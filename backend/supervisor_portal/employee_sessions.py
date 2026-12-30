"""Read the same attendance, role-session, and break rows Payroll uses.

This reader skips pay-rate and overtime enrichment. It does not calculate
productivity and it does not write.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.payroll_operations import (
    _attach_role_segments_to_time_records,
    _date_end_exclusive_dt,
    _date_start_dt,
    time_record_status,
)
from backend.payroll_time_record_breaks import attach_breaks_to_time_records
from backend.ta_helpers import json_safe, table_has_column


def employee_sessions(conn, organization_id: int, *, user_id: int, selected_date: date) -> dict[str, Any]:
    day = selected_date.isoformat()
    cursor = conn.cursor(dictionary=True)
    has_org = table_has_column(cursor, "shift_sessions", "organization_id")
    has_approved = table_has_column(cursor, "shift_sessions", "payroll_hours_approved")
    has_override = table_has_column(cursor, "shift_sessions", "manual_override")
    has_review = table_has_column(cursor, "payroll_cycles", "review_state")
    org_clause = "s.organization_id = %s" if has_org else "u.organization_id = %s"
    approved_sel = ", s.payroll_hours_approved" if has_approved else ", 0 AS payroll_hours_approved"
    override_sel = ", s.manual_override" if has_override else ", 0 AS manual_override"
    review_sel = ", pc.review_state AS payroll_cycle_review_state" if has_review else ", NULL AS payroll_cycle_review_state"
    cursor.execute(
        f"""
        SELECT s.id, s.user_id, s.clock_in_at, s.clock_out_at, s.status
               {approved_sel}{override_sel}{review_sel}
        FROM shift_sessions s
        JOIN users u ON u.id = s.user_id
        JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
        WHERE {org_clause}
          AND s.user_id = %s
          AND u.organization_id = %s
          AND s.clock_in_at >= %s
          AND s.clock_in_at < %s
        ORDER BY s.clock_in_at ASC, s.id ASC
        """,
        (
            int(organization_id),
            int(user_id),
            int(organization_id),
            _date_start_dt(day),
            _date_end_exclusive_dt(day),
        ),
    )
    items = []
    for row in cursor.fetchall() or []:
        items.append(
            json_safe(
                {
                    "id": row["id"],
                    "user_id": row["user_id"],
                    "clock_in_at": row.get("clock_in_at"),
                    "clock_out_at": row.get("clock_out_at"),
                    "status": time_record_status(row),
                    "payroll_hours_approved": bool(row.get("payroll_hours_approved")),
                }
            )
        )
    _attach_role_segments_to_time_records(conn, items)
    attach_breaks_to_time_records(conn, items)
    from backend.supervisor_portal.employee_activity import _task_rows_for_user

    from backend.payroll_operations import _tasks_for_shift

    tasks = _task_rows_for_user(cursor, organization_id, selected_date, int(user_id))
    for item in items:
        item["tasks"] = _tasks_for_shift(tasks, item)
    return {"items": items, "user_id": int(user_id), "date": selected_date.isoformat(), "tasks": tasks}
