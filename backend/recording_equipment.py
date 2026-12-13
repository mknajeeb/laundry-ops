"""Recording equipment assignments. This store never writes attendance data."""

from backend.rinse_scan_time import system_datetime_to_et

MODULE = "recording_equipment"
TABLE = "recording_equipment_assignments"
HISTORY_PAGE_SIZE = 50
FIELDS = "id, employee_id, employee_name, phone_number, collected_at, returned_at"


def has_active_assignment(cursor, organization_id, employee_id):
    cursor.execute(
        f"SELECT id FROM {TABLE} WHERE organization_id=%s AND active_employee=%s",
        (organization_id, employee_id),
    )
    return cursor.fetchone() is not None


def _serialize(row, *, management=False):
    collected = system_datetime_to_et(row["collected_at"])
    returned = system_datetime_to_et(row["returned_at"])
    return {
        "id": row["id"],
        "phone_number": row["phone_number"],
        "collected_at": collected.isoformat(),
        "returned_at": returned.isoformat() if returned else None,
        **({"employee_name": row["employee_name"]} if management else {}),
    }


def _current(cursor, organization_id):
    cursor.execute(
        f"""SELECT {FIELDS} FROM {TABLE}
            WHERE organization_id=%s AND active_phone IS NOT NULL
            ORDER BY active_phone""",
        (organization_id,),
    )
    return cursor.fetchall()


def employee_status(cursor, organization_id, employee_id, *, can_check_in):
    current = _current(cursor, organization_id)
    own = next((row for row in current if row["employee_id"] == employee_id), None)
    return {
        "assignment": _serialize(own) if own else None,
        "occupied_phone_numbers": [row["phone_number"] for row in current],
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


def collect(cursor, organization_id, employee_id, employee_name, phone_number, request_id):
    # Database unique constraints arbitrate concurrent collection requests.
    cursor.execute(
        f"""INSERT INTO {TABLE}
            (organization_id, employee_id, employee_name, phone_number, request_id, collected_at)
            VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6))""",
        (organization_id, employee_id, employee_name, phone_number, request_id),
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


def management_status(cursor, organization_id, *, before_id=None):
    # The current board is small (at most one row per phone). History is cursor-paged.
    current = _current(cursor, organization_id)
    boundary = "AND id < %s" if before_id is not None else ""
    params = (organization_id, before_id) if before_id is not None else (organization_id,)
    cursor.execute(
        f"""SELECT {FIELDS} FROM {TABLE}
            WHERE organization_id=%s {boundary} ORDER BY id DESC LIMIT %s""",
        (*params, HISTORY_PAGE_SIZE + 1),
    )
    history = cursor.fetchall()
    page = history[:HISTORY_PAGE_SIZE]
    return {
        "current": [_serialize(row, management=True) for row in current],
        "history": [_serialize(row, management=True) for row in page],
        "next_before_id": page[-1]["id"] if len(history) > HISTORY_PAGE_SIZE else None,
    }
