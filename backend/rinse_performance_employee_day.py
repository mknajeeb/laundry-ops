"""Employee-day Performance aggregation and day-level overrides.

Invariant: one employee + one America/New_York calendar day = one Performance
result. Performance eligibility is APPROVED ∩ non-excluded sessions only.
Pending / Needs Approval / Disapproved sessions remain visible in Review but
contribute zero until approved. Excluded sessions are neither active-visible
nor eligible. Daily rate is always Σ approved pounds / Σ approved Folder hours
— never an average of session rates.

Day Average Weight (lb/bag) is applied once:

    effective_pounds = average_weight × approved_bag_count

Do not apply the same average independently to every session.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping, Sequence

from backend.management_wf_folder_performance import weighted_aggregate_rates
from backend.rinse_performance_approvals import ROLE_FOLDER
from backend.ta_helpers import table_exists

DAY_OVERRIDES_TABLE = "rinse_performance_employee_day_overrides"
DAY_OVERRIDE_EVENTS_TABLE = "rinse_performance_employee_day_override_events"
# Derived/cache artifact for Rinse Hub Published boards — never a second calculator.
# Written only from compose_employee_day_from_sessions / mutation_employee_day_payload.
DAY_PUBLICATIONS_TABLE = "rinse_performance_employee_day_publications"

# Authoritative Performance eligibility: APPROVED and non-excluded sessions only.
# Visibility of pending sessions is separate (see session_is_visible_non_excluded).
DASHBOARD_ELIGIBILITY = "approved_non_excluded"

_SCHEMA_READY = False


def session_is_excluded(session: Mapping[str, Any] | None) -> bool:
    if not session:
        return False
    status = str(
        session.get("publication_status")
        or (session.get("publication") or {}).get("status")
        or ""
    ).upper()
    if status == "EXCLUDED":
        return True
    pub = session.get("publication") or {}
    if pub.get("excluded") is True:
        return True
    if pub.get("excluded_at"):
        return True
    return False


def session_publication_status(session: Mapping[str, Any] | None) -> str:
    if not session:
        return ""
    return str(
        session.get("publication_status")
        or (session.get("publication") or {}).get("status")
        or ""
    ).upper()


def session_is_approved_for_metrics(session: Mapping[str, Any] | None) -> bool:
    """True when publication stamp is APPROVED (and not excluded)."""
    if not session or session_is_excluded(session):
        return False
    return session_publication_status(session) == "APPROVED"


def session_is_included_for_metrics(session: Mapping[str, Any] | None) -> bool:
    """Countable toward employee-day Performance bags/lbs/hours/rates.

    Visibility ≠ eligibility: non-excluded sessions remain visible in Review, but
    only APPROVED (and non-excluded) sessions contribute to Performance metrics.
    Pending / Needs Approval / Disapproved sessions contribute zero until approved.
    """
    if not session:
        return False
    if session_is_excluded(session):
        return False
    if not session.get("include_in_authoritative_aggregate", True):
        return False
    if not session_is_approved_for_metrics(session):
        return False
    status = str(session.get("role_status") or "").lower()
    if status == "unresolved":
        return False
    return True


def session_is_visible_non_excluded(session: Mapping[str, Any] | None) -> bool:
    """Operational visibility in Review (not Performance eligibility)."""
    if not session:
        return False
    if session_is_excluded(session):
        return False
    if not session.get("include_in_authoritative_aggregate", True):
        return False
    status = str(session.get("role_status") or "").lower()
    if status == "unresolved":
        return False
    return True


def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    raw = str(value).strip().replace("Z", "")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw[:26])
    except ValueError:
        return None


def _fmt_duration_hours(hours: float | None) -> str | None:
    if hours is None:
        return None
    h = float(hours)
    if h < 0:
        h = 0.0
    total_min = int(round(h * 60))
    hh, mm = divmod(total_min, 60)
    if hh and mm:
        return f"{hh}h {mm}m"
    if hh:
        return f"{hh}h"
    return f"{mm}m"


def employee_day_override_key(
    *,
    employee_user_id: int | None,
    employee_name: str,
) -> str:
    """Stable unique identity for a day override within org/role/date.

    Prefer numeric user id so two people with the same display name cannot collide.
    Name fallback is only for rare rows without user_id.
    """
    if employee_user_id is not None:
        return f"u:{int(employee_user_id)}"
    name = str(employee_name or "").strip().casefold()
    if not name:
        raise ValueError("employee_user_id or employee_name is required")
    return f"n:{name}"


def ensure_employee_day_override_tables(cursor) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    if not table_exists(cursor, DAY_OVERRIDES_TABLE):
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {DAY_OVERRIDES_TABLE} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              role_key VARCHAR(32) NOT NULL,
              business_date_et DATE NOT NULL,
              employee_key VARCHAR(96) NOT NULL,
              employee_user_id INT NULL,
              employee_name VARCHAR(255) NOT NULL,
              average_weight_lbs DECIMAL(10,4) NULL,
              reason VARCHAR(255) NULL,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              created_by INT NULL,
              updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
              updated_by INT NULL,
              UNIQUE KEY uq_rinse_perf_day_ov
                (organization_id, role_key, business_date_et, employee_key),
              KEY idx_rinse_perf_day_ov_emp
                (organization_id, role_key, business_date_et, employee_user_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
    else:
        # Additive migration if an older preview table lacked employee_key.
        cursor.execute(f"SHOW COLUMNS FROM {DAY_OVERRIDES_TABLE}")
        cols = {
            (r["Field"] if isinstance(r, dict) else r[0])
            for r in (cursor.fetchall() or [])
        }
        if "employee_key" not in cols:
            cursor.execute(
                f"""
                ALTER TABLE {DAY_OVERRIDES_TABLE}
                  ADD COLUMN employee_key VARCHAR(96) NULL AFTER business_date_et
                """
            )
            cursor.execute(
                f"""
                UPDATE {DAY_OVERRIDES_TABLE}
                SET employee_key = CASE
                  WHEN employee_user_id IS NOT NULL THEN CONCAT('u:', employee_user_id)
                  ELSE CONCAT('n:', LOWER(TRIM(employee_name)))
                END
                WHERE employee_key IS NULL OR employee_key=''
                """
            )
            cursor.execute(
                f"""
                ALTER TABLE {DAY_OVERRIDES_TABLE}
                  MODIFY COLUMN employee_key VARCHAR(96) NOT NULL
                """
            )
            try:
                cursor.execute(
                    f"ALTER TABLE {DAY_OVERRIDES_TABLE} DROP INDEX uq_rinse_perf_day_ov"
                )
            except Exception:
                pass
            cursor.execute(
                f"""
                ALTER TABLE {DAY_OVERRIDES_TABLE}
                  ADD UNIQUE KEY uq_rinse_perf_day_ov
                    (organization_id, role_key, business_date_et, employee_key)
                """
            )
    if not table_exists(cursor, DAY_OVERRIDE_EVENTS_TABLE):
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {DAY_OVERRIDE_EVENTS_TABLE} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              role_key VARCHAR(32) NOT NULL,
              business_date_et DATE NOT NULL,
              employee_key VARCHAR(96) NULL,
              employee_user_id INT NULL,
              employee_name VARCHAR(255) NOT NULL,
              action VARCHAR(32) NOT NULL,
              average_weight_lbs DECIMAL(10,4) NULL,
              end_time_et VARCHAR(64) NULL,
              target_session_id VARCHAR(64) NULL,
              target_segment_id INT NULL,
              actor_user_id INT NULL,
              actor_name VARCHAR(255) NULL,
              reason VARCHAR(255) NULL,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              KEY idx_rinse_perf_day_ov_ev
                (organization_id, role_key, business_date_et, employee_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
    _SCHEMA_READY = True


def load_day_average_weight_overrides(
    cursor,
    organization_id: int,
    *,
    role_key: str,
    business_date_et: date,
) -> dict[str, float]:
    """Map employee_key → average_weight_lbs for the day (FOLDER role_key scoped)."""
    ensure_employee_day_override_tables(cursor)
    cursor.execute(
        f"""
        SELECT employee_key, employee_name, employee_user_id, average_weight_lbs
        FROM {DAY_OVERRIDES_TABLE}
        WHERE organization_id=%s AND role_key=%s AND business_date_et=%s
          AND average_weight_lbs IS NOT NULL
        """,
        (int(organization_id), str(role_key).upper(), business_date_et),
    )
    out: dict[str, float] = {}
    for row in cursor.fetchall() or []:
        r = dict(row) if not isinstance(row, dict) else row
        key = str(r.get("employee_key") or "").strip()
        if not key:
            try:
                key = employee_day_override_key(
                    employee_user_id=r.get("employee_user_id"),
                    employee_name=str(r.get("employee_name") or ""),
                )
            except ValueError:
                continue
        try:
            out[key] = float(r["average_weight_lbs"])
        except (TypeError, ValueError):
            continue
    return out


def upsert_day_average_weight(
    cursor,
    organization_id: int,
    *,
    role_key: str,
    business_date_et: date,
    employee_name: str,
    employee_user_id: int | None,
    average_weight_lbs: float | None,
    reason: str | None = None,
    actor_user_id: int | None = None,
    actor_name: str | None = None,
) -> dict[str, Any]:
    """Set or clear day-level average bag weight (lb/bag). None clears."""
    ensure_employee_day_override_tables(cursor)
    org = int(organization_id)
    rk = str(role_key).upper()
    name = str(employee_name or "").strip()
    if not name and employee_user_id is None:
        return {"ok": False, "status": "missing_employee"}
    try:
        emp_key = employee_day_override_key(
            employee_user_id=employee_user_id,
            employee_name=name or f"user-{employee_user_id}",
        )
    except ValueError:
        return {"ok": False, "status": "missing_employee"}
    if average_weight_lbs is not None:
        w = float(average_weight_lbs)
        if w < 0:
            return {"ok": False, "status": "invalid_average_weight"}
    else:
        w = None

    cursor.execute(
        f"""
        INSERT INTO {DAY_OVERRIDES_TABLE} (
          organization_id, role_key, business_date_et, employee_key,
          employee_user_id, employee_name, average_weight_lbs, reason,
          created_by, updated_by
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          employee_user_id=VALUES(employee_user_id),
          employee_name=VALUES(employee_name),
          average_weight_lbs=VALUES(average_weight_lbs),
          reason=VALUES(reason),
          updated_by=VALUES(updated_by),
          updated_at=CURRENT_TIMESTAMP
        """,
        (
            org,
            rk,
            business_date_et,
            emp_key,
            int(employee_user_id) if employee_user_id is not None else None,
            name or emp_key,
            w,
            (reason or None) and str(reason)[:255],
            actor_user_id,
            actor_user_id,
        ),
    )
    action = "SET_AVERAGE_WEIGHT" if w is not None else "CLEAR_AVERAGE_WEIGHT"
    cursor.execute(
        f"""
        INSERT INTO {DAY_OVERRIDE_EVENTS_TABLE} (
          organization_id, role_key, business_date_et, employee_key,
          employee_user_id, employee_name, action, average_weight_lbs,
          actor_user_id, actor_name, reason
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            org,
            rk,
            business_date_et,
            emp_key,
            int(employee_user_id) if employee_user_id is not None else None,
            name or emp_key,
            action,
            w,
            actor_user_id,
            actor_name,
            (reason or None) and str(reason)[:255],
        ),
    )
    return {
        "ok": True,
        "action": action,
        "employee": name or emp_key,
        "employee_key": emp_key,
        "average_weight_lbs": w,
        "business_date_et": business_date_et.isoformat(),
        "role_key": rk,
    }


def session_effective_performance_lbs(session: Mapping[str, Any] | None) -> float:
    """Pounds credited for one approved session in employee-day Performance.

    Manager rate overrides (Edit Session) publish lb/hr directly. Convert via
    published_numerator or rate × hours so day/graph totals match the Pub rate.
    A stored rate of exactly 0, with a zero numerator, does not replace evidence
    PRE pounds unless the row is marked ``rate_override_kind`` ``explicit``.
    Unmarked zeros were saved when the edit field had no rate. They stay unmarked
    so historical rows are not rewritten, and they still show the evidence pounds.
    A non-zero manager rate, or an explicit zero, replaces those pounds.
    """
    if not session:
        return 0.0
    pub = session.get("publication") if isinstance(session.get("publication"), Mapping) else {}
    is_rate_ovr = bool(
        (pub or {}).get("is_rate_override") or session.get("is_rate_override")
    )
    if is_rate_ovr:
        num = (pub or {}).get("published_numerator")
        if num is None:
            num = session.get("published_numerator")
        rate = (pub or {}).get("published_metric_value")
        if rate is None:
            rate = session.get("published_metric_value")
        num_f = None
        rate_f = None
        try:
            if num is not None:
                num_f = float(num)
        except (TypeError, ValueError):
            num_f = None
        try:
            if rate is not None:
                rate_f = float(rate)
        except (TypeError, ValueError):
            rate_f = None
        kind = str(
            (pub or {}).get("rate_override_kind") or session.get("rate_override_kind") or ""
        )
        legacy_missing_zero = (
            rate_f == 0.0 and (num_f is None or num_f == 0.0) and kind != "explicit"
        )
        if not legacy_missing_zero:
            if num_f is not None:
                return round(num_f, 2)
            hours = session.get("performance_hours")
            try:
                if rate_f is not None and hours is not None and float(hours) > 0:
                    return round(rate_f * float(hours), 2)
            except (TypeError, ValueError):
                pass
    try:
        return round(float(session.get("total_pre_lbs") or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def recompute_employee_day_metrics(
    emp: dict[str, Any],
    *,
    average_weight_override: float | None = None,
) -> dict[str, Any]:
    """Rewrite employee card Performance totals from APPROVED non-excluded sessions.

    Also attaches clearly labeled all-visible (non-excluded) operational totals so
    Review can show raw day activity without conflating it with Performance.
    """
    sessions = list(emp.get("sessions") or [])
    included: list[dict[str, Any]] = []
    visible: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for raw in sessions:
        sess = dict(raw)
        if session_is_excluded(sess):
            excluded.append(sess)
            continue
        if session_is_visible_non_excluded(sess):
            visible.append(sess)
        if session_is_included_for_metrics(sess):
            included.append(sess)
        elif session_is_visible_non_excluded(sess):
            pending.append(sess)

    calc_orders = sum(int(s.get("orders_completed") or 0) for s in included)
    # Evidence PRE sum (ignores session rate overrides) — kept for audit fields.
    calc_lbs = round(sum(float(s.get("total_pre_lbs") or 0) for s in included), 2)
    # Performance pounds honor manager session rate overrides when present.
    perf_lbs = round(sum(session_effective_performance_lbs(s) for s in included), 2)
    rate_override_applied = any(
        bool((s.get("publication") or {}).get("is_rate_override") or s.get("is_rate_override"))
        for s in included
    )
    hours_vals = [
        float(s["performance_hours"])
        for s in included
        if s.get("performance_hours") is not None
    ]
    has_hours = bool(hours_vals)
    calc_hours = round(sum(hours_vals), 4) if has_hours else None

    vis_orders = sum(int(s.get("orders_completed") or 0) for s in visible)
    vis_lbs = round(sum(float(s.get("total_pre_lbs") or 0) for s in visible), 2)
    vis_hours_vals = [
        float(s["performance_hours"])
        for s in visible
        if s.get("performance_hours") is not None
    ]
    vis_hours = round(sum(vis_hours_vals), 4) if vis_hours_vals else None
    recorded_rates = weighted_aggregate_rates(
        total_orders=vis_orders,
        total_pre_lbs=vis_lbs,
        total_session_hours=vis_hours,
    )

    override = None
    if average_weight_override is not None:
        try:
            override = float(average_weight_override)
        except (TypeError, ValueError):
            override = None
        if override is not None and override < 0:
            override = None

    if override is not None and calc_orders > 0:
        # Edit Day average weight is day-authoritative over session rate overrides.
        effective_lbs = round(override * calc_orders, 2)
        avg_weight = override
        is_override = True
        credited_basis = "DAY_AVERAGE_WEIGHT_OVERRIDE"
    else:
        effective_lbs = perf_lbs
        avg_weight = round(calc_lbs / calc_orders, 4) if calc_orders > 0 else None
        is_override = False
        credited_basis = (
            "SESSION_RATE_OVERRIDE" if rate_override_applied else "EVIDENCE_PRE"
        )

    rates = weighted_aggregate_rates(
        total_orders=calc_orders,
        total_pre_lbs=effective_lbs,
        total_session_hours=calc_hours if has_hours else None,
    )

    starts = [_parse_dt(s.get("start_time")) for s in included]
    starts = [t for t in starts if t]
    ends = [_parse_dt(s.get("end_time") or s.get("performance_end")) for s in included]
    ends = [t for t in ends if t]
    any_open = any(str(s.get("role_status") or "").lower() == "open" for s in included)

    # Authoritative Performance fields = approved subset only.
    emp["orders_completed"] = calc_orders
    emp["total_pre_lbs"] = effective_lbs
    emp["calculated_total_pre_lbs"] = calc_lbs
    emp["calculated_orders_completed"] = calc_orders
    emp["bags_per_hour"] = rates["bags_per_hour"]
    emp["lbs_per_hour"] = rates["lbs_per_hour"]
    emp["performance_hours"] = calc_hours
    emp["session_hours"] = calc_hours
    emp["session_count"] = len(sessions)
    emp["included_session_count"] = len(included)
    emp["approved_session_count"] = len(included)
    emp["pending_session_count"] = len(pending)
    emp["excluded_session_count"] = len(excluded)
    emp["visible_session_count"] = len(visible)
    # Operational all-visible totals (non-excluded) — not the Performance result.
    emp["all_visible_orders_completed"] = vis_orders
    emp["all_visible_total_pre_lbs"] = vis_lbs
    emp["all_visible_performance_hours"] = vis_hours
    emp["recorded_orders_completed"] = vis_orders
    emp["recorded_total_pre_lbs"] = vis_lbs
    emp["recorded_performance_hours"] = vis_hours
    emp["recorded_lbs_per_hour"] = recorded_rates["lbs_per_hour"]
    emp["combined_lbs_per_hour"] = recorded_rates["lbs_per_hour"]
    emp["combined_aggregate_method"] = "sum_pounds_over_sum_hours"
    emp["day_average_weight"] = avg_weight
    emp["day_average_weight_override"] = override if is_override else None
    emp["day_average_weight_is_override"] = is_override
    emp["credited_weight_basis"] = credited_basis
    emp["aggregate_method"] = "weighted_totals_approved_non_excluded"
    emp["metrics_basis"] = DASHBOARD_ELIGIBILITY
    emp["duration_label"] = _fmt_duration_hours(calc_hours)
    if starts or ends:
        from backend.management_wf_folder_performance import _fmt_clock  # noqa: PLC0415

        emp["time_range_label"] = (
            f"{_fmt_clock(min(starts)) if starts else '—'} – "
            f"{'Open' if any_open else (_fmt_clock(max(ends)) if ends else '—')}"
        )
    return emp


def apply_publication_and_day_metrics(
    cursor,
    organization_id: int,
    day: dict[str, Any],
) -> dict[str, Any]:
    """After session publication stamps exist, recompute included-only day metrics."""
    selected = day.get("selected_date_et") or day.get("business_date_et")
    biz: date | None = None
    if isinstance(selected, date):
        biz = selected
    elif selected:
        try:
            biz = date.fromisoformat(str(selected)[:10])
        except ValueError:
            biz = None

    overrides: dict[str, float] = {}
    if biz is not None:
        # Ensure tables exist on Performance GET (annotate path), not only on Edit Day.
        ensure_employee_day_override_tables(cursor)
        overrides = load_day_average_weight_overrides(
            cursor,
            organization_id,
            role_key=ROLE_FOLDER,
            business_date_et=biz,
        )

    for emp in day.get("employees") or []:
        try:
            key = employee_day_override_key(
                employee_user_id=emp.get("user_id"),
                employee_name=str(emp.get("employee") or ""),
            )
        except ValueError:
            key = ""
        ov = overrides.get(key) if key else None
        recompute_employee_day_metrics(emp, average_weight_override=ov)

    # Top-level session list is audit-oriented; leave raw. Summary recomputed later
    # by partition_employees_by_exclusion from employee cards.
    return day


def _pick_final_session_by(
    sessions: Sequence[Mapping[str, Any]],
    *,
    accept,
) -> dict[str, Any] | None:
    """Last Folder session by chronological end among those accepted by ``accept``."""
    candidates: list[tuple[datetime, int, dict[str, Any]]] = []
    for raw in sessions:
        sess = dict(raw)
        if not accept(sess):
            continue
        end = _parse_dt(sess.get("performance_end") or sess.get("end_time"))
        start = _parse_dt(sess.get("start_time"))
        key = end or start
        if key is None:
            continue
        # Tie-break only: stable among equal ends — still chronology-first.
        try:
            sid_tie = int(sess.get("session_id") or 0)
        except (TypeError, ValueError):
            sid_tie = 0
        candidates.append((key, sid_tie, sess))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[-1][2]


def pick_final_included_session(
    sessions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Last APPROVED non-excluded Folder session by effective chronological end.

    Sort key is performance_end / end_time (not session_id, not array order).
    Excluded sessions are ignored even if they end later. Folder Performance
    payloads only contain Folder sessions, so non-Folder roles never appear.
    """
    return _pick_final_session_by(sessions, accept=session_is_included_for_metrics)


def pick_final_visible_session(
    sessions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Last non-excluded Folder session — matches Edit Day UI end-time seeding.

    End-time edits target operational day closeout, including pending sessions.
    Approvals are invalidated afterward when the clock actually changes.
    """
    return _pick_final_session_by(sessions, accept=session_is_visible_non_excluded)


def _positive_int(raw: Any) -> int | None:
    """Parse a positive integer. Booleans and WF-prefixed keys are not integers."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    text = str(raw).strip()
    if not text.isdigit():
        return None
    value = int(text)
    return value if value > 0 else None


def resolve_edit_day_segment_target(
    session: Mapping[str, Any],
    cursor=None,
) -> dict[str, Any]:
    """Split a Folder session card into its three identifiers.

    ``performance_session_id`` is the stable approval key (``WF-2418`` or a
    legacy numeric string). It is never rewritten and is never the payroll
    parent id just because it contains digits.

    ``segment_id`` is ``shift_job_segments.id``. A ``WF-{n}`` key encodes that
    segment id when the card omits ``segment_id``.

    ``shift_session_id`` is the payroll parent required by
    ``update_time_record_segment``. Prefer the explicit field. A purely numeric
    session id is that parent for older callers. Otherwise read it from the
    segment row. This lookup does not update the segment or the approval key.
    """
    performance_session_id = str(session.get("session_id") or "").strip()
    segment_id = _positive_int(session.get("segment_id"))
    shift_session_id = _positive_int(session.get("shift_session_id"))
    if shift_session_id is None and _positive_int(performance_session_id) is not None:
        shift_session_id = _positive_int(performance_session_id)
    if segment_id is None and "-" in performance_session_id:
        segment_id = _positive_int(performance_session_id.rsplit("-", 1)[-1])
    if shift_session_id is None and segment_id is not None and cursor is not None:
        cursor.execute(
            "SELECT shift_session_id FROM shift_job_segments WHERE id=%s LIMIT 1",
            (int(segment_id),),
        )
        row = cursor.fetchone() or {}
        if not isinstance(row, Mapping):
            row = {}
        shift_session_id = _positive_int(row.get("shift_session_id"))
    return {
        "performance_session_id": performance_session_id,
        "segment_id": segment_id,
        "shift_session_id": shift_session_id,
    }


def _end_times_same_minute(a: Any, b: Any) -> bool:
    """True when both values resolve to the same ET wall minute (seconds ignored)."""
    da = _parse_dt(a)
    db = _parse_dt(b)
    if da is None or db is None:
        return False
    return (da.year, da.month, da.day, da.hour, da.minute) == (
        db.year,
        db.month,
        db.day,
        db.hour,
        db.minute,
    )


def apply_employee_day_end_time(
    conn,
    organization_id: int,
    *,
    selected_date_et: date,
    employee_name: str,
    employee_user_id: int | None,
    end_time_et: str,
    reason: str | None = None,
    actor_user_id: int | None = None,
    actor_name: str | None = None,
    day: Mapping[str, Any] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Set ended_at on the final included Folder segment for the employee-day.

    Prefer ``sessions`` (already-rendered Review cards) so Edit Day does not
    rebuild the entire Folder day. Fall back to ``day`` or a full day rebuild.
    """
    from backend.management_wf_folder_performance import build_day_folder_performance
    from backend.payroll_operations import update_time_record_segment
    from backend.rinse_performance_approvals import (
        approval_status_map,
        invalidate_approvals,
    )
    from backend.rinse_performance_folder_publisher import attach_publication_status_to_day

    cursor = conn.cursor(dictionary=True)
    ensure_employee_day_override_tables(cursor)

    target_emp: dict[str, Any] | None = None
    name_cf = str(employee_name or "").strip().casefold()

    if sessions is not None:
        # Fast path: stamp publication on the client session cards and pick final.
        sess_list = [dict(s) for s in sessions]
        sids = [str(s.get("session_id") or "") for s in sess_list if s.get("session_id")]
        status = approval_status_map(
            cursor, organization_id, role_key=ROLE_FOLDER, session_ids=sids
        )
        for sess in sess_list:
            sid = str(sess.get("session_id") or "")
            pub = status.get(sid) or {"status": "UNAPPROVED"}
            # Prefer live stamps from Review when the client already has them.
            if not sess.get("publication_status") and not (sess.get("publication") or {}).get(
                "status"
            ):
                sess["publication_status"] = pub["status"]
                sess["publication"] = pub
            elif not sess.get("publication_status"):
                sess["publication_status"] = (sess.get("publication") or {}).get(
                    "status"
                ) or pub["status"]
        target_emp = {
            "employee": employee_name,
            "user_id": employee_user_id,
            "sessions": sess_list,
        }
    else:
        day_payload = dict(day) if day else build_day_folder_performance(
            cursor,
            int(organization_id),
            selected_date_et=selected_date_et,
            attach_customers=False,
        )
        attach_publication_status_to_day(cursor, organization_id, day_payload)
        # Metrics filter excluded before picking final included session.
        apply_publication_and_day_metrics(cursor, organization_id, day_payload)

        for emp in day_payload.get("employees") or []:
            if employee_user_id is not None and emp.get("user_id") is not None:
                if int(emp["user_id"]) == int(employee_user_id):
                    target_emp = emp
                    break
            if str(emp.get("employee") or "").strip().casefold() == name_cf:
                target_emp = emp
                break
    if not target_emp:
        return {"ok": False, "status": "employee_not_found"}

    # Match Edit Day UI: last non-excluded session (approved or pending).
    final_sess = pick_final_visible_session(target_emp.get("sessions") or [])
    if not final_sess:
        return {"ok": False, "status": "no_included_session"}

    # Unchanged End Time (Average Weight prefill) must succeed before any
    # payroll-id lookup. WF-2418 is a performance key, not an integer.
    current_end = final_sess.get("performance_end") or final_sess.get("end_time")
    end_unchanged = _end_times_same_minute(current_end, end_time_et)
    ident = resolve_edit_day_segment_target(
        final_sess,
        cursor=None if end_unchanged else cursor,
    )
    perf_sid = ident["performance_session_id"]
    seg_id = ident["segment_id"]
    shift_sid = ident["shift_session_id"]
    if not perf_sid or (not end_unchanged and (seg_id is None or shift_sid is None)):
        return {
            "ok": False,
            "status": "invalid_session_segment",
            "session_id": perf_sid or final_sess.get("session_id"),
            "segment_id": final_sess.get("segment_id"),
            "error": "Could not save End Time because this session is not linked to a shift segment.",
        }

    if end_unchanged:
        # Prefill-only save (e.g. Average Weight edit) must not wipe approvals.
        return {
            "ok": True,
            "unchanged": True,
            "approval_reset": False,
            "employee": target_emp.get("employee"),
            "session_id": perf_sid,
            "segment_id": seg_id,
            "end_time_et": end_time_et,
            "business_date_et": selected_date_et.isoformat(),
        }

    try:
        update_time_record_segment(
            conn,
            int(organization_id),
            int(shift_sid),
            int(seg_id),
            ended_at=end_time_et,
            ended_at_provided=True,
        )
    except Exception as exc:  # noqa: BLE001 — surface validation to API
        return {"ok": False, "status": "segment_update_failed", "error": str(exc)}

    invalidate_approvals(
        cursor,
        organization_id,
        role_key=ROLE_FOLDER,
        session_ids=[perf_sid],
        reason="day_end_time_edit",
        actor_user_id=actor_user_id,
        actor_name=actor_name,
    )

    cursor.execute(
        f"""
        INSERT INTO {DAY_OVERRIDE_EVENTS_TABLE} (
          organization_id, role_key, business_date_et,
          employee_user_id, employee_name, action, end_time_et,
          target_session_id, target_segment_id,
          actor_user_id, actor_name, reason
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            int(organization_id),
            ROLE_FOLDER,
            selected_date_et,
            int(employee_user_id) if employee_user_id is not None else target_emp.get("user_id"),
            str(target_emp.get("employee") or employee_name),
            "SET_DAY_END_TIME",
            str(end_time_et)[:64],
            perf_sid,
            seg_id,
            actor_user_id,
            actor_name,
            (reason or None) and str(reason)[:255],
        ),
    )
    return {
        "ok": True,
        "employee": target_emp.get("employee"),
        "session_id": perf_sid,
        "segment_id": seg_id,
        "end_time_et": end_time_et,
        "business_date_et": selected_date_et.isoformat(),
        # End-time edit changes hours/fingerprint — session must be re-approved.
        "approval_reset": True,
        "approval_reset_reason": "day_end_time_edit",
    }


# ---------------------------------------------------------------------------
# Mutation-response helpers (fast path — no full bag rebuild)
# ---------------------------------------------------------------------------
# Live Management Performance rates use APPROVED non-excluded sessions only.
# Pending / Needs Approval / Disapproved remain visible in Review but contribute
# zero until approved. Exclude zeros contribution and marks EXCLUDED.
# An employee-day with any approved session or approved adjustment is
# dashboard_rankable. The badge can stay PARTIALLY_APPROVED. Pending-only
# days stay unranked.
# DASHBOARD_ELIGIBILITY (module top) = approved_non_excluded.


def apply_session_publication_patch(
    sessions: Sequence[Mapping[str, Any]],
    *,
    session_id: str | None = None,
    publication: Mapping[str, Any] | None = None,
    session_ids: Sequence[str] | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Return shallow-copied sessions with one/many publication stamps updated."""
    targets: set[str] = set()
    if session_id:
        targets.add(str(session_id).strip())
    for sid in session_ids or []:
        if sid:
            targets.add(str(sid).strip())
    pub = dict(publication or {})
    if status:
        pub["status"] = str(status).upper()
    st = str(pub.get("status") or status or "").upper()
    out: list[dict[str, Any]] = []
    for raw in sessions or []:
        sess = dict(raw)
        sid = str(sess.get("session_id") or "")
        if targets and sid in targets:
            sess["publication_status"] = st or sess.get("publication_status")
            prev = dict(sess.get("publication") or {})
            prev.update(pub)
            if st:
                prev["status"] = st
                prev["excluded"] = st == "EXCLUDED"
            sess["publication"] = prev
            sess["publication_status"] = prev.get("status") or st
        out.append(sess)
    return out


def approved_contribution_is_rankable(emp: Mapping[str, Any] | None) -> bool:
    """Approved sessions and approved adjustments publish immediately.

    The employee-day badge can stay PARTIALLY_APPROVED. Pending-only days
    stay unranked. Excluded days stay unranked.
    """
    if not emp:
        return False
    status = str(emp.get("day_publication_status") or emp.get("publication_status") or "").upper()
    if status == "EXCLUDED" or emp.get("excluded_from_metrics"):
        return False
    if status == "APPROVED":
        return True
    if emp.get("speed_only_adjustment") and emp.get("approved_lbs_per_hour") is not None:
        return True
    approved_sessions = int(emp.get("approved_session_count") or 0)
    approved_adjustments = int(emp.get("approved_adjustment_count") or 0)
    if approved_sessions <= 0 and approved_adjustments <= 0:
        return False
    orders = int(emp.get("orders_completed") or 0)
    try:
        hours = float(emp.get("performance_hours") or 0)
    except (TypeError, ValueError):
        hours = 0.0
    return orders > 0 or hours > 0


def compose_employee_day_from_sessions(
    *,
    employee_name: str,
    employee_user_id: int | None,
    sessions: Sequence[Mapping[str, Any]],
    average_weight_override: float | None = None,
    selected_date_et: date | str | None = None,
) -> dict[str, Any]:
    """Authoritative employee-day card from session facts + publication stamps.

    Does not touch bag attribution. Used after Approve/Exclude/Include/Unapprove/
    Edit Day average-weight so the UI can update without a full Performance rebuild.
    """
    from backend.rinse_performance_approvals import derive_employee_day_publication_status

    emp: dict[str, Any] = {
        "employee": employee_name,
        "user_id": employee_user_id,
        "sessions": [dict(s) for s in (sessions or [])],
        "selected_date_et": (
            selected_date_et.isoformat()
            if isinstance(selected_date_et, date)
            else (str(selected_date_et) if selected_date_et else None)
        ),
        "performance_unit": "employee_day",
        "metrics_basis": DASHBOARD_ELIGIBILITY,
    }
    recompute_employee_day_metrics(emp, average_weight_override=average_weight_override)
    day_pub = derive_employee_day_publication_status(emp["sessions"])
    emp["day_publication_status"] = day_pub["status"]
    emp["day_publication"] = day_pub
    emp["publication_status"] = day_pub["status"]
    # Rankable when any approved session contributes, even if siblings are pending.
    emp["dashboard_rankable"] = approved_contribution_is_rankable(emp)
    emp["eligibility_rule"] = DASHBOARD_ELIGIBILITY
    return emp


def load_override_for_employee(
    cursor,
    organization_id: int,
    *,
    business_date_et: date,
    employee_user_id: int | None,
    employee_name: str,
    role_key: str = ROLE_FOLDER,
) -> float | None:
    overrides = load_day_average_weight_overrides(
        cursor,
        organization_id,
        role_key=role_key,
        business_date_et=business_date_et,
    )
    try:
        key = employee_day_override_key(
            employee_user_id=employee_user_id,
            employee_name=employee_name,
        )
    except ValueError:
        return None
    return overrides.get(key)


def mutation_employee_day_payload(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    employee_name: str,
    employee_user_id: int | None,
    sessions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build employee_day + compact summary fields for mutation API responses."""
    ov = load_override_for_employee(
        cursor,
        organization_id,
        business_date_et=selected_date_et,
        employee_user_id=employee_user_id,
        employee_name=employee_name,
    )
    emp = compose_employee_day_from_sessions(
        employee_name=employee_name,
        employee_user_id=employee_user_id,
        sessions=sessions,
        average_weight_override=ov,
        selected_date_et=selected_date_et,
    )
    # Keep Rinse Hub derived publications in sync (cache only — same employee-day).
    try:
        sync_employee_day_publication(
            cursor,
            organization_id,
            emp,
            role_key=ROLE_FOLDER,
            business_date_et=selected_date_et,
        )
    except Exception:
        pass
    return {
        "employee_day": emp,
        "performance_unit": "employee_day",
        "eligibility_rule": DASHBOARD_ELIGIBILITY,
        "eligibility_note": (
            "Performance rates use APPROVED non-excluded sessions only. "
            "Pending sessions stay visible in Review but contribute zero until "
            "approved. Exclude removes a session from calculations. "
            "dashboard_rankable is true for any employee-day that already has an approved contribution."
        ),
    }


def _sessions_publication_snapshot(sessions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Compact session rows for Employee → Day → Sessions drilldown."""
    out: list[dict[str, Any]] = []
    for s in sessions or []:
        pub = str(
            s.get("publication_status")
            or (s.get("publication") or {}).get("status")
            or ""
        ).upper()
        out.append(
            {
                "session_id": s.get("session_id"),
                "session_code": s.get("session_code") or s.get("session_id"),
                "publication_status": pub,
                "orders_completed": int(s.get("orders_completed") or 0),
                "total_pre_lbs": float(s.get("total_pre_lbs") or 0),
                "performance_hours": (
                    float(s["performance_hours"])
                    if s.get("performance_hours") is not None
                    else None
                ),
                "lbs_per_hour": (
                    float(s["lbs_per_hour"]) if s.get("lbs_per_hour") is not None else None
                ),
            }
        )
    return out


_PUB_TABLES_READY = False


def _same_number(left: Any, right: Any, places: int = 4) -> bool:
    if left is None and right is None:
        return True
    if left is None or right is None:
        return False
    try:
        return round(float(left), places) == round(float(right), places)
    except (TypeError, ValueError):
        return False


def _publication_params_match(existing: Mapping[str, Any] | None, params: tuple) -> bool:
    """True when the cache row already stores this upsert."""
    if not isinstance(existing, Mapping):
        return False
    if "orders_completed" not in existing or "sessions_json" not in existing:
        return False
    (
        _org,
        _rk,
        _biz,
        uid,
        name,
        bags,
        lbs,
        hours,
        bags_hr,
        num,
        den,
        rate,
        inc,
        scount,
        status,
        rankable,
        sessions_json,
    ) = params[:17]
    return (
        int(existing.get("employee_user_id") or 0) == int(uid or 0)
        and str(existing.get("employee_name") or "") == str(name)
        and int(existing.get("orders_completed") or 0) == int(bags)
        and _same_number(existing.get("total_pre_lbs"), lbs)
        and _same_number(existing.get("performance_hours"), hours, 6)
        and _same_number(existing.get("bags_per_hour"), bags_hr)
        and _same_number(existing.get("published_numerator"), num)
        and _same_number(existing.get("published_denominator"), den, 6)
        and _same_number(existing.get("published_metric_value"), rate)
        and int(existing.get("included_session_count") or 0) == int(inc)
        and int(existing.get("session_count") or 0) == int(scount)
        and str(existing.get("day_publication_status") or "") == str(status)
        and int(existing.get("dashboard_rankable") or 0) == int(rankable or 0)
        and str(existing.get("sessions_json") or "") == str(sessions_json or "")
    )


def ensure_employee_day_publication_tables(cursor) -> None:
    """Derived employee-day publication cache for Rinse Hub weekly boards."""
    global _PUB_TABLES_READY
    if _PUB_TABLES_READY:
        return
    if not table_exists(cursor, DAY_PUBLICATIONS_TABLE):
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {DAY_PUBLICATIONS_TABLE} (
              id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              role_key VARCHAR(32) NOT NULL,
              business_date_et DATE NOT NULL,
              employee_user_id INT NOT NULL DEFAULT 0,
              employee_name VARCHAR(255) NOT NULL,
              orders_completed INT NOT NULL DEFAULT 0,
              total_pre_lbs DECIMAL(14,4) NOT NULL DEFAULT 0,
              performance_hours DECIMAL(14,6) NULL,
              bags_per_hour DECIMAL(14,4) NULL,
              published_numerator DECIMAL(14,4) NOT NULL DEFAULT 0,
              published_denominator DECIMAL(14,6) NOT NULL DEFAULT 0,
              published_metric_value DECIMAL(14,4) NULL,
              included_session_count INT NOT NULL DEFAULT 0,
              session_count INT NOT NULL DEFAULT 0,
              day_publication_status VARCHAR(32) NOT NULL DEFAULT 'NEEDS_APPROVAL',
              dashboard_rankable TINYINT(1) NOT NULL DEFAULT 0,
              sessions_json MEDIUMTEXT NULL,
              updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                ON UPDATE CURRENT_TIMESTAMP,
              UNIQUE KEY uq_emp_day_pub
                (organization_id, role_key, business_date_et, employee_user_id, employee_name),
              KEY idx_emp_day_pub_week
                (organization_id, role_key, business_date_et, dashboard_rankable),
              KEY idx_emp_day_pub_emp
                (organization_id, role_key, employee_user_id, business_date_et)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        return
    # Idempotent column ensure for older drafts of this table.
    for col, ddl in (
        ("bags_per_hour", "ADD COLUMN bags_per_hour DECIMAL(14,4) NULL"),
        ("sessions_json", "ADD COLUMN sessions_json MEDIUMTEXT NULL"),
    ):
        try:
            cursor.execute(f"ALTER TABLE {DAY_PUBLICATIONS_TABLE} {ddl}")
        except Exception:
            pass
    _PUB_TABLES_READY = True


def sync_employee_day_publication(
    cursor,
    organization_id: int,
    emp: Mapping[str, Any],
    *,
    role_key: str = ROLE_FOLDER,
    business_date_et: date | None = None,
    existing_row: Mapping[str, Any] | None = None,
) -> bool:
    """Upsert/clear derived publication row from an authoritative employee-day.

    Source of truth remains compose/recompute — this table is a Rinse-safe cache.
    - EXCLUDED days are deleted (not Published, not By-Employee active).
    - PARTIALLY_APPROVED days with an approved session or adjustment are stored
      with dashboard_rankable=1. Stored pounds and hours are that approved subset.
    - Pending-only days are stored with dashboard_rankable=0.
    - Fully APPROVED days store the complete approved-day totals.
    """
    import json

    ensure_employee_day_publication_tables(cursor)
    name = str(emp.get("employee") or "").strip()
    if not name:
        return
    biz = business_date_et
    if biz is None:
        raw = emp.get("selected_date_et")
        if isinstance(raw, date):
            biz = raw
        elif raw:
            biz = date.fromisoformat(str(raw)[:10])
    if biz is None:
        return
    uid = emp.get("user_id")
    try:
        uid_i = int(uid) if uid is not None and uid != "" else 0
    except (TypeError, ValueError):
        uid_i = 0

    day_status = str(
        emp.get("day_publication_status") or emp.get("publication_status") or ""
    ).upper()
    if day_status == "EXCLUDED":
        cursor.execute(
            f"""
            DELETE FROM {DAY_PUBLICATIONS_TABLE}
            WHERE organization_id=%s AND role_key=%s AND business_date_et=%s
              AND employee_user_id=%s AND employee_name=%s
            """,
            (int(organization_id), str(role_key).upper(), biz, uid_i, name),
        )
        return

    rankable = approved_contribution_is_rankable(emp) or day_status == "APPROVED"
    lbs = float(emp.get("total_pre_lbs") or 0)
    hours = emp.get("performance_hours")
    hours_f = float(hours) if hours is not None else 0.0
    bags = int(emp.get("orders_completed") or 0)
    rate = emp.get("lbs_per_hour")
    bags_hr = emp.get("bags_per_hour")
    published_numerator = lbs
    published_denominator = hours_f
    if emp.get("speed_only_adjustment") and emp.get("approved_lbs_per_hour") is not None:
        # Rank the supervisor speed by the recorded hours. Do not add a second
        # set of bags or hours on top of the sessions.
        recorded_hours = emp.get("recorded_performance_hours")
        if recorded_hours is None:
            recorded_hours = emp.get("all_visible_performance_hours")
        try:
            recorded_hours_f = float(recorded_hours) if recorded_hours is not None else 0.0
        except (TypeError, ValueError):
            recorded_hours_f = 0.0
        recorded_lbs = emp.get("recorded_total_pre_lbs")
        if recorded_lbs is None:
            recorded_lbs = emp.get("all_visible_total_pre_lbs")
        recorded_bags = emp.get("recorded_orders_completed")
        if recorded_bags is None:
            recorded_bags = emp.get("all_visible_orders_completed")
        try:
            rate = float(emp.get("approved_lbs_per_hour"))
        except (TypeError, ValueError):
            rate = None
        if recorded_hours_f > 0 and rate is not None:
            published_numerator = round(rate * recorded_hours_f, 4)
            published_denominator = recorded_hours_f
            hours_f = recorded_hours_f
            hours = recorded_hours_f
        try:
            lbs = float(recorded_lbs or 0)
        except (TypeError, ValueError):
            lbs = 0.0
        try:
            bags = int(recorded_bags or 0)
        except (TypeError, ValueError):
            bags = 0
    sessions_json = json.dumps(_sessions_publication_snapshot(emp.get("sessions") or []))
    upsert_params = (
        int(organization_id),
        str(role_key).upper(),
        biz,
        uid_i,
        name,
        bags,
        lbs,
        hours_f if hours is not None else None,
        float(bags_hr) if bags_hr is not None else None,
        published_numerator,
        published_denominator,
        float(rate) if rate is not None else None,
        int(emp.get("included_session_count") or emp.get("approved_session_count") or 0),
        int(emp.get("session_count") or len(emp.get("sessions") or [])),
        day_status or ("APPROVED" if rankable else "NEEDS_APPROVAL"),
        1 if rankable else 0,
        sessions_json,
    )
    if _publication_params_match(existing_row, upsert_params):
        return False

    # Published boards include any employee-day with an approved contribution.
    # Pending siblings stay out of the stored totals (recompute uses approved only).
    cursor.execute(
        f"""
        INSERT INTO {DAY_PUBLICATIONS_TABLE} (
          organization_id, role_key, business_date_et, employee_user_id, employee_name,
          orders_completed, total_pre_lbs, performance_hours, bags_per_hour,
          published_numerator, published_denominator, published_metric_value,
          included_session_count, session_count, day_publication_status,
          dashboard_rankable, sessions_json
        ) VALUES (
          %s,%s,%s,%s,%s,
          %s,%s,%s,%s,
          %s,%s,%s,
          %s,%s,%s,
          %s,%s
        )
        ON DUPLICATE KEY UPDATE
          orders_completed=VALUES(orders_completed),
          total_pre_lbs=VALUES(total_pre_lbs),
          performance_hours=VALUES(performance_hours),
          bags_per_hour=VALUES(bags_per_hour),
          published_numerator=VALUES(published_numerator),
          published_denominator=VALUES(published_denominator),
          published_metric_value=VALUES(published_metric_value),
          included_session_count=VALUES(included_session_count),
          session_count=VALUES(session_count),
          day_publication_status=VALUES(day_publication_status),
          dashboard_rankable=VALUES(dashboard_rankable),
          sessions_json=VALUES(sessions_json),
          employee_name=VALUES(employee_name)
        """,
        upsert_params,
    )
    return True


def sync_day_payload_publications(
    cursor,
    organization_id: int,
    day_payload: Mapping[str, Any],
    *,
    role_key: str = ROLE_FOLDER,
    business_date_et: date | None = None,
) -> None:
    """Sync every employee-day on a Management day payload to the publication cache.

    Also deletes orphan publication keys for that business date so identity moves
    (user_id/name) cannot leave stale rows beside the new key.
    """
    raw = business_date_et or day_payload.get("selected_date_et")
    biz: date | None
    if isinstance(raw, date):
        biz = raw
    elif raw:
        try:
            biz = date.fromisoformat(str(raw)[:10])
        except ValueError:
            biz = None
    else:
        biz = None
    if biz is None:
        return

    ensure_employee_day_publication_tables(cursor)
    # One read for the day. Unchanged employee-days are not rewritten.
    cursor.execute(
        f"""
        SELECT employee_user_id, employee_name, orders_completed, total_pre_lbs,
               performance_hours, bags_per_hour, published_numerator,
               published_denominator, published_metric_value,
               included_session_count, session_count, day_publication_status,
               dashboard_rankable, sessions_json
        FROM {DAY_PUBLICATIONS_TABLE}
        WHERE organization_id=%s AND role_key=%s AND business_date_et=%s
        """,
        (int(organization_id), str(role_key).upper(), biz),
    )
    existing_rows = [row for row in (cursor.fetchall() or []) if isinstance(row, Mapping)]
    cache_complete = all(
        "orders_completed" in row and "sessions_json" in row for row in existing_rows
    )
    existing_by_key: dict[tuple[int, str], Mapping[str, Any]] = {}
    for row in existing_rows:
        try:
            uid_i = int(row.get("employee_user_id") or 0)
        except (TypeError, ValueError):
            uid_i = 0
        existing_by_key[(uid_i, str(row.get("employee_name") or "").strip())] = row

    kept: set[tuple[int, str]] = set()
    for emp in list(day_payload.get("employees") or []) + list(
        day_payload.get("excluded_employees") or []
    ):
        name = str(emp.get("employee") or "").strip()
        if not name:
            continue
        try:
            uid_i = int(emp.get("user_id")) if emp.get("user_id") not in (None, "") else 0
        except (TypeError, ValueError):
            uid_i = 0
        key = (uid_i, name)
        if key in kept:
            continue
        kept.add(key)
        status = str(
            emp.get("day_publication_status") or emp.get("publication_status") or ""
        ).upper()
        if cache_complete and status == "EXCLUDED" and key not in existing_by_key:
            continue
        sync_employee_day_publication(
            cursor,
            organization_id,
            emp,
            role_key=role_key,
            business_date_et=biz,
            existing_row=existing_by_key.get(key) if cache_complete else None,
        )

    # Purge orphans for this date (old identity keys must not linger).
    for row in existing_rows:
        try:
            uid_i = int(row.get("employee_user_id") or 0)
        except (TypeError, ValueError):
            uid_i = 0
        name = str(row.get("employee_name") or "").strip()
        if (uid_i, name) in kept:
            continue
        cursor.execute(
            f"""
            DELETE FROM {DAY_PUBLICATIONS_TABLE}
            WHERE organization_id=%s AND role_key=%s AND business_date_et=%s
              AND employee_user_id=%s AND employee_name=%s
            """,
            (int(organization_id), str(role_key).upper(), biz, uid_i, name),
        )


def _week_dates(week_start: date) -> list[date]:
    from backend.rinse_performance_approvals import et_week_bounds

    start, end = et_week_bounds(week_start)
    out: list[date] = []
    cur = start
    while cur <= end:
        out.append(cur)
        cur = date.fromordinal(cur.toordinal() + 1)
    return out


def list_business_dates_needing_publication_ensure(
    cursor,
    organization_id: int,
    *,
    role_key: str,
    week_start: date | None = None,
    date_start: date | None = None,
    date_end: date | None = None,
) -> list[date]:
    """Dates in range whose publication cache is missing or stale vs approvals.

    Prefer ``date_start``/``date_end``. Legacy ``week_start`` expands to Mon–Sun.

    A date needs ensure when any active session approval exists and either:
    - no publication rows exist for that date, or
    - max(approval.updated_at/approved_at) is newer than max(publication.updated_at).
    """
    from backend.rinse_performance_approvals import APPROVALS_TABLE, et_week_bounds

    ensure_employee_day_publication_tables(cursor)
    if date_start is not None and date_end is not None:
        start, end = date_start, date_end
    elif week_start is not None:
        start, end = et_week_bounds(week_start)
    else:
        return []
    if end < start:
        return []
    rk = str(role_key).upper()
    oid = int(organization_id)

    cursor.execute(
        f"""
        SELECT business_date_et AS d,
               MAX(COALESCE(updated_at, approved_at, created_at)) AS max_touch
        FROM {APPROVALS_TABLE}
        WHERE organization_id=%s
          AND role_key=%s
          AND invalidated_at IS NULL
          AND excluded_at IS NULL
          AND business_date_et >= %s
          AND business_date_et <= %s
        GROUP BY business_date_et
        """,
        (oid, rk, start, end),
    )
    approval_dates: dict[date, Any] = {}
    for row in cursor.fetchall() or []:
        d = row.get("d")
        if hasattr(d, "isoformat"):
            approval_dates[d] = row.get("max_touch")
        elif d:
            try:
                approval_dates[date.fromisoformat(str(d)[:10])] = row.get("max_touch")
            except ValueError:
                pass

    if not approval_dates:
        return []

    cursor.execute(
        f"""
        SELECT business_date_et AS d, MAX(updated_at) AS max_touch
        FROM {DAY_PUBLICATIONS_TABLE}
        WHERE organization_id=%s
          AND role_key=%s
          AND business_date_et >= %s
          AND business_date_et <= %s
        GROUP BY business_date_et
        """,
        (oid, rk, start, end),
    )
    pub_dates: dict[date, Any] = {}
    for row in cursor.fetchall() or []:
        d = row.get("d")
        if hasattr(d, "isoformat"):
            pub_dates[d] = row.get("max_touch")
        elif d:
            try:
                pub_dates[date.fromisoformat(str(d)[:10])] = row.get("max_touch")
            except ValueError:
                pass

    need: list[date] = []
    for d, approval_touch in sorted(approval_dates.items()):
        pub_touch = pub_dates.get(d)
        if pub_touch is None:
            need.append(d)
            continue
        if approval_touch is None:
            continue
        # Stale when approvals moved after last publication write.
        try:
            if approval_touch > pub_touch:
                need.append(d)
        except TypeError:
            need.append(d)
    return need


def ensure_employee_day_publications_for_range(
    cursor,
    organization_id: int,
    *,
    role_key: str = ROLE_FOLDER,
    date_start: date,
    date_end: date,
) -> dict[str, Any]:
    """Read-through backfill for an arbitrary bounded ET date range.

    Only stale/missing dates rebuild (set-based detection, sequential rebuild).
    Idempotent: warm ranges with up-to-date pubs skip day builds.
    """
    from backend.management_wf_folder_performance import build_day_folder_performance
    from backend.rinse_performance_folder_publisher import (
        attach_publication_status_to_day,
        partition_employees_by_exclusion,
    )

    t0 = datetime.utcnow()
    rk = str(role_key).upper()
    start, end = date_start, date_end
    if end < start:
        raise ValueError("date_end_before_date_start")
    ensure_employee_day_publication_tables(cursor)

    dates = list_business_dates_needing_publication_ensure(
        cursor,
        organization_id,
        role_key=rk,
        date_start=start,
        date_end=end,
    )
    synced: list[str] = []
    for day_et in dates:
        day = build_day_folder_performance(
            cursor,
            int(organization_id),
            selected_date_et=day_et,
            attach_customers=False,
        )
        attach_publication_status_to_day(cursor, int(organization_id), day)
        partition_employees_by_exclusion(day)
        sync_day_payload_publications(
            cursor,
            int(organization_id),
            day,
            role_key=rk,
            business_date_et=day_et,
        )
        synced.append(day_et.isoformat())

    checked = (end - start).days + 1
    wall_ms = round((datetime.utcnow() - t0).total_seconds() * 1000, 2)
    return {
        "ok": True,
        "date_start": start.isoformat(),
        "date_end": end.isoformat(),
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "dates_checked": checked,
        "dates_synced": synced,
        "synced_count": len(synced),
        "wall_ms": wall_ms,
        "strategy": "read_through_stale_or_missing_vs_approvals",
    }


def ensure_employee_day_publications_for_week(
    cursor,
    organization_id: int,
    *,
    role_key: str = ROLE_FOLDER,
    week_start: date | None = None,
) -> dict[str, Any]:
    """Read-through backfill for a calendar Mon–Sun week (legacy wrapper)."""
    from backend.rinse_performance_approvals import current_et_week_start, et_week_bounds

    ws = week_start or current_et_week_start()
    start, end = et_week_bounds(ws)
    return ensure_employee_day_publications_for_range(
        cursor,
        organization_id,
        role_key=role_key,
        date_start=start,
        date_end=end,
    )
