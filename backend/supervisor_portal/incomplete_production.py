"""Incomplete production visibility for Supervisor.

These rows are not completed production and are not added to completed,
approved, or pending productivity totals.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.ta_helpers import json_safe, table_exists


def load_incomplete_production(
    cursor,
    organization_id: int,
    selected_date: date,
    *,
    include_bags: bool = True,
) -> dict[str, Any]:
    if not table_exists(cursor, "rinse_shift_monitor_day_bags"):
        return {"count": 0, "bags": [], "note": _NOTE}
    if not include_bags:
        cursor.execute(
            """
            SELECT COUNT(*) AS n
            FROM rinse_shift_monitor_day_bags
            WHERE organization_id=%s
              AND shift_date_et=%s
              AND UPPER(COALESCE(service_type, ''))='WF'
              AND NOT (
                productivity_credit_eligible = 1
                OR (productivity_credit_eligible IS NULL AND effective_status = 'completed')
              )
            """,
            (int(organization_id), selected_date.isoformat()),
        )
        row = cursor.fetchone() or {}
        return json_safe({"count": int(row.get("n") or 0), "bags": [], "note": _NOTE})
    cursor.execute(
        """
        SELECT bag_id, service_type, effective_status, productivity_credit_eligible,
               productivity_employee_name, canonical_completion_employee
        FROM rinse_shift_monitor_day_bags
        WHERE organization_id=%s
          AND shift_date_et=%s
          AND UPPER(COALESCE(service_type, ''))='WF'
          AND NOT (
            productivity_credit_eligible = 1
            OR (productivity_credit_eligible IS NULL AND effective_status = 'completed')
          )
        ORDER BY bag_id
        """,
        (int(organization_id), selected_date.isoformat()),
    )
    bags = []
    for row in cursor.fetchall() or []:
        bags.append({
            "bag_id": str(row.get("bag_id") or ""),
            "service_type": row.get("service_type"),
            "status": row.get("effective_status"),
            "employee": row.get("productivity_employee_name") or row.get("canonical_completion_employee"),
            "completed": False,
        })
    return json_safe({
        "count": len(bags),
        "bags": bags,
        "note": _NOTE,
    })


_NOTE = (
    "Incomplete Wash & Fold bags are listed for follow-up. "
    "They are not completed production and are not included in approved or pending productivity."
)
