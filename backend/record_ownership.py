"""Organization ownership for checkout and attendance rows.

New rows record the authenticated caller's organization only when the order
or employee is verified to belong to that same organization. Historical rows
whose owner cannot be proven stay NULL. They are not deleted or reassigned.
"""

from __future__ import annotations

from backend.ta_helpers import table_has_column


def require_same_organization(owner_org, caller_org):
    """Return the shared organization id, or None when ownership is not proven."""
    if owner_org is None or caller_org is None:
        return None
    try:
        owner = int(owner_org)
        caller = int(caller_org)
    except (TypeError, ValueError):
        return None
    if owner <= 0 or owner != caller:
        return None
    return owner


def organization_column_clause(cursor, table, alias=""):
    """SQL fragment and whether the organization column is present."""
    if not table_has_column(cursor, table, "organization_id"):
        return "", False
    prefix = f"{alias}." if alias else ""
    return f" AND {prefix}organization_id = %s", True


def insert_checkout_log(
    cursor, order, employee, organization_id, table="checkout_log", checked_out_by=None
):
    """Insert one checkout. The organization column is written when it exists.

    checked_out_by is the authenticated user id. Existing rows are not updated.
    """
    owned = require_same_organization(organization_id, organization_id)
    if owned is None:
        raise ValueError("checkout organization is not proven")
    columns = ["order_id", "name", "weight", "service", "rush_date", "employee"]
    values = [
        order["id"],
        order.get("name_clean"),
        order.get("weight_num"),
        order.get("service_type"),
        order.get("date_clean"),
        employee,
    ]
    if table_has_column(cursor, table, "organization_id"):
        columns.append("organization_id")
        values.append(owned)
    if table_has_column(cursor, table, "checked_out_by"):
        columns.append("checked_out_by")
        values.append(None if checked_out_by in (None, "") else str(checked_out_by)[:100])
    placeholders = ", ".join(["%s"] * len(values))
    cursor.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
        tuple(values),
    )


def backfill_checkout_organization(cursor, checkout_table="checkout_log"):
    """Copy organization_id from a matching order. Unmatched rows stay NULL."""
    cursor.execute(
        f"""
        UPDATE {checkout_table} c
        INNER JOIN orders_staging o ON o.id = c.order_id
        SET c.organization_id = o.organization_id
        WHERE c.organization_id IS NULL
          AND o.organization_id IS NOT NULL
        """
    )
    from_staging = int(cursor.rowcount or 0)
    from_final = 0
    if table_has_column(cursor, "orders_final", "organization_id"):
        cursor.execute(
            f"""
            UPDATE {checkout_table} c
            INNER JOIN orders_final f ON f.id = c.order_id
            SET c.organization_id = f.organization_id
            WHERE c.organization_id IS NULL
              AND f.organization_id IS NOT NULL
            """
        )
        from_final = int(cursor.rowcount or 0)
    return {"from_staging": from_staging, "from_final": from_final}


def backfill_attendance_organization(cursor, attendance_table="attendance_events"):
    """Copy organization_id from the employee user. Missing users stay NULL."""
    cursor.execute(
        f"""
        UPDATE {attendance_table} a
        INNER JOIN users u ON u.id = a.employee_id
        SET a.organization_id = u.organization_id
        WHERE a.organization_id IS NULL
          AND u.organization_id IS NOT NULL
        """
    )
    return {"from_users": int(cursor.rowcount or 0)}
