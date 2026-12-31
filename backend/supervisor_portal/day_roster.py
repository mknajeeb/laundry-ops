"""Add attendance and recorded activity to the Supervisor employee list.

Folding productivity stays on the existing day payload. Employees without a
finalized rate keep a blank rate. A missing rate is not stored as zero.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from backend.rinse_folding_et import eastern_now

from backend.supervisor_portal.employee_identity import (
    display_names,
    load_identity_maps,
    user_id_for_rinse_name,
)
from backend.ta_helpers import table_exists


def _blank_employee(user_id: int, display: str, *, source: str) -> dict[str, Any]:
    return {
        "employee": display,
        "user_id": int(user_id),
        "bags": None,
        "pounds": None,
        "completed_bags": None,
        "completed_pounds": None,
        "recorded_hours": None,
        "eligible_hours": None,
        "reported_rate": None,
        "pending_bags": None,
        "pending_pounds": None,
        "pending_hours": None,
        "achievement_percent": None,
        "below_target": False,
        "excluded": False,
        "session_count": 0,
        "sessions": [],
        "missing_session": False,
        "review_required": False,
        "productivity_status": "metrics_not_available",
        "roster_sources": [source],
        "role_label": "Attendance or recorded activity",
    }


def accumulate_attendance(rows: list[dict[str, Any]], *, now_et: datetime) -> tuple[dict[int, float], dict[int, dict[str, Any]]]:
    """Display attendance hours. Open shifts use now. Payable hours are not changed."""
    attendance_hours: dict[int, float] = {}
    attendance_bounds: dict[int, dict[str, Any]] = {}
    for row in rows or []:
        if row.get("user_id") is None or row.get("clock_in_at") is None:
            continue
        start_at = row["clock_in_at"]
        end_at = row["clock_out_at"] or now_et
        if not hasattr(start_at, "timestamp") or not hasattr(end_at, "timestamp"):
            continue
        seconds = (end_at - start_at).total_seconds()
        if seconds <= 0:
            continue
        uid = int(row["user_id"])
        attendance_hours[uid] = round(attendance_hours.get(uid, 0) + seconds / 3600, 2)
        bounds = attendance_bounds.setdefault(
            uid,
            {
                "clock_in_at": start_at,
                "clock_out_at": row.get("clock_out_at"),
                "attendance_open": row.get("clock_out_at") is None,
                "intervals": [],
            },
        )
        bounds.setdefault("intervals", []).append({
            "clock_in_at": start_at,
            "clock_out_at": row.get("clock_out_at"),
        })
        if start_at < bounds["clock_in_at"]:
            bounds["clock_in_at"] = start_at
        if row.get("clock_out_at") is None:
            bounds["attendance_open"] = True
            bounds["clock_out_at"] = None
        elif bounds.get("clock_out_at") is not None and row["clock_out_at"] > bounds["clock_out_at"]:
            bounds["clock_out_at"] = row["clock_out_at"]
    return attendance_hours, attendance_bounds


def _productivity_status(employee: dict[str, Any]) -> str:
    if employee.get("reported_rate") is not None:
        return "finalized"
    pending = any(employee.get(key) not in (None, 0, 0.0) for key in ("pending_bags", "pending_hours", "pending_pounds"))
    if pending:
        return "pending"
    if employee.get("missing_session") or employee.get("review_required"):
        return "data_exception"
    if employee.get("bags") or employee.get("completed_bags") or employee.get("session_count"):
        return "no_eligible_production"
    return employee.get("productivity_status") or "metrics_not_available"


def collect_day_roster_membership(cursor, organization_id: int, selected_date: date, maps: dict[str, Any] | None = None) -> dict[str, Any]:
    """Attendance, scan, and task user ids used by the Supervisor roster."""
    maps = maps if maps is not None else load_identity_maps(cursor, organization_id)
    next_day = selected_date + timedelta(days=1)
    start = f"{selected_date.isoformat()} 00:00:00"
    end = f"{next_day.isoformat()} 00:00:00"

    cursor.execute(
        """
        SELECT DISTINCT s.user_id
        FROM shift_sessions s
        JOIN users u ON u.id = s.user_id
        WHERE u.organization_id=%s
          AND s.clock_in_at >= %s
          AND s.clock_in_at < %s
        """,
        (int(organization_id), start, end),
    )
    attendance_ids = [int(row["user_id"]) for row in cursor.fetchall() or [] if row.get("user_id") is not None]

    scan_user_ids: list[int] = []
    scan_counts: dict[int, int] = {}
    unmatched_scan_names = 0
    unmatched_scan_rows = 0
    unmatched_names: list[dict[str, Any]] = []
    external_names: list[dict[str, Any]] = []
    reviews = {}
    if table_exists(cursor, "rinse_identity_reviews"):
        from backend.rinse_identity_review import NON_EMPLOYEE, list_reviews

        reviews = list_reviews(cursor, organization_id)
    else:
        NON_EMPLOYEE = frozenset()
    if table_exists(cursor, "rinse_bag_scan_events"):
        scan_sql = """
            SELECT TRIM(user_name) AS rinse_name, COUNT(*) AS n
            FROM rinse_bag_scan_events{hint}
            WHERE organization_id=%s
              AND scanned_at_parsed >= %s
              AND scanned_at_parsed < %s
              AND user_name IS NOT NULL
              AND TRIM(user_name) <> ''
            GROUP BY TRIM(user_name)
            """
        try:
            cursor.execute(
                scan_sql.format(hint=" FORCE INDEX (idx_rbse_org_scanned_at)"),
                (int(organization_id), start, end),
            )
        except Exception as exc:
            if "idx_rbse_org_scanned_at" not in str(exc):
                raise
            cursor.execute(scan_sql.format(hint=""), (int(organization_id), start, end))
        for row in cursor.fetchall() or []:
            uid = user_id_for_rinse_name(maps, row.get("rinse_name"))
            if uid is None:
                rinse_name = str(row.get("rinse_name") or "").strip()
                review = reviews.get(rinse_name.casefold()) or {}
                classification = str(review.get("classification") or "unresolved")
                payload = {
                    "rinse_name": rinse_name,
                    "scan_count": int(row.get("n") or 0),
                    "classification": classification,
                }
                if classification in NON_EMPLOYEE:
                    external_names.append(payload)
                    continue
                unmatched_scan_names += 1
                unmatched_scan_rows += int(row.get("n") or 0)
                unmatched_names.append(payload)
                continue
            scan_user_ids.append(uid)
            scan_counts[uid] = scan_counts.get(uid, 0) + int(row.get("n") or 0)

    task_user_ids: list[int] = []
    if table_exists(cursor, "cleaning_task_activities"):
        cursor.execute(
            """
            SELECT DISTINCT user_id
            FROM cleaning_task_activities
            WHERE organization_id=%s AND business_date=%s AND user_id IS NOT NULL
            """,
            (int(organization_id), selected_date),
        )
        task_user_ids = [int(row["user_id"]) for row in cursor.fetchall() or [] if row.get("user_id") is not None]
    return {
        "maps": maps,
        "start": start,
        "end": end,
        "attendance_ids": attendance_ids,
        "scan_user_ids": scan_user_ids,
        "scan_counts": scan_counts,
        "unmatched_scan_names": unmatched_scan_names,
        "unmatched_scan_rows": unmatched_scan_rows,
        "unmatched_names": unmatched_names,
        "external_names": external_names,
        "task_user_ids": task_user_ids,
    }


def employees_working_count(cursor, organization_id: int, selected_date: date, employees: list[dict[str, Any]] | None) -> int:
    """Same people-on-the-floor count as the roster-enriched day, without attaching roster fields."""
    rows = list(employees or [])
    known = {int(row["user_id"]) for row in rows if row.get("user_id") is not None}
    membership = collect_day_roster_membership(cursor, organization_id, selected_date)
    extra = {
        uid
        for uid in (
            list(membership["attendance_ids"])
            + list(membership["scan_user_ids"])
            + list(membership["task_user_ids"])
        )
        if uid not in known
    }
    return len(rows) + len(extra)


def attach_day_roster(cursor, organization_id: int, selected_date: date, payload: dict[str, Any]) -> dict[str, Any]:
    employees = list(payload.get("employees") or [])
    by_user = {int(row["user_id"]): row for row in employees if row.get("user_id") is not None}
    membership = collect_day_roster_membership(cursor, organization_id, selected_date)
    maps = membership["maps"]
    start = membership["start"]
    end = membership["end"]
    attendance_ids = membership["attendance_ids"]
    scan_user_ids = membership["scan_user_ids"]
    scan_counts = membership["scan_counts"]
    unmatched_scan_names = membership["unmatched_scan_names"]
    unmatched_scan_rows = membership["unmatched_scan_rows"]
    unmatched_names = membership.get("unmatched_names") or []
    task_user_ids = membership["task_user_ids"]

    needed = sorted(set(attendance_ids) | set(scan_user_ids) | set(task_user_ids) | set(by_user))
    names = display_names(cursor, organization_id, needed)

    def add_missing(user_id: int, source: str) -> None:
        if user_id in by_user:
            sources = list(by_user[user_id].get("roster_sources") or ["folding"])
            if source not in sources:
                sources.append(source)
            by_user[user_id]["roster_sources"] = sources
            return
        info = names.get(user_id) or {}
        rinse = (maps.get("by_user") or {}).get(user_id) or []
        display = info.get("payroll_name") or (rinse[0] if rinse else f"Employee {user_id}")
        row = _blank_employee(user_id, display, source=source)
        employees.append(row)
        by_user[user_id] = row

    for uid in attendance_ids:
        add_missing(uid, "attendance")
    for uid in scan_user_ids:
        add_missing(uid, "scans")
    for uid in task_user_ids:
        add_missing(uid, "tasks")

    now_et = eastern_now().replace(tzinfo=None)
    cursor.execute(
        """
        SELECT s.user_id, s.clock_in_at, s.clock_out_at
        FROM shift_sessions s
        JOIN users u ON u.id = s.user_id
        WHERE u.organization_id=%s
          AND s.clock_in_at >= %s
          AND s.clock_in_at < %s
        """,
        (int(organization_id), start, end),
    )
    attendance_hours, attendance_bounds = accumulate_attendance(cursor.fetchall() or [], now_et=now_et)

    task_counts: dict[int, int] = {}
    if table_exists(cursor, "cleaning_task_activities"):
        from backend.ta_helpers import table_has_column

        void_clause = " AND voided_at IS NULL" if table_has_column(cursor, "cleaning_task_activities", "voided_at") else ""
        cursor.execute(
            f"""
            SELECT user_id, COUNT(*) AS n
            FROM cleaning_task_activities
            WHERE organization_id=%s AND business_date=%s AND user_id IS NOT NULL{void_clause}
            GROUP BY user_id
            """,
            (int(organization_id), selected_date),
        )
        for row in cursor.fetchall() or []:
            if row.get("user_id") is not None:
                task_counts[int(row["user_id"])] = int(row.get("n") or 0)

    for row in employees:
        uid = row.get("user_id")
        if uid is not None and int(uid) in names:
            row["payroll_name"] = names[int(uid)].get("payroll_name")
            row["rinse_names"] = rinse_names_for_user_safe(maps, int(uid))
        if uid is not None:
            row["recorded_attendance_hours"] = attendance_hours.get(int(uid))
            bounds = attendance_bounds.get(int(uid)) or {}
            row["clock_in_at"] = _iso_bound(bounds.get("clock_in_at"))
            row["clock_out_at"] = _iso_bound(bounds.get("clock_out_at"))
            row["attendance_open"] = bool(bounds.get("attendance_open"))
            row["attendance_intervals"] = [
                {
                    "clock_in_at": _iso_bound(item.get("clock_in_at")),
                    "clock_out_at": _iso_bound(item.get("clock_out_at")),
                }
                for item in (bounds.get("intervals") or [])
            ]
            row["scan_count"] = scan_counts.get(int(uid), 0)
            row["task_count"] = task_counts.get(int(uid), 0)
        row["productivity_status"] = _productivity_status(row)
        if row.get("reported_rate") is None and row.get("productivity_status") != "finalized":
            row["reported_rate"] = None

    payload["employees"] = employees
    payload["identity"] = {
        "canonical_key": "organization_id + users.id",
        "mapping_table": "rinse_folding_user_map",
        "unmatched_scan_names": unmatched_scan_names,
        "unmatched_scan_rows": unmatched_scan_rows,
        "unmatched_names": unmatched_names,
        "external_names": membership.get("external_names") or [],
        "ambiguous_rinse_names": len(maps.get("ambiguous_rinse") or []),
        "mapped_users": len(maps.get("by_user") or {}),
        "mapping_path": "/performance/user-mapping",
    }
    return payload


def rinse_names_for_user_safe(maps: dict[str, Any], user_id: int) -> list[str]:
    return list((maps.get("by_user") or {}).get(int(user_id)) or [])


def _iso_bound(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if value is None:
        return None
    text = str(value).strip()
    return text or None
