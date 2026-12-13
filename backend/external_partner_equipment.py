"""Restricted Recording Equipment projection and immutable collection attribution."""

import re
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

from backend import recording_equipment as equipment
from backend.business_entity import ENTITY_RINSE_EXCLUSIVE
from backend.business_time import business_now
from backend.rinse_scan_time import system_datetime_to_et
from backend.ta_helpers import table_has_column

COLLECTION_SCOPE = "external_partner_equipment_collections"
_PUBLIC_ID = re.compile(r"[0-9a-f]{32}")
_ASSIGNMENT_FIELDS = (
    "s.public_id AS id, a.phone_number, a.employee_name, a.recording_username, "
    "a.collected_at, a.returned_at"
)
_SCOPED_ASSIGNMENTS = f"""
    FROM {COLLECTION_SCOPE} s
    JOIN {equipment.TABLE} a ON a.id=s.assignment_id AND a.organization_id=s.organization_id
    WHERE s.organization_id=%s AND s.customer_key=%s
"""


def is_customer_employee(cursor, organization_id, employee_id, customer_key):
    """Use only the explicit operational affiliation; absent/mixed is not proof."""
    if customer_key != "rinse" or not table_has_column(cursor, "payroll_worker_profiles", "business_entity"):
        return False
    cursor.execute(
        """SELECT 1 FROM payroll_worker_profiles
           WHERE organization_id=%s AND user_id=%s AND business_entity=%s LIMIT 1 FOR SHARE""",
        (organization_id, employee_id, ENTITY_RINSE_EXCLUSIVE),
    )
    return cursor.fetchone() is not None


def record_collection(cursor, organization_id, assignment_id, customer_key):
    """Insert only, inside the transaction that just created this checkout."""
    cursor.execute(
        f"""INSERT INTO {COLLECTION_SCOPE} (assignment_id, organization_id, customer_key, public_id)
            VALUES (%s, %s, %s, %s)""",
        (assignment_id, organization_id, customer_key, uuid4().hex),
    )


def _serialize(row, now):
    collected = system_datetime_to_et(row["collected_at"])
    returned = system_datetime_to_et(row["returned_at"])
    return {
        "id": row["id"],
        "phone_number": row["phone_number"],
        "employee_name": row["employee_name"],
        "recording_username": row["recording_username"],
        "collected_at": collected.isoformat(),
        "returned_at": returned.isoformat() if returned else None,
        "duration_seconds": max(0, int((returned or now).timestamp() - collected.timestamp())),
        "status": "returned" if returned else ("overdue" if collected.date() < now.date() else "in_use"),
    }


def _utc_start(day, now):
    return datetime.combine(day, time.min, tzinfo=now.tzinfo).astimezone(timezone.utc).replace(tzinfo=None)


def _register(cursor, organization_id, numbers, slots, customer):
    # W5 may not be installed. Only consume its optional assignee reference,
    # never its reservations, audit, employee options or staff identity fields.
    has_assignee = (
        customer == "rinse"
        and table_has_column(cursor, equipment.REGISTER, "assigned_employee_id")
        and table_has_column(cursor, equipment.REGISTER, "fixed_assignment")
        and table_has_column(cursor, "payroll_worker_profiles", "business_entity")
    )
    projection = ", NULLIF(TRIM(u.display_name), '') AS assigned_employee_name" if has_assignee else ""
    join = (
        """LEFT JOIN users u ON u.organization_id=r.organization_id AND u.id=r.assigned_employee_id
           AND r.fixed_assignment=1
           AND EXISTS (
               SELECT 1 FROM payroll_worker_profiles w WHERE w.user_id=u.id
                   AND w.organization_id=r.organization_id AND w.business_entity=%s
           )"""
        if has_assignee else ""
    )
    params = (ENTITY_RINSE_EXCLUSIVE, organization_id, *numbers) if has_assignee else (organization_id, *numbers)
    cursor.execute(
        f"""SELECT r.phone_number, r.active, r.recording_username{projection}
            FROM {equipment.REGISTER} r {join}
            WHERE r.organization_id=%s AND r.phone_number IN ({slots})""",
        params,
    )
    return {row["phone_number"]: row for row in cursor.fetchall()}


def _history(cursor, scoped, params, filters, now, before_id):
    # The opaque reference has no assignment sequence or staff identifiers.
    # Resolve it inside this same org/customer/current pool, even when reused
    # after filters change. It never grants access to the underlying row.
    conditions, bounds = [], []
    if before_id is not None:
        cursor.execute(f"SELECT s.assignment_id {scoped} AND s.public_id=%s", (*params, before_id))
        boundary = cursor.fetchone()
        if not boundary:
            raise ValueError("Invalid history cursor")
        conditions.append("s.assignment_id < %s")
        bounds.append(boundary["assignment_id"])

    day, employee = filters.get("day"), filters.get("employee")
    phone, status = filters.get("phone_number"), filters.get("status")
    if day is not None:
        conditions.extend(("a.collected_at >= %s", "a.collected_at < %s"))
        bounds.extend((_utc_start(day, now), _utc_start(day + timedelta(days=1), now)))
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
        bounds.append(_utc_start(now.date(), now))
    elif status in ("inactive", "available", "unavailable"):
        return [], None  # Phone states, not assignment states.

    where = "".join(f" AND {condition}" for condition in conditions)
    limit = equipment.HISTORY_PAGE_SIZE
    cursor.execute(
        f"""SELECT {_ASSIGNMENT_FIELDS} {scoped}{where}
            ORDER BY s.assignment_id DESC LIMIT %s""",
        (*params, *bounds, limit + 1),
    )
    rows = cursor.fetchall()
    history = [_serialize(row, now) for row in rows[:limit]]
    return history, history[-1]["id"] if len(rows) > limit else None


def management_status(cursor, organization_id, scope, *, before_id=None, summary_only=False, **filters):
    if before_id is not None and not _PUBLIC_ID.fullmatch(before_id):
        raise ValueError("Invalid history cursor")
    numbers = tuple(sorted(set(scope["phone_numbers"])))
    summary = dict.fromkeys(("active", "available", "in_use", "overdue", "inactive", "unavailable"), 0)
    phones, current, history, next_before_id = [], [], [], None
    if numbers:
        now = business_now()
        slots = ",".join(["%s"] * len(numbers))
        customer = scope["customer_key"]
        params = (organization_id, customer, *numbers)
        register = _register(cursor, organization_id, numbers, slots, customer)
        cursor.execute(
            f"SELECT {_ASSIGNMENT_FIELDS} {_SCOPED_ASSIGNMENTS} AND a.active_phone IN ({slots})",
            params,
        )
        assignments = {row["phone_number"]: _serialize(row, now) for row in cursor.fetchall()}
        for number in numbers:
            stored = register.get(number, {})
            active = bool(stored.get("active", True))
            assignment = assignments.get(number)
            # A vacant phone and one occupied by an unscoped checkout are
            # indistinguishable. Reading real availability would reveal when
            # an unscoped checkout starts or ends, including via the totals.
            status = assignment["status"] if assignment else ("unavailable" if active else "inactive")
            phones.append({
                "phone_number": number,
                "active": active,
                "recording_username": stored.get("recording_username"),
                "assigned_employee_name": stored.get("assigned_employee_name"),
                "status": status,
                "assignment": assignment,
            })
            summary["active" if active else "inactive"] += 1
            if assignment:
                current.append(assignment)
                summary["in_use"] += 1
                summary["overdue"] += status == "overdue"
            elif status == "unavailable":
                summary["unavailable"] += 1

        if not summary_only:
            scoped = f"{_SCOPED_ASSIGNMENTS} AND a.phone_number IN ({slots})"
            history, next_before_id = _history(cursor, scoped, params, filters, now, before_id)

    return {
        "phones": phones,
        "summary": summary,
        "current": current,
        "history": history,
        "next_before_id": next_before_id,
    }
