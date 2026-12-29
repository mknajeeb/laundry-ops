"""On-demand employee scans and tasks for Supervisor Performance.

Scan rows come from the existing chronology builder. Task rows come from the
existing task dashboard. This module does not calculate productivity.
"""

from __future__ import annotations

from datetime import date
from typing import Any

TASK_DURATION_NOTE = (
    "A task is placed on the shift timeline only when the task record has both "
    "a start and an end. Scheduled time, completion time, and verification time "
    "are not treated as the task duration."
)


def _scan_rows(payload: dict[str, Any], employee: str) -> list[dict[str, Any]]:
    wanted = str(employee or "").strip().casefold()
    rows: list[dict[str, Any]] = []
    for group in payload.get("employee_groups") or []:
        name = str(group.get("employee") or "").strip()
        if wanted and name.casefold() != wanted:
            continue
        for activity in group.get("activities") or []:
            rows.append(
                {
                    "time_et": activity.get("time_et"),
                    "end_et": activity.get("end_et"),
                    "bag_id": activity.get("bag_id"),
                    "stage": activity.get("activity_type"),
                    "stage_label": activity.get("activity_label") or activity.get("activity_type"),
                    "employee": activity.get("employee") or name,
                    "status": activity.get("status"),
                    "confidence": activity.get("confidence"),
                    "weight_lbs": activity.get("weight_lbs"),
                }
            )
    rows.sort(key=lambda row: str(row.get("time_et") or ""))
    return rows


def _work_interval(activity: dict[str, Any] | None) -> tuple[Any, Any, Any] | None:
    if not isinstance(activity, dict):
        return None
    if str(activity.get("timestamp_kind") or "work_interval") == "checklist_checkoff":
        return None
    started = activity.get("started_at")
    ended = activity.get("ended_at")
    if not started or not ended or str(started) == str(ended):
        return None
    return started, ended, activity.get("duration_seconds")


def _task_rows(assignments: list[dict[str, Any]], user_id: int | None, employee: str) -> list[dict[str, Any]]:
    wanted_name = str(employee or "").strip().casefold()
    rows: list[dict[str, Any]] = []
    for assignment in assignments or []:
        people = [str(name) for name in (assignment.get("assigned_employees") or [])]
        contributions = list(assignment.get("contributions") or [])
        matched = None
        if user_id is not None:
            for contribution in contributions:
                try:
                    contrib_id = int(contribution.get("employee_id") or contribution.get("user_id") or 0)
                except (TypeError, ValueError):
                    contrib_id = 0
                if contrib_id == int(user_id):
                    matched = contribution
                    break
            if matched is None and wanted_name and wanted_name not in {name.casefold() for name in people}:
                continue
        elif wanted_name and people and wanted_name not in {name.casefold() for name in people}:
            continue
        interval = _work_interval((matched or {}).get("activity") if matched else None)
        if interval is None and matched is None:
            for contribution in contributions:
                interval = _work_interval(contribution.get("activity") if isinstance(contribution, dict) else None)
                if interval is not None:
                    break
        started, ended, duration = interval if interval else (None, None, None)
        rows.append(
            {
                "assignment_key": assignment.get("assignment_key"),
                "task": assignment.get("role_label") or assignment.get("role"),
                "status": assignment.get("status_label") or assignment.get("status"),
                "verification_status": assignment.get("verification_status"),
                "assigned_employees": people,
                "started_at": started,
                "ended_at": ended,
                "duration_seconds": duration,
                "duration_known": bool(started and ended),
            }
        )
    return rows


def employee_activity(
    cursor,
    organization_id: int,
    *,
    selected_date: date,
    employee: str,
    user_id: int | None = None,
) -> dict[str, Any]:
    from backend.cleaning_task_activity import dashboard_summary
    from backend.rinse_scan_chronology import build_scan_chronology_payload
    from backend.rinse_scan_time import json_safe_rinse
    from backend.ta_helpers import json_safe

    scans_payload = build_scan_chronology_payload(
        cursor,
        int(organization_id),
        selected_date_et=selected_date,
        stage="user_activity",
        employee_filter=str(employee or "").strip() or None,
    )
    tasks_payload = dashboard_summary(
        cursor,
        int(organization_id),
        business_date=selected_date,
        user_id=int(user_id) if user_id is not None else None,
    )
    scans = _scan_rows(scans_payload, employee)
    tasks = _task_rows(tasks_payload.get("shared_assignments") or [], user_id, employee)
    return json_safe(
        json_safe_rinse(
            {
                "date_et": selected_date.isoformat(),
                "employee": employee,
                "user_id": user_id,
                "scans": scans,
                "tasks": tasks,
                "task_duration_note": TASK_DURATION_NOTE,
                "scan_count": len(scans),
                "task_count": len(tasks),
                "tasks_with_duration": sum(1 for row in tasks if row.get("duration_known")),
                "stage_counts": {
                    stage: sum(1 for row in scans if row.get("stage") == stage)
                    for stage in ("weighing", "sorting", "washing", "drying", "folder", "post_processing_weight")
                },
            }
        )
    )
