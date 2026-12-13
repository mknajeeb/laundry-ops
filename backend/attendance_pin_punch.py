"""
Stateless attendance kiosk: org slug + 4-digit PIN → clock in/out on shift_sessions.
No auth_sessions; does not return Bearer tokens.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Optional

from flask import Request, request

from backend.db import get_db
from backend.hr_compliance import clock_in_blocked_by_expired_documents
from backend.payroll_identity import eastern_now_naive, payroll_profiles_active
from backend.ta_helpers import as_bool, hash_password, table_exists, table_has_column, verify_password

logger = logging.getLogger(__name__)

INVALID_PIN_MESSAGE = "Invalid PIN. Please try again."
KIOSK_DISABLED_MESSAGE = "Attendance kiosk is not enabled for this company."
COMPLIANCE_BLOCK_MESSAGE = "Clock-in not allowed. Please contact manager."
OPEN_BREAK_MESSAGE = "Please end your break before clocking out."

PIN_LEN_KIOSK = 4
RATE_LIMIT_WINDOW_MINUTES = 15
RATE_LIMIT_MAX_FAILURES = 10
# A second Washpro submission this soon repeats the punch that just committed.
# The keypad stays locked through the success message, so a deliberate next
# punch starts after this window and still clocks the other direction.
WASHPRO_REPEAT_WINDOW_SECONDS = 1
PIN_AUDIT_ACTION_MAX = 32
PIN_AUDIT_ACTION_REJECTED = "pin_audit_name_rejected"

# auth_pin_attempts.action is VARCHAR(32). These labels are the stored form of
# names that do not fit. Existing rows are left unchanged.
PIN_AUDIT_ACTION_ALIASES = {
    "lost_found_reconciliation_hub_fail": "lost_found_recon_hub_fail",
    "pin_role_switch_module_denied_mutate": "pin_role_switch_denied_mutate",
}

ADMIN_ROLE_CODES = frozenset({"ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"})


def get_request_ip(req: Optional[Request] = None) -> str:
    r = req or request
    xff = (r.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    if xff:
        return xff[:64]
    return (r.remote_addr or "unknown")[:64]


def ensure_auth_pin_attempts_table(conn) -> bool:
    c = conn.cursor()
    if table_exists(c, "auth_pin_attempts"):
        return True
    try:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_pin_attempts (
              id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              ip_address VARCHAR(64) NULL,
              user_id INT NULL,
              success TINYINT(1) NOT NULL DEFAULT 0,
              action VARCHAR(32) NULL,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              KEY idx_pin_attempts_org_ip_created (organization_id, ip_address, created_at),
              KEY idx_pin_attempts_org_created (organization_id, created_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        conn.commit()
        return True
    except Exception:
        logger.exception("ensure_auth_pin_attempts_table failed")
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def canonical_pin_audit_action(action: Optional[str]) -> Optional[str]:
    """Return an action name that fits auth_pin_attempts.action.

    Unknown names that are still too long are not inserted as given. The attempt
    is recorded under PIN_AUDIT_ACTION_REJECTED and the original name is logged.
    """
    if action is None:
        return None
    name = str(action).strip()
    if not name:
        return None
    name = PIN_AUDIT_ACTION_ALIASES.get(name, name)
    if len(name) <= PIN_AUDIT_ACTION_MAX:
        return name
    logger.error(
        "pin audit action rejected; length %s exceeds %s: %s",
        len(name),
        PIN_AUDIT_ACTION_MAX,
        name[:80],
    )
    return PIN_AUDIT_ACTION_REJECTED


def record_pin_attempt(
    conn,
    organization_id: int,
    ip_address: str,
    success: bool,
    user_id: Optional[int] = None,
    action: Optional[str] = None,
) -> bool:
    """Insert one audit row. Database failures are logged and do not propagate."""
    stored_action = canonical_pin_audit_action(action)
    try:
        if not ensure_auth_pin_attempts_table(conn):
            logger.error(
                "pin audit table unavailable org=%s user=%s action=%s success=%s",
                organization_id,
                user_id,
                stored_action,
                bool(success),
            )
            return False
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO auth_pin_attempts (organization_id, ip_address, user_id, success, action)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                int(organization_id),
                ip_address[:64] if ip_address else None,
                user_id,
                1 if success else 0,
                stored_action,
            ),
        )
        return True
    except Exception:
        logger.exception(
            "pin audit insert failed org=%s user=%s action=%s success=%s",
            organization_id,
            user_id,
            stored_action,
            bool(success),
        )
        return False


def commit_pin_audit(conn) -> bool:
    """Commit an audit write. A commit failure must not change the auth response."""
    try:
        conn.commit()
        return True
    except Exception:
        logger.exception("pin audit commit failed")
        try:
            conn.rollback()
        except Exception:
            logger.exception("pin audit rollback after commit failure failed")
        return False


def recent_successful_punch_action(conn, user_id: int, *, within_seconds: int) -> Optional[str]:
    """Latest successful clock in/out for this employee inside the repeat window.

    The bound uses the database clock that wrote created_at. This is a short
    duplicate-submission interval, not a business-day comparison.
    """
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT action FROM auth_pin_attempts
        WHERE user_id=%s AND success=1 AND action IN ('CLOCK_IN', 'CLOCK_OUT')
          AND created_at >= (NOW() - INTERVAL %s SECOND)
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(user_id), int(within_seconds)),
    )
    row = c.fetchone()
    action = str((row or {}).get("action") or "").upper()
    return action or None


def latest_completed_shift(conn, user_id: int) -> Optional[dict]:
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT * FROM shift_sessions
        WHERE user_id=%s AND status='completed'
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(user_id),),
    )
    return c.fetchone()


def is_rate_limited(conn, organization_id: int, ip_address: str) -> bool:
    if not ensure_auth_pin_attempts_table(conn):
        return False
    since = datetime.utcnow() - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)
    c = conn.cursor()
    c.execute(
        """
        SELECT COUNT(*) FROM auth_pin_attempts
        WHERE organization_id = %s
          AND (ip_address = %s OR (%s IS NULL AND ip_address IS NULL))
          AND success = 0
          AND created_at >= %s
        """,
        (int(organization_id), ip_address, ip_address, since),
    )
    row = c.fetchone()
    n = int(row[0]) if row else 0
    return n >= RATE_LIMIT_MAX_FAILURES


def _employee_display_name(row: dict) -> str:
    first = (row.get("first_name") or "").strip()
    last = (row.get("last_name") or "").strip()
    if first or last:
        return f"{first} {last}".strip()
    return (row.get("display_name") or row.get("username") or "Employee").strip()


def _employee_first_name(row: dict) -> str:
    first = (row.get("first_name") or "").strip()
    if first:
        return first
    full = _employee_display_name(row)
    return full.split()[0] if full else "there"


def _format_clock_time_est(dt) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
            if getattr(dt, "tzinfo", None):
                dt = dt.replace(tzinfo=None)
        except Exception:
            return str(dt)
    try:
        return dt.strftime("%-I:%M %p")
    except ValueError:
        h = dt.hour % 12 or 12
        ampm = "AM" if dt.hour < 12 else "PM"
        return f"{h}:{dt.minute:02d} {ampm}"


def fetch_organization_by_slug(conn, org_slug: str) -> Optional[dict]:
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "organizations"):
        return None
    c.execute(
        """
        SELECT id, slug, display_name, active
        FROM organizations
        WHERE LOWER(slug) = %s AND active = 1
        LIMIT 1
        """,
        (org_slug,),
    )
    return c.fetchone()


def list_organizations_for_attendance(conn) -> list[dict]:
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "organizations"):
        return []
    if table_has_column(c, "organizations", "logo_url"):
        c.execute(
            """
            SELECT id, slug, display_name, logo_url
            FROM organizations
            WHERE active = 1
            ORDER BY display_name ASC, slug ASC
            """
        )
    else:
        c.execute(
            """
            SELECT id, slug, display_name
            FROM organizations
            WHERE active = 1
            ORDER BY display_name ASC, slug ASC
            """
        )
    return c.fetchall() or []


def shared_device_attendance_enabled(conn, organization_id: int) -> bool:
    from backend.ta_routes import load_clock_payroll_ui

    ui = load_clock_payroll_ui(conn, int(organization_id))
    return as_bool((ui.get("clock") or {}).get("shared_device_attendance"), False)


def _pin_last4(pin: str) -> str:
    p = str(pin or "").strip()
    return p[-4:] if len(p) >= 4 else p


def resolve_user_by_attendance_pin(
    conn, organization_id: int, pin: str, fetch_roles_fn, *, allow_admin: bool = False
) -> Optional[dict]:
    """Return matched user row dict or None.

    The default lookup hides admin roles. Attendance punch, break, and role
    switch pass allow_admin so a saved PIN identifies its owner. That match
    does not change the person's roles or permissions.
    """
    c = conn.cursor(dictionary=True)
    has_last4 = table_has_column(c, "payroll_profiles", "attendance_pin_last4")
    last4 = _pin_last4(pin)
    if has_last4 and len(last4) == 4:
        c.execute(
            """
            SELECT u.id, u.username, u.display_name, u.active, u.organization_id,
                   pp.attendance_pin_hash, pp.first_name, pp.last_name,
                   pp.termination_date, pp.attendance_pin_last4
            FROM payroll_profiles pp
            INNER JOIN users u ON u.id = pp.user_id
            WHERE u.organization_id = %s
              AND u.active = 1
              AND pp.attendance_pin_hash IS NOT NULL
              AND pp.attendance_pin_last4 = %s
            """,
            (int(organization_id), last4),
        )
        rows = c.fetchall() or []
    else:
        c.execute(
            """
            SELECT u.id, u.username, u.display_name, u.active, u.organization_id,
                   pp.attendance_pin_hash, pp.first_name, pp.last_name,
                   pp.termination_date
            FROM payroll_profiles pp
            INNER JOIN users u ON u.id = pp.user_id
            WHERE u.organization_id = %s
              AND u.active = 1
              AND pp.attendance_pin_hash IS NOT NULL
            """,
            (int(organization_id),),
        )
        rows = c.fetchall() or []

    matched = None
    for row in rows:
        h = row.get("attendance_pin_hash")
        if not h or not verify_password(str(h), pin):
            continue
        if has_last4 and not row.get("attendance_pin_last4"):
            try:
                uc = conn.cursor()
                uc.execute(
                    "UPDATE payroll_profiles SET attendance_pin_last4=%s WHERE user_id=%s",
                    (last4, row["id"]),
                )
            except Exception:
                logger.debug("backfill attendance_pin_last4 failed user=%s", row["id"])
        if row.get("termination_date"):
            continue
        if matched is not None:
            logger.warning(
                "duplicate attendance PIN match org=%s users=%s,%s",
                organization_id,
                matched["id"],
                row["id"],
            )
            return None
        matched = row

    if not matched:
        return None

    roles = fetch_roles_fn(c, matched["id"])
    rs = {str(r).upper() for r in roles}
    if rs & ADMIN_ROLE_CODES and not allow_admin:
        return None
    matched["_roles"] = roles
    return matched


def _active_shift(conn, user_id: int) -> Optional[dict]:
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT * FROM shift_sessions
        WHERE user_id=%s AND status='active'
        ORDER BY id DESC LIMIT 1
        """,
        (int(user_id),),
    )
    return c.fetchone()


def kiosk_clock_in(
    conn,
    user_id: int,
    organization_id: int,
    matched_user: Optional[dict] = None,
    *,
    category_id: Optional[int] = None,
    role_id: Optional[int] = None,
) -> tuple[Optional[dict], Optional[str], int]:
    """Returns (session_row, error_message, http_status)."""
    from backend.category_role_tracking_settings import is_category_role_tracking_enabled
    from backend.ta_routes import (
        get_or_create_payroll_cycle,
        table_has_column,
        write_audit,
        _tenant_fallback_geofence_id,
    )

    tracking_enabled = is_category_role_tracking_enabled(conn, organization_id)
    if tracking_enabled and (not category_id or not role_id):
        return None, "category_id and role_id are required to check in", 400

    if matched_user:
        if matched_user.get("termination_date"):
            return None, INVALID_PIN_MESSAGE, 401
        if not matched_user.get("active"):
            return None, INVALID_PIN_MESSAGE, 401
    else:
        c0 = conn.cursor(dictionary=True)
        c0.execute(
            "SELECT active FROM users WHERE id=%s AND organization_id=%s LIMIT 1",
            (user_id, organization_id),
        )
        ur = c0.fetchone()
        if not ur or not as_bool(ur.get("active"), False):
            return None, INVALID_PIN_MESSAGE, 401

    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT id FROM shift_sessions WHERE user_id=%s AND status='active'",
        (user_id,),
    )
    if c.fetchone():
        return None, "Already clocked in", 400

    if clock_in_blocked_by_expired_documents(conn, user_id, organization_id):
        return None, COMPLIANCE_BLOCK_MESSAGE, 403

    geofence_id_for_session = _tenant_fallback_geofence_id(conn, organization_id)
    if not geofence_id_for_session:
        logger.error("pin punch clock-in: no geofence org=%s", organization_id)
        return None, KIOSK_DISABLED_MESSAGE, 503

    c.execute(
        """
        SELECT employment_category_id FROM user_employment_categories
        WHERE user_id=%s AND effective_from <= CURDATE()
          AND (effective_to IS NULL OR effective_to >= CURDATE())
        ORDER BY effective_from DESC LIMIT 1
        """,
        (user_id,),
    )
    row = c.fetchone()
    employment_category_id = row["employment_category_id"] if row else None

    now = eastern_now_naive()
    pc_id = get_or_create_payroll_cycle(conn, now, organization_id)

    chk = conn.cursor()
    has_plb = table_has_column(chk, "shift_sessions", "personal_laundry_bags")
    plb_val = 0 if has_plb else None

    c2 = conn.cursor()
    if has_plb:
        c2.execute(
            """
            INSERT INTO shift_sessions (
              user_id, organization_id, payroll_cycle_id, geofence_id, employment_category_id,
              clock_in_at, clock_in_lat, clock_in_lng, status, personal_laundry_bags
            ) VALUES (%s,%s,%s,%s,%s,%s,NULL,NULL,'active',%s)
            """,
            (
                user_id,
                organization_id,
                pc_id,
                geofence_id_for_session,
                employment_category_id,
                now,
                plb_val,
            ),
        )
    else:
        c2.execute(
            """
            INSERT INTO shift_sessions (
              user_id, organization_id, payroll_cycle_id, geofence_id, employment_category_id,
              clock_in_at, clock_in_lat, clock_in_lng, status
            ) VALUES (%s,%s,%s,%s,%s,%s,NULL,NULL,'active')
            """,
            (
                user_id,
                organization_id,
                pc_id,
                geofence_id_for_session,
                employment_category_id,
                now,
            ),
        )
    sid = c2.lastrowid
    if tracking_enabled and category_id and role_id:
        try:
            from backend.shift_job_tracking import init_session_job_tracking

            init_session_job_tracking(
                conn,
                sid,
                organization_id,
                user_id,
                now,
                category_id=int(category_id),
                role_id=int(role_id),
            )
        except ValueError as e:
            conn.rollback()
            return None, str(e), 400
    write_audit(
        conn,
        user_id,
        "shift_session",
        sid,
        "pin_clock_in",
        new={
            "clock_in_at": now.isoformat(),
            "geofence_id": geofence_id_for_session,
            **(
                {"category_id": int(category_id), "role_id": int(role_id)}
                if tracking_enabled and category_id and role_id
                else {}
            ),
        },
        organization_id=organization_id,
    )
    from backend.ta_routes import fetch_session

    return fetch_session(conn, sid), None, 201


def kiosk_clock_out(conn, user_id: int, organization_id: int) -> tuple[Optional[dict], Optional[str], int]:
    from backend.ta_routes import (
        fetch_session,
        get_open_break,
        sum_break_seconds,
        write_audit,
        _parse_mysql_dt,
    )

    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT * FROM shift_sessions
        WHERE user_id=%s AND status='active' ORDER BY id DESC LIMIT 1
        """,
        (user_id,),
    )
    sess = c.fetchone()
    if not sess:
        return None, "No active session", 400

    now = eastern_now_naive()
    if get_open_break(conn, sess["id"]):
        from backend.company_origins import WASHPRO_ORG_ID

        if int(organization_id) == int(WASHPRO_ORG_ID):
            return None, OPEN_BREAK_MESSAGE, 403
        from backend.shift_break_ops import close_open_break_at

        # VeeWash clock-out still closes an open break, then finishes the shift.
        close_open_break_at(conn, int(sess["id"]), now=now)

    br = sum_break_seconds(conn, sess["id"])
    clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
    if not clock_in:
        return None, "Invalid session", 500
    from backend.payroll_et_elapsed import et_wall_elapsed_seconds

    elapsed = et_wall_elapsed_seconds(clock_in, now)
    net = elapsed - br

    from backend.category_role_tracking_settings import is_category_role_tracking_enabled

    tracking_enabled = is_category_role_tracking_enabled(conn, organization_id)
    if tracking_enabled:
        from backend.shift_job_tracking import get_open_job_segment, on_manual_clock_out

        had_open_segment = get_open_job_segment(conn, sess["id"]) is not None
        on_manual_clock_out(conn, sess["id"])
    else:
        had_open_segment = True
    if tracking_enabled and not had_open_segment:
        write_audit(
            conn,
            user_id,
            "shift_session",
            sess["id"],
            "checkout_without_task_segment",
            old={"session_id": sess["id"]},
            new={"warning": "No active task segment at checkout"},
            remarks="Category & Role Tracking enabled but no open task segment at checkout",
            organization_id=organization_id,
        )

    c2 = conn.cursor()
    c2.execute(
        """
        UPDATE shift_sessions
        SET clock_out_at=%s, clock_out_lat=NULL, clock_out_lng=NULL,
            status='completed', total_break_seconds=%s, net_work_seconds=%s
        WHERE id=%s
        """,
        (now, br, net, sess["id"]),
    )
    write_audit(
        conn,
        user_id,
        "shift_session",
        sess["id"],
        "pin_clock_out",
        old={"session_id": sess["id"]},
        new={"clock_out_at": now.isoformat(), "net_work_seconds": net},
        organization_id=organization_id,
    )
    return fetch_session(conn, sess["id"]), None, 200


def build_success_payload(
    user_row: dict, action: str, session_row: dict
) -> dict[str, Any]:
    name = _employee_display_name(user_row)
    first = _employee_first_name(user_row)
    now = eastern_now_naive()
    if action == "CLOCK_IN":
        clocked_at = session_row.get("clock_in_at") or now
        message = f"You are clocked in. Have a great shift, {first}."
    else:
        clocked_at = session_row.get("clock_out_at") or now
        t = _format_clock_time_est(clocked_at)
        message = f"You are clocked out. Shift ended at {t}."
    return {
        "ok": True,
        "employee_name": name,
        "employee_first_name": first,
        "action": action,
        "clocked_at": clocked_at.isoformat() if hasattr(clocked_at, "isoformat") else str(clocked_at),
        "message": message,
        "session_id": session_row.get("id"),
    }


def perform_pin_punch(
    conn,
    organization_slug: str,
    pin: str,
    fetch_roles_fn,
    ip_address: str,
    *,
    category_id: Optional[int] = None,
    role_id: Optional[int] = None,
    customer_id: Optional[int] = None,
    requested_organization_id=None,
    confirm_clock_out: bool = False,
) -> tuple[dict, int]:
    """
    Main entry. Returns (json_body, http_status).
    Never includes token or employee name on failure.
    """
    org_slug = (organization_slug or "").strip().lower()
    pin_clean = str(pin or "").strip()

    if not org_slug or not pin_clean:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 400
    if not pin_clean.isdigit() or len(pin_clean) != PIN_LEN_KIOSK:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 400

    if not payroll_profiles_active(conn):
        return {"ok": False, "error": KIOSK_DISABLED_MESSAGE}, 503

    org = fetch_organization_by_slug(conn, org_slug)
    if not org:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 401

    org_id = int(org["id"])
    from backend.company_origins import cross_organization_request

    if cross_organization_request(org_id, requested_organization_id):
        return {"ok": False, "error": "This account is not authorized for this company."}, 403

    if not shared_device_attendance_enabled(conn, org_id):
        return {"ok": False, "error": KIOSK_DISABLED_MESSAGE}, 503

    if is_rate_limited(conn, org_id, ip_address):
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 429

    # A saved PIN authenticates the employee who owns it. An admin role does not
    # turn a correct PIN into "Invalid PIN", and it does not add permissions.
    matched = resolve_user_by_attendance_pin(
        conn, org_id, pin_clean, fetch_roles_fn, allow_admin=True
    )
    if not matched:
        record_pin_attempt(conn, org_id, ip_address, success=False, action="pin_punch_fail")
        commit_pin_audit(conn)
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 401

    user_id = int(matched["id"])
    if matched.get("organization_id") not in (None, "") and cross_organization_request(
        matched.get("organization_id"), org_id
    ):
        return {"ok": False, "error": "This account is not authorized for this company."}, 403

    from backend.company_origins import WASHPRO_ORG_ID

    washpro_kiosk = int(org_id) == int(WASHPRO_ORG_ID)
    if washpro_kiosk:
        # Serialize this employee's punch so two submissions cannot insert
        # two active shifts or reverse a shift that just completed.
        lock = conn.cursor()
        lock.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,))
        lock.fetchall()
    active = _active_shift(conn, user_id)
    if washpro_kiosk:
        recent = recent_successful_punch_action(
            conn, user_id, within_seconds=WASHPRO_REPEAT_WINDOW_SECONDS
        )
        if recent == "CLOCK_IN" and active:
            conn.commit()
            return build_success_payload(matched, "CLOCK_IN", active), 200
        if recent == "CLOCK_OUT" and not active:
            last = latest_completed_shift(conn, user_id) or {}
            conn.commit()
            return build_success_payload(matched, "CLOCK_OUT", last), 200

    try:
        if active:
            # The first PIN ends the shift. confirm_clock_out is still accepted
            # so an older kiosk screen cannot stay stuck on a second tap.
            _ = confirm_clock_out
            sess, err, status = kiosk_clock_out(conn, user_id, org_id)
            action = "CLOCK_OUT"
        else:
            from backend.category_role_tracking_settings import is_category_role_tracking_enabled

            tracking_enabled = is_category_role_tracking_enabled(conn, org_id)
            if tracking_enabled and (not category_id or not role_id):
                from backend.shift_job_tracking import (
                    list_active_selection_tree,
                    seed_default_categories_and_roles,
                )

                c = conn.cursor(dictionary=True)
                seed_default_categories_and_roles(c, org_id)
                tree = list_active_selection_tree(c, org_id)
                from backend.attendance_role_customers import attach_customers_to_tree

                tree = attach_customers_to_tree(c, org_id, tree)
                conn.commit()
                return {
                    "ok": False,
                    "needs_category_role": True,
                    "selection_tree": tree,
                    "error": "Select a category and role to check in",
                }, 400
            sess, err, status = kiosk_clock_in(
                conn,
                user_id,
                org_id,
                matched,
                category_id=int(category_id) if category_id else None,
                role_id=int(role_id) if role_id else None,
            )
            action = "CLOCK_IN"

        if err:
            record_pin_attempt(
                conn, org_id, ip_address, success=False, user_id=user_id, action=action
            )
            conn.commit()
            if err == INVALID_PIN_MESSAGE:
                return {"ok": False, "error": INVALID_PIN_MESSAGE}, status
            return {"ok": False, "error": err}, status

        if action == "CLOCK_IN" and customer_id not in (None, "") and isinstance(sess, dict) and sess.get("id"):
            try:
                from backend.attendance_role_customers import record_customer_choice
                from backend.shift_job_tracking import get_open_job_segment

                segment = get_open_job_segment(conn, int(sess["id"])) or {}
                choice_cursor = conn.cursor(dictionary=True)
                record_customer_choice(
                    choice_cursor,
                    org_id,
                    segment.get("id"),
                    int(customer_id),
                    int(role_id or 0),
                    category_id=int(category_id) if category_id else None,
                )
            except (TypeError, ValueError):
                pass
        record_pin_attempt(
            conn, org_id, ip_address, success=True, user_id=user_id, action=action
        )
        conn.commit()
        body = build_success_payload(matched, action, sess or {})
        return body, 200
    except Exception:
        logger.exception("pin punch failed user=%s org=%s", user_id, org_id)
        try:
            conn.rollback()
        except Exception:
            pass
        record_pin_attempt(conn, org_id, ip_address, success=False, user_id=user_id)
        try:
            conn.commit()
        except Exception:
            pass
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 500


def pin_already_used_in_org(conn, organization_id: int, pin: str, exclude_user_id: int) -> bool:
    """True if another user in the org already has this PIN (for admin set validation tests)."""
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT pp.user_id, pp.attendance_pin_hash
        FROM payroll_profiles pp
        JOIN users u ON u.id = pp.user_id
        WHERE u.organization_id = %s AND pp.user_id != %s AND pp.attendance_pin_hash IS NOT NULL
        """,
        (int(organization_id), int(exclude_user_id)),
    )
    for ow in c.fetchall() or []:
        h = ow.get("attendance_pin_hash")
        if h and verify_password(str(h), pin):
            return True
    return False
