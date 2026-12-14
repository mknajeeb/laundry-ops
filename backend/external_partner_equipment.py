"""Read-only partner projection of shared phones and their authorized assignments."""

import base64
import hmac
import re

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app

from backend import recording_equipment as equipment
from backend.business_time import business_now
from backend.rinse_scan_time import system_datetime_to_et
from backend.ta_helpers import table_exists, table_has_column

_CURSOR = re.compile(r"[A-Za-z0-9_-]{98}==")  # Fernet token for one uint64.
_ASSIGNMENT_FIELDS = (
    "a.id AS assignment_id, a.phone_number, a.employee_name, a.recording_username, "
    "a.collected_at, a.returned_at"
)


class _References:
    """Stable display IDs and encrypted keyset cursors, without ledger writes."""

    def __init__(self, organization_id, viewer_user_id):
        secret = current_app.secret_key
        if isinstance(secret, str):
            secret = secret.encode()
        context = f"external-recording-equipment:v2:{organization_id}:{viewer_user_id}:".encode()
        self._id_key = hmac.digest(secret, context + b"id", "sha256")
        cursor_key = hmac.digest(secret, context + b"history-cursor", "sha256")
        self._cursor = Fernet(base64.urlsafe_b64encode(cursor_key))
        self._scope_key = hmac.digest(secret, context + b"history-scope", "sha256")

    def public_id(self, assignment_id):
        return hmac.digest(self._id_key, assignment_id.to_bytes(8, "big"), "sha256")[:16].hex()

    def history_scope(self, numbers, shared_since):
        # A summary refresh can invalidate locally displayed history even when
        # a phone was removed and re-added between polls. Do not send cutoffs.
        pair = tuple((number, shared_since.get(number)) for number in numbers)
        value = ",".join(f"{number}:{cutoff.isoformat() if cutoff else ''}" for number, cutoff in pair)
        return hmac.digest(self._scope_key, value.encode(), "sha256")[:16].hex()

    def encode_cursor(self, assignment_id):
        return self._cursor.encrypt(assignment_id.to_bytes(8, "big")).decode()

    def decode_cursor(self, token):
        if not _CURSOR.fullmatch(token):
            raise ValueError("Invalid history cursor")
        try:
            data = self._cursor.decrypt(token.encode())
        except InvalidToken as exc:
            raise ValueError("Invalid history cursor") from exc
        if len(data) != 8:
            raise ValueError("Invalid history cursor")
        return int.from_bytes(data, "big")


def _serialize(row, now, refs):
    collected = system_datetime_to_et(row["collected_at"])
    returned = system_datetime_to_et(row["returned_at"])
    return {
        "id": refs.public_id(row["assignment_id"]),
        "phone_number": row["phone_number"],
        "employee_name": row["employee_name"],
        "recording_username": row["recording_username"],
        "collected_at": collected.isoformat(),
        "returned_at": returned.isoformat() if returned else None,
        "duration_seconds": max(0, int((returned or now).timestamp() - collected.timestamp())),
        "status": "returned" if returned else ("overdue" if collected.date() < now.date() else "in_use"),
    }


def _register(cursor, organization_id, numbers, slots):
    # The optional W5 mapping contributes only the fixed assignee's display name.
    has_assignee = all(
        table_has_column(cursor, equipment.REGISTER, column)
        for column in ("assigned_employee_id", "fixed_assignment")
    )
    projection, join = "", ""
    if has_assignee:
        name = "NULLIF(TRIM(u.display_name), '')"
        join = """LEFT JOIN users u ON u.organization_id=r.organization_id AND u.id=r.assigned_employee_id
                  AND r.fixed_assignment=1"""
        if table_exists(cursor, "payroll_profiles"):
            # Use only the employee's name as a fallback, never their login or pay data.
            name = f"COALESCE({name}, NULLIF(TRIM(CONCAT_WS(' ', pp.first_name, pp.last_name)), ''))"
            join += " LEFT JOIN payroll_profiles pp ON pp.user_id=u.id"
        projection = f", {name} AS assigned_employee_name"
    cursor.execute(
        f"""SELECT r.phone_number, r.active, r.recording_username{projection}
            FROM {equipment.REGISTER} r {join}
            WHERE r.organization_id=%s AND r.phone_number IN ({slots})""",
        (organization_id, *numbers),
    )
    return {row["phone_number"]: row for row in cursor.fetchall()}


def _assignment_visibility(numbers, shared_since):
    conditions, bounds = [], []
    for phone in numbers:
        cutoff = shared_since.get(phone)
        if cutoff is not None:
            conditions.append("(a.phone_number=%s AND a.collected_at >= %s)")
            bounds.extend((phone, cutoff))
    # If sharing cannot be dated, allow physical status but no assignment details.
    return " OR ".join(conditions) or "1=0", bounds


def _active_phones(cursor, organization_id, numbers, slots, visible, bounds):
    # Open rows establish occupancy. Mask all assignment details in SQL until
    # the viewer's per-phone cutoff, including the age of an earlier checkout.
    cursor.execute(
        f"""SELECT p.active_phone, {_ASSIGNMENT_FIELDS}
            FROM {equipment.TABLE} p
            LEFT JOIN {equipment.TABLE} a ON a.id=p.id AND a.organization_id=p.organization_id
              AND ({visible})
            WHERE p.organization_id=%s AND p.active_phone IN ({slots})""",
        (*bounds, organization_id, *numbers),
    )
    return {row["active_phone"]: row for row in cursor.fetchall()}


def _history(cursor, scoped, params, filters, now, refs, before_id):
    conditions, bounds = [], []
    if before_id is not None:
        boundary = refs.decode_cursor(before_id)
        # A previous cursor must still belong to this viewer's visible phone
        # and sharing period. The current filters may differ from the last page.
        cursor.execute(f"SELECT 1 {scoped} AND a.id=%s", (*params, boundary))
        if cursor.fetchone() is None:
            raise ValueError("Invalid history cursor")
        conditions.append("a.id < %s")
        bounds.append(boundary)

    employee, username = filters.get("employee"), filters.get("recording_username")
    phone, status = filters.get("phone_number"), filters.get("status")
    range_conditions, range_bounds = equipment.history_range_conditions(
        "a.collected_at", filters.get("day"), filters.get("from_date"), filters.get("to_date"),
    )
    conditions.extend(range_conditions)
    bounds.extend(range_bounds)
    if username:
        conditions.append("a.recording_username COLLATE utf8mb4_bin = %s")
        bounds.append(username)
    if employee:
        conditions.append("LOCATE(%s, a.employee_name)>0")
        bounds.append(employee)
    if phone is not None:
        conditions.append("a.phone_number=%s")
        bounds.append(phone)
    if status == "returned":
        conditions.append("a.returned_at IS NOT NULL")
    elif status in ("in_use", "overdue"):
        conditions.append("a.returned_at IS NULL")
        conditions.append("a.collected_at < %s" if status == "overdue" else "a.collected_at >= %s")
        bounds.append(equipment.history_utc_start(now.date()))
    elif status in ("inactive", "available", "unavailable"):
        return [], None  # Phone states, not assignment states.

    where = "".join(f" AND {condition}" for condition in conditions)
    limit = equipment.HISTORY_PAGE_SIZE
    cursor.execute(
        f"""SELECT {_ASSIGNMENT_FIELDS} {scoped}{where}
            ORDER BY a.id DESC LIMIT %s""",
        (*params, *bounds, limit + 1),
    )
    rows = cursor.fetchall()
    history = [_serialize(row, now, refs) for row in rows[:limit]]
    return history, refs.encode_cursor(rows[limit - 1]["assignment_id"]) if len(rows) > limit else None


def management_status(cursor, organization_id, scope, *, before_id=None, summary_only=True, **filters):
    include_history = scope.get("include_history") is True
    wants_history = include_history and not summary_only
    if before_id is not None and not wants_history:
        raise ValueError("Invalid history cursor")
    numbers = tuple(sorted(set(scope["phone_numbers"])))
    shared_since = scope["shared_since"]
    summary = dict.fromkeys(("active", "available", "in_use", "overdue", "inactive"), 0)
    phones, current, history, next_before_id = [], [], [], None
    username_options = {}
    history_scope = None
    if numbers:
        now = business_now()
        refs = _References(organization_id, scope["viewer_user_id"])
        if include_history:
            history_scope = refs.history_scope(numbers, shared_since)
        slots = ",".join(["%s"] * len(numbers))
        visible, bounds = _assignment_visibility(numbers, shared_since)
        register = _register(cursor, organization_id, numbers, slots)
        occupied = _active_phones(cursor, organization_id, numbers, slots, visible, bounds)
        for number in numbers:
            stored = register.get(number, {})
            active = bool(stored.get("active", True))
            row = occupied.get(number)
            assignment = _serialize(row, now, refs) if row and row["assignment_id"] is not None else None
            status = assignment["status"] if assignment else (
                "in_use" if row else ("available" if active else "inactive")
            )
            phones.append({
                "phone_number": number,
                "active": active,
                "recording_username": stored.get("recording_username"),
                "assigned_employee_name": stored.get("assigned_employee_name"),
                "status": status,
                "assignment": assignment,
            })
            summary["active" if active else "inactive"] += 1
            summary["available"] += status == "available"
            summary["in_use"] += row is not None
            summary["overdue"] += status == "overdue"
            if assignment:
                current.append(assignment)

        if wants_history:
            scoped = f"FROM {equipment.TABLE} a WHERE a.organization_id=%s AND ({visible})"
            params = (organization_id, *bounds)
            if bounds or before_id is not None:
                history, next_before_id = _history(cursor, scoped, params, filters, now, refs, before_id)
            username_options["history_recording_usernames"] = equipment.history_usernames(cursor, scoped, params, phones)
    elif before_id is not None:
        raise ValueError("Invalid history cursor")

    return {
        "phones": phones,
        "summary": summary,
        "current": current,
        "history_available": include_history,
        "history_scope": history_scope,
        "history": history,
        "next_before_id": next_before_id,
        **username_options,
    }
