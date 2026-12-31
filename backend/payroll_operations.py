"""Payroll operations: time records, payout batches, accountant summaries."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

from backend.contractor_management import (
    compute_payment_summary_amounts,
    sum_payments_ytd,
    user_is_contractor,
    user_is_short_term_temp,
)
from backend.payroll_identity import (
    fetch_payroll_profile_row,
    get_or_create_payroll_cycle_unified,
    payroll_profiles_active,
)
from backend.payroll_payment_protection import (
    ACCOUNTANT_APPROVAL_INVALIDATED,
    PayrollLifecycleConflict,
    audit_json_with_events,
    batch_has_payment_history,
    has_required_accountant_approval,
    line_has_payment_history,
    lock_payout_batch,
    require_authenticated_actor,
    require_no_payment_history,
    rollback_on_failure,
    stored_dict,
)
from backend.payroll_worker_categories import (
    CATEGORY_LABELS,
    WORKER_CATEGORIES,
    batch_send_to_accountant_enabled,
    default_send_to_accountant_for_category,
)
from backend.ta_helpers import invalidate_schema_cache, json_safe, table_exists, table_has_column

BATCH_STATUSES = (
    "draft",
    "hours_reviewed",
    "sent_to_accountant",
    "accountant_reviewed",
    "approved_for_payment",
    "paid",
    "closed",
)


def worker_category_for_user(
    conn,
    user_id: int,
    *,
    on: Optional[date] = None,
    assignments: Optional[list[dict]] = None,
    known_not_system: bool = False,
) -> str:
    """Resolve payroll worker category for a user.

    When ``on`` is set (work date), uses employment-category history covering that
    America/New_York calendar day. When omitted, uses business today — still via
    history, not a CURDATE()-only lane query that ignores past periods.

    ``known_not_system=True`` skips the portal/system-user check when the caller
    already filtered system accounts (avoids N remote round-trips in coverage scans).
    """
    if not known_not_system:
        try:
            from backend.portal_system_users import is_portal_system_user

            if is_portal_system_user(conn, int(user_id)):
                return "system"
        except Exception:
            pass

    from backend.business_time import business_today
    from backend.employment_category_history import (
        category_from_employment_history,
        load_user_employment_assignments,
    )

    on_day = on or business_today()
    rows = assignments
    if rows is None:
        try:
            rows = load_user_employment_assignments(conn, int(user_id))
        except Exception:
            rows = []

    from_history = category_from_employment_history(rows, on_day)
    if from_history:
        return from_history

    # No covering history row — fall back to legacy lane inference (today-only).
    try:
        from backend.hr_forms.delivery import infer_user_form_lanes

        lanes = infer_user_form_lanes(conn, user_id)
        if "tryout" in lanes:
            return "tryout"
        has_1099 = "contractor_1099" in lanes
        has_temp = "temp_worker" in lanes
        if has_temp and not has_1099:
            return "temp"
        if has_1099:
            return "contractor_1099"
    except Exception:
        try:
            has_1099 = user_is_contractor(conn, user_id)
            has_temp = user_is_short_term_temp(conn, user_id)
            if has_temp and not has_1099:
                return "temp"
            if has_1099:
                return "contractor_1099"
        except Exception:
            pass
    return "w2"


def _session_work_date_et(clock_in_at: Any) -> Optional[date]:
    """Business (America/New_York) calendar date for a shift clock-in.

    ``shift_sessions.clock_in_at`` is stored as naive Eastern wall time
    (``eastern_now_naive``), not UTC — same rule as the payroll cycle week.
    Aware values are converted to Eastern.
    """
    from backend.payroll_identity import payroll_calendar_date_for_cycle

    dt: Optional[datetime] = None
    if isinstance(clock_in_at, datetime):
        dt = clock_in_at
    elif clock_in_at is not None:
        try:
            dt = datetime.fromisoformat(str(clock_in_at).strip().replace("Z", "+00:00"))
        except ValueError:
            dt = _parse_dt(clock_in_at)
    if dt is None:
        return None
    return payroll_calendar_date_for_cycle(dt)


def _date_start_dt(value: str) -> datetime:
    """Inclusive lower bound for a YYYY-MM-DD (or datetime) filter."""
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("date required")
    try:
        d = datetime.fromisoformat(raw.replace("Z", "+00:00")[:10]).date()
    except ValueError as exc:
        raise ValueError("Invalid date") from exc
    return datetime(d.year, d.month, d.day)


def _date_end_exclusive_dt(value: str) -> datetime:
    """Exclusive upper bound (start of day after YYYY-MM-DD)."""
    start = _date_start_dt(value)
    return start + timedelta(days=1)


def _money(val: Any) -> Decimal:
    try:
        return Decimal(str(val or 0)).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("0.00")


def _parse_dt(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    try:
        return datetime.fromisoformat(str(val).replace("Z", "+00:00")[:19])
    except Exception:
        return None


def format_hours_display(seconds: Any) -> str:
    if seconds is None:
        return "—"
    s = max(0, int(seconds))
    h = s // 3600
    m = (s % 3600) // 60
    dec = round(s / 3600, 2)
    if h > 0:
        return f"{h}h {m}m ({dec} h)"
    if m > 0:
        return f"{m}m ({dec} h)"
    return f"{dec} h"


RECORD_WORKER_CATEGORIES = ("w2", "contractor_1099", "temp")


def parse_record_worker_category(value: Any) -> Optional[str]:
    """None leaves the stored classification alone. An empty string clears it."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "":
        return ""
    if text not in RECORD_WORKER_CATEGORIES:
        raise ValueError("worker_category must be w2, contractor_1099, or temp")
    return text


def ensure_payroll_worker_category_column(cursor) -> None:
    if not table_exists(cursor, "shift_sessions"):
        return
    if table_has_column(cursor, "shift_sessions", "payroll_worker_category"):
        return
    try:
        cursor.execute(
            """
            ALTER TABLE shift_sessions
            ADD COLUMN payroll_worker_category VARCHAR(32) NULL
            """
        )
    except Exception as exc:
        if getattr(exc, "args", (None,))[0] != 1060:
            raise
    invalidate_schema_cache()


def ensure_payroll_hours_approved_column(cursor) -> None:
    if not table_exists(cursor, "shift_sessions"):
        return
    if table_has_column(cursor, "shift_sessions", "payroll_hours_approved"):
        return
    try:
        cursor.execute(
            """
            ALTER TABLE shift_sessions
            ADD COLUMN payroll_hours_approved TINYINT(1) NOT NULL DEFAULT 0
            """
        )
    except Exception as exc:
        # 1060: duplicate column — another request added it first; refresh cache.
        if getattr(exc, "args", (None,))[0] != 1060:
            raise
    invalidate_schema_cache()


def time_record_status(row: dict) -> str:
    st = str(row.get("status") or "")
    if st == "active":
        return "open"
    if bool(row.get("payroll_hours_approved")):
        return "approved"
    if bool(row.get("manual_override")):
        return "pending_approval"
    if str(row.get("payroll_cycle_review_state") or "") == "approved":
        return "approved"
    if st in ("completed", "auto_closed"):
        return "completed"
    return st or "completed"


def ensure_payout_batches_tables(cursor) -> None:
    if not table_exists(cursor, "payout_batches"):
        cursor.execute(
            """
            CREATE TABLE payout_batches (
              id INT AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              batch_name VARCHAR(255) NOT NULL,
              worker_category VARCHAR(32) NOT NULL,
              pay_period_start DATE NOT NULL,
              pay_period_end DATE NOT NULL,
              payout_frequency VARCHAR(16) NOT NULL DEFAULT 'biweekly',
              status VARCHAR(32) NOT NULL DEFAULT 'draft',
              notes TEXT NULL,
              supplemental_for_user_id INT NULL,
              supplemental_reason VARCHAR(500) NULL,
              worker_count INT NOT NULL DEFAULT 0,
              total_approved_hours DECIMAL(12,2) NOT NULL DEFAULT 0,
              total_gross_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
              total_adjustments DECIMAL(12,2) NOT NULL DEFAULT 0,
              total_payout_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
              documents_missing_count INT NOT NULL DEFAULT 0,
              send_to_accountant TINYINT(1) NOT NULL DEFAULT 0,
              sent_to_accountant_at DATETIME NULL,
              paid_at DATETIME NULL,
              created_by INT NULL,
              approved_by INT NULL,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
              INDEX idx_pb_org_cat (organization_id, worker_category, pay_period_start),
              INDEX idx_pb_org_status (organization_id, status)
            ) ENGINE=InnoDB
            """
        )
    if table_exists(cursor, "payout_batches") and not table_has_column(
        cursor, "payout_batches", "send_to_accountant"
    ):
        try:
            cursor.execute(
                """
                ALTER TABLE payout_batches
                ADD COLUMN send_to_accountant TINYINT(1) NOT NULL DEFAULT 0
                """
            )
        except Exception as exc:
            if getattr(exc, "args", (None,))[0] != 1060:
                raise
        # Additive backfill only: category defaults. Does not touch statuses or payments.
        cursor.execute(
            """
            UPDATE payout_batches
            SET send_to_accountant = 1
            WHERE worker_category = 'w2' AND send_to_accountant = 0
            """
        )
        invalidate_schema_cache()
    # Existing databases receive supplemental_for_user_id and supplemental_reason
    # only from backend/sql/payout_batch_supplemental_v1.sql. A payout-batch
    # request must not ALTER production tables.
    if not table_exists(cursor, "payout_batch_lines"):
        cursor.execute(
            """
            CREATE TABLE payout_batch_lines (
              id INT AUTO_INCREMENT PRIMARY KEY,
              batch_id INT NOT NULL,
              organization_id INT NOT NULL,
              user_id INT NULL,
              worker_name_snapshot VARCHAR(255) NOT NULL,
              worker_category VARCHAR(32) NOT NULL,
              approved_hours DECIMAL(10,2) NOT NULL DEFAULT 0,
              rate DECIMAL(10,2) NOT NULL DEFAULT 0,
              gross_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
              adjustments DECIMAL(10,2) NOT NULL DEFAULT 0,
              total_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
              payment_method VARCHAR(64) NULL,
              payment_reference VARCHAR(255) NULL,
              payment_date DATE NULL,
              line_status VARCHAR(32) NOT NULL DEFAULT 'pending',
              document_status VARCHAR(64) NULL,
              notes TEXT NULL,
              gross_wages DECIMAL(10,2) NULL,
              federal_withholding DECIMAL(10,2) NULL,
              state_withholding DECIMAL(10,2) NULL,
              city_withholding DECIMAL(10,2) NULL,
              social_security_withholding DECIMAL(10,2) NULL,
              medicare_withholding DECIMAL(10,2) NULL,
              other_deductions DECIMAL(10,2) NULL,
              net_pay DECIMAL(10,2) NULL,
              accountant_notes TEXT NULL,
              accountant_updated_at DATETIME NULL,
              accountant_updated_by INT NULL,
              source_type VARCHAR(32) NOT NULL DEFAULT 'manual',
              source_shift_session_ids JSON NULL,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
              INDEX idx_pbl_batch (batch_id),
              CONSTRAINT fk_pbl_batch FOREIGN KEY (batch_id) REFERENCES payout_batches(id) ON DELETE CASCADE
            ) ENGINE=InnoDB
            """
        )


def list_time_records(
    conn,
    organization_id: int,
    *,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    user_id: Optional[int] = None,
    worker_category: Optional[str] = None,
    status_filter: Optional[str] = None,
    limit: int = 500,
) -> list[dict]:
    if not payroll_profiles_active(conn):
        return []
    chk = conn.cursor()
    ensure_payroll_hours_approved_column(chk)
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    has_remarks = table_has_column(chk, "shift_sessions", "period_adjustment_remarks")
    has_override = table_has_column(chk, "shift_sessions", "manual_override")
    has_hours_approved = table_has_column(chk, "shift_sessions", "payroll_hours_approved")
    has_review = table_has_column(chk, "payroll_cycles", "review_state")
    remarks_sel = (
        ", s.period_adjustment_remarks"
        if has_remarks
        else ", NULL AS period_adjustment_remarks"
    )
    override_sel = ", s.manual_override" if has_override else ", 0 AS manual_override"
    hours_approved_sel = (
        ", s.payroll_hours_approved"
        if has_hours_approved
        else ", 0 AS payroll_hours_approved"
    )
    has_class_override = table_has_column(
        chk, "shift_sessions", "payroll_classification_override"
    )
    class_sel = (
        ", s.payroll_classification_override"
        if has_class_override
        else ", NULL AS payroll_classification_override"
    )
    has_rate_override = table_has_column(chk, "shift_sessions", "payroll_rate_override")
    rate_override_sel = (
        ", s.payroll_rate_override"
        if has_rate_override
        else ", NULL AS payroll_rate_override"
    )
    has_record_cat = table_has_column(chk, "shift_sessions", "payroll_worker_category")
    record_cat_sel = (
        ", s.payroll_worker_category"
        if has_record_cat
        else ", NULL AS payroll_worker_category"
    )
    review_sel = ", pc.review_state AS payroll_cycle_review_state" if has_review else ""
    jt_cols = []
    for col in (
        "scheduled_end_at",
        "force_checkout_at",
        "force_checkout_waived",
        "force_checked_out_at",
        "checkout_type",
        "continuation_allowed",
    ):
        if table_has_column(chk, "shift_sessions", col):
            jt_cols.append(f"s.{col}")
    jt_sel = (", " + ", ".join(jt_cols)) if jt_cols else ""
    if has_ss_org:
        org_clause = "s.organization_id = %s"
    else:
        org_clause = "u.organization_id = %s"
    c = conn.cursor(dictionary=True)
    q = f"""
        SELECT s.id, s.user_id, s.clock_in_at, s.clock_out_at, s.status,
               s.total_break_seconds, s.net_work_seconds
               {override_sel}{hours_approved_sel}{class_sel}{rate_override_sel}{record_cat_sel}{remarks_sel}{jt_sel},
               pp.first_name, pp.last_name
               {review_sel}
        FROM shift_sessions s
        JOIN users u ON u.id = s.user_id
        JOIN payroll_profiles pp ON pp.user_id = s.user_id
        JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
        WHERE {org_clause}
    """
    params: list[Any] = [int(organization_id)]
    # Prefer range predicates (sargable) over DATE(column) so clock_in indexes can be used.
    if from_date and to_date:
        from backend.payroll_week_period import canonical_inclusive_period

        start_d, end_d = canonical_inclusive_period(from_date, to_date)
        from_date = start_d.isoformat()
        to_date = end_d.isoformat()
    if from_date:
        q += " AND s.clock_in_at >= %s"
        params.append(_date_start_dt(from_date))
    if to_date:
        q += " AND s.clock_in_at < %s"
        params.append(_date_end_exclusive_dt(to_date))
    if user_id:
        q += " AND s.user_id = %s"
        params.append(int(user_id))
    q += " ORDER BY s.clock_in_at DESC, s.id DESC LIMIT %s"
    params.append(int(limit))
    c.execute(q, params)
    rows = c.fetchall() or []
    out = []
    from backend.payroll_list_lookup_cache import build_payroll_list_lookup_cache

    uids = sorted({int(r["user_id"]) for r in rows if r.get("user_id") is not None})
    lookup = build_payroll_list_lookup_cache(conn, int(organization_id), uids)

    from backend.payroll_identity import payroll_week_bounds
    from backend.payroll_session_rate import resolve_session_hourly_rate
    from backend.payroll_week_ot import OT_MODE_DEFAULT, load_employee_week_ot_modes

    week_starts: list = []
    for row in rows:
        work_day = _session_work_date_et(row.get("clock_in_at"))
        if work_day:
            ws, _ = payroll_week_bounds(conn, work_day, int(organization_id))
            week_starts.append(ws)
    ot_modes = load_employee_week_ot_modes(conn, int(organization_id), uids, week_starts)

    for row in rows:
        uid = int(row["user_id"])
        rate_info = lookup.rate_for(uid)
        work_day = _session_work_date_et(row.get("clock_in_at"))
        from backend.payroll_classification import resolve_session_payroll_category

        profile_cat = lookup.category_for(uid, on=work_day)
        cat, class_source = resolve_session_payroll_category(
            profile_cat, row.get("payroll_classification_override")
        )
        if class_source == "profile":
            legacy = str(row.get("payroll_worker_category") or "").strip()
            if legacy in RECORD_WORKER_CATEGORIES:
                cat = legacy
                class_source = "record_override"
        if worker_category and worker_category != "all" and cat != worker_category:
            continue
        profile_rate = rate_info.get("hourly_rate")
        resolved_rate, rate_source, rate_override = resolve_session_hourly_rate(
            profile_rate, row.get("payroll_rate_override")
        )
        payroll_week_start = None
        ot_week_mode = OT_MODE_DEFAULT
        if work_day:
            ws, _ = payroll_week_bounds(conn, work_day, int(organization_id))
            payroll_week_start = ws.isoformat()
            ot_week_mode = ot_modes.get((uid, payroll_week_start), OT_MODE_DEFAULT)
        net = int(row.get("net_work_seconds") or 0)
        approved_sec = net
        rec = {
            "id": row["id"],
            "user_id": row["user_id"],
            "worker_name": f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip(),
            "worker_category": cat,
            "worker_category_label": CATEGORY_LABELS.get(cat, cat),
            "profile_worker_category": profile_cat,
            "classification_source": class_source,
            "worker_category_source": class_source,
            "payroll_classification_override": (
                cat if class_source == "record_override" else None
            ),
            "payroll_rate_override": float(rate_override) if rate_override is not None else None,
            "resolved_hourly_rate": float(resolved_rate) if resolved_rate > 0 else None,
            "profile_hourly_rate": float(profile_rate) if profile_rate else None,
            "rate_source": rate_source,
            "payroll_week_start": payroll_week_start,
            "ot_week_mode": ot_week_mode,
            "work_date": work_day.isoformat() if work_day else str(row.get("clock_in_at") or "")[:10],
            "clock_in_at": row.get("clock_in_at"),
            "clock_out_at": row.get("clock_out_at"),
            "break_seconds": int(row.get("total_break_seconds") or 0),
            "total_hours_display": format_hours_display(net),
            "approved_hours": round(approved_sec / 3600, 2),
            "approved_hours_display": format_hours_display(approved_sec),
            "hourly_rate": float(resolved_rate) if resolved_rate > 0 else rate_info.get("hourly_rate"),
            "rate_missing": bool(resolved_rate <= 0),
            "status": time_record_status(row),
            "notes": row.get("period_adjustment_remarks") or "",
            "payroll_hours_approved": bool(row.get("payroll_hours_approved")),
            "pending_approval": bool(row.get("manual_override"))
            and not bool(row.get("payroll_hours_approved")),
            "scheduled_end_at": row.get("scheduled_end_at"),
            "force_checkout_at": row.get("force_checkout_at"),
            "force_checkout_waived": bool(int(row.get("force_checkout_waived") or 0))
            if row.get("force_checkout_waived") is not None
            else False,
            "force_checked_out_at": row.get("force_checked_out_at"),
            "checkout_type": row.get("checkout_type"),
            "continuation_allowed": bool(int(row.get("continuation_allowed") or 0))
            if row.get("continuation_allowed") is not None
            else False,
            "was_force_checked_out": bool(row.get("force_checked_out_at")),
        }
        if status_filter and status_filter != "all" and rec["status"] != status_filter:
            continue
        out.append(json_safe(rec))
    _attach_role_segments_to_time_records(conn, out)
    from backend.payroll_time_record_breaks import attach_breaks_to_time_records

    attach_breaks_to_time_records(conn, out)
    _attach_tasks_to_time_records(conn, int(organization_id), out)
    locked: set[int] = set()
    try:
        locked = _finalized_payroll_session_ids(
            conn,
            int(organization_id),
            uids,
            [it.get("id") for it in out],
        )
    except Exception:
        locked = set()
    for it in out:
        it["payroll_finalized"] = int(it["id"]) in locked
    return out


def _tasks_for_shift(tasks: list[dict], item: dict) -> list[dict]:
    """Keep tasks that belong on this attendance window.

    Undated tasks stay visible. A timed task stays when it overlaps the shift
    or has no recorded clock-out yet.
    """
    clock_in = _as_naive_dt(item.get("clock_in_at"))
    clock_out = _as_naive_dt(item.get("clock_out_at"))
    kept = []
    for task in tasks or []:
        started = _as_naive_dt(task.get("started_at"))
        ended = _as_naive_dt(task.get("ended_at"))
        if started is None or ended is None or started == ended:
            kept.append(task)
            continue
        if clock_in is None:
            kept.append(task)
            continue
        if ended <= clock_in:
            continue
        if clock_out is not None and started >= clock_out:
            continue
        kept.append(task)
    return kept


def _attach_tasks_to_time_records(conn, organization_id: int, items: list[dict]) -> None:
    """Attach the same task rows Supervisor Performance shows on the shift timeline."""
    if not items:
        return
    from backend.supervisor_portal.employee_activity import _task_rows_for_user

    cursor = conn.cursor(dictionary=True)
    cache: dict[tuple[int, str], list] = {}
    for item in items:
        user_id = item.get("user_id")
        clock_in = item.get("clock_in_at")
        if user_id is None or not clock_in:
            item["tasks"] = []
            continue
        day = str(clock_in)[:10]
        key = (int(user_id), day)
        if key not in cache:
            try:
                selected = date.fromisoformat(day)
            except ValueError:
                cache[key] = []
            else:
                cache[key] = _task_rows_for_user(cursor, int(organization_id), selected, int(user_id))
        item["tasks"] = _tasks_for_shift(cache[key], item)


def _attach_role_segments_to_time_records(conn, items: list[dict]) -> None:
    """Attach role_segments + role_label for Time Records Role column (no payroll math change)."""
    if not items:
        return

    c = conn.cursor(dictionary=True)
    if not table_exists(c, "shift_job_segments"):
        for it in items:
            it["role_segments"] = []
            it["role_label"] = None
        return
    ids = [int(it["id"]) for it in items]
    ph = ",".join(["%s"] * len(ids))
    c.execute(
        f"""
        SELECT id, shift_session_id, category_id, role_id,
               category_code, role_code,
               category_name_snapshot, role_name_snapshot,
               started_at, ended_at, change_source
        FROM shift_job_segments
        WHERE shift_session_id IN ({ph})
        ORDER BY shift_session_id ASC, started_at ASC, id ASC
        """,
        tuple(ids),
    )
    by_session: dict[int, list] = {}
    for row in c.fetchall() or []:
        sid = int(row["shift_session_id"])
        cat = row.get("category_name_snapshot")
        role = row.get("role_name_snapshot")
        label = f"{cat} — {role}" if cat and role else None
        by_session.setdefault(sid, []).append(
            json_safe(
                {
                    "id": row["id"],
                    "category_id": row.get("category_id"),
                    "role_id": row.get("role_id"),
                    "category_code": row.get("category_code"),
                    "role_code": row.get("role_code"),
                    "category_name": cat,
                    "role_name": role,
                    "display_label": label,
                    "started_at": row.get("started_at"),
                    "ended_at": row.get("ended_at"),
                    "change_source": row.get("change_source"),
                }
            )
        )
    for it in items:
        segs = by_session.get(int(it["id"]), [])
        it["role_segments"] = segs
        # Current/last role for the session summary column
        it["role_label"] = segs[-1]["display_label"] if segs else None


def _sum_break_seconds(conn, shift_id: int) -> int:
    from backend.payroll_time_record_breaks import (
        completed_break_seconds,
        load_session_breaks,
    )

    return completed_break_seconds(load_session_breaks(conn, int(shift_id)))


def _geofence_for_user(conn, user_id: int, organization_id: int) -> int:
    c = conn.cursor(dictionary=True)
    if table_exists(c, "user_geofences"):
        c.execute(
            """
            SELECT geofence_id FROM user_geofences
            WHERE user_id=%s
            ORDER BY is_primary DESC, geofence_id ASC
            LIMIT 1
            """,
            (int(user_id),),
        )
        row = c.fetchone()
        if row and row.get("geofence_id") is not None:
            return int(row["geofence_id"])
    chk = conn.cursor()
    if table_has_column(chk, "geofences", "organization_id"):
        c.execute(
            """
            SELECT id FROM geofences
            WHERE organization_id=%s AND active=1
            ORDER BY id ASC
            LIMIT 1
            """,
            (int(organization_id),),
        )
    else:
        c.execute(
            """
            SELECT id FROM geofences
            WHERE active=1
            ORDER BY id ASC
            LIMIT 1
            """,
        )
    row = c.fetchone()
    if row and row.get("id") is not None:
        return int(row["id"])
    raise ValueError(
        "No active geofence for this organization. Configure a geofence under Time & Attendance."
    )


def _employment_category_for_user(conn, user_id: int) -> Optional[int]:
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "user_employment_categories"):
        return None
    c.execute(
        """
        SELECT employment_category_id FROM user_employment_categories
        WHERE user_id=%s AND effective_from <= CURDATE()
          AND (effective_to IS NULL OR effective_to >= CURDATE())
        ORDER BY effective_from DESC LIMIT 1
        """,
        (int(user_id),),
    )
    row = c.fetchone()
    if row and row.get("employment_category_id") is not None:
        return int(row["employment_category_id"])
    return None


def _session_in_org(conn, organization_id: int, session_id: int) -> bool:
    chk = conn.cursor()
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    c = conn.cursor(dictionary=True)
    if has_ss_org:
        c.execute(
            "SELECT id FROM shift_sessions WHERE id=%s AND organization_id=%s",
            (int(session_id), int(organization_id)),
        )
    else:
        c.execute(
            """
            SELECT s.id FROM shift_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.id=%s AND u.organization_id=%s
            """,
            (int(session_id), int(organization_id)),
        )
    return c.fetchone() is not None


def _parse_clock_dt(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _user_has_active_shift(conn, user_id: int) -> bool:
    c = conn.cursor()
    c.execute(
        "SELECT id FROM shift_sessions WHERE user_id=%s AND status='active' LIMIT 1",
        (int(user_id),),
    )
    return c.fetchone() is not None


def _parse_optional_id(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, str) and not val.strip():
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        raise ValueError("category_id and role_id must be integers") from None


def _count_role_segments(conn, session_id: int) -> int:
    c = conn.cursor()
    if not table_exists(c, "shift_job_segments"):
        return 0
    c.execute(
        "SELECT COUNT(*) AS cnt FROM shift_job_segments WHERE shift_session_id=%s",
        (int(session_id),),
    )
    row = c.fetchone()
    if isinstance(row, dict):
        return int(row.get("cnt") or 0)
    if row is None:
        return 0
    return int(row[0] or 0)


def _resync_role_segments_to_session_clock(
    conn,
    organization_id: int,
    *,
    session_id: int,
    user_id: int,
    started_at: datetime,
    ended_at: Optional[datetime] = None,
) -> bool:
    """Align first/last role-segment edges to the session clock without collapsing history.

    Multi-segment sessions keep intermediate segments byte-for-byte unchanged and
    retain stable segment IDs. Only the first segment start and/or last segment end
    are adjusted when needed for chronology with the new clock window.

    Previously this path deleted all segments and inserted one span from the last
    assignment — that destroyed valid role-switch history on day-level clock edits.
    """
    del organization_id, user_id  # reserved for call-site compatibility
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "shift_job_segments"):
        return False
    c.execute(
        """
        SELECT id, started_at, ended_at, category_id, role_id, category_role_id
        FROM shift_job_segments
        WHERE shift_session_id=%s
        ORDER BY started_at ASC, id ASC
        """,
        (int(session_id),),
    )
    segments = list(c.fetchall() or [])
    if not segments:
        return False

    def _as_dt(val: Any) -> Optional[datetime]:
        if val is None or val == "":
            return None
        if isinstance(val, datetime):
            return val.replace(tzinfo=None) if val.tzinfo else val
        return _parse_clock_dt(val)

    first = dict(segments[0])
    last = dict(segments[-1])
    first_id = int(first["id"])
    last_id = int(last["id"])
    first_start = _as_dt(first.get("started_at"))
    first_end = _as_dt(first.get("ended_at"))
    last_start = _as_dt(last.get("started_at"))
    last_end = _as_dt(last.get("ended_at"))
    new_start = started_at
    new_end = ended_at

    if first_end is not None and new_start >= first_end:
        raise ValueError(
            "Clock in would invalidate the first role segment "
            f"(starts at {first_start}, ends at {first_end}). "
            "Edit role segments individually or choose an earlier clock in."
        )
    if new_end is not None and last_start is not None and new_end <= last_start:
        raise ValueError(
            "Clock out would invalidate the last role segment "
            f"(starts at {last_start}). "
            "Edit role segments individually or choose a later clock out."
        )

    # Proposed windows for validation (middle segments unchanged).
    proposed: list[dict] = []
    for i, seg in enumerate(segments):
        row = dict(seg)
        if i == 0:
            row["started_at"] = new_start
        if i == len(segments) - 1:
            row["ended_at"] = new_end
        proposed.append(row)
    _validate_role_segment_windows(
        proposed,
        session_clock_in=new_start,
        session_clock_out=new_end,
    )

    upd = conn.cursor()
    changed = False
    if first_start != new_start:
        upd.execute(
            """
            UPDATE shift_job_segments
            SET started_at=%s
            WHERE id=%s AND shift_session_id=%s
            """,
            (new_start, first_id, int(session_id)),
        )
        changed = True

    # An open parent day must not wipe a manager-set last-segment end.
    if last_end != new_end and not (new_end is None and last_end is not None):
        sets = ["ended_at=%s"]
        params: list[Any] = [new_end]
        if table_has_column(upd, "shift_job_segments", "close_source"):
            if new_end is None:
                sets.append("close_source=NULL")
            else:
                sets.append("close_source=%s")
                params.append("payroll_manual")
        params.extend([last_id, int(session_id)])
        upd.execute(
            f"""
            UPDATE shift_job_segments
            SET {', '.join(sets)}
            WHERE id=%s AND shift_session_id=%s
            """,
            tuple(params),
        )
        changed = True

    if changed:
        _sync_session_current_assignment_from_segments(conn, int(session_id), proposed)
    return True


def _apply_time_record_role_tag(
    conn,
    organization_id: int,
    *,
    session_id: int,
    user_id: int,
    category_id: int,
    role_id: int,
    started_at: datetime,
    ended_at: Optional[datetime] = None,
) -> None:
    """Tag a payroll time record with a single category/role for the shift window.

    Manager correction path: replaces prior segments for this session with one
    span so the Role column matches the tagged assignment. Does not enforce
    employee allowed-work-assignment rules.
    """
    from backend.shift_job_tracking import (
        ensure_shift_job_tracking_schema,
        resolve_active_assignment,
    )

    c = conn.cursor(dictionary=True)
    ensure_shift_job_tracking_schema(c)
    if not table_exists(c, "shift_job_segments"):
        raise ValueError("Role tracking is not available")

    assignment = resolve_active_assignment(
        c, int(organization_id), category_id=int(category_id), role_id=int(role_id)
    )
    started = started_at
    ended = ended_at
    if ended is not None and ended <= started:
        raise ValueError("Clock out must be after clock in")

    ins = conn.cursor()
    ins.execute(
        "DELETE FROM shift_job_segments WHERE shift_session_id=%s",
        (int(session_id),),
    )
    cols = (
        "shift_session_id, user_id, category_id, role_id, category_role_id, "
        "category_code, role_code, category_name_snapshot, role_name_snapshot, "
        "started_at, ended_at, change_source"
    )
    values = (
        int(session_id),
        int(user_id),
        int(assignment["category_id"]),
        int(assignment["role_id"]),
        int(assignment["id"]),
        assignment.get("category_code"),
        assignment.get("role_code"),
        assignment.get("category_name"),
        assignment.get("role_name"),
        started,
        ended,
        "payroll_manual",
    )
    if table_has_column(ins, "shift_job_segments", "close_source") and ended is not None:
        cols += ", close_source"
        values = values + ("payroll_manual",)
    placeholders = ", ".join(["%s"] * len(values))
    ins.execute(
        f"INSERT INTO shift_job_segments ({cols}) VALUES ({placeholders})",
        values,
    )

    upd: list[str] = []
    vals: list[Any] = []
    if table_has_column(ins, "shift_sessions", "current_category_id"):
        upd.append("current_category_id=%s")
        vals.append(int(assignment["category_id"]) if ended is None else None)
    if table_has_column(ins, "shift_sessions", "current_role_id"):
        upd.append("current_role_id=%s")
        vals.append(int(assignment["role_id"]) if ended is None else None)
    if table_has_column(ins, "shift_sessions", "current_category_role_id"):
        upd.append("current_category_role_id=%s")
        vals.append(int(assignment["id"]) if ended is None else None)
    if upd:
        vals.append(int(session_id))
        ins.execute(f"UPDATE shift_sessions SET {', '.join(upd)} WHERE id=%s", vals)


def _apply_saved_classification(conn, organization_id: int, session_id: int, record_category: str) -> None:
    """Store a classification on the session override. Does not clear approval or payout lines."""
    from backend.payroll_classification import set_session_payroll_classification_override

    set_session_payroll_classification_override(
        conn,
        int(organization_id),
        int(session_id),
        value=record_category or None,
    )


def create_manual_time_record(
    conn,
    organization_id: int,
    *,
    user_id: int,
    clock_in_at: Any,
    clock_out_at: Any = None,
    remarks: str = "",
    category_id: Any = None,
    role_id: Any = None,
    worker_category: Any = None,
) -> dict:
    ci = _parse_clock_dt(clock_in_at)
    co_raw = clock_out_at
    co = _parse_clock_dt(co_raw) if co_raw is not None and str(co_raw).strip() != "" else None
    if not ci:
        raise ValueError("Clock in is required")
    if co is not None and co <= ci:
        raise ValueError("Clock out must be after clock in")
    cat_id = _parse_optional_id(category_id)
    rol_id = _parse_optional_id(role_id)
    if (cat_id is None) ^ (rol_id is None):
        raise ValueError("category_id and role_id are required together to tag a role")
    uid = int(user_id)
    oid = int(organization_id)
    if co is None and _user_has_active_shift(conn, uid):
        open_cur = conn.cursor(dictionary=True)
        open_cur.execute(
            """
            SELECT id, clock_in_at FROM shift_sessions
            WHERE user_id=%s AND status='active'
            ORDER BY clock_in_at DESC LIMIT 1
            """,
            (uid,),
        )
        open_row = open_cur.fetchone() or {}
        open_id = open_row.get("id")
        open_ci = open_row.get("clock_in_at")
        when = str(open_ci)[:16] if open_ci else "unknown date"
        raise ValueError(
            f"Worker already has an open shift (#{open_id} from {when}). "
            "Clock them out first or edit the existing record — widen date filters if it is outside this period."
        )
    pc_id = get_or_create_payroll_cycle_unified(conn, ci, oid)
    geofence_id = _geofence_for_user(conn, uid, oid)
    employment_category_id = _employment_category_for_user(conn, uid)

    chk = conn.cursor()
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    has_remarks = table_has_column(chk, "shift_sessions", "period_adjustment_remarks")
    has_manual = table_has_column(chk, "shift_sessions", "manual_override")
    record_category = parse_record_worker_category(worker_category)

    if co is None:
        status = "active"
        net = None
    else:
        status = "completed"
        net = int((co - ci).total_seconds())

    cols = [
        "user_id",
        "payroll_cycle_id",
        "geofence_id",
        "employment_category_id",
        "clock_in_at",
        "clock_out_at",
        "status",
        "total_break_seconds",
        "net_work_seconds",
    ]
    vals: list[Any] = [uid, pc_id, geofence_id, employment_category_id, ci, co, status, 0, net]
    if has_ss_org:
        cols.insert(1, "organization_id")
        vals.insert(1, oid)
    if has_manual:
        cols.append("manual_override")
        vals.append(1)
    if has_remarks:
        cols.append("period_adjustment_remarks")
        vals.append((remarks or "Manual payroll entry")[:2000])

    placeholders = ", ".join(["%s"] * len(cols))
    c = conn.cursor()
    c.execute(
        f"INSERT INTO shift_sessions ({', '.join(cols)}) VALUES ({placeholders})",
        tuple(vals),
    )
    sid = c.lastrowid
    if cat_id is not None and rol_id is not None:
        _apply_time_record_role_tag(
            conn,
            oid,
            session_id=sid,
            user_id=uid,
            category_id=cat_id,
            role_id=rol_id,
            started_at=ci,
            ended_at=co,
        )
    conn.commit()
    if record_category:
        _apply_saved_classification(conn, oid, int(sid), record_category)
    # UI reloads the filtered list after save — avoid list_time_records(limit=2000).
    return {
        "id": int(sid),
        "user_id": uid,
        "clock_in_at": ci,
        "clock_out_at": co,
        "status": "open" if co is None else "pending_approval",
        "payroll_hours_approved": False,
        "worker_category": record_category or None,
    }


def update_time_record(
    conn,
    organization_id: int,
    session_id: int,
    *,
    clock_in_at: Any = None,
    clock_out_at: Any = None,
    remarks: Optional[str] = None,
    category_id: Any = None,
    role_id: Any = None,
    worker_category: Any = None,
) -> dict:
    sid = int(session_id)
    if not _session_in_org(conn, organization_id, sid):
        raise ValueError("Time record not found")

    chk = conn.cursor()
    has_remarks = table_has_column(chk, "shift_sessions", "period_adjustment_remarks")
    has_manual = table_has_column(chk, "shift_sessions", "manual_override")
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    record_category = parse_record_worker_category(worker_category)
    ensure_payroll_hours_approved_column(chk)
    has_hours_approved = table_has_column(chk, "shift_sessions", "payroll_hours_approved")

    ci = _parse_clock_dt(clock_in_at) if clock_in_at is not None else None
    co = _parse_clock_dt(clock_out_at) if clock_out_at is not None else None
    # Retag only when the client sends a complete category+role pair.
    cat_provided = category_id is not None and str(category_id).strip() != ""
    rol_provided = role_id is not None and str(role_id).strip() != ""
    wants_role_tag = cat_provided or rol_provided
    cat_id = rol_id = None
    if wants_role_tag:
        if not cat_provided or not rol_provided:
            raise ValueError("category_id and role_id are required together to tag a role")
        cat_id = _parse_optional_id(category_id)
        rol_id = _parse_optional_id(role_id)
        if cat_id is None or rol_id is None:
            raise ValueError("category_id and role_id are required together to tag a role")

    c = conn.cursor(dictionary=True)
    approved_sel = ", payroll_hours_approved" if has_hours_approved else ""
    c.execute(
        f"SELECT user_id, clock_in_at, clock_out_at{approved_sel} FROM shift_sessions WHERE id=%s",
        (sid,),
    )
    cur = c.fetchone()
    if not cur:
        raise ValueError("Time record not found")

    new_ci = ci if ci is not None else cur.get("clock_in_at")
    if clock_out_at is not None and str(clock_out_at).strip() == "":
        new_co = None
    elif co is not None:
        new_co = co
    else:
        new_co = cur.get("clock_out_at")
    if isinstance(new_ci, str):
        new_ci = _parse_clock_dt(new_ci)
    if isinstance(new_co, str):
        new_co = _parse_clock_dt(new_co)
    if not new_ci:
        raise ValueError("Clock in is required")
    if new_co is not None and new_co <= new_ci:
        raise ValueError("Clock out must be after clock in")

    updates = ["clock_in_at=%s"]
    params: list[Any] = [new_ci]
    if new_co is None:
        updates.append("clock_out_at=NULL")
        updates.append("status=%s")
        params.append("active")
    else:
        updates.append("clock_out_at=%s")
        params.append(new_co)
        updates.append("status=%s")
        params.append("completed")

    if has_manual:
        updates.append("manual_override=1")
    if has_remarks and remarks is not None:
        updates.append("period_adjustment_remarks=%s")
        params.append(str(remarks)[:2000])
    where = "id=%s"
    params.append(sid)
    if has_ss_org:
        where += " AND organization_id=%s"
        params.append(int(organization_id))

    c2 = conn.cursor()
    c2.execute(f"UPDATE shift_sessions SET {', '.join(updates)} WHERE {where}", tuple(params))
    # MySQL reports 0 affected rows when SET values are unchanged (common when only
    # retagging category/role). Session was already verified via _session_in_org + SELECT.
    if c2.rowcount < 1 and not _session_in_org(conn, organization_id, sid):
        raise ValueError("Time record not found")

    if wants_role_tag and cat_id is not None and rol_id is not None:
        seg_count = _count_role_segments(conn, sid)
        if seg_count > 1:
            raise ValueError(
                "This attendance day has multiple role segments. "
                "Edit each role segment individually — day-level role tagging "
                "would replace the full role history."
            )
        _apply_time_record_role_tag(
            conn,
            int(organization_id),
            session_id=sid,
            user_id=int(cur["user_id"]),
            category_id=cat_id,
            role_id=rol_id,
            started_at=new_ci,
            ended_at=new_co,
        )
    else:
        # Clock/metadata edits realign only first/last segment edges (preserve history).
        _resync_role_segments_to_session_clock(
            conn,
            int(organization_id),
            session_id=sid,
            user_id=int(cur["user_id"]),
            started_at=new_ci,
            ended_at=new_co,
        )
    from backend.payroll_time_record_breaks import recompute_session_work_seconds

    recomputed = recompute_session_work_seconds(conn, sid)
    conn.commit()

    # UI reloads the filtered list after save — avoid list_time_records(limit=2000).
    status = "open" if new_co is None else "pending_approval"
    if recomputed.get("approval_cleared"):
        status = "pending_approval"
    if record_category is not None:
        _apply_saved_classification(conn, int(organization_id), sid, record_category)
    return {
        "id": sid,
        "user_id": int(cur["user_id"]),
        "clock_in_at": new_ci,
        "clock_out_at": new_co,
        "status": status,
        "net_work_seconds": recomputed.get("net_work_seconds"),
        "total_break_seconds": recomputed.get("total_break_seconds"),
        "approved_hours": recomputed.get("approved_hours"),
        "approval_cleared": recomputed.get("approval_cleared"),
        "has_open_break": recomputed.get("has_open_break"),
        "worker_category": record_category or None,
    }


def _payroll_hours_approve_sets(has_manual: bool) -> list[str]:
    sets = ["payroll_hours_approved=1"]
    if has_manual:
        sets.append("manual_override=0")
    return sets


def session_ids_locked_by_finalized_payroll(session_ids, payloads) -> set[int]:
    """Session ids that appear on a finalized payout line payload."""
    wanted: set[int] = set()
    for raw_id in session_ids or []:
        try:
            wanted.add(int(raw_id))
        except (TypeError, ValueError):
            continue
    found: set[int] = set()
    for raw in payloads or []:
        if raw is None or raw == "":
            continue
        try:
            parsed = raw if isinstance(raw, (list, tuple)) else json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(parsed, (list, tuple)):
            continue
        for item in parsed:
            try:
                sid = int(item)
            except (TypeError, ValueError):
                continue
            if sid in wanted:
                found.add(sid)
    return found


def _finalized_payroll_session_ids(conn, organization_id: int, user_ids, session_ids) -> set[int]:
    ids = []
    for raw_id in session_ids or []:
        try:
            ids.append(int(raw_id))
        except (TypeError, ValueError):
            continue
    users = []
    for raw_id in user_ids or []:
        try:
            users.append(int(raw_id))
        except (TypeError, ValueError):
            continue
    if not ids or not users:
        return set()
    c = conn.cursor()
    if not table_exists(c, "payout_batches") or not table_exists(c, "payout_batch_lines"):
        return set()
    if not table_has_column(c, "payout_batches", "payout_details_finalized_at"):
        return set()
    if not table_has_column(c, "payout_batch_lines", "source_shift_session_ids"):
        return set()
    uniq = sorted(set(users))
    ph = ",".join(["%s"] * len(uniq))
    cur = conn.cursor(dictionary=True)
    cur.execute(
        f"""
        SELECT l.source_shift_session_ids
        FROM payout_batch_lines l
        INNER JOIN payout_batches b ON b.id = l.batch_id
        WHERE b.organization_id = %s
          AND b.payout_details_finalized_at IS NOT NULL
          AND l.user_id IN ({ph})
          AND l.source_shift_session_ids IS NOT NULL
        """,
        tuple([int(organization_id), *uniq]),
    )
    payloads = [row.get("source_shift_session_ids") for row in cur.fetchall() or []]
    return session_ids_locked_by_finalized_payroll(ids, payloads)


def approve_time_record(conn, organization_id: int, session_id: int) -> dict:
    if not _session_in_org(conn, organization_id, session_id):
        raise ValueError("Time record not found")
    who = conn.cursor(dictionary=True)
    who.execute("SELECT user_id FROM shift_sessions WHERE id=%s", (int(session_id),))
    owner = who.fetchone() or {}
    locked = _finalized_payroll_session_ids(
        conn,
        int(organization_id),
        [owner.get("user_id")],
        [session_id],
    )
    if int(session_id) in locked:
        raise ValueError("Finalized payroll — this time record stays locked")
    from backend.payroll_time_record_breaks import assert_no_open_break_for_approval

    assert_no_open_break_for_approval(conn, int(session_id))
    chk = conn.cursor()
    ensure_payroll_hours_approved_column(chk)
    has_manual = table_has_column(chk, "shift_sessions", "manual_override")
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    sets = _payroll_hours_approve_sets(has_manual)
    where = "id=%s"
    params: list[Any] = [int(session_id)]
    if has_ss_org:
        where += " AND organization_id=%s"
        params.append(int(organization_id))
    c = conn.cursor()
    c.execute(f"UPDATE shift_sessions SET {', '.join(sets)} WHERE {where}", tuple(params))
    if c.rowcount < 1:
        raise ValueError("Time record not found")
    conn.commit()
    # UI reloads the list after approve; avoid re-running list_time_records (N rows × rate lookups).
    return {"id": int(session_id), "status": "approved", "payroll_hours_approved": True}


def bulk_approve_time_records(
    conn,
    organization_id: int,
    *,
    session_ids: Optional[list[int]] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    user_id: Optional[int] = None,
    worker_category: Optional[str] = None,
) -> dict:
    if session_ids:
        ids = [int(x) for x in session_ids]
    else:
        records = list_time_records(
            conn,
            organization_id,
            from_date=from_date,
            to_date=to_date,
            user_id=user_id,
            worker_category=worker_category,
            limit=2000,
        )
        ids = [
            int(r["id"])
            for r in records
            if r.get("status") in ("pending_approval", "completed")
        ]
    # Preserve order while de-duplicating.
    seen: set[int] = set()
    unique_ids: list[int] = []
    for sid in ids:
        if sid in seen:
            continue
        seen.add(sid)
        unique_ids.append(sid)
    ids = unique_ids
    if not ids:
        return {"approved": 0, "skipped": 0, "errors": []}

    chk = conn.cursor()
    ensure_payroll_hours_approved_column(chk)
    has_manual = table_has_column(chk, "shift_sessions", "manual_override")
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    ph = ",".join(["%s"] * len(ids))
    find = conn.cursor(dictionary=True)
    if has_ss_org:
        find.execute(
            f"SELECT id FROM shift_sessions WHERE id IN ({ph}) AND organization_id=%s",
            tuple(ids) + (int(organization_id),),
        )
    else:
        find.execute(
            f"""
            SELECT s.id FROM shift_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.id IN ({ph}) AND u.organization_id=%s
            """,
            tuple(ids) + (int(organization_id),),
        )
    found = {int(r["id"]) for r in (find.fetchall() or [])}
    errors = [
        {"id": sid, "error": "Time record not found"}
        for sid in ids
        if sid not in found
    ]
    valid = [sid for sid in ids if sid in found]
    if not valid:
        return {"approved": 0, "skipped": len(errors), "errors": errors}

    from backend.payroll_time_record_breaks import (
        OpenBreakApprovalError,
        assert_no_open_break_for_approval,
    )

    approvable: list[int] = []
    for sid in valid:
        try:
            assert_no_open_break_for_approval(conn, sid)
            approvable.append(sid)
        except OpenBreakApprovalError as exc:
            errors.append({"id": sid, "error": str(exc)})
    if not approvable:
        return {"approved": 0, "skipped": len(errors), "errors": errors}

    sets = _payroll_hours_approve_sets(has_manual)
    ph_valid = ",".join(["%s"] * len(approvable))
    where = f"id IN ({ph_valid})"
    params: list[Any] = list(approvable)
    if has_ss_org:
        where += " AND organization_id=%s"
        params.append(int(organization_id))
    upd = conn.cursor()
    upd.execute(
        f"UPDATE shift_sessions SET {', '.join(sets)} WHERE {where}",
        tuple(params),
    )
    conn.commit()
    return {"approved": len(approvable), "skipped": len(errors), "errors": errors}


def delete_time_record(conn, organization_id: int, session_id: int) -> bool:
    chk = conn.cursor()
    has_ss_org = table_has_column(chk, "shift_sessions", "organization_id")
    c = conn.cursor()
    if has_ss_org:
        c.execute(
            "DELETE FROM shift_sessions WHERE id=%s AND organization_id=%s",
            (int(session_id), int(organization_id)),
        )
    else:
        c.execute(
            """
            DELETE s FROM shift_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.id=%s AND u.organization_id=%s
            """,
            (int(session_id), int(organization_id)),
        )
    conn.commit()
    return c.rowcount > 0


def _segment_display_label(category_name: Any, role_name: Any) -> Optional[str]:
    if category_name and role_name:
        return f"{category_name} — {role_name}"
    return None


def _load_session_for_segment_edit(
    conn, organization_id: int, session_id: int
) -> dict:
    if not _session_in_org(conn, organization_id, session_id):
        raise ValueError("Time record not found")
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT id, user_id, clock_in_at, clock_out_at, status,
               net_work_seconds, total_break_seconds
        FROM shift_sessions
        WHERE id=%s
        """,
        (int(session_id),),
    )
    row = c.fetchone()
    if not row:
        raise ValueError("Time record not found")
    return row


def _load_role_segments_for_session(conn, session_id: int) -> list[dict]:
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "shift_job_segments"):
        raise ValueError("Role tracking is not available")
    c.execute(
        """
        SELECT id, shift_session_id, user_id, category_id, role_id, category_role_id,
               category_code, role_code, category_name_snapshot, role_name_snapshot,
               started_at, ended_at, change_source
        FROM shift_job_segments
        WHERE shift_session_id=%s
        ORDER BY started_at ASC, id ASC
        """,
        (int(session_id),),
    )
    return list(c.fetchall() or [])


def _parse_segment_end(value: Any, *, provided: bool) -> tuple[Optional[datetime], bool]:
    """Parse ended_at. Empty string clears to open (NULL). Returns (dt_or_none, clear_open)."""
    if not provided:
        return None, False
    if value is None or (isinstance(value, str) and not str(value).strip()):
        return None, True
    dt = _parse_clock_dt(value)
    if dt is None:
        raise ValueError("Invalid segment end time")
    return dt, False


def _coalesce_same_minute_seconds(
    proposed: Optional[datetime], existing: Optional[datetime]
) -> Optional[datetime]:
    """Keep existing sub-minute precision when the client only posts minute resolution.

    ``<input type="datetime-local">`` / MUI DateTimePicker round to minutes and the
    UI re-sends ``:00`` seconds. That falsely overlaps an adjacent segment that ends
    at ``HH:MM:SS`` with SS>0 when the edited segment also starts at that same minute
    (e.g. prior ends 07:56:45, edited start truncated to 07:56:00).
    """
    if proposed is None or existing is None:
        return proposed
    if not isinstance(proposed, datetime) or not isinstance(existing, datetime):
        return proposed
    prop = proposed.replace(tzinfo=None) if proposed.tzinfo else proposed
    ex = existing.replace(tzinfo=None) if existing.tzinfo else existing
    if (
        prop.year == ex.year
        and prop.month == ex.month
        and prop.day == ex.day
        and prop.hour == ex.hour
        and prop.minute == ex.minute
        and prop.second == 0
        and prop.microsecond == 0
        and (ex.second != 0 or ex.microsecond != 0)
    ):
        return ex
    return prop


def _segments_overlap(
    start_a: datetime,
    end_a: Optional[datetime],
    start_b: datetime,
    end_b: Optional[datetime],
) -> bool:
    """True when intervals overlap in time. Touching endpoints (end == other start) is OK."""
    # Treat open end as far future for comparison.
    far = datetime(9999, 12, 31, 23, 59, 59)
    a_end = end_a if end_a is not None else far
    b_end = end_b if end_b is not None else far
    return start_a < b_end and start_b < a_end


def _coalesce_against_neighbor_boundaries(
    proposed: Optional[datetime],
    segments: list[dict],
    *,
    neighbor_field: str,
    skip_id: int | None = None,
) -> Optional[datetime]:
    """Restore adjacent seconds when the client posts a minute-rounded boundary."""
    if proposed is None:
        return proposed
    restored = proposed
    for seg in segments or []:
        if skip_id is not None and int(seg.get("id") or 0) == int(skip_id):
            continue
        existing = seg.get(neighbor_field)
        if isinstance(existing, str):
            existing = _parse_clock_dt(existing)
        restored = _coalesce_same_minute_seconds(restored, existing)
    return restored


def _apply_shift_extension_if_confirmed(
    conn,
    session_row: dict,
    *,
    started_at,
    ended_at,
    extend_shift: bool,
) -> bool:
    """Extend attendance only after an explicit confirmation.

    A session outside the recorded shift does not change clock-in, clock-out, or
    payable hours unless ``extend_shift`` is true.
    """
    clock_in = _as_naive_dt(session_row.get("clock_in_at"))
    clock_out = _as_naive_dt(session_row.get("clock_out_at"))
    start = _as_naive_dt(started_at)
    end = _as_naive_dt(ended_at) if ended_at else None
    extend_start = bool(clock_in and start and start < clock_in)
    extend_end = bool(clock_out and end and end > clock_out)
    if not extend_start and not extend_end:
        return False
    if not extend_shift:
        raise ValueError(
            "SHIFT_EXTENSION_REQUIRED: This session is outside the recorded shift. "
            "Confirm to extend the shift boundary. Payable hours will change."
        )
    sid = int(session_row["id"])
    sets = []
    params: list[Any] = []
    if extend_start:
        sets.append("clock_in_at=%s")
        params.append(start)
        session_row["clock_in_at"] = start
    if extend_end:
        sets.append("clock_out_at=%s")
        params.append(end)
        session_row["clock_out_at"] = end
        sets.append("status=%s")
        params.append("completed")
        session_row["status"] = "completed"
    chk = conn.cursor()
    if table_has_column(chk, "shift_sessions", "manual_override"):
        sets.append("manual_override=1")
    params.append(sid)
    conn.cursor().execute(
        f"UPDATE shift_sessions SET {', '.join(sets)} WHERE id=%s",
        tuple(params),
    )
    return True


def _validate_role_segment_windows(
    segments: list[dict],
    *,
    session_clock_in: Optional[datetime],
    session_clock_out: Optional[datetime],
) -> list[str]:
    """Reject overlaps / bad chronology; return soft warnings (gaps, outside session)."""
    warnings: list[str] = []
    normalized: list[tuple[int, datetime, Optional[datetime]]] = []
    open_count = 0
    for seg in segments:
        sid = int(seg["id"])
        start = seg.get("started_at")
        end = seg.get("ended_at")
        if isinstance(start, str):
            start = _parse_clock_dt(start)
        if isinstance(end, str):
            end = _parse_clock_dt(end)
        if not start:
            raise ValueError("Each role segment needs a start time")
        if end is not None and end <= start:
            raise ValueError("Role segment end time must be after start time")
        if end is None:
            open_count += 1
        normalized.append((sid, start, end))

    if open_count > 1:
        raise ValueError("Only one role segment can be open at a time")
    if session_clock_out is not None and open_count > 0:
        raise ValueError(
            "Cannot leave a role segment open on a clocked-out attendance record"
        )

    for i, (aid, a_start, a_end) in enumerate(normalized):
        for bid, b_start, b_end in normalized[i + 1 :]:
            if _segments_overlap(a_start, a_end, b_start, b_end):
                raise ValueError(
                    "Role segments overlap. Adjust start/end times so segments do not overlap. "
                    f"Conflicts: segment {aid} {a_start}–{a_end or 'open'} and "
                    f"segment {bid} {b_start}–{b_end or 'open'}."
                )

    ordered = sorted(normalized, key=lambda t: (t[1], t[0]))
    for i in range(1, len(ordered)):
        prev_end = ordered[i - 1][2]
        cur_start = ordered[i][1]
        if prev_end is not None and cur_start > prev_end:
            gap_sec = int((cur_start - prev_end).total_seconds())
            if gap_sec > 0:
                mins = gap_sec // 60
                warnings.append(
                    f"Gap of {mins} minute(s) between role segments "
                    f"(adjacent times were not auto-adjusted)."
                )

    if session_clock_in is not None and ordered:
        first_start = ordered[0][1]
        if first_start < session_clock_in:
            warnings.append(
                "First role segment starts before the employee check-in time "
                "(attendance check-in was not changed)."
            )
        elif first_start > session_clock_in:
            gap_sec = int((first_start - session_clock_in).total_seconds())
            if gap_sec > 0:
                warnings.append(
                    f"Gap of {gap_sec // 60} minute(s) between check-in and first role segment "
                    f"(attendance check-in was not changed)."
                )
    if session_clock_out is not None and ordered:
        last_end = ordered[-1][2]
        if last_end is not None and last_end > session_clock_out:
            warnings.append(
                "Last role segment ends after the employee check-out time "
                "(attendance check-out was not changed)."
            )
        elif last_end is not None and last_end < session_clock_out:
            gap_sec = int((session_clock_out - last_end).total_seconds())
            if gap_sec > 0:
                warnings.append(
                    f"Gap of {gap_sec // 60} minute(s) between last role segment and check-out "
                    f"(attendance check-out was not changed)."
                )

    # de-dupe while preserving order
    seen: set[str] = set()
    out: list[str] = []
    for w in warnings:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _sync_session_current_assignment_from_segments(
    conn, session_id: int, segments: list[dict]
) -> None:
    """Keep shift_sessions.current_* aligned with the open role segment, if any."""
    chk = conn.cursor()
    has_cat = table_has_column(chk, "shift_sessions", "current_category_id")
    has_role = table_has_column(chk, "shift_sessions", "current_role_id")
    has_cr = table_has_column(chk, "shift_sessions", "current_category_role_id")
    if not (has_cat or has_role or has_cr):
        return

    open_seg = next((s for s in segments if s.get("ended_at") is None), None)
    sets: list[str] = []
    vals: list[Any] = []
    if has_cat:
        sets.append("current_category_id=%s")
        vals.append(int(open_seg["category_id"]) if open_seg and open_seg.get("category_id") is not None else None)
    if has_role:
        sets.append("current_role_id=%s")
        vals.append(int(open_seg["role_id"]) if open_seg and open_seg.get("role_id") is not None else None)
    if has_cr:
        sets.append("current_category_role_id=%s")
        cr = open_seg.get("category_role_id") if open_seg else None
        vals.append(int(cr) if cr is not None else None)
    if not sets:
        return
    vals.append(int(session_id))
    upd = conn.cursor()
    upd.execute(f"UPDATE shift_sessions SET {', '.join(sets)} WHERE id=%s", tuple(vals))


def _as_naive_dt(val: Any) -> Optional[datetime]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=None) if val.tzinfo else val
    return _parse_clock_dt(val)


def _sync_session_clock_out_from_last_segment(
    conn,
    session_row: dict,
    segments: list[dict],
    *,
    edited_segment_id: Optional[int] = None,
) -> None:
    """Close (or reopen) the parent day from the last role segment only.

    Segment edits previously left shift_sessions.clock_out NULL, so Time Records
    stayed Open with 0.00 hours after the last segment already had an end.
    Clock-in is never changed.
    """
    if not segments:
        return
    ordered = sorted(
        segments,
        key=lambda s: (
            _as_naive_dt(s.get("started_at")) or datetime.min,
            int(s.get("id") or 0),
        ),
    )
    last = ordered[-1]
    last_id = int(last["id"])
    if edited_segment_id is not None and int(edited_segment_id) != last_id:
        return

    last_end = _as_naive_dt(last.get("ended_at"))
    clock_in = _as_naive_dt(session_row.get("clock_in_at"))
    sid = int(session_row["id"])
    chk = conn.cursor()
    has_manual = table_has_column(chk, "shift_sessions", "manual_override")

    if last_end is None:
        if _as_naive_dt(session_row.get("clock_out_at")) is not None:
            return
        sets = ["clock_out_at=NULL", "status=%s", "net_work_seconds=NULL"]
        params: list[Any] = ["active"]
        if has_manual:
            sets.append("manual_override=1")
        params.append(sid)
        conn.cursor().execute(
            f"UPDATE shift_sessions SET {', '.join(sets)} WHERE id=%s",
            tuple(params),
        )
        session_row["clock_out_at"] = None
        session_row["status"] = "active"
        session_row["net_work_seconds"] = None
        return

    if not clock_in:
        return
    if last_end <= clock_in:
        raise ValueError("Role segment end time must be after the employee check-in")

    existing_out = _as_naive_dt(session_row.get("clock_out_at"))
    if existing_out is not None:
        # A recorded clock-out stays put. Extending it requires extend_shift.
        # Shortening the last session leaves the remaining on-clock time paid.
        return

    br = _sum_break_seconds(conn, sid)
    net = int((last_end - clock_in).total_seconds()) - br
    sets = [
        "clock_out_at=%s",
        "status=%s",
        "total_break_seconds=%s",
        "net_work_seconds=%s",
    ]
    params = [last_end, "completed", br, net]
    if has_manual:
        sets.append("manual_override=1")
    params.append(sid)
    conn.cursor().execute(
        f"UPDATE shift_sessions SET {', '.join(sets)} WHERE id=%s",
        tuple(params),
    )
    session_row["clock_out_at"] = last_end
    session_row["status"] = "completed"
    session_row["net_work_seconds"] = net
    session_row["total_break_seconds"] = br


def _session_summary_for_segment_response(session_row: dict) -> dict:
    net = session_row.get("net_work_seconds")
    hours = round(float(net) / 3600.0, 4) if net is not None else None
    status = session_row.get("status")
    if status == "active" or session_row.get("clock_out_at") is None:
        ui_status = "open"
    else:
        ui_status = "pending_approval"
    return json_safe(
        {
            "id": int(session_row["id"]),
            "user_id": int(session_row["user_id"]),
            "clock_in_at": session_row.get("clock_in_at"),
            "clock_out_at": session_row.get("clock_out_at"),
            "status": ui_status,
            "approved_hours": hours,
            "net_work_seconds": net,
        }
    )


def update_time_record_segment(
    conn,
    organization_id: int,
    session_id: int,
    segment_id: int,
    *,
    category_id: Any = None,
    role_id: Any = None,
    started_at: Any = None,
    ended_at: Any = None,
    ended_at_provided: bool = False,
    break_conflict_resolution: Any = None,
    resolve_break_id: Any = None,
    extend_shift: bool = False,
) -> dict:
    """Update a single role segment without rewriting the parent attendance record.

    Clock-in is never changed. If the edited row is the last segment, its end
    becomes the parent clock-out and hours. Neighbor segments are not auto-adjusted
    (gaps become warnings).

    A segment that overlaps a completed unpaid break is rejected unless the manager
    explicitly resolves the conflict (delete/sync/trim the break).
    """
    from backend.payroll_time_record_breaks import (
        apply_break_conflict_resolution,
        find_break_resume_sync_candidate,
        load_session_breaks,
        raise_segment_break_conflict,
        recompute_session_work_seconds,
        segment_break_conflicts,
    )

    sid = int(session_id)
    seg_id = int(segment_id)
    session_row = _load_session_for_segment_edit(conn, organization_id, sid)
    segments = _load_role_segments_for_session(conn, sid)
    target = next((s for s in segments if int(s["id"]) == seg_id), None)
    if not target:
        raise ValueError("Role segment not found")

    previous_start = target.get("started_at")
    cat_provided = category_id is not None and str(category_id).strip() != ""
    rol_provided = role_id is not None and str(role_id).strip() != ""
    if cat_provided ^ rol_provided:
        raise ValueError("category_id and role_id are required together")

    new_start = target.get("started_at")
    if started_at is not None and str(started_at).strip() != "":
        parsed_start = _parse_clock_dt(started_at)
        if parsed_start is None:
            raise ValueError("Invalid segment start time")
        new_start = parsed_start
    if isinstance(new_start, str):
        new_start = _parse_clock_dt(new_start)
    if not new_start:
        raise ValueError("Segment start time is required")
    new_start = _coalesce_same_minute_seconds(new_start, target.get("started_at"))
    new_start = _coalesce_against_neighbor_boundaries(
        new_start, segments, neighbor_field="ended_at", skip_id=int(target["id"])
    )

    new_end = target.get("ended_at")
    if isinstance(new_end, str):
        new_end = _parse_clock_dt(new_end)
    if ended_at_provided:
        new_end, _ = _parse_segment_end(ended_at, provided=True)
    if new_end is not None:
        new_end = _coalesce_same_minute_seconds(new_end, target.get("ended_at"))
        new_end = _coalesce_against_neighbor_boundaries(
            new_end, segments, neighbor_field="started_at", skip_id=int(target["id"])
        )

    if new_end is not None and new_end <= new_start:
        raise ValueError("Role segment end time must be after start time")

    assignment = None
    if cat_provided and rol_provided:
        from backend.shift_job_tracking import (
            ensure_shift_job_tracking_schema,
            resolve_active_assignment,
        )

        c_assign = conn.cursor(dictionary=True)
        ensure_shift_job_tracking_schema(c_assign)
        assignment = resolve_active_assignment(
            c_assign,
            int(organization_id),
            category_id=int(category_id),
            role_id=int(role_id),
        )

    proposed = []
    for seg in segments:
        if int(seg["id"]) == seg_id:
            row = dict(seg)
            row["started_at"] = new_start
            row["ended_at"] = new_end
            if assignment is not None:
                row["category_id"] = int(assignment["category_id"])
                row["role_id"] = int(assignment["role_id"])
                row["category_role_id"] = int(assignment["id"])
                row["category_code"] = assignment.get("category_code")
                row["role_code"] = assignment.get("role_code")
                row["category_name_snapshot"] = assignment.get("category_name")
                row["role_name_snapshot"] = assignment.get("role_name")
            proposed.append(row)
        else:
            proposed.append(dict(seg))

    warnings = _validate_role_segment_windows(
        proposed,
        session_clock_in=session_row.get("clock_in_at"),
        session_clock_out=session_row.get("clock_out_at"),
    )
    if _apply_shift_extension_if_confirmed(
        conn,
        session_row,
        started_at=new_start,
        ended_at=new_end,
        extend_shift=bool(extend_shift),
    ):
        warnings = _validate_role_segment_windows(
            proposed,
            session_clock_in=session_row.get("clock_in_at"),
            session_clock_out=session_row.get("clock_out_at"),
        )

    breaks = load_session_breaks(conn, sid)
    proposed_target = next(s for s in proposed if int(s["id"]) == seg_id)
    conflicts = segment_break_conflicts([proposed_target], breaks)
    sync_candidate = find_break_resume_sync_candidate(
        target, breaks, previous_start=previous_start
    )
    resolution = str(break_conflict_resolution or "").strip()
    if conflicts:
        if not resolution or resolution in ("keep_break", "abort"):
            raise_segment_break_conflict(
                conflicts=conflicts,
                sync_candidate=sync_candidate,
                proposed_start=new_start,
                proposed_end=new_end,
            )
        break_id = resolve_break_id
        if break_id is None:
            break_id = (
                sync_candidate["id"]
                if sync_candidate
                else conflicts[0].get("break_id")
            )
        apply_break_conflict_resolution(
            conn,
            sid,
            resolution=resolution,
            break_id=int(break_id),
            segment_started_at=new_start,
        )
        breaks = load_session_breaks(conn, sid)
        conflicts_after = segment_break_conflicts([proposed_target], breaks)
        if conflicts_after:
            raise_segment_break_conflict(
                conflicts=conflicts_after,
                sync_candidate=None,
                proposed_start=new_start,
                proposed_end=new_end,
            )
    elif resolution in ("sync_break_end", "trim_break_to_segment_start", "shorten_break") and sync_candidate:
        # Explicit sync offer accepted even when the new window no longer overlaps.
        apply_break_conflict_resolution(
            conn,
            sid,
            resolution=resolution,
            break_id=int(resolve_break_id or sync_candidate["id"]),
            segment_started_at=new_start,
        )

    sets = ["started_at=%s", "ended_at=%s"]
    params: list[Any] = [new_start, new_end]
    if assignment is not None:
        sets.extend(
            [
                "category_id=%s",
                "role_id=%s",
                "category_role_id=%s",
                "category_code=%s",
                "role_code=%s",
                "category_name_snapshot=%s",
                "role_name_snapshot=%s",
            ]
        )
        params.extend(
            [
                int(assignment["category_id"]),
                int(assignment["role_id"]),
                int(assignment["id"]),
                assignment.get("category_code"),
                assignment.get("role_code"),
                assignment.get("category_name"),
                assignment.get("role_name"),
            ]
        )

    chk = conn.cursor()
    if table_has_column(chk, "shift_job_segments", "close_source"):
        if new_end is None:
            sets.append("close_source=NULL")
        elif target.get("ended_at") is None or new_end != target.get("ended_at"):
            sets.append("close_source=%s")
            params.append("payroll_manual")

    params.extend([seg_id, sid])
    upd = conn.cursor()
    upd.execute(
        f"""
        UPDATE shift_job_segments
        SET {', '.join(sets)}
        WHERE id=%s AND shift_session_id=%s
        """,
        tuple(params),
    )
    if upd.rowcount < 1 and not any(int(s["id"]) == seg_id for s in segments):
        raise ValueError("Role segment not found")

    _sync_session_current_assignment_from_segments(conn, sid, proposed)
    _sync_session_clock_out_from_last_segment(
        conn, session_row, proposed, edited_segment_id=seg_id
    )
    recomputed = recompute_session_work_seconds(conn, sid)
    session_row["net_work_seconds"] = recomputed.get("net_work_seconds")
    session_row["total_break_seconds"] = recomputed.get("total_break_seconds")

    conn.commit()

    out_seg = next(s for s in proposed if int(s["id"]) == seg_id)
    session_summary = _session_summary_for_segment_response(session_row)
    session_summary["approval_cleared"] = recomputed.get("approval_cleared")
    session_summary["has_open_break"] = recomputed.get("has_open_break")
    session_summary["total_break_seconds"] = recomputed.get("total_break_seconds")
    return json_safe(
        {
            "id": seg_id,
            "shift_session_id": sid,
            "category_id": out_seg.get("category_id"),
            "role_id": out_seg.get("role_id"),
            "category_name": out_seg.get("category_name_snapshot"),
            "role_name": out_seg.get("role_name_snapshot"),
            "display_label": _segment_display_label(
                out_seg.get("category_name_snapshot"),
                out_seg.get("role_name_snapshot"),
            ),
            "started_at": out_seg.get("started_at"),
            "ended_at": out_seg.get("ended_at"),
            "change_source": out_seg.get("change_source"),
            "warnings": warnings,
            "session": session_summary,
            "break_conflict_resolved": bool(resolution)
            and resolution not in ("", "keep_break", "abort"),
        }
    )


def create_time_record_segment(
    conn,
    organization_id: int,
    session_id: int,
    *,
    category_id: Any,
    role_id: Any,
    started_at: Any,
    ended_at: Any = None,
    ended_at_provided: bool = False,
    break_conflict_resolution: Any = None,
    resolve_break_id: Any = None,
    extend_shift: bool = False,
) -> dict:
    """Insert one role session on an existing attendance record.

    The parent clock-in and clock-out stay unchanged. Overlaps are rejected.
    A completed unpaid break overlap requires the same explicit resolution used
    when an existing segment is edited.
    """
    from backend.payroll_time_record_breaks import (
        apply_break_conflict_resolution,
        load_session_breaks,
        raise_segment_break_conflict,
        recompute_session_work_seconds,
        segment_break_conflicts,
    )
    from backend.shift_job_tracking import (
        ensure_shift_job_tracking_schema,
        resolve_active_assignment,
    )

    sid = int(session_id)
    session_row = _load_session_for_segment_edit(conn, organization_id, sid)
    segments = _load_role_segments_for_session(conn, sid)
    if category_id is None or role_id is None or str(category_id).strip() == "" or str(role_id).strip() == "":
        raise ValueError("category_id and role_id are required together")
    new_start = _parse_clock_dt(started_at)
    if not new_start:
        raise ValueError("Segment start time is required")
    new_start = _coalesce_against_neighbor_boundaries(
        new_start, segments, neighbor_field="ended_at"
    )
    new_end = None
    if ended_at_provided:
        new_end, _ = _parse_segment_end(ended_at, provided=True)
        new_end = _coalesce_against_neighbor_boundaries(
            new_end, segments, neighbor_field="started_at"
        )
    if new_end is not None and new_end <= new_start:
        raise ValueError("Role segment end time must be after start time")

    assign_cursor = conn.cursor(dictionary=True)
    ensure_shift_job_tracking_schema(assign_cursor)
    assignment = resolve_active_assignment(
        assign_cursor,
        int(organization_id),
        category_id=int(category_id),
        role_id=int(role_id),
    )
    new_row = {
        "id": 0,
        "shift_session_id": sid,
        "user_id": session_row.get("user_id"),
        "started_at": new_start,
        "ended_at": new_end,
        "category_id": int(assignment["category_id"]),
        "role_id": int(assignment["role_id"]),
        "category_role_id": int(assignment["id"]),
        "category_code": assignment.get("category_code"),
        "role_code": assignment.get("role_code"),
        "category_name_snapshot": assignment.get("category_name"),
        "role_name_snapshot": assignment.get("role_name"),
        "change_source": "payroll_manual",
    }
    proposed = [dict(seg) for seg in segments] + [new_row]
    warnings = _validate_role_segment_windows(
        proposed,
        session_clock_in=session_row.get("clock_in_at"),
        session_clock_out=session_row.get("clock_out_at"),
    )
    if _apply_shift_extension_if_confirmed(
        conn,
        session_row,
        started_at=new_start,
        ended_at=new_end,
        extend_shift=bool(extend_shift),
    ):
        warnings = _validate_role_segment_windows(
            proposed,
            session_clock_in=session_row.get("clock_in_at"),
            session_clock_out=session_row.get("clock_out_at"),
        )
    breaks = load_session_breaks(conn, sid)
    conflicts = segment_break_conflicts([new_row], breaks)
    resolution = str(break_conflict_resolution or "").strip()
    if conflicts:
        if not resolution or resolution in ("keep_break", "abort"):
            raise_segment_break_conflict(
                conflicts=conflicts,
                sync_candidate=None,
                proposed_start=new_start,
                proposed_end=new_end,
            )
        break_id = resolve_break_id if resolve_break_id is not None else conflicts[0].get("break_id")
        apply_break_conflict_resolution(
            conn,
            sid,
            resolution=resolution,
            break_id=int(break_id),
            segment_started_at=new_start,
        )
        breaks = load_session_breaks(conn, sid)
        if segment_break_conflicts([new_row], breaks):
            raise_segment_break_conflict(
                conflicts=segment_break_conflicts([new_row], breaks),
                sync_candidate=None,
                proposed_start=new_start,
                proposed_end=new_end,
            )

    cols = (
        "shift_session_id, user_id, category_id, role_id, category_role_id, "
        "category_code, role_code, category_name_snapshot, role_name_snapshot, "
        "started_at, ended_at, change_source"
    )
    values = (
        sid,
        int(session_row["user_id"]),
        int(assignment["category_id"]),
        int(assignment["role_id"]),
        int(assignment["id"]),
        assignment.get("category_code"),
        assignment.get("role_code"),
        assignment.get("category_name"),
        assignment.get("role_name"),
        new_start,
        new_end,
        "payroll_manual",
    )
    ins = conn.cursor()
    if table_has_column(ins, "shift_job_segments", "close_source") and new_end is not None:
        cols += ", close_source"
        values = values + ("payroll_manual",)
    placeholders = ", ".join(["%s"] * len(values))
    ins.execute(
        f"INSERT INTO shift_job_segments ({cols}) VALUES ({placeholders})",
        values,
    )
    new_id = int(ins.lastrowid or 0)
    if new_id <= 0:
        raise ValueError("Role session was not created")
    new_row["id"] = new_id
    _sync_session_current_assignment_from_segments(conn, sid, proposed)
    recomputed = recompute_session_work_seconds(conn, sid)
    conn.commit()
    session_summary = _session_summary_for_segment_response(session_row)
    session_summary["approval_cleared"] = recomputed.get("approval_cleared")
    session_summary["has_open_break"] = recomputed.get("has_open_break")
    session_summary["total_break_seconds"] = recomputed.get("total_break_seconds")
    return json_safe(
        {
            "id": new_id,
            "shift_session_id": sid,
            "category_id": new_row.get("category_id"),
            "role_id": new_row.get("role_id"),
            "category_name": new_row.get("category_name_snapshot"),
            "role_name": new_row.get("role_name_snapshot"),
            "display_label": _segment_display_label(
                new_row.get("category_name_snapshot"),
                new_row.get("role_name_snapshot"),
            ),
            "started_at": new_start,
            "ended_at": new_end,
            "change_source": "payroll_manual",
            "warnings": warnings,
            "session": session_summary,
            "break_conflict_resolved": bool(resolution)
            and resolution not in ("", "keep_break", "abort"),
        }
    )


def delete_time_record_segment(
    conn, organization_id: int, session_id: int, segment_id: int
) -> dict:
    """Delete one role segment. Never deletes the parent attendance (shift_sessions) row."""
    sid = int(session_id)
    seg_id = int(segment_id)
    session_row = _load_session_for_segment_edit(conn, organization_id, sid)
    segments = _load_role_segments_for_session(conn, sid)
    if not any(int(s["id"]) == seg_id for s in segments):
        raise ValueError("Role segment not found")

    remaining = [dict(s) for s in segments if int(s["id"]) != seg_id]
    warnings = _validate_role_segment_windows(
        remaining,
        session_clock_in=session_row.get("clock_in_at"),
        session_clock_out=session_row.get("clock_out_at"),
    ) if remaining else []

    c = conn.cursor()
    c.execute(
        "DELETE FROM shift_job_segments WHERE id=%s AND shift_session_id=%s",
        (seg_id, sid),
    )
    if c.rowcount < 1:
        raise ValueError("Role segment not found")

    _sync_session_current_assignment_from_segments(conn, sid, remaining)

    chk = conn.cursor()
    if table_has_column(chk, "shift_sessions", "manual_override"):
        mo = conn.cursor()
        mo.execute(
            "UPDATE shift_sessions SET manual_override=1 WHERE id=%s",
            (sid,),
        )

    conn.commit()
    return json_safe(
        {
            "ok": True,
            "deleted_segment_id": seg_id,
            "shift_session_id": sid,
            "remaining_segment_count": len(remaining),
            "warnings": warnings,
            "session": _session_summary_for_segment_response(session_row),
        }
    )


def _recompute_batch_totals(conn, batch_id: int) -> None:
    from backend.payroll_accrual import ensure_payout_line_accrual_columns

    ensure_payout_line_accrual_columns(conn.cursor())
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT COUNT(*) AS cnt,
               COALESCE(SUM(approved_hours + COALESCE(ot_hours, 0)), 0) AS hours,
               COALESCE(SUM(gross_amount), 0) AS gross,
               COALESCE(SUM(adjustments), 0) AS adj,
               COALESCE(SUM(total_amount), 0) AS total
        FROM payout_batch_lines WHERE batch_id = %s
        """,
        (int(batch_id),),
    )
    agg = c.fetchone() or {}
    c2 = conn.cursor()
    c2.execute(
        """
        UPDATE payout_batches SET
          worker_count=%s, total_approved_hours=%s, total_gross_amount=%s,
          total_adjustments=%s, total_payout_amount=%s, updated_at=CURRENT_TIMESTAMP
        WHERE id=%s
        """,
        (
            int(agg.get("cnt") or 0),
            float(agg.get("hours") or 0),
            float(agg.get("gross") or 0),
            float(agg.get("adj") or 0),
            float(agg.get("total") or 0),
            int(batch_id),
        ),
    )


def list_payout_batches(
    conn,
    organization_id: int,
    *,
    worker_category: Optional[str] = None,
    limit: int = 100,
    accountant_visible_only: bool = False,
) -> list[dict]:
    ensure_payout_batches_tables(conn.cursor())
    c = conn.cursor(dictionary=True)
    q = "SELECT * FROM payout_batches WHERE organization_id=%s"
    params: list[Any] = [int(organization_id)]
    if worker_category and worker_category != "all":
        q += " AND worker_category=%s"
        params.append(worker_category)
    if accountant_visible_only:
        q += (
            " AND COALESCE(send_to_accountant, 0) = 1"
            " AND status IN ("
            "'sent_to_accountant', 'accountant_reviewed', "
            "'approved_for_payment', 'paid', 'closed'"
            ")"
        )
    q += " ORDER BY pay_period_start DESC, id DESC LIMIT %s"
    params.append(int(limit))
    c.execute(q, params)
    rows = [json_safe(r) for r in c.fetchall() or []]
    from backend.payroll_status_display import enrich_list_item_payroll_display
    from backend.payroll_workflow import _available_batch_actions

    attach_list_payment_facts(c, organization_id, rows)
    if accountant_visible_only:
        from backend.payroll_workflow import accountant_batch_processing_status

        for row in rows:
            row["accountant_processing_status"] = accountant_batch_processing_status(row)
    for row in rows:
        row["available_actions"] = _available_batch_actions(row)
        enrich_list_item_payroll_display(row)
    return rows


def attach_list_payment_facts(cursor, organization_id: int, rows: list[dict]) -> None:
    """Fetch line facts for only the selected tenant's batch list, without worker data."""
    from backend.payroll_payment_facts import attach_payment_summary, payment_event_dates, projected_payment_events

    grouped = {row["id"]: [] for row in rows}
    if not grouped:
        return
    cursor.execute(
        "SELECT id, batch_id, line_status, payment_status, gross_amount, total_amount, "
        "payment_date, payout_details_json "
        f"FROM payout_batch_lines WHERE organization_id=%s AND batch_id IN ({','.join(['%s'] * len(grouped))})",
        (int(organization_id), *grouped),
    )
    for line in cursor.fetchall() or []:
        grouped[line["batch_id"]].append(line)

    for row in rows:
        facts = attach_payment_summary(row, grouped[row["id"]])
        settlement = row["payment_summary"]
        row["worker_count"] = settlement["total_workers"]
        row["total_gross_amount"] = settlement["gross_payroll"]
        row["total_payout_amount"] = settlement["net_payroll"]
        dates = payment_event_dates(event for fact in facts for event in projected_payment_events(fact))
        row.update({name: day.isoformat() if day else None for name, day in dates.items()})


def _fetch_payout_batch_core(conn, organization_id: int, batch_id: int) -> Optional[dict]:
    """Load batch + lines from DB without rate backfill or workflow enrichment."""
    ensure_payout_batches_tables(conn.cursor())
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT * FROM payout_batches WHERE id=%s AND organization_id=%s LIMIT 1",
        (int(batch_id), int(organization_id)),
    )
    batch = c.fetchone()
    if not batch:
        return None
    c.execute(
        "SELECT * FROM payout_batch_lines WHERE batch_id=%s AND organization_id=%s ORDER BY worker_name_snapshot",
        (int(batch_id), int(organization_id)),
    )
    lines = [json_safe(r) for r in c.fetchall() or []]
    batch = json_safe(batch)
    batch["lines"] = lines
    batch["worker_category_label"] = CATEGORY_LABELS.get(
        batch.get("worker_category"), batch.get("worker_category")
    )
    return batch


def get_payout_batch(conn, organization_id: int, batch_id: int) -> Optional[dict]:
    batch = _fetch_payout_batch_core(conn, organization_id, batch_id)
    if not batch:
        return None
    from backend.payroll_workflow import backfill_batch_line_rates, enrich_payout_batch

    if backfill_batch_line_rates(conn, organization_id, batch):
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM payout_batch_lines WHERE batch_id=%s AND organization_id=%s ORDER BY worker_name_snapshot",
            (int(batch_id), int(organization_id)),
        )
        batch["lines"] = [json_safe(r) for r in c.fetchall() or []]
    return enrich_payout_batch(conn, organization_id, batch)


@rollback_on_failure
def create_payout_batch(
    conn, organization_id: int, body: dict, *, created_by: Optional[int] = None
) -> dict:
    ensure_payout_batches_tables(conn.cursor())
    if body.get("supplemental_for_user_id") not in (None, "", 0, "0"):
        from backend.payroll_supplemental import create_supplemental_payout_batch

        return create_supplemental_payout_batch(
            conn, organization_id, body, created_by=created_by
        )
    if str(body.get("status") or "draft") != "draft":
        raise ValueError("New payroll batches must start in draft.")
    cat = str(body.get("worker_category") or "").strip()
    if cat not in WORKER_CATEGORIES:
        raise ValueError("worker_category must be w2, contractor_1099, temp, or tryout")
    freq = str(body.get("payout_frequency") or "biweekly").strip()
    if freq not in ("weekly", "biweekly"):
        freq = "biweekly"
    period_start = body.get("pay_period_start")
    period_end = body.get("pay_period_end")
    if period_start and period_end:
        _prepare_clock_sync_schema(conn)
        from backend.payroll_week_period import canonical_inclusive_period

        start_d, end_d = canonical_inclusive_period(period_start, period_end)
        period_start = start_d.isoformat()
        period_end = end_d.isoformat()
    name = (body.get("batch_name") or "").strip() or f"{CATEGORY_LABELS[cat]} {period_start}"
    if "send_to_accountant" in body and body.get("send_to_accountant") is not None:
        send_flag = 1 if batch_send_to_accountant_enabled({"send_to_accountant": body.get("send_to_accountant"), "worker_category": cat}) else 0
    else:
        send_flag = 1 if default_send_to_accountant_for_category(cat) else 0
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO payout_batches (
          organization_id, batch_name, worker_category, pay_period_start, pay_period_end,
          payout_frequency, status, notes, send_to_accountant, created_by
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            int(organization_id),
            name[:255],
            cat,
            period_start,
            period_end,
            freq,
            str(body.get("status") or "draft"),
            body.get("notes"),
            send_flag,
            created_by,
        ),
    )
    batch_id = int(c.lastrowid)
    if period_start and period_end:
        return build_batch_from_time_records(
            conn,
            organization_id,
            batch_id,
            from_date=str(period_start),
            to_date=str(period_end),
            allow_empty=True,
            _schema_ready=True,
        )
    return get_payout_batch(conn, organization_id, batch_id) or {}


def _record_financial_correction_audit(
    cursor,
    organization_id: int,
    batch: dict,
    *,
    event_name: str,
    actor_id: Optional[int],
    detail: str,
    invalidation_detail: str,
) -> None:
    """Atomically record a financial correction audit event and invalidate approval if routed."""
    needs_invalidation = (
        batch_send_to_accountant_enabled(batch) and has_required_accountant_approval(batch)
    )
    if not batch.get("correction_reopened_at") and not needs_invalidation:
        return
    actor = require_authenticated_actor(actor_id)
    from backend.payroll_payout_details import _audit_append

    events = _audit_append(batch, event_name, actor, detail)
    if needs_invalidation:
        events = _audit_append(
            {**batch, "payout_details_audit_json": {"events": events}},
            ACCOUNTANT_APPROVAL_INVALIDATED,
            actor,
            invalidation_detail,
        )
    cursor.execute(
        """UPDATE payout_batches SET payout_details_audit_json=%s, updated_at=CURRENT_TIMESTAMP
           WHERE id=%s AND organization_id=%s""",
        (audit_json_with_events(batch, events), int(batch["id"]), int(organization_id)),
    )


@rollback_on_failure
def update_payout_batch(
    conn, organization_id: int, batch_id: int, body: dict, *, actor_id: Optional[int] = None
) -> Optional[dict]:
    period_changed = any(
        k in body and body[k] is not None for k in ("pay_period_start", "pay_period_end")
    )
    if period_changed:
        _prepare_clock_sync_schema(conn)
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    require_no_payment_history(batch)
    if batch.get("payout_details_finalized_at"):
        raise PayrollLifecycleConflict("Finalized payroll is locked.")
    if str(batch.get("status") or "") not in ("draft", "hours_reviewed"):
        raise ValueError("Only draft or hours-reviewed batches can be edited")
    fields = []
    vals: list[Any] = []
    for key, col in (
        ("batch_name", "batch_name"),
        ("pay_period_start", "pay_period_start"),
        ("pay_period_end", "pay_period_end"),
        ("payout_frequency", "payout_frequency"),
        ("notes", "notes"),
    ):
        if key in body and body[key] is not None:
            fields.append(f"{col}=%s")
            vals.append(body[key])
    if "send_to_accountant" in body and body.get("send_to_accountant") is not None:
        fields.append("send_to_accountant=%s")
        vals.append(
            1
            if batch_send_to_accountant_enabled(
                {
                    "send_to_accountant": body.get("send_to_accountant"),
                    "worker_category": batch.get("worker_category"),
                }
            )
            else 0
        )
    if not fields:
        return batch
    vals.extend([int(batch_id), int(organization_id)])
    c = conn.cursor()
    c.execute(
        f"UPDATE payout_batches SET {', '.join(fields)}, updated_at=CURRENT_TIMESTAMP "
        f"WHERE id=%s AND organization_id=%s",
        tuple(vals),
    )
    _record_financial_correction_audit(
        c,
        organization_id,
        batch,
        event_name="correction_wages_updated",
        actor_id=actor_id,
        detail="batch updated",
        invalidation_detail="Batch settings changed after accountant approval.",
    )
    if period_changed:
        start = body.get("pay_period_start") or batch.get("pay_period_start")
        end = body.get("pay_period_end") or batch.get("pay_period_end")
        if start and end:
            return build_batch_from_time_records(
                conn,
                organization_id,
                batch_id,
                from_date=str(start),
                to_date=str(end),
                allow_empty=True,
                actor_id=actor_id,
                _schema_ready=True,
            )
    conn.commit()
    return get_payout_batch(conn, organization_id, batch_id)


_EARLY_DELETABLE_STATUSES = frozenset({"draft", "hours_reviewed"})
_POST_FINALIZE_DELETABLE_STATUSES = frozenset({"approved_for_payment"})


def can_delete_payout_batch(batch: dict) -> bool:
    """Whether the batch can be deleted (possibly after unfinalize)."""
    st = str(batch.get("status") or "")
    return not batch_has_payment_history(batch) and (
        st in _EARLY_DELETABLE_STATUSES or st in _POST_FINALIZE_DELETABLE_STATUSES
    )


@rollback_on_failure
def delete_payout_batch(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    unlock_finalized: bool = False,
) -> bool:
    """Delete only an unpaid batch, with explicit confirmation if finalized."""
    from backend.payroll_accrual import ensure_payroll_accrual_ledger, reverse_ledger_entries_for_batch

    ensure_payroll_accrual_ledger(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        return False
    require_no_payment_history(batch, "A batch with recorded payment history cannot be deleted.")
    if not can_delete_payout_batch(batch):
        raise ValueError("This payroll batch cannot be deleted in its current state.")
    if batch.get("payout_details_finalized_at") and not unlock_finalized:
        raise ValueError("Unfinalize this batch before deleting, or confirm Unfinalize & delete")

    reverse_ledger_entries_for_batch(conn, organization_id, int(batch_id))
    c = conn.cursor()
    c.execute(
        "DELETE FROM payout_batches WHERE id=%s AND organization_id=%s",
        (int(batch_id), int(organization_id)),
    )
    conn.commit()
    return c.rowcount > 0


@rollback_on_failure
def delete_payout_batch_line(
    conn,
    organization_id: int,
    line_id: int,
    *,
    batch_id: Optional[int] = None,
    actor_id: Optional[int] = None,
) -> bool:
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT batch_id FROM payout_batch_lines WHERE id=%s AND organization_id=%s",
        (int(line_id), int(organization_id)),
    )
    row = c.fetchone()
    if not row or (batch_id is not None and int(row["batch_id"]) != int(batch_id)):
        return False
    batch_id = int(row["batch_id"])
    from backend.payroll_accrual import ensure_payroll_accrual_ledger, reverse_ledger_entries_for_line

    ensure_payroll_accrual_ledger(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch or not any(int(line["id"]) == int(line_id) for line in batch["lines"]):
        return False
    require_no_payment_history(batch, "Worker lines cannot be deleted from payroll with recorded payments.")
    if batch.get("payout_details_finalized_at") or batch.get("status") not in _EARLY_DELETABLE_STATUSES:
        raise PayrollLifecycleConflict("Only editable draft or hours-reviewed worker lines may be deleted.")
    if batch_send_to_accountant_enabled(batch) and has_required_accountant_approval(batch):
        require_authenticated_actor(actor_id)
    reverse_ledger_entries_for_line(conn, organization_id, int(line_id))
    c2 = conn.cursor()
    c2.execute(
        "DELETE FROM payout_batch_lines WHERE id=%s AND batch_id=%s AND organization_id=%s",
        (int(line_id), int(batch_id), int(organization_id)),
    )
    _recompute_batch_totals(conn, batch_id)
    _record_financial_correction_audit(
        c2,
        organization_id,
        batch,
        event_name="correction_line_deleted",
        actor_id=actor_id,
        detail=f"line_id={line_id}",
        invalidation_detail="Worker line removed after accountant approval.",
    )
    conn.commit()
    return True


def _compute_payout_line_amounts(
    conn,
    organization_id: int,
    batch: dict,
    body: dict,
    *,
    user_id: Optional[int] = None,
    batch_id: Optional[int] = None,
    line_id: Optional[int] = None,
    created_by: Optional[int] = None,
) -> dict[str, Any]:
    """Compute gross/total with sick leave (W-2) or health credit (1099/temp)."""
    from backend.payroll_accrual import (
        process_contractor_line_health_credit,
        process_w2_line_accruals,
    )
    from backend.payroll_overtime import (
        batch_allows_contractor_overtime_autosplit,
        compute_wage_with_overtime,
        resolve_batch_overtime_policy,
        resolve_overtime_rate,
        split_hours_for_overtime,
    )
    from backend.payroll_workflow import ensure_payout_batch_line_extensions

    ensure_payout_batch_line_extensions(conn.cursor())
    cat = str(batch.get("worker_category") or "")
    regular = float(_money(body.get("approved_hours") or body.get("hours") or 0))
    ot = float(_money(body.get("ot_hours") or 0))
    rate = float(_money(body.get("rate")))
    # New/unfinalized unpaid temp/1099: auto-split hours above weekly threshold.
    # Never rewrite paid/finalized historical lines. Authorized override via disable_overtime.
    ot_week_disabled = str(
        body.get("ot_week_override_snapshot") or body.get("ot_week_mode") or ""
    ).strip().lower() in {"disable_ot", "disabled", "off"}
    if (
        batch_allows_contractor_overtime_autosplit(batch)
        and not bool(body.get("disable_overtime") or body.get("skip_overtime_split") or ot_week_disabled)
        and rate > 0
        and ot <= 0
        and regular > 0
    ):
        policy = resolve_batch_overtime_policy(conn, organization_id, cat)
        threshold = float(policy.get("threshold_hours") or 40)
        if regular > threshold and policy.get("enabled", True):
            reg_d, ot_d = split_hours_for_overtime(
                regular,
                threshold=threshold,
                enabled=True,
            )
            regular = float(reg_d)
            ot = float(ot_d)
            if ot > 0 and body.get("ot_rate") in (None, "", 0, "0"):
                body = dict(body)
                body["ot_rate"] = float(
                    resolve_overtime_rate(rate, multiplier=policy.get("multiplier"))
                )
    ot_rate = float(
        resolve_overtime_rate(rate, explicit_ot_rate=body.get("ot_rate"))
        if ot > 0
        else Decimal("0")
    )
    adj = float(_money(body.get("adjustments")))
    bonus = float(_money(body.get("bonus_tip_amount") or 0))
    reimb = float(_money(body.get("reimbursement_amount") or 0))
    uid = user_id or body.get("user_id")
    period_start = batch.get("pay_period_start")
    period_end = batch.get("pay_period_end")

    out: dict[str, Any] = {
        "approved_hours": regular,
        "ot_hours": ot,
        "rate": rate,
        "ot_rate": ot_rate,
        "adjustments": adj,
        "bonus_tip_amount": bonus,
        "reimbursement_amount": reimb,
        "sick_hours_accrued": 0,
        "sick_hours_used": float(_money(body.get("sick_hours_used") or 0)),
        "sick_pay_amount": 0,
        "health_credit_amount": 0,
        "gross_amount": 0,
        "total_amount": 0,
        "line_type": str(body.get("line_type") or "REGULAR"),
    }

    if cat == "w2" and uid and batch_id and line_id:
        from backend.payroll_accrual import reverse_ledger_entries_for_line

        reverse_ledger_entries_for_line(conn, organization_id, int(line_id), created_by=created_by)
        acc = process_w2_line_accruals(
            conn,
            organization_id,
            user_id=int(uid),
            batch_id=int(batch_id),
            line_id=int(line_id),
            regular_hours=_money(regular),
            ot_hours=_money(ot),
            sick_hours_used=_money(out["sick_hours_used"]),
            hourly_rate=_money(rate),
            ot_hourly_rate=_money(ot_rate) if ot > 0 else None,
            period_start=str(period_start) if period_start else None,
            period_end=str(period_end) if period_end else None,
            allow_sick_over_balance=bool(body.get("allow_sick_over_balance")),
            sick_override_note=body.get("sick_override_note"),
            created_by=created_by,
        )
        out.update(acc)
        out["gross_amount"] = acc["gross_wages"]
        out["total_amount"] = float(_money(acc["gross_wages"] + adj + bonus + reimb))
        return out

    eligible_hours = _money(regular + ot)
    wage_base = float(
        compute_wage_with_overtime(regular, ot, rate, ot_rate if ot > 0 else None)
    )
    if cat in ("contractor_1099", "temp") and uid and batch_id and line_id:
        from backend.payroll_accrual import reverse_ledger_entries_for_line

        reverse_ledger_entries_for_line(conn, organization_id, int(line_id), created_by=created_by)
        manual_hc = body.get("health_credit_amount")
        hc = process_contractor_line_health_credit(
            conn,
            organization_id,
            user_id=int(uid),
            worker_category=cat,
            batch_id=int(batch_id),
            line_id=int(line_id),
            eligible_hours=eligible_hours,
            manual_health_credit=_money(manual_hc) if manual_hc is not None else None,
            manual_note=body.get("health_credit_note"),
            period_start=str(period_start) if period_start else None,
            period_end=str(period_end) if period_end else None,
            created_by=created_by,
        )
        out["health_credit_amount"] = hc["health_credit_amount"]
        # Same OT wage rules as Time Records for 1099 and temp.
        if cat == "contractor_1099" and ot <= 0:
            legacy_hc_hours = float(body.get("health_safety_credit_hours") or 0)
            amounts = compute_payment_summary_amounts(regular, rate, legacy_hc_hours, 0)
            base = amounts["service_amount"]
        else:
            base = wage_base
        out["gross_amount"] = base
        out["total_amount"] = float(
            _money(base + hc["health_credit_amount"] + adj + bonus + reimb)
        )
        return out

    if cat == "contractor_1099" and ot <= 0:
        amounts = compute_payment_summary_amounts(
            regular, rate, body.get("health_safety_credit_hours") or 0, adj
        )
        out["gross_amount"] = amounts["service_amount"]
        out["total_amount"] = amounts["total_payment"] + bonus + reimb
    else:
        out["gross_amount"] = wage_base
        out["total_amount"] = wage_base + adj + bonus + reimb
    return out


def _stamp_other_earnings_included(
    conn,
    organization_id: int,
    batch_id: int,
    line_id: int,
    previous_raw: dict,
    amount: Any,
) -> None:
    from backend.payroll_other_earnings import normalize_other_earnings_amount

    raw = dict(previous_raw or {})
    raw["other_earnings_included_amount"] = normalize_other_earnings_amount(amount)
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batch_lines SET payout_details_json=%s
        WHERE id=%s AND batch_id=%s AND organization_id=%s
        """,
        (json.dumps(raw), int(line_id), int(batch_id), int(organization_id)),
    )


def _require_editable_batch_wages(batch: dict, *, allow_correction: bool = False) -> None:
    if batch.get("payout_details_finalized_at"):
        raise PayrollLifecycleConflict("Finalized payroll is locked.")
    if allow_correction and batch.get("correction_reopened_at") and batch.get("status") == "approved_for_payment":
        return
    require_no_payment_history(batch)
    if batch.get("status") not in _EARLY_DELETABLE_STATUSES:
        raise PayrollLifecycleConflict("Only editable draft or hours-reviewed batches may change wages.")


def _prepare_wage_schema(conn):
    from backend.payroll_accrual import ensure_payroll_accrual_ledger
    from backend.payroll_workflow import ensure_payout_batch_line_extensions

    c = conn.cursor()
    ensure_payout_batch_line_extensions(c)
    ensure_payroll_accrual_ledger(c)


@rollback_on_failure
def update_payout_batch_line(
    conn, organization_id: int, batch_id: int, line_id: int, body: dict,
    *, actor_id: Optional[int] = None, _commit: bool = True,
) -> dict:
    if _commit:
        _prepare_wage_schema(conn)
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    _require_editable_batch_wages(batch, allow_correction=True)
    previous = next((line for line in batch["lines"] if int(line["id"]) == int(line_id)), None)
    if previous is None:
        raise ValueError("Line not found")
    previous_raw = stored_dict(previous.get("payout_details_json"))
    previous_settlement = stored_dict(previous_raw.get("settlement"))
    if line_has_payment_history(previous) and not previous_settlement.get("correction_accounting"):
        raise PayrollLifecycleConflict("Payment history on this worker line cannot be safely edited.")
    if batch.get("correction_reopened_at") or (
        batch_send_to_accountant_enabled(batch) and has_required_accountant_approval(batch)
    ):
        require_authenticated_actor(actor_id)
    uid = previous.get("user_id")
    body = dict(body or {})
    from backend.payroll_other_earnings import resolve_other_earnings_line_edit

    other_earnings = resolve_other_earnings_line_edit(body, previous, previous_raw)
    body["bonus_tip_amount"] = other_earnings["bonus_tip_amount"]
    for key in (
        "bonus_tip_amount",
        "reimbursement_amount",
        "ot_hours",
        "ot_rate",
        "sick_hours_used",
    ):
        if key not in body:
            body[key] = previous.get(key) or 0
    if "ot_week_override_snapshot" not in body:
        body["ot_week_override_snapshot"] = previous.get("ot_week_override_snapshot")
    amounts = _compute_payout_line_amounts(
        conn,
        organization_id,
        batch,
        body,
        user_id=int(uid) if uid else None,
        batch_id=int(batch_id),
        line_id=int(line_id),
        created_by=actor_id,
    )
    from backend.payroll_other_earnings import include_other_earnings_in_wage_gross

    wage_gross = amounts["gross_amount"]
    amounts["gross_amount"] = include_other_earnings_in_wage_gross(
        wage_gross, amounts.get("bonus_tip_amount") or 0
    )
    hours = amounts["approved_hours"]
    rate = amounts["rate"]
    adj = amounts["adjustments"]
    gross = amounts["gross_amount"]
    total = amounts["total_amount"]
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batch_lines SET
          approved_hours=%s, rate=%s, gross_amount=%s, adjustments=%s, total_amount=%s,
          ot_hours=%s, ot_rate=%s, sick_hours_accrued=%s, sick_hours_used=%s, sick_pay_amount=%s,
          health_credit_amount=%s, bonus_tip_amount=%s, reimbursement_amount=%s,
          line_status=%s, notes=%s
        WHERE id=%s AND batch_id=%s AND organization_id=%s
        """,
        (
            hours,
            rate,
            gross,
            adj,
            total,
            amounts.get("ot_hours") or 0,
            amounts.get("ot_rate") or 0,
            amounts.get("sick_hours_accrued") or 0,
            amounts.get("sick_hours_used") or 0,
            amounts.get("sick_pay_amount") or 0,
            amounts.get("health_credit_amount") or 0,
            amounts.get("bonus_tip_amount") or 0,
            amounts.get("reimbursement_amount") or 0,
            previous["line_status"] if batch.get("correction_reopened_at") else str(
                body.get("line_status") or "pending_approval"
            ),
            body.get("notes"),
            int(line_id),
            int(batch_id),
            int(organization_id),
        ),
    )
    previous_raw["other_earnings_included_amount"] = float(amounts.get("bonus_tip_amount") or 0)
    if other_earnings["submitting"]:
        previous_raw["other_earnings_description"] = other_earnings["other_earnings_description"]
        previous_raw["other_earnings_discretionary_confirmed"] = other_earnings[
            "other_earnings_discretionary_confirmed"
        ]
        previous_raw["other_earnings_tax_review_required"] = other_earnings[
            "other_earnings_tax_review_required"
        ]
    _stamp_other_earnings_included(
        conn, organization_id, batch_id, line_id, previous_raw, amounts.get("bonus_tip_amount") or 0
    )
    _recompute_batch_totals(conn, batch_id)
    if batch["worker_category"] == "w2" and uid:
        from backend.payroll_workflow import persist_w2_line_taxes

        persist_w2_line_taxes(
            conn,
            organization_id,
            int(line_id),
            int(uid),
            gross,
            pay_period_start=str(batch.get("pay_period_start") or "") or None,
        )
    if batch.get("correction_reopened_at") and previous_settlement.get("correction_accounting"):
        from backend.payroll_payout_details import apply_settlement_math, parse_line_payout_details

        details = parse_line_payout_details(previous, worker_category=batch.get("worker_category"))
        settlement = apply_settlement_math(details, total)["settlement"]
        c.execute(
            """UPDATE payout_batch_lines SET payout_details_json=%s
               WHERE id=%s AND batch_id=%s AND organization_id=%s""",
            (json.dumps({**previous_raw, "settlement": settlement}), int(line_id), int(batch_id), int(organization_id)),
        )
    _record_financial_correction_audit(
        c,
        organization_id,
        batch,
        event_name="correction_wages_updated",
        actor_id=actor_id,
        detail=f"line_id={line_id}",
        invalidation_detail="Worker wages changed after accountant approval.",
    )
    if _commit:
        conn.commit()
    c2 = conn.cursor(dictionary=True)
    c2.execute(
        "SELECT * FROM payout_batch_lines WHERE id=%s AND batch_id=%s AND organization_id=%s",
        (int(line_id), int(batch_id), int(organization_id)),
    )
    return json_safe(c2.fetchone() or {})


def update_payout_batch_status(
    conn, organization_id: int, batch_id: int, status: str, *, actor_id: Optional[int] = None
) -> Optional[dict]:
    raise ValueError("Manual status changes are disabled. Use workflow actions.")


@rollback_on_failure
def add_payout_batch_line(
    conn,
    organization_id: int,
    batch_id: int,
    body: dict,
    *,
    actor_id: Optional[int] = None,
    _commit: bool = True,
) -> dict:
    if _commit:
        _prepare_wage_schema(conn)
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    _require_editable_batch_wages(batch, allow_correction=True)
    if batch.get("correction_reopened_at") or (
        batch_send_to_accountant_enabled(batch) and has_required_accountant_approval(batch)
    ):
        require_authenticated_actor(actor_id)
    if str(body.get("payment_status") or "pending") != "pending":
        raise ValueError("Use the payment recording workflow to record payment.")
    line_cat = str(body.get("worker_category") or batch["worker_category"])
    if line_cat != batch["worker_category"]:
        raise ValueError("Line worker_category must match batch category")
    uid = body.get("user_id")
    if uid:
        uid = int(uid)
        # Clock-record sync already filtered by category-as-of work date; do not
        # re-check against today's category (blocks category switches mid-history).
        if str(body.get("source_type") or "") != "clock_records":
            as_of = None
            raw_as_of = body.get("category_as_of") or batch.get("pay_period_end")
            if raw_as_of:
                try:
                    as_of = date.fromisoformat(str(raw_as_of)[:10])
                except ValueError:
                    as_of = None
            if worker_category_for_user(conn, uid, on=as_of) != batch["worker_category"]:
                raise ValueError("Worker category does not match batch")
    name = (body.get("worker_name_snapshot") or body.get("worker_name") or "").strip()
    if not name and uid:
        u = fetch_payroll_profile_row(conn, uid)
        if u:
            name = f"{u.get('first_name') or ''} {u.get('last_name') or ''}".strip()
    if not name:
        raise ValueError("worker_name required")
    from backend.payroll_workflow import apply_w2_fields_on_line_insert, ensure_payout_batch_line_extensions

    ensure_payout_batch_line_extensions(conn.cursor())
    w2_extra = {}
    stub_gross = float(_money(body.get("approved_hours") or 0) * _money(body.get("rate") or 0))
    if uid and batch["worker_category"] == "w2":
        w2_extra = apply_w2_fields_on_line_insert(
            conn, int(uid), batch["worker_category"], stub_gross, organization_id
        )
    payment_status = str(body.get("payment_status") or "pending")
    tax_calc_status = w2_extra.get("tax_calc_status") or (
        "not_applicable" if batch["worker_category"] != "w2" else "pending"
    )
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO payout_batch_lines (
          batch_id, organization_id, user_id, worker_name_snapshot, worker_category,
          approved_hours, rate, gross_amount, adjustments, total_amount,
          payment_method, payment_reference, payment_date, line_status,
          document_status, notes, gross_wages, source_type, source_shift_session_ids,
          payment_status, tax_calc_status
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            int(batch_id),
            int(organization_id),
            uid,
            name[:255],
            line_cat,
            float(_money(body.get("approved_hours") or 0)),
            float(_money(body.get("rate") or 0)),
            stub_gross,
            float(_money(body.get("adjustments") or 0)),
            stub_gross,
            (body.get("payment_method") or "")[:64] or None,
            (body.get("payment_reference") or "")[:255] or None,
            body.get("payment_date"),
            str(body.get("line_status") or "pending_approval"),
            body.get("document_status"),
            body.get("notes"),
            w2_extra.get("gross_wages") if batch["worker_category"] == "w2" else None,
            str(body.get("source_type") or "manual"),
            json.dumps(body.get("source_shift_session_ids"))
            if body.get("source_shift_session_ids")
            else None,
            payment_status,
            tax_calc_status,
        ),
    )
    line_id = int(c.lastrowid)
    amounts = _compute_payout_line_amounts(
        conn,
        organization_id,
        batch,
        body,
        user_id=int(uid) if uid else None,
        batch_id=int(batch_id),
        line_id=line_id,
        created_by=actor_id,
    )
    from backend.payroll_other_earnings import include_other_earnings_in_wage_gross

    wage_gross = amounts["gross_amount"]
    amounts["gross_amount"] = include_other_earnings_in_wage_gross(
        wage_gross, amounts.get("bonus_tip_amount") or 0
    )
    gross = amounts["gross_amount"]
    total = amounts["total_amount"]
    c.execute(
        """
        UPDATE payout_batch_lines SET
          approved_hours=%s, rate=%s, gross_amount=%s, adjustments=%s, total_amount=%s,
          ot_hours=%s, ot_rate=%s, sick_hours_accrued=%s, sick_hours_used=%s, sick_pay_amount=%s,
          health_credit_amount=%s, bonus_tip_amount=%s, reimbursement_amount=%s,
          gross_wages=%s
        WHERE id=%s AND organization_id=%s
        """,
        (
            amounts["approved_hours"],
            amounts["rate"],
            gross,
            amounts["adjustments"],
            total,
            amounts.get("ot_hours") or 0,
            amounts.get("ot_rate") or 0,
            amounts.get("sick_hours_accrued") or 0,
            amounts.get("sick_hours_used") or 0,
            amounts.get("sick_pay_amount") or 0,
            amounts.get("health_credit_amount") or 0,
            amounts.get("bonus_tip_amount") or 0,
            amounts.get("reimbursement_amount") or 0,
            wage_gross if batch["worker_category"] == "w2" else None,
            line_id,
            int(organization_id),
        ),
    )
    _stamp_other_earnings_included(
        conn,
        organization_id,
        batch_id,
        line_id,
        {},
        amounts.get("bonus_tip_amount") or 0,
    )
    _recompute_batch_totals(conn, batch_id)
    if uid and batch["worker_category"] == "w2":
        from backend.payroll_workflow import persist_w2_line_taxes

        persist_w2_line_taxes(
            conn,
            organization_id,
            line_id,
            int(uid),
            gross,
            pay_period_start=str(batch.get("pay_period_start") or "") or None,
        )
    _record_financial_correction_audit(
        c,
        organization_id,
        batch,
        event_name="correction_line_added",
        actor_id=actor_id,
        detail=f"line_id={line_id}",
        invalidation_detail="Worker line added after accountant approval.",
    )
    if _commit:
        conn.commit()
    c2 = conn.cursor(dictionary=True)
    c2.execute("SELECT * FROM payout_batch_lines WHERE id=%s", (line_id,))
    return json_safe(c2.fetchone() or {})


def _planned_clock_payloads(
    conn,
    organization_id: int,
    batch: dict,
    records: list[dict],
    *,
    omit_session_ids: Optional[set[int]] = None,
) -> list[dict]:
    """Clock-record lines for one batch.

    Already-attached sessions stay in the overtime walk and are omitted from
    the lines. A supplemental batch keeps only its selected employee.
    """
    from backend.payroll_overtime import (
        aggregate_classified_batch_lines,
        resolve_batch_overtime_policy,
        resolve_overtime_rate,
        week_ot_enabled_flags,
        weekly_ot_policy_category,
    )
    from backend.payroll_session_rate import resolve_session_hourly_rate
    from backend.payroll_workflow import resolve_rate_for_batch_line

    only_raw = batch.get("supplemental_for_user_id")
    only_user_id = None
    if only_raw not in (None, "", 0, "0"):
        only_user_id = int(only_raw)
    by_user: dict[int, list] = {}
    for rec in records:
        by_user.setdefault(int(rec["user_id"]), []).append(rec)
    planned: list[dict] = []
    for uid, recs in by_user.items():
        if only_user_id is not None and int(uid) != only_user_id:
            continue
        profile_rate = resolve_rate_for_batch_line(conn, organization_id, uid)
        for rec in recs:
            resolved, source, ov = resolve_session_hourly_rate(
                rec.get("profile_hourly_rate")
                if rec.get("profile_hourly_rate") is not None
                else profile_rate,
                rec.get("payroll_rate_override"),
            )
            if rec.get("resolved_hourly_rate") is None:
                rec["resolved_hourly_rate"] = (
                    float(resolved) if resolved > 0 else float(profile_rate or 0)
                )
                rec["rate_source"] = source
                if ov is not None:
                    rec["payroll_rate_override"] = float(ov)
            if rec.get("profile_hourly_rate") is None and profile_rate:
                rec["profile_hourly_rate"] = float(profile_rate)
            if not rec.get("hourly_rate"):
                rec["hourly_rate"] = rec.get("resolved_hourly_rate") or profile_rate
        policy = resolve_batch_overtime_policy(
            conn, organization_id, weekly_ot_policy_category(recs)
        )
        week_ot_enabled = week_ot_enabled_flags(
            recs, default_enabled=bool(policy["enabled"])
        )
        any_rate = any(
            float(r.get("resolved_hourly_rate") or r.get("hourly_rate") or 0) > 0
            for r in recs
        )
        payloads = aggregate_classified_batch_lines(
            recs,
            batch_category=str(batch["worker_category"]),
            threshold_hours=policy["threshold_hours"],
            ot_enabled=bool(policy["enabled"]) and any_rate,
            week_ot_enabled=week_ot_enabled if week_ot_enabled else None,
            omit_session_ids=omit_session_ids,
        )
        for agg in payloads:
            rate = float(agg.get("rate") or 0)
            if rate <= 0:
                rate = float(profile_rate or 0)
            ot_rate = (
                float(resolve_overtime_rate(rate, multiplier=policy["multiplier"]))
                if float(agg["ot_hours"]) > 0 and rate > 0
                else 0.0
            )
            planned.append({**agg, "rate": rate, "ot_rate": ot_rate, "user_id": uid})
    return planned


def _prepare_clock_sync_schema(conn):
    _prepare_wage_schema(conn)
    ensure_payroll_hours_approved_column(conn.cursor())


@rollback_on_failure
def build_batch_from_time_records(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    from_date: str,
    to_date: str,
    allow_empty: bool = False,
    actor_id: Optional[int] = None,
    _schema_ready: bool = False,
) -> dict:
    if not _schema_ready:
        _prepare_clock_sync_schema(conn)
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    require_no_payment_history(
        batch, "Cannot rebuild payroll with payment history. Correct wages on the existing worker lines."
    )
    _require_editable_batch_wages(batch)
    fd = from_date or batch.get("pay_period_start")
    td = to_date or batch.get("pay_period_end")
    records = list_time_records(
        conn,
        organization_id,
        from_date=fd,
        to_date=td,
        worker_category=None,
        status_filter="approved",
    )
    from backend.payroll_supplemental import attached_session_ids
    from backend.payroll_accrual import reverse_ledger_entries_for_line

    # Query before deleting this batch's clock lines. except_batch_id keeps
    # this batch's own sessions eligible on refresh and excludes every other
    # live batch, including drafts and already paid batches.
    omit_session_ids = attached_session_ids(
        conn, organization_id, except_batch_id=int(batch_id)
    )
    from backend.payroll_classification import write_line_classification_provenance
    from backend.payroll_week_ot import write_line_ot_week_snapshot

    planned = _planned_clock_payloads(
        conn,
        organization_id,
        batch,
        records,
        omit_session_ids=omit_session_ids,
    )
    if not planned and not allow_empty:
        if batch.get("supplemental_for_user_id") not in (None, "", 0, "0"):
            raise ValueError(
                "No approved time records for this employee are available for a supplemental payout. "
                "Hours already on another payout batch are not included again."
            )
        raise ValueError(
            "No approved time records in this period. Approve hours on the Time Records tab first."
        )
    for line in batch["lines"]:
        if line.get("source_type") == "clock_records":
            reverse_ledger_entries_for_line(conn, organization_id, int(line["id"]))
    conn.cursor().execute(
        """DELETE FROM payout_batch_lines
           WHERE batch_id=%s AND organization_id=%s AND source_type='clock_records'""",
        (int(batch_id), int(organization_id)),
    )
    for agg in planned:
        created = add_payout_batch_line(
            conn,
            organization_id,
            batch_id,
            {
                "user_id": int(agg["user_id"]),
                "worker_name_snapshot": agg["worker_name"],
                "approved_hours": agg["approved_hours"],
                "ot_hours": agg["ot_hours"],
                "rate": float(agg.get("rate") or 0),
                "ot_rate": float(agg.get("ot_rate") or 0),
                "adjustments": 0,
                "line_status": "approved",
                "source_type": "clock_records",
                "source_shift_session_ids": agg["session_ids"],
                "ot_week_override_snapshot": agg.get("ot_week_override_snapshot"),
                "disable_overtime": str(agg.get("ot_week_override_snapshot") or "") == "disable_ot",
            },
            actor_id=actor_id,
            _commit=False,
        )
        if created.get("id") is not None:
            write_line_classification_provenance(
                conn, int(created["id"]), agg["classification_provenance"]
            )
            write_line_ot_week_snapshot(
                conn, int(created["id"]), agg.get("ot_week_override_snapshot")
            )
    from backend.payroll_workflow import recalculate_w2_batch_taxes

    _recompute_batch_totals(conn, batch_id)
    recalculate_w2_batch_taxes(conn, organization_id, batch_id, _commit=False)
    conn.commit()
    return get_payout_batch(conn, organization_id, batch_id) or {}


def accountant_ytd_summary(
    conn, organization_id: int, *, year: Optional[int] = None, worker_category: Optional[str] = None
) -> list[dict]:
    year = int(year or date.today().year)
    if not payroll_profiles_active(conn):
        return []
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT pp.user_id, pp.first_name, pp.last_name
        FROM payroll_profiles pp
        JOIN users u ON u.id = pp.user_id
        WHERE u.organization_id = %s
        ORDER BY pp.last_name, pp.first_name
        """,
        (int(organization_id),),
    )
    out = []
    for row in c.fetchall() or []:
        uid = int(row["user_id"])
        cat = worker_category_for_user(conn, uid)
        if worker_category and worker_category != "all" and cat != worker_category:
            continue
        name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
        ytd_paid = 0.0
        payment_count = 0
        last_payment = None
        if cat in ("contractor_1099", "temp"):
            y = sum_payments_ytd(conn, organization_id, uid, year=year)
            ytd_paid = float(y.get("total_paid_ytd") or 0)
            payment_count = int(y.get("payment_count") or 0)
        ensure_payout_batches_tables(conn.cursor())
        c2 = conn.cursor(dictionary=True)
        c2.execute(
            """
            SELECT COALESCE(SUM(pbl.total_amount), 0) AS paid,
                   COUNT(*) AS cnt,
                   MAX(pbl.payment_date) AS last_dt
            FROM payout_batch_lines pbl
            JOIN payout_batches pb ON pb.id = pbl.batch_id
            WHERE pb.organization_id = %s AND pbl.user_id = %s
              AND pb.worker_category = %s
              AND pb.status IN ('paid', 'closed', 'approved_for_payment')
              AND YEAR(COALESCE(pbl.payment_date, pb.pay_period_end)) = %s
            """,
            (int(organization_id), uid, cat, year),
        )
        pl = c2.fetchone() or {}
        batch_paid = float(pl.get("paid") or 0)
        if batch_paid > ytd_paid:
            ytd_paid = batch_paid
        payment_count += int(pl.get("cnt") or 0)
        if pl.get("last_dt"):
            last_payment = str(pl["last_dt"])[:10]
        weeks = max(1, payment_count)
        out.append(
            json_safe(
                {
                    "user_id": uid,
                    "worker_name": name,
                    "worker_category": cat,
                    "worker_category_label": CATEGORY_LABELS.get(cat, cat),
                    "year": year,
                    "total_paid_ytd": ytd_paid,
                    "payment_count": payment_count,
                    "avg_weekly_pay": round(ytd_paid / weeks, 2),
                    "avg_monthly_pay": round(ytd_paid / max(1, weeks / 4.33), 2),
                    "last_payment_date": last_payment,
                    "reporting_threshold_warning": cat != "w2" and ytd_paid >= 600,
                }
            )
        )
    return out
