"""Tenant equipment register and assignment ledger. No attendance writes."""

from datetime import datetime, time, timedelta, timezone

from backend.business_time import business_now
from backend.rinse_scan_time import system_datetime_to_et

MODULE = "recording_equipment"
TABLE = "recording_equipment_assignments"
REGISTER = "recording_equipment_register"
HISTORY_PAGE_SIZE = 50
FIELDS = (
    "id, employee_id, employee_name, phone_number, collected_at, returned_at, "
    "recording_username, serial_number, returned_by_user_id, returned_by_name, return_reason"
)


class InactivePhone(Exception):
    pass


class PhoneInUse(Exception):
    pass


def has_active_assignment(cursor, organization_id, employee_id):
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND active_employee=%s",
        (organization_id, employee_id),
    )
    return cursor.fetchone() is not None


def _serialize(row, *, now=None):
    collected = system_datetime_to_et(row["collected_at"])
    returned = system_datetime_to_et(row["returned_at"])
    result = {
        "id": row["id"],
        "phone_number": row["phone_number"],
        "collected_at": collected.isoformat(),
        "returned_at": returned.isoformat() if returned else None,
    }
    if now is not None:
        # Actual elapsed seconds across a DST change, not naive clock subtraction.
        result.update(
            employee_name=row["employee_name"],
            employee_id=row["employee_id"],
            recording_username=row["recording_username"],
            serial_number=row["serial_number"],
            returned_by_user_id=row["returned_by_user_id"],
            returned_by_name=row["returned_by_name"],
            return_reason=row["return_reason"],
            duration_seconds=max(0, int((returned or now).timestamp() - collected.timestamp())),
            status="returned" if returned else ("overdue" if collected.date() < now.date() else "in_use"),
        )
    return result


def _current(cursor, organization_id, *, phone_number=None):
    scope = "AND active_phone=%s" if phone_number is not None else "AND active_phone IS NOT NULL"
    params = (organization_id, phone_number) if phone_number is not None else (organization_id,)
    cursor.execute(
        f"SELECT {FIELDS} FROM {TABLE} WHERE organization_id=%s {scope} ORDER BY active_phone",
        params,
    )
    return cursor.fetchall()


def employee_status(cursor, organization_id, employee_id, *, can_check_in):
    cursor.execute(
        f"""SELECT id, employee_id, phone_number, collected_at, returned_at
            FROM {TABLE} WHERE organization_id=%s AND active_phone IS NOT NULL
            ORDER BY active_phone""",
        (organization_id,),
    )
    current = cursor.fetchall()
    own = next((row for row in current if row["employee_id"] == employee_id), None)
    cursor.execute(
        f"SELECT phone_number FROM {REGISTER} WHERE organization_id=%s AND active=0 ORDER BY phone_number",
        (organization_id,),
    )
    return {
        "assignment": _serialize(own) if own else None,
        "occupied_phone_numbers": [row["phone_number"] for row in current],
        "inactive_phone_numbers": [row["phone_number"] for row in cursor.fetchall()],
        "can_check_in": bool(can_check_in),
    }


def request_phone(cursor, organization_id, employee_id, request_id):
    cursor.execute(
        f"""SELECT phone_number FROM {TABLE}
            WHERE organization_id=%s AND employee_id=%s AND request_id=%s""",
        (organization_id, employee_id, request_id),
    )
    row = cursor.fetchone()
    return row["phone_number"] if row else None


def _lock_phone(cursor, organization_id, phone_number):
    # Both collection and configuration take this lock first, including on an
    # implicitly active phone that did not have a persisted mapping yet.
    cursor.execute(
        f"""INSERT INTO {REGISTER} (organization_id, phone_number) VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE phone_number=phone_number""",
        (organization_id, phone_number),
    )
    cursor.execute(
        f"""SELECT active, recording_username, serial_number FROM {REGISTER}
            WHERE organization_id=%s AND phone_number=%s FOR UPDATE""",
        (organization_id, phone_number),
    )
    return cursor.fetchone()


def collect(cursor, organization_id, employee_id, employee_name, phone_number, request_id):
    mapping = _lock_phone(cursor, organization_id, phone_number)
    if not mapping["active"]:
        # A racing idempotent retry can arrive after the initial assignment was
        # returned and this phone deactivated; still recognize the original.
        cursor.execute(
            f"""SELECT phone_number FROM {TABLE} WHERE organization_id=%s
                AND employee_id=%s AND request_id=%s FOR UPDATE""",
            (organization_id, employee_id, request_id),
        )
        prior = cursor.fetchone()
        if prior and prior["phone_number"] == phone_number:
            return
        raise InactivePhone()
    # DB uniqueness also arbitrates concurrent claims on different phones by
    # the same employee. The mapping is snapshotted while the register is locked.
    cursor.execute(
        f"""INSERT INTO {TABLE}
            (organization_id, employee_id, employee_name, phone_number, request_id, collected_at,
             recording_username, serial_number)
            VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6), %s, %s)""",
        (organization_id, employee_id, employee_name, phone_number, request_id,
         mapping["recording_username"], mapping["serial_number"]),
    )


def return_assignment(cursor, organization_id, employee_id, assignment_id):
    cursor.execute(
        f"""UPDATE {TABLE} SET returned_at=UTC_TIMESTAMP(6)
            WHERE organization_id=%s AND employee_id=%s AND id=%s AND returned_at IS NULL""",
        (organization_id, employee_id, assignment_id),
    )
    if cursor.rowcount:
        return True
    # A retry returns success for the original assignment, never a later one.
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND employee_id=%s AND id=%s",
        (organization_id, employee_id, assignment_id),
    )
    return cursor.fetchone() is not None


def exceptional_return(cursor, organization_id, assignment_id, manager_id, manager_name, reason):
    cursor.execute(
        f"""UPDATE {TABLE}
            SET returned_at=UTC_TIMESTAMP(6), returned_by_user_id=%s, returned_by_name=%s, return_reason=%s
            WHERE organization_id=%s AND id=%s AND returned_at IS NULL""",
        (manager_id, manager_name, reason, organization_id, assignment_id),
    )
    if cursor.rowcount:
        return "returned"
    cursor.execute(
        f"""SELECT returned_by_user_id, return_reason FROM {TABLE}
            WHERE organization_id=%s AND id=%s FOR UPDATE""",
        (organization_id, assignment_id),
    )
    row = cursor.fetchone()
    if row is None:
        return "missing"
    if row["returned_by_user_id"] == manager_id and row["return_reason"] == reason:
        return "returned"  # exact retry preserves original audit and timestamp
    return "already_returned"


def save_mapping(cursor, organization_id, phone_number, *, active, recording_username, serial_number):
    prior = _lock_phone(cursor, organization_id, phone_number)
    if (bool(prior["active"]), prior["recording_username"], prior["serial_number"]) == (
        active, recording_username, serial_number,
    ):
        return
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND active_phone=%s FOR UPDATE",
        (organization_id, phone_number),
    )
    if cursor.fetchone():
        raise PhoneInUse()
    cursor.execute(
        f"""UPDATE {REGISTER} SET active=%s, recording_username=%s, serial_number=%s
            WHERE organization_id=%s AND phone_number=%s""",
        (active, recording_username, serial_number, organization_id, phone_number),
    )


def phone_status(cursor, organization_id, *, now=None, include_assignment=True, phone_number=None):
    now = now or business_now()
    conditions = "AND phone_number=%s" if phone_number is not None else ""
    params = (organization_id, phone_number) if phone_number is not None else (organization_id,)
    cursor.execute(
        f"""SELECT phone_number, active, recording_username, serial_number
            FROM {REGISTER} WHERE organization_id=%s {conditions}""",
        params,
    )
    register = {row["phone_number"]: row for row in cursor.fetchall()}
    if include_assignment:
        current = {
            row["phone_number"]: _serialize(row, now=now)
            for row in _current(cursor, organization_id, phone_number=phone_number)
        }
    else:
        # Register permission alone gives a busy/locked indicator, not employee history.
        cursor.execute(
            f"SELECT active_phone, collected_at FROM {TABLE} WHERE organization_id=%s AND active_phone IS NOT NULL",
            (organization_id,),
        )
        current = {
            row["active_phone"]: {
                "status": "overdue" if system_datetime_to_et(row["collected_at"]).date() < now.date() else "in_use",
            }
            for row in cursor.fetchall()
        }
    result = []
    for phone in range(1, 21) if phone_number is None else (phone_number,):
        stored = register.get(phone, {})
        active = bool(stored.get("active", True))
        assignment = current.get(phone)
        result.append({
            "phone_number": phone,
            "active": active,
            "recording_username": stored.get("recording_username"),
            "serial_number": stored.get("serial_number"),
            "status": assignment["status"] if assignment else ("available" if active else "inactive"),
            "assignment": assignment if include_assignment else None,
        })
    return result


def _start_utc(day, now):
    # The business boundary is ET midnight (including DST), then translated to
    # a UTC storage bound so the database compares timestamps in the same zone.
    return datetime.combine(day, time.min, tzinfo=now.tzinfo).astimezone(timezone.utc).replace(tzinfo=None)


def management_status(cursor, organization_id, *, before_id=None, day=None, employee=None,
                      phone_number=None, status=None, summary_only=False):
    now = business_now()
    phones = phone_status(cursor, organization_id, now=now)
    board = {
        "phones": phones,
        "summary": {
            "active": sum(phone["active"] for phone in phones),
            "available": sum(phone["status"] == "available" for phone in phones),
            "in_use": sum(phone["assignment"] is not None for phone in phones),
            "overdue": sum(phone["status"] == "overdue" for phone in phones),
            "inactive": sum(not phone["active"] for phone in phones),
        },
        "current": [phone["assignment"] for phone in phones if phone["assignment"] is not None],
    }
    if summary_only:
        return {**board, "history": [], "next_before_id": None}
    conditions, params = ["organization_id=%s"], [organization_id]
    if before_id is not None:
        conditions.append("id < %s")
        params.append(before_id)
    if day is not None:
        conditions.extend(("collected_at >= %s", "collected_at < %s"))
        params.extend((_start_utc(day, now), _start_utc(day + timedelta(days=1), now)))
    if employee:
        conditions.append("(LOCATE(%s, employee_name)>0 OR CAST(employee_id AS CHAR)=%s)")
        params.extend((employee, employee))
    if phone_number is not None:
        conditions.append("phone_number=%s")
        params.append(phone_number)
    if status == "returned":
        conditions.append("returned_at IS NOT NULL")
    elif status in ("in_use", "overdue"):
        conditions.append("returned_at IS NULL")
        conditions.append("collected_at < %s" if status == "overdue" else "collected_at >= %s")
        params.append(_start_utc(now.date(), now))
    elif status in ("inactive", "available"):
        # These are phone states, not assignment states.
        conditions.append("1=0")
    cursor.execute(
        f"""SELECT {FIELDS} FROM {TABLE}
            WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT %s""",
        (*params, HISTORY_PAGE_SIZE + 1),
    )
    history = cursor.fetchall()
    page = history[:HISTORY_PAGE_SIZE]
    return {
        **board,
        "history": [_serialize(row, now=now) for row in page],
        "next_before_id": page[-1]["id"] if len(history) > HISTORY_PAGE_SIZE else None,
    }
