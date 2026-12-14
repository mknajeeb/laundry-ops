"""Tenant equipment register and assignment ledger. No attendance writes."""

from datetime import datetime, time, timedelta, timezone

from backend.business_time import ET, business_now
from backend.rinse_scan_time import system_datetime_to_et

MODULE = "recording_equipment"
TABLE = "recording_equipment_assignments"
REGISTER = "recording_equipment_register"
RESERVATION_AUDIT = "recording_equipment_reservation_audit"
HISTORY_PAGE_SIZE = 50
UNCHANGED = object()
EMPLOYEE_NAME = """COALESCE(NULLIF(TRIM(u.display_name), ''),
    NULLIF(TRIM(CONCAT_WS(' ', pp.first_name, pp.last_name)), ''), u.username)"""
# People and attendance treat a populated termination date as terminated even
# when an older profile still has both account and payroll active flags set.
ACTIVE_EMPLOYEE = "(COALESCE(u.active, 0)=1 AND COALESCE(pp.active, 0)=1 AND pp.termination_date IS NULL)"
FIELDS = (
    "id, employee_id, employee_name, phone_number, collected_at, returned_at, "
    "recording_username, serial_number, returned_by_user_id, returned_by_name, return_reason"
)


class InactivePhone(Exception):
    pass


class ReservedPhone(Exception):
    pass


class InvalidAssignee(Exception):
    pass


class PhoneInUse(Exception):
    pass


def has_active_assignment(cursor, organization_id, employee_id):
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND active_employee=%s",
        (organization_id, employee_id),
    )
    return cursor.fetchone() is not None


def _duration_seconds(collected, end):
    # Actual elapsed seconds across a DST change, not naive clock subtraction.
    return max(0, int((end.astimezone(timezone.utc) - collected.astimezone(timezone.utc)).total_seconds()))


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
        result.update(
            employee_name=row["employee_name"],
            employee_id=row["employee_id"],
            recording_username=row["recording_username"],
            serial_number=row["serial_number"],
            returned_by_user_id=row["returned_by_user_id"],
            returned_by_name=row["returned_by_name"],
            return_reason=row["return_reason"],
            duration_seconds=_duration_seconds(collected, returned or now),
            status="returned" if returned else ("overdue" if collected.date() < now.date() else "in_use"),
        )
    return result


def _return_receipt(row):
    receipt = _serialize(row)
    collected = system_datetime_to_et(row["collected_at"])
    returned = system_datetime_to_et(row["returned_at"])
    return {
        **receipt,
        "employee_name": row["employee_name"],
        "duration_seconds": _duration_seconds(collected, returned),
    }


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
        f"""SELECT r.phone_number,
                   r.active=0 OR (r.fixed_assignment=1 AND (r.assigned_employee_id <=> %s)
                                 AND NOT {ACTIVE_EMPLOYEE}) AS unavailable,
                   r.fixed_assignment=1 AND NOT (r.assigned_employee_id <=> %s) AS reserved
            FROM {REGISTER} r
            LEFT JOIN users u ON u.id=r.assigned_employee_id AND u.organization_id=r.organization_id
            LEFT JOIN payroll_profiles pp ON pp.user_id=u.id
            WHERE r.organization_id=%s ORDER BY r.phone_number""",
        (employee_id, employee_id, organization_id),
    )
    unavailable = cursor.fetchall()
    return {
        "assignment": _serialize(own) if own else None,
        "occupied_phone_numbers": [row["phone_number"] for row in current],
        "inactive_phone_numbers": [row["phone_number"] for row in unavailable if row["unavailable"]],
        "reserved_phone_numbers": [
            row["phone_number"] for row in unavailable if not row["unavailable"] and row["reserved"]
        ],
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
        f"""SELECT active, recording_username, serial_number, assigned_employee_id, fixed_assignment FROM {REGISTER}
            WHERE organization_id=%s AND phone_number=%s FOR UPDATE""",
        (organization_id, phone_number),
    )
    return cursor.fetchone()


def collect(cursor, organization_id, employee_id, employee_name, phone_number, request_id):
    mapping = _lock_phone(cursor, organization_id, phone_number)
    reserved = mapping["fixed_assignment"] and mapping["assigned_employee_id"] != employee_id
    inactive = not mapping["active"]
    if mapping["fixed_assignment"] and not reserved and not inactive:
        assignee = _directory_entry(cursor, organization_id, employee_id, lock=True)
        inactive = not assignee or not assignee["active"]
    if inactive or reserved:
        # A racing idempotent retry can arrive after the initial assignment was
        # returned and this phone deactivated/reserved; still recognize it.
        cursor.execute(
            f"""SELECT phone_number FROM {TABLE} WHERE organization_id=%s
                AND employee_id=%s AND request_id=%s FOR UPDATE""",
            (organization_id, employee_id, request_id),
        )
        prior = cursor.fetchone()
        if prior and prior["phone_number"] == phone_number:
            return
        if inactive:
            raise InactivePhone()
        raise ReservedPhone()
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
    # Fetch the persisted receipt even for a retry or a manager's earlier
    # return. Do not send mapping or manager audit fields to the PIN client.
    cursor.execute(
        f"""SELECT id, employee_name, phone_number, collected_at, returned_at FROM {TABLE}
            WHERE organization_id=%s AND employee_id=%s AND id=%s AND returned_at IS NOT NULL FOR UPDATE""",
        (organization_id, employee_id, assignment_id),
    )
    row = cursor.fetchone()
    return _return_receipt(row) if row else None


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


def employee_options(cursor, organization_id, search):
    # The same payroll identity source as People. No category/role filter and
    # no HR details, logins, pay data or permission records in this response.
    cursor.execute(
        f"""SELECT u.id, {EMPLOYEE_NAME} AS name, {ACTIVE_EMPLOYEE} AS active FROM payroll_profiles pp
            JOIN users u ON u.id=pp.user_id WHERE u.organization_id=%s AND {ACTIVE_EMPLOYEE}
            AND (%s='' OR LOCATE(%s, {EMPLOYEE_NAME})>0
                 OR LOCATE(%s, CONCAT_WS(' ', pp.first_name, pp.last_name))>0)
            ORDER BY name, u.id LIMIT %s""",
        (organization_id, search, search, search, HISTORY_PAGE_SIZE),
    )
    return [{**row, "active": bool(row["active"])} for row in cursor.fetchall()]


def _directory_entry(cursor, organization_id, employee_id, *, lock=False):
    if employee_id is None:
        return None
    cursor.execute(
        f"""SELECT {EMPLOYEE_NAME} AS name, {ACTIVE_EMPLOYEE} AS active
            FROM users u LEFT JOIN payroll_profiles pp ON pp.user_id=u.id
            WHERE u.organization_id=%s AND u.id=%s""" + (" FOR SHARE" if lock else ""),
        (organization_id, employee_id),
    )
    return cursor.fetchone()


def save_mapping(cursor, organization_id, phone_number, *, active, recording_username, serial_number,
                 assigned_employee_id=UNCHANGED, fixed_assignment=UNCHANGED, manager_id, manager_name):
    prior = _lock_phone(cursor, organization_id, phone_number)
    previous_id, previous_fixed = prior["assigned_employee_id"], bool(prior["fixed_assignment"])
    if assigned_employee_id is UNCHANGED:
        assigned_employee_id, fixed_assignment = previous_id, previous_fixed
    if fixed_assignment and assigned_employee_id is None:
        raise InvalidAssignee()
    reservation_changed = (assigned_employee_id, fixed_assignment) != (previous_id, previous_fixed)
    if (bool(prior["active"]), prior["recording_username"], prior["serial_number"]) == (
        active, recording_username, serial_number,
    ) and not reservation_changed:
        return
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND active_phone=%s FOR UPDATE",
        (organization_id, phone_number),
    )
    if cursor.fetchone():
        raise PhoneInUse()
    if reservation_changed:
        assigned = _directory_entry(cursor, organization_id, assigned_employee_id, lock=True)
        if assigned_employee_id is not None and (assigned_employee_id != previous_id or fixed_assignment) and (
            not assigned or not assigned["active"]
        ):
            raise InvalidAssignee()
        previous = _directory_entry(cursor, organization_id, previous_id)
        cursor.execute(
            f"""INSERT INTO {RESERVATION_AUDIT}
                (organization_id, phone_number, changed_at, changed_by_user_id, changed_by_name,
                 previous_employee_id, previous_employee_name, previous_fixed_assignment,
                 assigned_employee_id, assigned_employee_name, fixed_assignment)
                VALUES (%s, %s, UTC_TIMESTAMP(6), %s, %s, %s, %s, %s, %s, %s, %s)""",
            (organization_id, phone_number, manager_id, manager_name,
             previous_id, previous["name"] if previous else None, previous_fixed,
             assigned_employee_id, assigned["name"] if assigned else None, fixed_assignment),
        )
    cursor.execute(
        f"""UPDATE {REGISTER} SET active=%s, recording_username=%s, serial_number=%s,
            assigned_employee_id=%s, fixed_assignment=%s
            WHERE organization_id=%s AND phone_number=%s""",
        (active, recording_username, serial_number, assigned_employee_id, fixed_assignment,
         organization_id, phone_number),
    )


def reservation_history(cursor, organization_id, phone_number, before_id):
    condition = "AND id < %s" if before_id is not None else ""
    args = (organization_id, phone_number) + ((before_id,) if before_id is not None else ())
    cursor.execute(
        f"""SELECT id, changed_at, changed_by_user_id, changed_by_name,
                   previous_employee_id, previous_employee_name, previous_fixed_assignment,
                   assigned_employee_id, assigned_employee_name, fixed_assignment
            FROM {RESERVATION_AUDIT} WHERE organization_id=%s AND phone_number=%s {condition}
            ORDER BY id DESC LIMIT %s""",
        (*args, HISTORY_PAGE_SIZE + 1),
    )
    rows = cursor.fetchall()
    page = rows[:HISTORY_PAGE_SIZE]
    return {
        "history": [
            {**row, "changed_at": system_datetime_to_et(row["changed_at"]).isoformat(),
             "previous_fixed_assignment": bool(row["previous_fixed_assignment"]),
             "fixed_assignment": bool(row["fixed_assignment"])}
            for row in page
        ],
        "next_before_id": page[-1]["id"] if len(rows) > HISTORY_PAGE_SIZE else None,
    }


def phone_status(cursor, organization_id, *, now=None, include_assignment=True, phone_number=None):
    now = now or business_now()
    conditions = "AND r.phone_number=%s" if phone_number is not None else ""
    params = (organization_id, phone_number) if phone_number is not None else (organization_id,)
    cursor.execute(
        f"""SELECT r.phone_number, r.active, r.recording_username, r.serial_number,
                   r.assigned_employee_id, r.fixed_assignment,
                   {EMPLOYEE_NAME} AS assigned_employee_name, {ACTIVE_EMPLOYEE} AS assigned_employee_active
            FROM {REGISTER} r
            LEFT JOIN users u ON u.id=r.assigned_employee_id AND u.organization_id=r.organization_id
            LEFT JOIN payroll_profiles pp ON pp.user_id=u.id
            WHERE r.organization_id=%s {conditions}""",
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
            "assigned_employee_id": stored.get("assigned_employee_id"),
            "assigned_employee_name": stored.get("assigned_employee_name"),
            "assigned_employee_active": (
                bool(stored.get("assigned_employee_active")) if stored.get("assigned_employee_id") is not None else None
            ),
            "fixed_assignment": bool(stored.get("fixed_assignment")),
            "status": assignment["status"] if assignment else ("available" if active else "inactive"),
            "assignment": assignment if include_assignment else None,
        })
    return result


def history_utc_start(day):
    # The business boundary is ET midnight (including DST), then translated to
    # a UTC storage bound so the database compares timestamps in the same zone.
    return datetime.combine(day, time.min, tzinfo=ET).astimezone(timezone.utc).replace(tzinfo=None)


def history_range_conditions(column, day, from_date, to_date):
    start, end = (day, day) if day is not None else (from_date, to_date)
    conditions, bounds = [], []
    if start is not None:
        conditions.append(f"{column} >= %s")
        bounds.append(history_utc_start(start))
    if end is not None:
        conditions.append(f"{column} < %s")
        bounds.append(history_utc_start(end + timedelta(days=1)))
    return conditions, bounds


def history_usernames(cursor, scoped, params, phones):
    """Only enumerate ledger usernames from the same authorized scope as history."""
    cursor.execute(
        f"""SELECT DISTINCT a.recording_username COLLATE utf8mb4_bin AS recording_username {scoped}
            AND a.recording_username IS NOT NULL AND a.recording_username <> ''""",
        params,
    )
    return sorted({
        row["recording_username"] for row in [*phones, *cursor.fetchall()] if row.get("recording_username")
    }, key=lambda value: (value.casefold(), value))


def management_status(cursor, organization_id, *, before_id=None, day=None, employee=None,
                      from_date=None, to_date=None, recording_username=None,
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
    usernames = history_usernames(cursor, f"FROM {TABLE} a WHERE a.organization_id=%s", (organization_id,), phones)
    conditions, params = ["organization_id=%s"], [organization_id]
    if before_id is not None:
        conditions.append("id < %s")
        params.append(before_id)
    range_conditions, range_bounds = history_range_conditions("collected_at", day, from_date, to_date)
    conditions.extend(range_conditions)
    params.extend(range_bounds)
    if recording_username:
        conditions.append("recording_username COLLATE utf8mb4_bin = %s")
        params.append(recording_username)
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
        params.append(history_utc_start(now.date()))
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
        "history_recording_usernames": usernames,
        "history": [_serialize(row, now=now) for row in page],
        "next_before_id": page[-1]["id"] if len(history) > HISTORY_PAGE_SIZE else None,
    }
