"""On-demand employee drawer payload.

Built from the already assembled Supervisor day. It does not recalculate
completions, weights, sessions, or approvals.
"""

from __future__ import annotations

from typing import Any, Mapping


def _matches(employee: Mapping[str, Any], *, user_id: Any, name: str) -> bool:
    if user_id not in (None, "") and employee.get("user_id") is not None:
        try:
            return int(employee.get("user_id")) == int(user_id)
        except (TypeError, ValueError):
            return False
    wanted = str(name or "").strip().casefold()
    return bool(wanted) and str(employee.get("employee") or "").strip().casefold() == wanted


def employee_detail(day: Mapping[str, Any], *, user_id: Any = None, name: str = "") -> dict[str, Any] | None:
    employees = [row for row in (day.get("employees") or []) if isinstance(row, Mapping)]
    matches = [row for row in employees if _matches(row, user_id=user_id, name=name)]
    if len(matches) != 1:
        return None
    employee = dict(matches[0])
    employee_name = str(employee.get("employee") or "").strip().casefold()
    bags = [
        dict(bag)
        for bag in ((day.get("reconciliation") or {}).get("bags") or [])
        if isinstance(bag, Mapping) and str(bag.get("employee") or "").strip().casefold() == employee_name
    ]
    bags.sort(key=lambda bag: (str(bag.get("completion_at") or ""), str(bag.get("bag_id") or "")))
    times = [str(bag.get("completion_at")) for bag in bags if bag.get("completion_at")]
    outside = [bag for bag in bags if bag.get("primary_category") == "outside_session"]
    adjustments = []
    for session in employee.get("sessions") or []:
        adjustments.extend(session.get("adjustments") or [])
    return {
        "date_et": day.get("date_et"),
        "timezone": "America/New_York",
        "employee": employee,
        "orders": bags,
        "outside_session_orders": outside,
        "first_completion_at": times[0] if times else employee.get("first_completion_at"),
        "last_completion_at": times[-1] if times else employee.get("last_completion_at"),
        "order_count": len(bags),
        "order_pounds": round(sum(float(bag.get("pounds") or 0) for bag in bags), 4),
    }
