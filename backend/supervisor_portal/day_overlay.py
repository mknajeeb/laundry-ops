"""Apply one session decision to an already assembled Supervisor day.

Hours, pounds, bags, and rates stay the measurements from the last day load.
This module only reapplies publication status through the same assembly rules.
It does not rebuild folder performance.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date
from typing import Any, Mapping

from backend.supervisor_portal.rinse_reporting import adjusted_reporting_rate, outstanding_exceptions
from backend.supervisor_portal.service import assemble_supervisor_day

_STATUS = {
    "approve": "APPROVED",
    "exclude": "EXCLUDED",
    "return": "UNAPPROVED",
}

_ROSTER_KEYS = (
    "payroll_name",
    "rinse_names",
    "recorded_attendance_hours",
    "scan_count",
    "task_count",
    "roster_sources",
    "role_label",
    "productivity_status",
    "rinse_adjustment_percent",
    "rinse_adjustment_reason",
    "rinse_adjustment_id",
    "rinse_publication_status",
)


def overlay_session_decision(payload: Mapping[str, Any], session_id: str, action: str) -> dict[str, Any]:
    status = _STATUS.get(str(action or "").strip().lower())
    if status is None:
        raise ValueError("Action must be approve, exclude, or return")
    wanted = str(session_id or "")
    if not wanted:
        raise ValueError("Session is required")

    day = deepcopy(dict(payload))
    found = False
    for employee in day.get("employees") or []:
        for session in employee.get("sessions") or []:
            if str(session.get("session_id") or "") != wanted:
                continue
            session["publication_status"] = status
            session["excluded"] = status == "EXCLUDED"
            session["counts_toward_approved"] = status == "APPROVED"
            session["approval_source"] = "Manual" if status in {"APPROVED", "EXCLUDED"} else None
            found = True
    if not found:
        raise ValueError("Session was not on this business day")

    adjustments = [dict(row) for row in (day.get("adjustments") or []) if isinstance(row, Mapping)]
    if status == "EXCLUDED":
        if not any(
            str(row.get("session_id") or "") == wanted
            and str(row.get("kind") or "") == "exclude"
            and not row.get("reversed_at")
            for row in adjustments
        ):
            adjustments.append({"kind": "exclude", "session_id": wanted, "reason": ""})
    elif status == "UNAPPROVED":
        for row in adjustments:
            if str(row.get("session_id") or "") == wanted and str(row.get("kind") or "") == "exclude" and not row.get("reversed_at"):
                row["reversed_at"] = "overlay"

    rebuilt = assemble_supervisor_day(
        selected_date=date.fromisoformat(str(day.get("date_et") or date.today().isoformat())[:10]),
        completed=_completed_from_day(day),
        day=_folder_day_from_payload(day),
        adjustments=adjustments,
        auto_approval_threshold=(day.get("auto_approve") or {}).get("threshold_lbs_per_hour"),
        scoring_target=day.get("scoring_target_lbs_per_hour"),
        auto_approve_enabled=bool((day.get("auto_approve") or {}).get("enabled")),
    )
    return _merge_overlay(day, rebuilt, adjustments)


def _completed_from_day(day: Mapping[str, Any]) -> list[dict[str, Any]]:
    completed = []
    for bag in ((day.get("reconciliation") or {}).get("bags") or []):
        if not isinstance(bag, Mapping):
            continue
        flags = bag.get("secondary_flags") or []
        completed.append(
            {
                "bag_id": bag.get("bag_id"),
                "pounds": bag.get("pounds"),
                "completion_at": bag.get("completion_at"),
                "order_id": bag.get("order_id"),
                "order_instance_id": bag.get("order_instance_id"),
                "order_ids": bag.get("order_ids") or [],
                "employee": bag.get("employee"),
                "qualifying_fold": bag.get("primary_category") != "nonqualifying" and "nonqualifying" not in flags,
            }
        )
    return completed


def _folder_day_from_payload(day: Mapping[str, Any]) -> dict[str, Any]:
    bags = [bag for bag in ((day.get("reconciliation") or {}).get("bags") or []) if isinstance(bag, Mapping)]
    employees = []
    for employee in day.get("employees") or []:
        if not isinstance(employee, Mapping):
            continue
        sessions = []
        for session in employee.get("sessions") or []:
            if not isinstance(session, Mapping):
                continue
            sid = str(session.get("session_id") or "")
            orders = [
                {
                    "bag_id": bag.get("bag_id"),
                    "pre_lbs": bag.get("pounds"),
                    "credited_weight_lbs": bag.get("pounds"),
                    "completion_at": bag.get("completion_at"),
                    "order_instance_id": bag.get("order_instance_id"),
                }
                for bag in bags
                if sid and (str(bag.get("session_id") or "") == sid or sid in [str(item) for item in (bag.get("session_ids") or [])])
            ]
            sessions.append(
                {
                    "session_id": session.get("session_id"),
                    "session_code": session.get("session_code"),
                    "start_time": session.get("start_time"),
                    "end_time": session.get("end_time"),
                    "role_status": session.get("role_status"),
                    "publication_status": session.get("publication_status"),
                    "approval_source": session.get("approval_source"),
                    "is_rate_override": session.get("is_rate_override"),
                    "performance_hours": session.get("original_hours"),
                    "session_hours": session.get("original_hours"),
                    "total_pre_lbs": session.get("original_lbs"),
                    "lbs_per_hour": session.get("original_rate"),
                    "orders_completed": session.get("orders_completed"),
                    "orders": orders,
                    "publication": {
                        "status": session.get("publication_status"),
                        "approval_source": session.get("approval_source"),
                        "is_rate_override": session.get("is_rate_override"),
                    },
                }
            )
        if not sessions and not employee.get("session_count") and employee.get("reported_rate") is None and not employee.get("missing_session"):
            continue
        employees.append(
            {
                "employee": employee.get("employee"),
                "user_id": employee.get("user_id"),
                "sessions": sessions,
                "missing_session": employee.get("missing_session"),
                "review_required": employee.get("review_required"),
                "session_status": employee.get("session_status"),
                "review_orders_completed": employee.get("review_bags"),
                "review_total_pre_lbs": employee.get("review_pounds"),
                "day_publication_status": "EXCLUDED" if employee.get("excluded") and not sessions else None,
            }
        )
    outside = [dict(bag) for bag in bags if bag.get("primary_category") == "outside_session"]
    unmapped = [dict(bag) for bag in bags if bag.get("primary_category") == "unmapped" or "unmapped" in (bag.get("secondary_flags") or [])]
    return {
        "employees": employees,
        "outside_folder_session_orders": outside,
        "needs_attribution_orders": unmapped,
    }


def _merge_overlay(original: dict[str, Any], rebuilt: dict[str, Any], adjustments: list[dict[str, Any]]) -> dict[str, Any]:
    previous = {
        int(row["user_id"]): row
        for row in (original.get("employees") or [])
        if isinstance(row, Mapping) and row.get("user_id") is not None
    }
    rebuilt_ids = set()
    employees = []
    for row in rebuilt.get("employees") or []:
        merged = dict(row)
        uid = merged.get("user_id")
        if uid is not None:
            rebuilt_ids.add(int(uid))
            prior = previous.get(int(uid)) or {}
            for key in _ROSTER_KEYS:
                if key in prior:
                    merged[key] = prior[key]
            percent = prior.get("rinse_adjustment_percent") or 0
            merged["rinse_adjustment_percent"] = percent
            merged["rinse_reporting_rate"] = adjusted_reporting_rate(merged.get("reported_rate"), percent)
            merged["rinse_reporting_adjusted"] = bool(percent)
        employees.append(merged)
    for row in original.get("employees") or []:
        uid = row.get("user_id")
        if uid is None or int(uid) not in rebuilt_ids:
            employees.append(dict(row))
    original.update(rebuilt)
    original["employees"] = employees
    original["adjustments"] = adjustments
    reporting = dict(original.get("rinse_reporting") or {})
    exceptions = outstanding_exceptions(original)
    reporting["exceptions"] = exceptions
    reporting["exception_count"] = sum(int(item["count"]) for item in exceptions)
    reporting["publishing_enabled"] = False
    reporting["partner_access_enabled"] = False
    original["rinse_reporting"] = reporting
    original["below_target"] = [row["employee"] for row in employees if row.get("below_target")]
    return original
