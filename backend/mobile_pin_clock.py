"""Per-employee clock-in requirement for Mobile PIN features.

A missing stored choice keeps today's production behavior: Role and Take a
Break need an open shift, and the other mobile features do not. Take a Break
cannot be turned off. An open break is still an open shift, so it satisfies
the requirement. Desktop password sessions are not gated here.
"""

from __future__ import annotations

import json
from typing import Any, Optional

CLOCK_IN_MESSAGE = "Clock in at the attendance kiosk first."

# Keys match Mobile PIN feature ids. Issues uses the Issues access choice for
# permission and this map only for attendance.
CLOCK_FEATURE_KEYS = (
    "switch_role",
    "take_break",
    "cleaning_tasks",
    "cleaning_task_review",
    "checklist",
    "inventory",
    "revenue_cost",
    "team_status",
    "checkout",
    "rush_checkout",
    "scan_chronology",
    "machines",
    "report_issue",
    "issues",
    "ops_dashboard",
    "payroll",
    "payroll_details",
    "payroll_payment",
    "recording_equipment",
)

# Matches production before this setting existed.
CLOCK_IN_DEFAULTS = {
    "switch_role": True,
    "take_break": True,
}
ALWAYS_CLOCK_IN = frozenset({"take_break"})

# Break mode hides these working actions and shows Resume. An open break still
# counts as clocked in for the attendance requirement.
BREAK_MODE_HIDDEN = frozenset(
    {
        "switch_role",
        "revenue_cost",
        "checklist",
        "inventory",
        "team_status",
        "cleaning_tasks",
        "cleaning_task_review",
        "clock",
    }
)


def default_clock_required(feature_id: str) -> bool:
    key = str(feature_id or "").strip()
    if key in ALWAYS_CLOCK_IN:
        return True
    return bool(CLOCK_IN_DEFAULTS.get(key, False))


def normalize_clock_requirements(raw: Any) -> dict[str, bool]:
    stored = raw if isinstance(raw, dict) else {}
    out = {}
    for key in CLOCK_FEATURE_KEYS:
        if key in ALWAYS_CLOCK_IN:
            out[key] = True
        elif key in stored:
            out[key] = bool(stored.get(key))
        else:
            out[key] = default_clock_required(key)
    return out


def parse_clock_json(value: Any) -> dict[str, bool]:
    if isinstance(value, dict):
        return normalize_clock_requirements(value)
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", errors="ignore")
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = {}
        return normalize_clock_requirements(parsed if isinstance(parsed, dict) else {})
    return normalize_clock_requirements({})


def clock_json_from_body(body: Any) -> dict[str, bool]:
    raw = body if isinstance(body, dict) else {}
    return normalize_clock_requirements(raw)


def employee_is_clocked_in(cursor, user_id: int) -> bool:
    """An open shift counts, including while the employee is on break."""
    try:
        cursor.execute(
            """
            SELECT id FROM shift_sessions
            WHERE user_id=%s AND status='active'
            ORDER BY id DESC LIMIT 1
            """,
            (int(user_id),),
        )
        return cursor.fetchone() is not None
    except Exception:
        return False


def pin_request_clock_block(cursor, me: Optional[dict], feature_id: str):
    """Recheck attendance on a PIN session. Password sessions are left alone."""
    if not session_is_pin(me):
        return None
    try:
        org_id = int((me or {}).get("organization_id") or 0)
        user_id = int((me or {}).get("user_id") or (me or {}).get("id") or 0)
    except (TypeError, ValueError):
        return None
    required = load_clock_requirements(cursor, org_id, user_id)
    needs_clock = str(feature_id or "") in ALWAYS_CLOCK_IN or bool(required.get(feature_id))
    if not needs_clock:
        return None
    return pin_clock_error(
        feature_id,
        True,
        clocked_in=employee_is_clocked_in(cursor, user_id),
    )


def clock_requirement_blocks(feature_id: str, required: bool, *, clocked_in: bool) -> bool:
    if str(feature_id or "").strip() in ALWAYS_CLOCK_IN:
        required = True
    if not required:
        return False
    return not bool(clocked_in)


def pin_clock_error(feature_id: str, required: bool, *, clocked_in: bool):
    """Flask response when a PIN session must be clocked in, else None."""
    if not clock_requirement_blocks(feature_id, required, clocked_in=clocked_in):
        return None
    from flask import jsonify

    return jsonify({"error": CLOCK_IN_MESSAGE, "code": "clock_in_required"}), 403


def load_clock_requirements(cursor, organization_id: int, user_id: int) -> dict[str, bool]:
    from backend.employee_mobile_pin_access import ACCESS_TABLE
    from backend.ta_helpers import table_exists, table_has_column

    if not table_exists(cursor, ACCESS_TABLE) or not table_has_column(
        cursor, ACCESS_TABLE, "clock_in_required_json"
    ):
        return normalize_clock_requirements({})
    cursor.execute(
        f"""
        SELECT clock_in_required_json
        FROM {ACCESS_TABLE}
        WHERE organization_id = %s AND user_id = %s
        LIMIT 1
        """,
        (int(organization_id), int(user_id)),
    )
    row = cursor.fetchone()
    if not isinstance(row, dict):
        return normalize_clock_requirements({})
    return parse_clock_json(row.get("clock_in_required_json"))


def session_is_pin(me: Optional[dict]) -> bool:
    return bool(str((me or {}).get("pin_hub_module") or "").strip())
