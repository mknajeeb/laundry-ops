"""
Checkout identity and Mobile PIN lane rules.

Password sessions (auth_sessions.pin_hub_module IS NULL) keep both lanes.
PIN sessions are re-checked on every checkout, including bulk, so turning a
grant off stops the next request without deleting the session.

Clock-in gate exemption and geofence exemption are different flags. This
module does not change either flag and does not change get_operational_state.
It calls that existing function only for users who already have ta.clock,
which is the same condition the checkout screen uses today.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.employee_mobile_pin_access import (
    employee_allows_module,
    ensure_employee_mobile_pin_access_tables,
)

ET = ZoneInfo("America/New_York")
CHECKOUT_MODULE = "checkout"
RUSH_MODULE = "rush_checkout"
PIN_SESSION_UNTAGGED = "pin"


class CheckoutDenied(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.message = message
        self.status = int(status)


def business_today_et(now=None):
    moment = now or datetime.now(ET)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ET)
    return moment.astimezone(ET).date()


def order_is_rush(order: dict | None, *, today=None) -> bool:
    """Same rule as the checkout screen: rush type wins, otherwise a past due date."""
    row = order or {}
    rush_type = str(row.get("rush_type") or "").strip()
    if rush_type:
        return rush_type.upper() == "RUSH"
    raw = row.get("rush_date") or row.get("date_clean") or row.get("date")
    if raw is None or str(raw).strip() == "":
        return False
    text = str(raw).strip()[:10]
    try:
        due = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return False
    return due < (today or business_today_et())


def checkout_actor(cursor, me: dict | None) -> dict:
    """Server identity. The client employee string is ignored."""
    user = me or {}
    user_id = user.get("user_id") or user.get("id")
    org_id = user.get("organization_id")
    name = _employee_display_name(cursor, user_id, org_id, user)
    return {
        "employee": name[:100],
        "checked_out_by": "" if user_id is None else str(user_id)[:100],
        "user_id": None if user_id is None else int(user_id),
        "organization_id": org_id,
    }


def _employee_display_name(cursor, user_id, organization_id, user: dict) -> str:
    display = str(user.get("display_name") or "").strip()
    if display:
        return display
    if cursor is not None and user_id is not None:
        from backend.ta_helpers import table_has_column

        if table_has_column(cursor, "payroll_profiles", "first_name") and table_has_column(
            cursor, "payroll_profiles", "last_name"
        ):
            org_clause = ""
            params: list = [int(user_id)]
            if organization_id is not None and table_has_column(cursor, "users", "organization_id"):
                org_clause = " AND u.organization_id = %s"
                params.append(int(organization_id))
            cursor.execute(
                f"""
                SELECT pp.first_name, pp.last_name
                FROM payroll_profiles pp
                INNER JOIN users u ON u.id = pp.user_id
                WHERE pp.user_id = %s{org_clause}
                LIMIT 1
                """,
                tuple(params),
            )
            row = cursor.fetchone() or {}
            payroll_name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
            if payroll_name:
                return payroll_name
    username = str(user.get("username") or "").strip()
    return username or "Unknown"


def company_checkout_enabled(cursor, organization_id) -> bool:
    """Company entitlement. Zero entitlement rows still mean every module is on."""
    from backend.app import load_tenant_modules_map

    modules = load_tenant_modules_map(cursor, int(organization_id))
    return bool(modules.get(CHECKOUT_MODULE, False))


def session_pin_hub_module(cursor, session_id) -> str | None:
    if session_id is None:
        return None
    from backend.ta_helpers import table_has_column

    if not table_has_column(cursor, "auth_sessions", "pin_hub_module"):
        return None
    cursor.execute(
        "SELECT pin_hub_module FROM auth_sessions WHERE id = %s LIMIT 1",
        (int(session_id),),
    )
    row = cursor.fetchone() or {}
    raw = row.get("pin_hub_module")
    text = str(raw or "").strip()
    return text or None


def pin_session_lane_grants(cursor, organization_id, user_id) -> dict:
    ensure_employee_mobile_pin_access_tables(cursor)
    return {
        "allow_standard": bool(
            employee_allows_module(cursor, organization_id, user_id, CHECKOUT_MODULE)
        ),
        "allow_rush": bool(
            employee_allows_module(cursor, organization_id, user_id, RUSH_MODULE)
        ),
    }


def lane_access_for_session(cursor, me: dict) -> dict:
    """
    Password session: both lanes.
    PIN session: current Mobile PIN Access grants, read again on this request.
    """
    org_id = me.get("organization_id")
    if org_id is None or not company_checkout_enabled(cursor, org_id):
        return {
            "checkout_enabled": False,
            "pin_session": False,
            "allow_standard": False,
            "allow_rush": False,
        }
    marker = session_pin_hub_module(cursor, me.get("session_id"))
    if marker is None:
        return {
            "checkout_enabled": True,
            "pin_session": False,
            "allow_standard": True,
            "allow_rush": True,
        }
    grants = pin_session_lane_grants(cursor, org_id, me.get("user_id") or me.get("id"))
    return {
        "checkout_enabled": True,
        "pin_session": True,
        "pin_hub_module": marker,
        **grants,
    }


def _permission_keys(conn, me: dict) -> set[str]:
    from backend.ta_routes import effective_washpro_permission_keys

    user_id = me.get("user_id") or me.get("id")
    if user_id is None:
        return set()
    return set(effective_washpro_permission_keys(conn, int(user_id)) or [])


def _has_ta_clock(conn, me: dict) -> bool:
    return "ta.clock" in _permission_keys(conn, me)


def _active_shift_id(cursor, user_id) -> int | None:
    cursor.execute(
        """
        SELECT id
        FROM shift_sessions
        WHERE user_id = %s AND status = 'active'
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(user_id),),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return int(row["id"])


def _clock_in_gate_requires_shift(conn, me: dict) -> bool:
    """
    Match ClockInGate.jsx.

    clock_in_gate_exempt skips the redirect to /clock.
    clock_geofence_exempt does not. Geofence exemption is applied only inside
    get_operational_state.
    """
    from backend.ta_helpers import as_bool
    from backend.ta_routes import load_clock_payroll_ui, user_clock_in_gate_exempt

    user_id = int(me.get("user_id") or me.get("id"))
    org_id = int(me["organization_id"])
    ui = load_clock_payroll_ui(conn, org_id)
    clock_ui = ui.get("clock") if isinstance(ui, dict) else {}
    if not as_bool((clock_ui or {}).get("clock_in_gate_enabled"), True):
        return False
    if user_clock_in_gate_exempt(conn, user_id):
        return False
    if as_bool((clock_ui or {}).get("clock_in_gate_strict"), False):
        return True
    roles = {str(role).upper() for role in (me.get("roles") or [])}
    if "ADMIN" in roles:
        return False
    keys = _permission_keys(conn, me)
    if "ta.monitor" in keys or "ta.settings" in keys:
        return False
    return True


def clock_blocks_checkout(conn, cursor, me: dict) -> str | None:
    """
    None means checkout may continue.

    Users without ta.clock are not given a new clock requirement.
    Users with ta.clock follow the same two checks as password checkout:
    the clock-in gate (active shift unless clock_in_gate_exempt or the
    company gate is off), then get_operational_state. Password and PIN
    sessions both use this helper. Exemption flags are not modified.
    """
    if not _has_ta_clock(conn, me):
        return None
    user_id = int(me.get("user_id") or me.get("id"))
    shift_id = _active_shift_id(cursor, user_id)
    if _clock_in_gate_requires_shift(conn, me) and shift_id is None:
        return "Clock in before checkout."

    from backend.ta_routes import get_operational_state

    state = get_operational_state(
        conn,
        user_id,
        {"id": shift_id} if shift_id is not None else None,
        geofence_inside=None,
    )
    if state.get("allowed"):
        return None
    reasons = state.get("reasons") or []
    labels = {
        "not_clocked_in": "Clock in before checkout.",
        "on_break": "End your break before checkout.",
        "no_geofence": "No clock location is assigned.",
        "outside_geofence": "Checkout is only available inside the work location.",
    }
    if reasons:
        return labels.get(str(reasons[0]), "Clock in before checkout.")
    return "Clock in before checkout."


def authorize_checkout(conn, cursor, me: dict, orders: list[dict]) -> dict:
    """
    Validate one request, then return the employee name and user id to store.
    Any failing order rejects the whole request, including bulk checkout.
    """
    if not me or me.get("organization_id") is None:
        raise CheckoutDenied("Unauthorized", 401)
    org_id = int(me["organization_id"])
    if not company_checkout_enabled(cursor, org_id):
        raise CheckoutDenied("Checkout is not enabled for this company.", 403)

    clock_message = clock_blocks_checkout(conn, cursor, me)
    if clock_message:
        raise CheckoutDenied(clock_message, 403)

    access = lane_access_for_session(cursor, me)
    today = business_today_et()
    for order in orders:
        order_org = order.get("organization_id")
        if order_org is not None and int(order_org) != org_id:
            raise CheckoutDenied("Order is not in your company.", 403)
        rush = order_is_rush(order, today=today)
        if rush and not access["allow_rush"]:
            raise CheckoutDenied("Rush Checkout is not enabled for this PIN.", 403)
        if not rush and not access["allow_standard"]:
            raise CheckoutDenied("Checkout is not enabled for this PIN.", 403)
    return checkout_actor(cursor, me)


def tag_pin_unlock_session(cursor, token: str, pin_hub_module: str | None) -> None:
    """Mark a session created by PIN unlock. Password login rows stay NULL."""
    from backend.ta_helpers import table_has_column

    ensure_checkout_identity_schema(cursor)
    if not token or not table_has_column(cursor, "auth_sessions", "pin_hub_module"):
        return
    marker = str(pin_hub_module or "").strip() or PIN_SESSION_UNTAGGED
    cursor.execute(
        "UPDATE auth_sessions SET pin_hub_module = %s WHERE token = %s",
        (marker[:32], token),
    )


def _duplicate_column(exc) -> bool:
    errno = getattr(exc, "errno", None)
    return errno == 1060 or "Duplicate column" in str(exc)


def add_column_ignoring_duplicate(cursor, table: str, column: str, ddl: str) -> bool:
    """Add one column. A concurrent ADD of the same column is a no-op, not an error.

    Does not UPDATE existing rows. Nullable columns stay NULL. A NOT NULL DEFAULT
    in ``ddl`` is applied by MySQL itself.
    """
    from backend.ta_helpers import invalidate_schema_cache, table_exists, table_has_column

    if not table_exists(cursor, table) or table_has_column(cursor, table, column):
        return False
    try:
        cursor.execute(ddl)
    except Exception as exc:
        if not _duplicate_column(exc):
            raise
    invalidate_schema_cache()
    return True


def ensure_checkout_identity_schema(cursor) -> None:
    """Add nullable identity columns. Does not update existing FrontDesk rows."""
    add_column_ignoring_duplicate(
        cursor,
        "checkout_log",
        "checked_out_by",
        """
        ALTER TABLE checkout_log
        ADD COLUMN checked_out_by VARCHAR(100) NULL
        """,
    )
    add_column_ignoring_duplicate(
        cursor,
        "checkout_history_checkouts",
        "checked_out_by",
        """
        ALTER TABLE checkout_history_checkouts
        ADD COLUMN checked_out_by VARCHAR(100) NULL
        """,
    )
    add_column_ignoring_duplicate(
        cursor,
        "auth_sessions",
        "pin_hub_module",
        """
        ALTER TABLE auth_sessions
        ADD COLUMN pin_hub_module VARCHAR(32) NULL
        """,
    )
