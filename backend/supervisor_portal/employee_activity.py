"""On-demand employee scans and tasks for Supervisor Performance.

Scan rows come from the existing production scan table, resolved through the
existing Rinse-to-user map. Task rows come from the existing task activity
table. This module does not calculate productivity and does not match by a
guessed name.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from backend.supervisor_portal.employee_identity import load_identity_maps, rinse_names_for_user, user_id_for_rinse_name
from backend.ta_helpers import json_safe, table_exists

TASK_DURATION_NOTE = (
    "A task is placed on the shift timeline only when the task record has both "
    "a start and an end. Scheduled time, completion time, and verification time "
    "are not treated as the task duration."
)


def _stage_for_purpose(purpose: str | None) -> tuple[str, str]:
    from backend.rinse_scan_purpose import (
        is_complete_cleaning_purpose,
        is_drying_purpose,
        is_start_cleaning_purpose,
        is_weight_entry_purpose,
        normalize_scan_purpose,
    )

    raw = str(purpose or "").strip()
    normalized = normalize_scan_purpose(raw)
    if is_weight_entry_purpose(raw):
        return "weighing", "Weighing"
    if is_start_cleaning_purpose(raw):
        return "washing", "Washing"
    if is_drying_purpose(raw):
        return "drying", "Drying"
    if is_complete_cleaning_purpose(raw) or "fold" in normalized:
        return "folder", "Folding"
    if "sort" in normalized:
        return "sorting", "Sorting"
    return normalized or "scan", raw or "Scan"


def _scan_rows_for_names(cursor, organization_id: int, selected_date: date, rinse_names: list[str]) -> list[dict[str, Any]]:
    if not rinse_names or not table_exists(cursor, "rinse_bag_scan_events"):
        return []
    next_day = selected_date + timedelta(days=1)
    placeholders = ",".join(["%s"] * len(rinse_names))
    cursor.execute(
        f"""
        SELECT bag_id, user_name, purpose, scanned_at_parsed, rack
        FROM rinse_bag_scan_events
        WHERE organization_id=%s
          AND scanned_at_parsed >= %s
          AND scanned_at_parsed < %s
          AND user_name IN ({placeholders})
        ORDER BY scanned_at_parsed ASC, id ASC
        """,
        (int(organization_id), f"{selected_date.isoformat()} 00:00:00", f"{next_day.isoformat()} 00:00:00", *rinse_names),
    )
    rows = []
    for row in cursor.fetchall() or []:
        stage, label = _stage_for_purpose(row.get("purpose"))
        stamp = row.get("scanned_at_parsed")
        rows.append(
            {
                "time_et": stamp.isoformat(sep=" ") if hasattr(stamp, "isoformat") else stamp,
                "end_et": None,
                "bag_id": row.get("bag_id"),
                "stage": stage,
                "stage_label": label,
                "employee": row.get("user_name"),
                "status": None,
                "confidence": None,
                "purpose": row.get("purpose"),
                "rack": row.get("rack"),
            }
        )
    return rows


def _task_rows_for_user(cursor, organization_id: int, selected_date: date, user_id: int) -> list[dict[str, Any]]:
    if not table_exists(cursor, "cleaning_task_activities"):
        return []
    from backend.ta_helpers import table_has_column

    void_clause = " AND voided_at IS NULL" if table_has_column(cursor, "cleaning_task_activities", "voided_at") else ""
    kind_sel = ", activity_kind, parent_activity_id" if table_has_column(cursor, "cleaning_task_activities", "activity_kind") else ""
    cursor.execute(
        f"""
        SELECT id, role, status, started_at, ended_at, duration_seconds{kind_sel}
        FROM cleaning_task_activities
        WHERE organization_id=%s AND business_date=%s AND user_id=%s{void_clause}
        ORDER BY started_at ASC, id ASC
        """,
        (int(organization_id), selected_date, int(user_id)),
    )
    fetched = list(cursor.fetchall() or [])
    rows = []
    from backend.cleaning_task_activity import _role_catalog, _role_label

    catalog = _role_catalog(cursor, int(organization_id))
    for row in fetched:
        if str(row.get("activity_kind") or "") == "group_item":
            continue
        started = row.get("started_at")
        ended = row.get("ended_at")
        known = bool(started and ended and str(started) != str(ended))
        rows.append(
            {
                "assignment_key": f"activity-{row.get('id')}",
                "task": _role_label(row.get("role"), catalog) or row.get("role"),
                "status": row.get("status"),
                "verification_status": None,
                "assigned_employees": [],
                "started_at": started.isoformat(sep=" ") if hasattr(started, "isoformat") else started,
                "ended_at": ended.isoformat(sep=" ") if hasattr(ended, "isoformat") else ended,
                "duration_seconds": row.get("duration_seconds") if known else None,
                "duration_known": known,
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
    maps = load_identity_maps(cursor, organization_id)
    resolved_user = int(user_id) if user_id is not None else user_id_for_rinse_name(maps, employee)
    rinse_names = rinse_names_for_user(maps, resolved_user)
    scans = _scan_rows_for_names(cursor, organization_id, selected_date, rinse_names)
    tasks = _task_rows_for_user(cursor, organization_id, selected_date, resolved_user) if resolved_user is not None else []
    identity_status = "mapped" if resolved_user is not None and rinse_names else (
        "mapped_without_rinse_name" if resolved_user is not None else "unmatched"
    )
    return json_safe(
        {
            "date_et": selected_date.isoformat(),
            "employee": employee,
            "user_id": resolved_user,
            "rinse_names": rinse_names,
            "identity_status": identity_status,
            "scans": scans,
            "tasks": tasks,
            "task_duration_note": TASK_DURATION_NOTE,
            "scan_count": len(scans),
            "task_count": len(tasks),
            "tasks_with_duration": sum(1 for row in tasks if row.get("duration_known")),
            "stage_counts": {
                stage: sum(1 for row in scans if row.get("stage") == stage)
                for stage in ("weighing", "sorting", "washing", "drying", "folder")
            },
        }
    )


# Kept for existing unit tests that still describe chronology grouping.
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


def _task_rows(assignments: list[dict[str, Any]], user_id: int | None, employee: str) -> list[dict[str, Any]]:
    wanted_name = str(employee or "").strip().casefold()
    rows: list[dict[str, Any]] = []
    for assignment in assignments or []:
        people = [str(name) for name in (assignment.get("assigned_employees") or [])]
        if wanted_name and people and wanted_name not in {name.casefold() for name in people} and user_id is None:
            continue
        started = ended = duration = None
        for contribution in assignment.get("contributions") or []:
            activity = contribution.get("activity") if isinstance(contribution.get("activity"), dict) else {}
            if str(activity.get("timestamp_kind") or "work_interval") == "checklist_checkoff":
                continue
            if activity.get("started_at") and activity.get("ended_at") and str(activity.get("started_at")) != str(activity.get("ended_at")):
                started = activity.get("started_at")
                ended = activity.get("ended_at")
                duration = activity.get("duration_seconds")
                break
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
