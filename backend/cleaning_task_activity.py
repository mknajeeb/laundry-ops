"""PIN Tasks execution on top of weekly schedule assignments.

Assignments stay in ``planned_weekly_schedule_responsibilities``. This module
tracks per-employee start/complete timers, optional verification, inputs, and
dashboard metrics without changing payroll clock-in/out.

Table names retain the ``cleaning_task_*`` prefix for backward compatibility.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Optional, Sequence

from backend.business_time import business_now, business_today
from backend.payroll_identity import eastern_now_naive
from backend.planned_weekly_schedule import normalize_week_start
from backend.planned_weekly_schedule_responsibilities import (
    assignment_key,
    ensure_responsibilities_table,
    list_week_responsibilities,
)
from backend.planned_weekly_schedule_task_timing import TIMING_LABELS, timing_display
from backend.ta_helpers import (
    invalidate_table_schema,
    once_per_cursor,
    remember_column,
    table_exists,
    table_has_column,
)
from backend.task_catalog import (
    COMPLETION_INPUT,
    COMPLETION_SIMPLE,
    VERIFY_EMPLOYEE,
    VERIFY_NONE,
    VERIFY_ROLE,
    VERIFY_SCHEDULE_ROLE,
    VERIFY_SUPERVISOR,
    VERIFY_TIMING_LATER_SHIFT,
    VERIFY_TIMING_NEXT_DAY,
    get_task_definition,
    list_categories,
    list_task_definitions,
    seed_builtin_categories,
    validate_completion_input,
    TaskCatalogError,
)
from backend.weekly_schedule_roles import catalog_index, is_task_role, list_role_catalog

TABLE = "cleaning_task_activities"
EVENTS = "cleaning_task_activity_events"


def _role_catalog(cursor, organization_id: int) -> dict[str, dict[str, Any]]:
    oid = int(organization_id)
    store = getattr(cursor, "_vw_role_catalog", None)
    if isinstance(store, dict) and oid in store:
        return store[oid]
    catalog = catalog_index(list_role_catalog(cursor, oid))
    if not isinstance(store, dict):
        store = {}
        try:
            setattr(cursor, "_vw_role_catalog", store)
        except Exception:
            return catalog
    store[oid] = catalog
    return catalog


def _role_label(code: Any, catalog: Mapping[str, Mapping[str, Any]] | None = None) -> str:
    key = str(code or "").strip()
    if not key:
        return ""
    info = (catalog or {}).get(key) or {}
    return str(info.get("name") or key).strip() or key


def _minutes(value: Any) -> int | None:
    text = str(value or "")[:5]
    if len(text) < 4 or ":" not in text:
        return None
    try:
        hour, minute = int(text[:2]), int(text[3:5])
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute

STATUS_IN_PROGRESS = "in_progress"
STATUS_PENDING_APPROVAL = "pending_approval"  # pending verification
STATUS_APPROVED = "approved"  # verified
STATUS_COMPLETED = "completed"  # done, no verification required
STATUS_REJECTED = "rejected"
STATUS_CANCELLED = "cancelled"

ACTIVE_STATUSES = frozenset({STATUS_IN_PROGRESS})
COMPLETED_STATUSES = frozenset(
    {STATUS_PENDING_APPROVAL, STATUS_APPROVED, STATUS_REJECTED, STATUS_COMPLETED}
)
TERMINAL_OK_STATUSES = frozenset({STATUS_APPROVED, STATUS_COMPLETED})
OPEN_OR_PENDING = frozenset({STATUS_IN_PROGRESS, STATUS_PENDING_APPROVAL})

DISPLAY_PENDING = "pending"
DISPLAY_IN_PROGRESS = "in_progress"
DISPLAY_PENDING_APPROVAL = "pending_approval"  # UI: Waiting for Verification
DISPLAY_APPROVED = "approved"  # UI: Verified
DISPLAY_COMPLETED = "completed"
DISPLAY_REJECTED = "rejected"
DISPLAY_OVERDUE = "overdue"

_ACTIVITY_EXTRA_COLUMNS: tuple[tuple[str, str], ...] = (
    ("category_code", "VARCHAR(40) NULL"),
    ("completion_type", "VARCHAR(32) NULL"),
    ("timer_enabled", "TINYINT(1) NULL"),
    ("verification_required", "TINYINT(1) NULL"),
    ("verification_method", "VARCHAR(32) NULL"),
    ("verification_timing", "VARCHAR(32) NULL"),
    ("completion_input_json", "TEXT NULL"),
    ("checklist_id", "INT NULL"),
    ("parent_activity_id", "BIGINT NULL"),
    ("activity_kind", "VARCHAR(20) NULL"),
    ("completion_source", "VARCHAR(32) NOT NULL DEFAULT 'pin'"),
    ("recorded_by_user_id", "INT NULL"),
    ("manual_reason", "VARCHAR(500) NULL"),
    ("manual_remarks", "VARCHAR(1000) NULL"),
    ("times_manual", "TINYINT(1) NOT NULL DEFAULT 0"),
)


class CleaningTaskError(Exception):
    def __init__(self, message: str, *, status: int = 400, payload: Optional[dict] = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.payload = payload or {}


@once_per_cursor("cleaning_task_activity")
def ensure_cleaning_task_activity_tables(cursor) -> None:
    activities_ready = table_exists(cursor, TABLE)
    events_ready = table_exists(cursor, EVENTS)
    if not activities_ready:
        cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
          id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          responsibility_id INT NOT NULL,
          assignment_group_id VARCHAR(36) NULL,
          user_id INT NOT NULL,
          shift_session_id INT NULL,
          business_date DATE NOT NULL,
          role VARCHAR(64) NOT NULL,
          timing_mode VARCHAR(20) NOT NULL DEFAULT 'anytime',
          planned_start_time TIME NULL,
          status VARCHAR(32) NOT NULL,
          started_at DATETIME NOT NULL,
          ended_at DATETIME NULL,
          duration_seconds INT NULL,
          paused_category_id INT NULL,
          paused_role_id INT NULL,
          approved_by_user_id INT NULL,
          approved_at DATETIME NULL,
          rejection_reason VARCHAR(500) NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
          INDEX idx_cta_org_date (organization_id, business_date),
          INDEX idx_cta_org_user_date (organization_id, user_id, business_date),
          INDEX idx_cta_org_status (organization_id, status),
          INDEX idx_cta_resp (responsibility_id),
          INDEX idx_cta_open_user (organization_id, user_id, status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
        )
        invalidate_table_schema(TABLE)
    if not events_ready:
        cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {EVENTS} (
          id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          activity_id BIGINT NOT NULL,
          event_type VARCHAR(40) NOT NULL,
          actor_user_id INT NULL,
          payload_json TEXT NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          INDEX idx_ctae_activity (activity_id),
          INDEX idx_ctae_org (organization_id, created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
        )
        invalidate_table_schema(EVENTS)
    for col, ddl in _ACTIVITY_EXTRA_COLUMNS:
        if not table_has_column(cursor, TABLE, col):
            cursor.execute(f"ALTER TABLE {TABLE} ADD COLUMN {col} {ddl}")
            remember_column(TABLE, col)


def _dow_for_date(day: date) -> int:
    return (day.weekday() + 1) % 7


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(microsecond=0).isoformat(sep=" ")
    text = str(value)
    return text[:19] if text else None


def _serialize_time(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, timedelta):
        total = int(value.total_seconds()) % (24 * 3600)
        hour, rem = divmod(total, 3600)
        minute = rem // 60
        return f"{hour:02d}:{minute:02d}"
    text = str(value)
    if hasattr(value, "strftime"):
        try:
            return value.strftime("%H:%M")
        except Exception:
            pass
    if len(text) >= 4 and ":" in text:
        hour, minute, *_rest = text.split(":")
        try:
            return f"{int(hour):02d}:{int(minute):02d}"
        except ValueError:
            return None
    return None


def _record_event(
    cursor,
    *,
    organization_id: int,
    activity_id: int,
    event_type: str,
    actor_user_id: int | None,
    payload: Mapping[str, Any] | None = None,
) -> None:
    cursor.execute(
        f"""
        INSERT INTO {EVENTS}
          (organization_id, activity_id, event_type, actor_user_id, payload_json)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (
            int(organization_id),
            int(activity_id),
            str(event_type),
            int(actor_user_id) if actor_user_id is not None else None,
            json.dumps(payload or {}, default=str) if payload else None,
        ),
    )


def _display_status(status: str) -> str:
    """Map storage status to operator-facing status labels used in PIN/UI."""
    return {
        STATUS_PENDING_APPROVAL: "pending_verification",
        STATUS_APPROVED: "verified",
        STATUS_COMPLETED: DISPLAY_COMPLETED,
        STATUS_REJECTED: DISPLAY_REJECTED,
        STATUS_IN_PROGRESS: DISPLAY_IN_PROGRESS,
    }.get(str(status or ""), str(status or ""))


def friendly_status_label(status: str | None, *, overdue: bool = False) -> str:
    """Management-facing status wording (never expose raw codes in UI)."""
    if overdue or str(status or "") == DISPLAY_OVERDUE:
        return "Overdue"
    key = _display_status(str(status or ""))
    return {
        "pending": "Not Started",
        "not_started": "Not Started",
        DISPLAY_IN_PROGRESS: "In Progress",
        "pending_verification": "Waiting for Verification",
        DISPLAY_PENDING_APPROVAL: "Waiting for Verification",
        "verified": "Verified",
        DISPLAY_APPROVED: "Verified",
        DISPLAY_COMPLETED: "Completed",
        DISPLAY_REJECTED: "Needs Correction",
        DISPLAY_OVERDUE: "Overdue",
    }.get(key, "Not Started")


def _merge_supervisor_remark(raw: Any, remark: str | None, supervisor_user_id: int, at: datetime) -> dict[str, Any] | None:
    text = str(remark or "").strip()
    if not text:
        return None
    current: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        current = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                current = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            current = {}
    current["supervisor_remark"] = {
        "text": text[:1000],
        "author_user_id": int(supervisor_user_id),
        "at": at.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return current


def _with_employee_remark(validated: Any, remark: str | None, user_id: int, at) -> Any:
    from backend.cleaning_task_shared_execution import _employee_remark_input

    extra = _employee_remark_input(remark, int(user_id), at)
    if not extra:
        return validated
    merged = dict(validated or {})
    merged.update(extra)
    return merged


def _stored_remark(completion_input: Any, key: str) -> dict[str, Any] | None:
    if not isinstance(completion_input, Mapping):
        return None
    raw = completion_input.get(key)
    if not isinstance(raw, Mapping):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    return {
        "text": text[:1000],
        "author_user_id": int(raw["author_user_id"]) if raw.get("author_user_id") is not None else None,
        "author_name": (str(raw.get("author_name") or "").strip() or None),
        "at": str(raw.get("at") or "")[:19] or None,
    }


def _participation_sessions(raw: Any) -> list[dict[str, Any]]:
    if raw in (None, ""):
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []
    out = []
    for item in parsed:
        if not isinstance(item, Mapping):
            continue
        out.append(
            {
                "started_at": str(item.get("started_at") or "")[:19] or None,
                "ended_at": str(item.get("ended_at") or "")[:19] or None,
            }
        )
    return out


def serialize_activity(row: Mapping[str, Any], *, catalog: Mapping[str, Any] | None = None) -> dict[str, Any]:
    mode = str(row.get("timing_mode") or "anytime")
    start = _serialize_time(row.get("planned_start_time"))
    status = str(row.get("status") or "")
    input_raw = row.get("completion_input_json")
    try:
        completion_input = json.loads(input_raw) if input_raw else None
    except (TypeError, ValueError, json.JSONDecodeError):
        completion_input = None
    return {
        "id": int(row.get("id") or 0),
        "organization_id": int(row.get("organization_id") or 0),
        "responsibility_id": int(row.get("responsibility_id") or 0),
        "assignment_group_id": (str(row.get("assignment_group_id") or "").strip() or None),
        "user_id": int(row.get("user_id") or 0),
        "shift_session_id": int(row["shift_session_id"]) if row.get("shift_session_id") is not None else None,
        "business_date": str(row.get("business_date") or "")[:10],
        "role": str(row.get("role") or ""),
        "role_label": _role_label(row.get("role"), catalog),
        "category_code": (str(row.get("category_code") or "").strip() or None),
        "timing_mode": mode,
        "timing_label": timing_display(mode, start) or TIMING_LABELS.get(mode, ""),
        "planned_start_time": start,
        "status": status,
        "display_status": _display_status(status),
        "status_label": friendly_status_label(status),
        "started_at": _serialize_dt(row.get("started_at")),
        "ended_at": _serialize_dt(row.get("ended_at")),
        # Group checklist children stamp started_at=ended_at at check-off; expose clearly.
        "checked_off_at": (
            _serialize_dt(row.get("ended_at") or row.get("started_at"))
            if str(row.get("activity_kind") or "") == "group_item"
            else None
        ),
        "timestamp_kind": (
            "checklist_checkoff"
            if str(row.get("activity_kind") or "") == "group_item"
            else "work_interval"
        ),
        "duration_seconds": (
            None
            if (
                row.get("times_manual") in (1, True)
                and row.get("duration_seconds") is None
            )
            else (int(row["duration_seconds"]) if row.get("duration_seconds") is not None else None)
        ),
        "completion_source": str(row.get("completion_source") or "pin"),
        "completion_source_label": {
            "pin": "Completed via PIN",
            "manual": "Recorded by Supervisor",
            "corrected": "Corrected by Supervisor",
        }.get(str(row.get("completion_source") or "pin").lower(), "Completed via PIN"),
        "recorded_by_user_id": int(row["recorded_by_user_id"])
        if row.get("recorded_by_user_id") is not None
        else None,
        "manual_reason": (str(row.get("manual_reason") or "").strip() or None),
        "manual_remarks": (str(row.get("manual_remarks") or "").strip() or None),
        "employee_remark": _stored_remark(completion_input, "employee_remark"),
        "supervisor_remark": _stored_remark(completion_input, "supervisor_remark"),
        "times_manual": bool(row.get("times_manual")),
        "is_manual_completion": str(row.get("completion_source") or "pin").lower()
        in {"manual", "corrected"},
        "paused_category_id": int(row["paused_category_id"]) if row.get("paused_category_id") is not None else None,
        "paused_role_id": int(row["paused_role_id"]) if row.get("paused_role_id") is not None else None,
        "approved_by_user_id": int(row["approved_by_user_id"])
        if row.get("approved_by_user_id") is not None
        else None,
        "verified_by_user_id": int(row["approved_by_user_id"])
        if row.get("approved_by_user_id") is not None
        else None,
        "approved_at": _serialize_dt(row.get("approved_at")),
        "verified_at": _serialize_dt(row.get("approved_at")),
        "rejection_reason": (str(row.get("rejection_reason") or "").strip() or None),
        "completion_type": (str(row.get("completion_type") or "").strip() or None),
        "timer_enabled": None if row.get("timer_enabled") is None else bool(row.get("timer_enabled")),
        "verification_required": None
        if row.get("verification_required") is None
        else bool(row.get("verification_required")),
        "verification_method": (str(row.get("verification_method") or "").strip() or None),
        "verification_timing": (str(row.get("verification_timing") or "").strip() or None),
        "completion_input": completion_input,
        "checklist_id": int(row["checklist_id"]) if row.get("checklist_id") is not None else None,
        "parent_activity_id": int(row["parent_activity_id"])
        if row.get("parent_activity_id") is not None
        else None,
        "activity_kind": (str(row.get("activity_kind") or "").strip() or None),
        "shared_session_id": int(row["shared_session_id"])
        if row.get("shared_session_id") is not None
        else None,
        "is_activity_group": str(row.get("activity_kind") or "") == "group"
        or str(row.get("role") or "").startswith("agroup_"),
        "execution_mode": "shared" if row.get("shared_session_id") is not None else "individual",
        "voided_at": _serialize_dt(row.get("voided_at")),
        "voided_by_user_id": int(row["voided_by_user_id"])
        if row.get("voided_by_user_id") is not None
        else None,
        "void_reason": (str(row.get("void_reason") or "").strip() or None),
        "is_voided": row.get("voided_at") not in (None, ""),
        "participation_sessions": _participation_sessions(row.get("participation_sessions_json")),
        "superseded_by_activity_id": int(row["superseded_by_activity_id"])
        if row.get("superseded_by_activity_id") is not None
        else None,
    }


def get_open_activity(cursor, organization_id: int, user_id: int) -> dict[str, Any] | None:
    ensure_cleaning_task_activity_tables(cursor)
    cursor.execute(
        f"""
        SELECT *
        FROM {TABLE}
        WHERE organization_id = %s AND user_id = %s AND status = %s
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(organization_id), int(user_id), STATUS_IN_PROGRESS),
    )
    row = cursor.fetchone()
    return row if isinstance(row, dict) else None


def get_activity(cursor, organization_id: int, activity_id: int, *, for_update: bool = False) -> dict[str, Any] | None:
    ensure_cleaning_task_activity_tables(cursor)
    cursor.execute(
        f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s AND id = %s
        LIMIT 1 {'FOR UPDATE' if for_update else ''}
        """,
        (int(organization_id), int(activity_id)),
    )
    row = cursor.fetchone()
    return row if isinstance(row, dict) else None


def _day_responsibilities(
    cursor,
    organization_id: int,
    *,
    business_date: date,
    user_id: int | None = None,
    include_inactive_open_week: bool = False,
) -> list[dict[str, Any]]:
    from backend.task_recurrence import (
        OPEN_STATUSES,
        open_week_assignee_excluded,
        open_week_overlaps,
        open_week_responsibilities,
    )

    ensure_responsibilities_table(cursor)
    week = normalize_week_start(business_date)
    if not week:
        return []
    dow = _dow_for_date(business_date)
    catalog = _role_catalog(cursor, int(organization_id))
    week_store = getattr(cursor, "_vw_week_resp", None)
    if not isinstance(week_store, dict):
        week_store = {}
        setattr(cursor, "_vw_week_resp", week_store)

    def load(storage):
        key = (int(organization_id), storage)
        if key not in week_store:
            rows = list_week_responsibilities(cursor, int(organization_id), week_start=storage)
            week_store[key] = (rows, open_week_responsibilities(cursor, organization_id, rows))
        return week_store[key]

    week_rows, week_open = load(week)
    open_rows, open_rules = load(week - timedelta(days=7)) if dow == 0 else (week_rows, week_open)

    def belongs(item):
        return (user_id is None or int(item.get("user_id") or 0) == int(user_id)) and is_task_role(
            item.get("role") or "", catalog
        )

    items = []
    for item in week_rows:
        # Sunday is stored as 0. `or -1` treats that as missing and hides the day.
        raw_dow = item.get("day_of_week")
        if raw_dow is not None and int(raw_dow) == dow and int(item["id"]) not in week_open and belongs(item):
            items.append(item)
    for item in open_rows:
        rule = open_rules.get(int(item["id"]))
        if not rule or not belongs(item) or not rule["week_start"] <= business_date <= rule["week_start"] + timedelta(days=6):
            continue
        active = (
            rule["status"] in OPEN_STATUSES
            and rule["current_generation"]
            and int(item["user_id"]) in rule.get("assignee_user_ids", [])
            and not open_week_assignee_excluded(rule, rule["recurrence_key"], item["user_id"])
            and open_week_overlaps(rule, business_date, business_date)
        )
        if active or include_inactive_open_week:
            items.append({**item, "_open_week_rule": rule, "_open_week_active": active})
    return items


def _prime_activities_for_range(cursor, organization_id: int, start: date, end: date) -> None:
    """One indexed read for a dashboard range. Later day lookups reuse it."""
    params: list[Any] = [int(organization_id), start, end]
    sql = f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s AND business_date >= %s AND business_date <= %s
          AND voided_at IS NULL
        ORDER BY id ASC
    """
    try:
        cursor.execute(sql, tuple(params))
        fetched = cursor.fetchall() or []
    except Exception:
        return
    buckets: dict[tuple[int, date], list[dict[str, Any]]] = {}
    day = start
    while day <= end:
        buckets[(int(organization_id), day)] = []
        day += timedelta(days=1)
    for row in fetched:
        if not isinstance(row, dict):
            continue
        raw = row.get("business_date")
        if isinstance(raw, datetime):
            raw = raw.date()
        elif not isinstance(raw, date):
            try:
                raw = date.fromisoformat(str(raw)[:10])
            except ValueError:
                continue
        buckets.setdefault((int(organization_id), raw), []).append(row)
    try:
        setattr(cursor, "_vw_day_activities", buckets)
    except Exception:
        pass


def _activities_for_day(
    cursor,
    organization_id: int,
    business_date: date,
    *,
    user_id: int | None = None,
    include_voided: bool = False,
) -> list[dict[str, Any]]:
    if user_id is None and not include_voided:
        cached = getattr(cursor, "_vw_day_activities", None)
        hit = cached.get((int(organization_id), business_date)) if isinstance(cached, dict) else None
        if hit is not None:
            return list(hit)
    ensure_cleaning_task_activity_tables(cursor)
    params: list[Any] = [int(organization_id), business_date]
    sql = f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s AND business_date = %s
    """
    if user_id is not None:
        sql += " AND user_id = %s"
        params.append(int(user_id))
    # Soft-voided rows stay in the table for audit but leave operational day views.
    from backend.ta_helpers import table_has_column

    if not include_voided and table_has_column(cursor, TABLE, "voided_at"):
        sql += " AND voided_at IS NULL"
    sql += " ORDER BY id ASC"
    cursor.execute(sql, tuple(params))
    return [r for r in (cursor.fetchall() or []) if isinstance(r, dict)]


def _completions_by_responsibility(
    cursor,
    organization_id: int,
    responsibility_ids: Sequence[int],
    *,
    for_update: bool = False,
    include_rejected: bool = False,
) -> dict[int, list[dict[str, Any]]]:
    """Counted completions for one responsibility, across the days it stays open."""
    ids = sorted({int(item) for item in responsibility_ids if item})
    if not ids:
        return {}
    ensure_cleaning_task_activity_tables(cursor)
    placeholders = ", ".join(["%s"] * len(ids))
    params: list[Any] = [
        int(organization_id),
        *ids,
        STATUS_PENDING_APPROVAL,
        STATUS_APPROVED,
        STATUS_COMPLETED,
    ]
    sql = f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s AND responsibility_id IN ({placeholders})
          AND status IN (%s, %s, %s{', %s' if include_rejected else ''})
          AND parent_activity_id IS NULL
    """
    if include_rejected:
        params.append(STATUS_REJECTED)
    from backend.ta_helpers import table_has_column

    if table_has_column(cursor, TABLE, "voided_at"):
        sql += " AND voided_at IS NULL"
    sql += " ORDER BY id ASC"
    if for_update:
        sql += " FOR UPDATE"
    try:
        cursor.execute(sql, tuple(params))
        fetched = cursor.fetchall() or []
    except Exception:
        if for_update:
            raise
        return {}
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in fetched:
        if not isinstance(row, dict):
            continue
        grouped.setdefault(int(row.get("responsibility_id") or 0), []).append(row)
    return grouped


def _activity_for_submission(cursor, organization_id: int, user_id: int, responsibility_id: int, submission_id: str | None):
    token = str(submission_id or "").strip()
    if not token or len(token) > 80:
        return None
    ensure_cleaning_task_activity_tables(cursor)
    cursor.execute(
        f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s AND user_id = %s
          AND responsibility_id = %s
          AND BINARY JSON_UNQUOTE(JSON_EXTRACT(
              IF(JSON_VALID(completion_input_json), completion_input_json, NULL),
              '$._submission_id'
          )) = BINARY %s
        ORDER BY id DESC LIMIT 1 FOR UPDATE
        """,
        (int(organization_id), int(user_id), int(responsibility_id), token),
    )
    row = cursor.fetchone()
    return row if isinstance(row, dict) else None


def _lock_responsibility(cursor, organization_id: int, user_id: int, responsibility_id: int) -> bool:
    cursor.execute(
        """
        SELECT id FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND user_id=%s AND id=%s FOR UPDATE
        """,
        (organization_id, user_id, responsibility_id),
    )
    return bool(cursor.fetchone())


def _repeat_block_message(cadence: str | None, done: int, required: int | None, latest_status: str | None) -> str | None:
    """None means another completion may be recorded. A message means it may not."""
    if latest_status == STATUS_IN_PROGRESS:
        return "This task is already in progress or completed."
    if cadence == "ongoing":
        return None
    if cadence == "times_per_week":
        if required is not None and done >= int(required):
            return "This week's requirement is already complete."
        return None
    if latest_status in {
        STATUS_IN_PROGRESS,
        STATUS_PENDING_APPROVAL,
        STATUS_APPROVED,
        STATUS_COMPLETED,
    }:
        return "This task is already completed."
    return None


def _employee_names(cursor, organization_id: int, user_ids: Sequence[int]) -> dict[int, str]:
    ids = sorted({int(u) for u in user_ids if u})
    if not ids:
        return {}
    placeholders = ", ".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        SELECT id, display_name, username
        FROM users
        WHERE organization_id = %s AND id IN ({placeholders})
        """,
        (int(organization_id), *ids),
    )
    out: dict[int, str] = {}
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        uid = int(row["id"])
        out[uid] = (str(row.get("display_name") or "").strip() or str(row.get("username") or uid))
    return out


def _latest_activity_by_resp(activities: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
    """Prefer in-progress, else newest non-cancelled row per responsibility.

    Child group-item rows (parent_activity_id set) are ignored so assignment
    status tracks the parent group / standalone activity only.
    """
    best: dict[int, dict[str, Any]] = {}
    for row in activities:
        if str(row.get("status") or "") == STATUS_CANCELLED:
            continue
        if row.get("parent_activity_id") is not None or str(row.get("activity_kind") or "") == "group_item":
            continue
        rid = int(row.get("responsibility_id") or 0)
        prev = best.get(rid)
        if prev is None:
            best[rid] = dict(row)
            continue
        if str(row.get("status")) == STATUS_IN_PROGRESS:
            best[rid] = dict(row)
            continue
        if str(prev.get("status")) == STATUS_IN_PROGRESS:
            continue
        if int(row.get("id") or 0) > int(prev.get("id") or 0):
            best[rid] = dict(row)
    return best


def _coerce_business_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError):
        return None


def _is_overdue(
    *,
    timing_mode: str,
    planned_start_time: Any,
    now: datetime,
    business_date: date | None = None,
    shift_start: Any = None,
    shift_end: Any = None,
    break_start: Any = None,
    break_end: Any = None,
) -> bool:
    """Overdue vs America/New_York business calendar.

    - Future business dates are never overdue (clock time alone must not mark them).
    - Past incomplete assignments are overdue once the business day has ended.
    - Anytime tasks are not overdue on the current business day.
    - Timed / relative modes on the current day use ET wall-clock vs anchors.
    Callers must only invoke this for incomplete (not pending-verification) work.
    """
    mode = str(timing_mode or "anytime")
    today = business_today()
    day = _coerce_business_date(business_date)
    if day is not None:
        if day > today:
            return False
        if day < today:
            return True
    # Current ET business day (or unknown date → treat as current).
    if mode == "anytime":
        return False
    now_m = int(getattr(now, "hour", 0) or 0) * 60 + int(getattr(now, "minute", 0) or 0)
    if mode == "specific_time":
        point = _minutes(planned_start_time)
        return point is not None and now_m > point + 15
    if mode == "upon_entry":
        point = _minutes(shift_start)
        return point is not None and now_m > point + 30
    if mode == "before_break":
        point = _minutes(break_start)
        return point is not None and now_m > point
    if mode == "after_break":
        point = _minutes(break_end)
        return point is not None and now_m > point + 30
    if mode == "before_exit":
        point = _minutes(shift_end)
        return point is not None and now_m > point
    return False


def _day_shifts_by_user(
    cursor,
    organization_id: int,
    user_ids: Sequence[int],
    business_date: date,
) -> dict[int, list[dict]]:
    """Shift anchors for every assignee on a day, in one query."""
    ids = sorted({int(uid) for uid in user_ids if uid})
    if not ids or not table_exists(cursor, "planned_weekly_schedule_entries"):
        return {}
    week = normalize_week_start(business_date)
    if not week:
        return {}
    dow = _dow_for_date(business_date)
    placeholders = ", ".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        SELECT user_id, start_time, end_time, break_slots, break_minutes
        FROM planned_weekly_schedule_entries
        WHERE organization_id = %s AND week_start = %s AND day_of_week = %s
          AND user_id IN ({placeholders})
        ORDER BY user_id ASC, start_time ASC, id ASC
        """,
        (int(organization_id), week, dow, *ids),
    )
    grouped: dict[int, list[dict]] = {}
    for row in cursor.fetchall() or []:
        if isinstance(row, dict) and row.get("user_id") is not None:
            grouped.setdefault(int(row["user_id"]), []).append(row)
    return grouped


def _day_shifts_for_user(cursor, organization_id: int, user_id: int, business_date: date) -> list[dict]:
    week = normalize_week_start(business_date)
    if not week:
        return []
    dow = _dow_for_date(business_date)
    if not table_exists(cursor, "planned_weekly_schedule_entries"):
        return []
    cursor.execute(
        """
        SELECT start_time, end_time, break_slots, break_minutes
        FROM planned_weekly_schedule_entries
        WHERE organization_id = %s AND week_start = %s AND user_id = %s AND day_of_week = %s
        ORDER BY start_time ASC, id ASC
        """,
        (int(organization_id), week, int(user_id), dow),
    )
    return [r for r in (cursor.fetchall() or []) if isinstance(r, dict)]


def _shift_break_anchors(shifts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    from backend.planned_weekly_schedule import parse_break_slots_storage

    if not shifts:
        return {}
    first = shifts[0]
    last = shifts[-1]
    break_start = break_end = None
    for shift in shifts:
        slots = parse_break_slots_storage(shift.get("break_slots"))
        for slot in slots or []:
            if isinstance(slot, dict):
                bs = slot.get("start") or slot.get("start_time")
                be = slot.get("end") or slot.get("end_time")
                if bs and break_start is None:
                    break_start = bs
                if be:
                    break_end = be
    return {
        "shift_start": _serialize_time(first.get("start_time")),
        "shift_end": _serialize_time(last.get("end_time")),
        "break_start": _serialize_time(break_start),
        "break_end": _serialize_time(break_end),
    }


def _task_meta_for_role(cursor, organization_id: int, role_code: str) -> dict[str, Any]:
    key = (int(organization_id), str(role_code or ""))
    store = getattr(cursor, "_vw_task_meta", None)
    if isinstance(store, dict) and key in store:
        return store[key]
    defn = get_task_definition(cursor, int(organization_id), str(role_code or ""))
    meta = defn or {
        "code": role_code,
        "name": role_code,
        "category_code": "intra_day",
        "category_name": "Intra-Day",
        "completion_type": COMPLETION_SIMPLE,
        "timer_enabled": True,
        "verification_required": True,
        "verification_method": VERIFY_SUPERVISOR,
        "verification_timing": "same_shift",
        "verifier_config": {},
        "input_schema": [],
        "checklist_id": None,
    }
    if not isinstance(store, dict):
        store = {}
        try:
            setattr(cursor, "_vw_task_meta", store)
        except Exception:
            return meta
    store[key] = meta
    return meta


def list_employee_day_tasks(
    cursor,
    organization_id: int,
    user_id: int,
    *,
    business_date: date | None = None,
) -> dict[str, Any]:
    """Tasks assigned to one employee for the business day, with activity status."""
    day = business_date or business_today()
    if day == business_today():
        from backend.task_recurrence import materialize_task_day

        materialize_task_day(cursor, organization_id, day)
    try:
        seed_builtin_categories(cursor, int(organization_id))
    except Exception:
        pass
    catalog = _role_catalog(cursor, int(organization_id))
    categories = list_categories(cursor, int(organization_id), include_inactive=False)
    assignments = _day_responsibilities(
        cursor, organization_id, business_date=day, user_id=user_id, include_inactive_open_week=True
    )
    activities = _activities_for_day(cursor, organization_id, day, user_id=user_id)
    by_resp = _latest_activity_by_resp(activities)
    open_row = get_open_activity(cursor, organization_id, user_id)
    all_member_ids = {int(user_id)}
    for item in assignments:
        for mid in item.get("user_ids") or []:
            all_member_ids.add(int(mid))
    names = _employee_names(cursor, organization_id, sorted(all_member_ids))
    shared_by_resp: dict[int, dict[str, Any]] = {}
    if any(
        str(item.get("execution_mode") or "") == "shared" and len(item.get("user_ids") or []) >= 2
        for item in assignments
    ):
        shared_by_resp = _latest_activity_by_resp(
            _activities_for_day(cursor, organization_id, day)
        )
    shifts = _day_shifts_for_user(cursor, organization_id, user_id, day)
    anchors = _shift_break_anchors(shifts)
    try:
        from backend.cleaning_task_shared_execution import excused_ids_by_group

        excused_by_group = excused_ids_by_group(cursor, int(organization_id), day)
    except Exception:
        excused_by_group = {}
    now = business_now()
    if getattr(now, "tzinfo", None) is not None:
        now = now.replace(tzinfo=None)

    pending: list[dict] = []
    in_progress: list[dict] = []
    completed: list[dict] = []
    by_category: dict[str, list[dict]] = {c["code"]: [] for c in categories}
    completions_by_rid = _completions_by_responsibility(
        cursor,
        int(organization_id),
        [int(item["id"]) for item in assignments if item.get("_open_week_rule")],
        include_rejected=True,
    )

    from backend.task_activity_groups import get_activity_group, is_activity_group_code

    for item in assignments:
        rid = int(item["id"])
        act = by_resp.get(rid)
        # Skip child verification rows when matching by responsibility — use latest parent/standalone.
        if act and act.get("parent_activity_id") is not None:
            act = None
            for candidate in activities:
                if int(candidate.get("responsibility_id") or 0) != rid:
                    continue
                if candidate.get("parent_activity_id") is not None:
                    continue
                act = candidate
        role_code = str(item.get("role") or "")
        is_group = is_activity_group_code(role_code)
        group_cfg = get_activity_group(cursor, int(organization_id), role_code=role_code) if is_group else None
        meta = _task_meta_for_role(cursor, organization_id, role_code)
        if is_group and group_cfg:
            cat_code = group_cfg.get("category_code") or meta.get("category_code") or "intra_day"
            cat_name = next(
                (c["name"] for c in categories if c["code"] == cat_code),
                meta.get("category_name") or cat_code,
            )
            meta = {
                **meta,
                "name": group_cfg.get("name") or meta.get("name"),
                "category_code": cat_code,
                "category_name": cat_name,
                "timer_enabled": True,
                "completion_type": COMPLETION_SIMPLE,
                "verification_required": False,
                "verification_method": VERIFY_NONE,
                "input_schema": [],
            }
        member_ids = [int(x) for x in (item.get("user_ids") or [item["user_id"]])]
        member_names = [names.get(mid, f"User #{mid}") for mid in member_ids]
        member_names_sorted = sorted(member_names, key=lambda s: s.lower())
        copy = _assignment_copy(cursor, int(organization_id), item)
        base = {
            "responsibility_id": rid,
            "assignment_key": assignment_key(item),
            "assignment_group_id": item.get("assignment_group_id"),
            "role": item.get("role"),
            "role_label": meta.get("name") or _role_label(item.get("role"), catalog),
            "category_code": meta.get("category_code"),
            "category_name": meta.get("category_name"),
            "completion_type": meta.get("completion_type") or COMPLETION_SIMPLE,
            "timer_enabled": bool(meta.get("timer_enabled", True)),
            "verification_required": bool(meta.get("verification_required", True)),
            "verification_method": meta.get("verification_method"),
            "input_schema": meta.get("input_schema") or [],
            "timing_mode": item.get("timing_mode") or "anytime",
            "timing_label": item.get("timing_label")
            or timing_display(item.get("timing_mode"), item.get("start_time")),
            "planned_start_time": item.get("start_time"),
            "remarks": item.get("remarks"),
            "instructions": copy.get("instructions"),
            "instructions_es": copy.get("instructions_es"),
            "name_es": copy.get("name_es"),
            "user_ids": member_ids,
            "assigned_employees": member_names_sorted,
            "shared": len(member_ids) > 1,
            "execution_mode": str(item.get("execution_mode") or "individual"),
            "partners": _shared_partner_rows(
                item,
                int(user_id),
                names,
                shared_by_resp,
                excused_by_group.get(str(item.get("assignment_group_id") or "").strip(), set()),
            ),
            "is_activity_group": is_group,
            "activity_kind": "group" if is_group else "standalone",
            "group_items": (group_cfg or {}).get("items") if is_group else None,
            "group_item_count": int((group_cfg or {}).get("item_count") or 0) if is_group else None,
        }
        viewer_excused = int(user_id) in excused_by_group.get(str(item.get("assignment_group_id") or "").strip(), set())
        cadence_rule = item.get("_open_week_rule") or {}
        cadence = cadence_rule.get("cadence")
        history_rows = [
            row for row in completions_by_rid.get(rid, [])
            if str(row["business_date"])[:10] <= day.isoformat()
        ]
        done_count = sum(row["status"] != STATUS_REJECTED for row in history_rows)
        required = (
            int(cadence_rule.get("weekly_frequency") or 0) if cadence == "times_per_week" else None
        )
        if cadence:
            base["cadence"] = cadence
            base["weekly_progress"] = {"completed": done_count, "required": required}
            base["recurrence_label"] = (
                "Ongoing" if cadence == "ongoing" else f"{done_count}/{required} this week"
            )
        if cadence_rule and open_row and day == business_today() and int(open_row.get("responsibility_id") or 0) == rid:
            act = open_row
        in_progress_now = bool(act and str(act.get("status")) == STATUS_IN_PROGRESS)
        quota_met = bool(
            cadence == "times_per_week" and required is not None and done_count >= required and not in_progress_now
        )
        def _history_row(finished: Mapping[str, Any]) -> dict[str, Any]:
            st = str(finished.get("status") or "")
            display = {
                STATUS_PENDING_APPROVAL: "pending_verification",
                STATUS_APPROVED: "verified",
                STATUS_COMPLETED: DISPLAY_COMPLETED,
                STATUS_REJECTED: DISPLAY_REJECTED,
            }.get(st, st)
            return {
                **base,
                "status": display,
                "activity": serialize_activity(finished, catalog=catalog),
                "history_only": True,
            }

        row = None
        if viewer_excused:
            row = {
                **base,
                "status": "excused",
                "activity": serialize_activity(act, catalog=catalog) if act else None,
            }
            completed.append(row)
        elif cadence_rule:
            for finished in history_rows:
                completed.append(_history_row(finished))
            if in_progress_now:
                row = {**base, "status": DISPLAY_IN_PROGRESS, "activity": serialize_activity(act, catalog=catalog)}
                in_progress.append(row)
            elif item["_open_week_active"] and not quota_met:
                overdue = _is_overdue(
                    timing_mode=str(item.get("timing_mode") or "anytime"),
                    planned_start_time=item.get("start_time"),
                    now=now,
                    business_date=day,
                    **anchors,
                )
                status = DISPLAY_OVERDUE if overdue else DISPLAY_PENDING
                row = {**base, "status": status, "activity": None}
                pending.append(row)
        elif act and str(act.get("status")) == STATUS_IN_PROGRESS:
            row = {**base, "status": DISPLAY_IN_PROGRESS, "activity": serialize_activity(act, catalog=catalog)}
            in_progress.append(row)
        elif act and str(act.get("status")) in COMPLETED_STATUSES:
            st = str(act.get("status"))
            display = {
                STATUS_PENDING_APPROVAL: "pending_verification",
                STATUS_APPROVED: "verified",
                STATUS_COMPLETED: DISPLAY_COMPLETED,
                STATUS_REJECTED: DISPLAY_REJECTED,
            }.get(st, st)
            row = {**base, "status": display, "activity": serialize_activity(act, catalog=catalog)}
            completed.append(row)
        else:
            overdue = _is_overdue(
                timing_mode=str(item.get("timing_mode") or "anytime"),
                planned_start_time=item.get("start_time"),
                now=now,
                business_date=day,
                **anchors,
            )
            status = DISPLAY_OVERDUE if overdue else DISPLAY_PENDING
            row = {**base, "status": status, "activity": None}
            pending.append(row)
        if row is not None:
            cat = str(base.get("category_code") or "intra_day")
            by_category.setdefault(cat, []).append(row)

    open_ser = None
    if open_row and int(user_id) in excused_by_group.get(str(open_row.get("assignment_group_id") or "").strip(), set()):
        open_row = None
    if open_row:
        open_ser = serialize_activity(open_row, catalog=catalog)
        open_meta = _task_meta_for_role(cursor, organization_id, str(open_row.get("role") or ""))
        open_ser["input_schema"] = open_meta.get("input_schema") or []
        open_ser["completion_type"] = open_meta.get("completion_type") or COMPLETION_SIMPLE
        try:
            from backend.cleaning_task_group_execution import enrich_open_group_activity
            from backend.task_activity_groups import is_activity_group_code

            if open_ser.get("is_activity_group") or is_activity_group_code(open_row.get("role")):
                open_ser = enrich_open_group_activity(cursor, int(organization_id), open_ser)
            open_ser["partners"] = partners_for_activity(cursor, int(organization_id), open_row)
        except Exception:
            pass

    # After finishing a shared timer, keep checklist reachable until required items are done.
    shared_checklist_followup = None
    if open_ser is None:
        try:
            from backend.cleaning_task_group_execution import enrich_open_group_activity

            for act in activities:
                if act.get("parent_activity_id") is not None:
                    continue
                if int(act.get("user_id") or 0) != int(user_id):
                    continue
                if act.get("shared_session_id") is None:
                    continue
                if str(act.get("status") or "") not in COMPLETED_STATUSES:
                    continue
                enriched = enrich_open_group_activity(
                    cursor,
                    int(organization_id),
                    serialize_activity(act, catalog=catalog),
                )
                if enriched.get("shared_checklist_complete") or (
                    isinstance(enriched.get("group"), Mapping)
                    and enriched["group"].get("checklist_complete")
                ):
                    continue
                enriched["checklist_followup_only"] = True
                enriched["can_finish_participation"] = False
                shared_checklist_followup = enriched
                break
        except Exception:
            shared_checklist_followup = None

    try:
        from backend.task_activity_remarks import list_remarks_for_activity

        for target, source in ((open_ser, open_row), (shared_checklist_followup, None)):
            if not target:
                continue
            source_row = source if source is not None else target
            target["remarks"] = list_remarks_for_activity(cursor, int(organization_id), source_row)
            target["remark_count"] = len(target["remarks"])
    except Exception:
        pass

    return {
        "business_date": str(day),
        "user_id": int(user_id),
        "open_activity": open_ser,
        "shared_checklist_followup": shared_checklist_followup,
        "pending": pending,
        "in_progress": in_progress,
        "completed": completed,
        "actionable": [
            *pending,
            *in_progress,
            *[
                row for row in completed
                if row.get("status") == DISPLAY_REJECTED and not row.get("history_only")
            ],
        ],
        "tasks": pending + in_progress + completed,
        "categories": categories,
        "tasks_by_category": [
            {
                "category_code": c["code"],
                "category_name": c["name"],
                "tasks": by_category.get(c["code"]) or [],
            }
            for c in categories
            if by_category.get(c["code"])
        ],
    }


def start_task(
    conn,
    cursor,
    *,
    organization_id: int,
    user_id: int,
    responsibility_id: int,
    shift_session_id: int | None,
    business_date: date | None = None,
) -> dict[str, Any]:
    """Start a cleaning task. Closes open production role; blocks if on break or already on a task.

    Optional ``business_date`` supports supervisor historical backfill (manual completion).
    """
    from backend.shift_job_tracking import close_open_job_segment, get_open_job_segment
    from backend.ta_routes import get_open_break

    ensure_cleaning_task_activity_tables(cursor)
    oid = int(organization_id)
    uid = int(user_id)
    today = business_today()
    day = business_date or today
    catalog = _role_catalog(cursor, oid)
    historical = day != today
    # Historical supervisor backfill must never attach to a live shift or pause
    # production-role job segments.
    if historical:
        shift_session_id = None

    # Live PIN starts must not stack; historical supervisor backfill may proceed.
    if not historical and get_open_activity(cursor, oid, uid):
        raise CleaningTaskError("Finish your current task first.", status=400)

    if shift_session_id and get_open_break(conn, int(shift_session_id)):
        raise CleaningTaskError("Finish your break before starting a task.", status=400)

    if not historical:
        from backend.task_recurrence import materialize_task_day

        materialize_task_day(cursor, oid, day)
    assignments = _day_responsibilities(cursor, oid, business_date=day, user_id=uid)
    target = next((a for a in assignments if int(a["id"]) == int(responsibility_id)), None)
    if not target:
        raise CleaningTaskError(
            "That task is not assigned to you today."
            if not historical
            else "That task is not assigned on the selected date.",
            status=404,
        )

    from backend.task_activity_groups import is_activity_group_code

    if is_activity_group_code(target.get("role")):
        raise CleaningTaskError(
            "Use Start Group for activity groups.",
            status=400,
        )
    meta = _task_meta_for_role(cursor, oid, str(target.get("role") or ""))
    if not bool(meta.get("timer_enabled", True)):
        raise CleaningTaskError(
            "This task is untimed. Mark it complete instead of starting a timer.",
            status=400,
        )

    activities = _activities_for_day(cursor, oid, day, user_id=uid)
    latest = _latest_activity_by_resp(activities).get(int(responsibility_id))
    cadence_rule = target.get("_open_week_rule") or {}
    if cadence_rule:
        if not _lock_responsibility(cursor, oid, uid, int(responsibility_id)):
            raise CleaningTaskError("That task is not assigned to you today.", status=404)
        cursor.execute(
            f"""
            SELECT id FROM {TABLE}
            WHERE organization_id=%s AND responsibility_id=%s AND status=%s
            LIMIT 1 FOR UPDATE
            """,
            (oid, int(responsibility_id), STATUS_IN_PROGRESS),
        )
        if cursor.fetchone():
            raise CleaningTaskError("This task is already in progress or completed.", status=400)
    done = len(
        _completions_by_responsibility(
            cursor, oid, [int(responsibility_id)], for_update=bool(cadence_rule)
        ).get(int(responsibility_id), [])
    )
    required = (
        int(cadence_rule.get("weekly_frequency") or 0)
        if cadence_rule.get("cadence") == "times_per_week"
        else None
    )
    repeat_message = _repeat_block_message(
        cadence_rule.get("cadence"),
        done,
        required,
        str(latest.get("status")) if latest else None,
    )
    if repeat_message:
        raise CleaningTaskError(repeat_message, status=400)
    # Rejected rows stay in history; a new activity may be started for redo.

    at = eastern_now_naive()
    paused_cat = paused_role = None
    if shift_session_id:
        open_seg = get_open_job_segment(conn, int(shift_session_id))
        if open_seg:
            paused_cat = open_seg.get("category_id")
            paused_role = open_seg.get("role_id")
            close_open_job_segment(conn, int(shift_session_id), at, close_source="cleaning_task_start")

    from backend.task_verification_policy import resolve_verification_policy, snapshot_columns

    policy = resolve_verification_policy(
        cursor, oid, task_code=str(target.get("role") or ""), task_definition=meta
    )
    snap = snapshot_columns(policy)
    cursor.execute(
        f"""
        INSERT INTO {TABLE} (
          organization_id, responsibility_id, assignment_group_id, user_id,
          shift_session_id, business_date, role, timing_mode, planned_start_time,
          status, started_at, paused_category_id, paused_role_id,
          category_code, completion_type, timer_enabled, verification_required,
          verification_method, verification_timing, checklist_id,
          parent_activity_id, activity_kind
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            oid,
            int(target["id"]),
            target.get("assignment_group_id"),
            uid,
            int(shift_session_id) if shift_session_id else None,
            day,
            target.get("role"),
            target.get("timing_mode") or "anytime",
            target.get("start_time"),
            STATUS_IN_PROGRESS,
            at,
            int(paused_cat) if paused_cat is not None else None,
            int(paused_role) if paused_role is not None else None,
            meta.get("category_code"),
            meta.get("completion_type") or COMPLETION_SIMPLE,
            1,
            snap["verification_required"],
            snap["verification_method"],
            snap["verification_timing"],
            meta.get("checklist_id"),
            None,
            "standalone",
        ),
    )
    aid = int(cursor.lastrowid)
    _record_event(
        cursor,
        organization_id=oid,
        activity_id=aid,
        event_type="started",
        actor_user_id=uid,
        payload={"responsibility_id": int(target["id"]), "paused_role": bool(paused_role)},
    )
    row = get_activity(cursor, oid, aid)
    out = serialize_activity(row or {}, catalog=catalog)
    out["input_schema"] = meta.get("input_schema") or []
    out["completion_type"] = meta.get("completion_type") or COMPLETION_SIMPLE
    out["role_label"] = meta.get("name") or out.get("role_label")
    return out


def _resolve_post_complete_status(row: Mapping[str, Any], meta: Mapping[str, Any] | None = None) -> str:
    verify_required = row.get("verification_required")
    if verify_required is None and meta is not None:
        verify_required = meta.get("verification_required", True)
    method = str(row.get("verification_method") or (meta or {}).get("verification_method") or VERIFY_SUPERVISOR)
    if verify_required in (0, False) or method == VERIFY_NONE:
        return STATUS_COMPLETED
    return STATUS_PENDING_APPROVAL


def _gate_lost_found_completion(
    cursor,
    *,
    organization_id: int,
    user_id: int,
    business_date: Any,
    activity_id: int | None,
    role_codes: Sequence[Any],
) -> None:
    """Finish Lost & Found reconciliation through the normal activity completion path."""
    from backend.lost_found import gate_lost_found_activity_completion
    from backend.lost_found_rules import LostFoundError

    try:
        gate_lost_found_activity_completion(
            cursor,
            organization_id=int(organization_id),
            user_id=int(user_id),
            user_name=None,
            business_date=business_date,
            activity_id=int(activity_id) if activity_id else None,
            role_codes=role_codes,
        )
    except LostFoundError as exc:
        raise CleaningTaskError(
            exc.message,
            status=exc.status,
            payload={"code": exc.code, "blockers": exc.blockers},
        ) from exc


def _finalize_completion(
    cursor,
    *,
    oid: int,
    uid: int,
    activity_id: int,
    row: Mapping[str, Any],
    at: datetime,
    duration: int | None,
    completion_input: Mapping[str, Any] | None,
    interrupt_role: bool,
    force_status: str | None = None,
    force_verify: bool | None = None,
) -> dict[str, Any]:
    _gate_lost_found_completion(
        cursor,
        organization_id=oid,
        user_id=uid,
        business_date=row.get("business_date"),
        activity_id=int(activity_id),
        role_codes=[row.get("role")],
    )
    catalog = _role_catalog(cursor, oid)
    meta = _task_meta_for_role(cursor, oid, str(row.get("role") or ""))
    final_status = force_status or _resolve_post_complete_status(row, meta)
    if force_verify is False and final_status == STATUS_PENDING_APPROVAL:
        final_status = STATUS_COMPLETED
    cursor.execute(
        f"""
        UPDATE {TABLE}
        SET status = %s, ended_at = %s, duration_seconds = %s, completion_input_json = %s
        WHERE id = %s AND organization_id = %s
        """,
        (
            final_status,
            at,
            duration,
            json.dumps(completion_input, default=str) if completion_input else None,
            int(activity_id),
            oid,
        ),
    )
    try:
        from backend.task_recurrence import record_machine_cleanings

        record_machine_cleanings(
            cursor,
            organization_id=oid,
            task_code=str(row.get("role") or ""),
            activity_id=int(activity_id),
            user_id=uid,
            completed_at=at,
            completion_input=completion_input,
            verified=final_status == "approved",
            occurrence_key=str(row.get("assignment_group_id") or "") or None,
        )
    except Exception:
        pass
    _record_event(
        cursor,
        organization_id=oid,
        activity_id=int(activity_id),
        event_type="completed",
        actor_user_id=uid,
        payload={
            "duration_seconds": duration,
            "final_status": final_status,
            "completion_input": completion_input,
        },
    )
    updated = get_activity(cursor, oid, int(activity_id))
    out = serialize_activity(updated or {}, catalog=catalog)
    if interrupt_role:
        out["next_options"] = [
            {"id": "resume_work", "label": "Resume Work"},
            {"id": "change_role", "label": "Change Role"},
            {"id": "take_break", "label": "Take Break"},
        ]
    else:
        out["next_options"] = []
    out["paused_category_id"] = (
        int(row["paused_category_id"]) if row.get("paused_category_id") is not None else None
    )
    out["paused_role_id"] = int(row["paused_role_id"]) if row.get("paused_role_id") is not None else None
    out["verification_required"] = final_status == STATUS_PENDING_APPROVAL
    return out


def complete_task(
    conn,
    cursor,
    *,
    organization_id: int,
    user_id: int,
    activity_id: int,
    completion_input: Any = None,
    remark: str | None = None,
) -> dict[str, Any]:
    ensure_cleaning_task_activity_tables(cursor)
    oid = int(organization_id)
    uid = int(user_id)
    row = get_activity(cursor, oid, int(activity_id), for_update=True)
    if not row or int(row.get("user_id") or 0) != uid:
        raise CleaningTaskError("Active task not found.", status=404)
    if str(row.get("status")) != STATUS_IN_PROGRESS:
        if str(row.get("status")) in COMPLETED_STATUSES:
            return serialize_activity(row, catalog=_role_catalog(cursor, oid))
        raise CleaningTaskError("That task is not in progress.", status=400)

    meta = _task_meta_for_role(cursor, oid, str(row.get("role") or ""))
    try:
        validated = validate_completion_input(meta, completion_input)
    except TaskCatalogError as exc:
        raise CleaningTaskError(exc.message, status=exc.status) from exc

    at = eastern_now_naive()
    started = row.get("started_at")
    if isinstance(started, str):
        try:
            started = datetime.fromisoformat(started[:19])
        except ValueError:
            started = at
    from backend.business_time import eastern_elapsed_seconds

    duration = eastern_elapsed_seconds(started, at) if isinstance(started, datetime) else 0
    if str(remark or "").strip():
        from backend.task_activity_remarks import append_remark

        names = _employee_names(cursor, oid, [uid])
        append_remark(
            cursor,
            organization_id=oid,
            activity=row,
            author_user_id=uid,
            author_name=names.get(uid) or f"User #{uid}",
            author_role="employee",
            body=str(remark),
        )
    return _finalize_completion(
        cursor,
        oid=oid,
        uid=uid,
        activity_id=int(activity_id),
        row=row,
        at=at,
        duration=duration,
        completion_input=_with_employee_remark(validated, remark, uid, at),
        interrupt_role=True,
    )


def complete_untimed_task(
    conn,
    cursor,
    *,
    organization_id: int,
    user_id: int,
    responsibility_id: int,
    shift_session_id: int | None,
    completion_input: Any = None,
    remark: str | None = None,
    submission_id: str | None = None,
) -> dict[str, Any]:
    """Mark an untimed task complete without pausing the production role."""
    ensure_cleaning_task_activity_tables(cursor)
    from backend.task_verification_policy import ensure_verification_policy_schema

    ensure_verification_policy_schema(cursor)
    oid = int(organization_id)
    uid = int(user_id)
    day = business_today()
    token = str(submission_id or "").strip()
    if len(token) > 80:
        raise CleaningTaskError("The task submission ID is too long.", status=400)
    if token and _lock_responsibility(cursor, oid, uid, int(responsibility_id)):
        prior = _activity_for_submission(cursor, oid, uid, int(responsibility_id), token)
        if prior:
            return serialize_activity(prior, catalog=_role_catalog(cursor, oid))
    if get_open_activity(cursor, oid, uid):
        raise CleaningTaskError("Finish your current timed task first.", status=400)
    from backend.task_recurrence import materialize_task_day

    materialize_task_day(cursor, oid, day)
    assignments = _day_responsibilities(cursor, oid, business_date=day, user_id=uid)
    target = next((a for a in assignments if int(a["id"]) == int(responsibility_id)), None)
    if not target:
        raise CleaningTaskError("That task is not assigned to you today.", status=404)
    meta = _task_meta_for_role(cursor, oid, str(target.get("role") or ""))
    if bool(meta.get("timer_enabled", True)):
        raise CleaningTaskError("This task requires a timer. Start the task first.", status=400)
    if not _lock_responsibility(cursor, oid, uid, int(responsibility_id)):
        raise CleaningTaskError("That task is not assigned to you today.", status=404)
    if token:
        prior = _activity_for_submission(cursor, oid, uid, int(responsibility_id), token)
        if prior:
            return serialize_activity(prior, catalog=_role_catalog(cursor, oid))
    activities = _activities_for_day(cursor, oid, day, user_id=uid)
    latest = _latest_activity_by_resp(activities).get(int(responsibility_id))
    cadence_rule = target.get("_open_week_rule") or {}
    done = len(
        _completions_by_responsibility(cursor, oid, [int(responsibility_id)], for_update=True).get(int(responsibility_id), [])
    )
    required = (
        int(cadence_rule.get("weekly_frequency") or 0)
        if cadence_rule.get("cadence") == "times_per_week"
        else None
    )
    repeat_message = _repeat_block_message(
        cadence_rule.get("cadence"),
        done,
        required,
        str(latest.get("status")) if latest else STATUS_COMPLETED if done and not cadence_rule else None,
    )
    if repeat_message:
        raise CleaningTaskError(
            "This task is already completed." if cadence_rule.get("cadence") not in ("times_per_week", "ongoing") else repeat_message,
            status=400,
        )
    try:
        validated = validate_completion_input(meta, completion_input)
    except TaskCatalogError as exc:
        raise CleaningTaskError(exc.message, status=exc.status) from exc

    at = eastern_now_naive()
    validated = _with_employee_remark(validated, remark, uid, at)
    if token:
        if not isinstance(validated, dict):
            validated = {"values": validated} if validated else {}
        validated = {**validated, "_submission_id": token}
    from backend.task_verification_policy import resolve_verification_policy, snapshot_columns

    policy = resolve_verification_policy(
        cursor, oid, task_code=str(target.get("role") or ""), task_definition=meta
    )
    snap = snapshot_columns(policy)
    cursor.execute(
        f"""
        INSERT INTO {TABLE} (
          organization_id, responsibility_id, assignment_group_id, user_id,
          shift_session_id, business_date, role, timing_mode, planned_start_time,
          status, started_at, ended_at, duration_seconds,
          category_code, completion_type, timer_enabled, verification_required,
          verification_method, verification_timing, checklist_id, completion_input_json
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            oid,
            int(target["id"]),
            target.get("assignment_group_id"),
            uid,
            int(shift_session_id) if shift_session_id else None,
            day,
            target.get("role"),
            target.get("timing_mode") or "anytime",
            target.get("start_time"),
            STATUS_IN_PROGRESS,
            at,
            at,
            0,
            meta.get("category_code"),
            meta.get("completion_type") or COMPLETION_SIMPLE,
            0,
            snap["verification_required"],
            snap["verification_method"],
            snap["verification_timing"],
            meta.get("checklist_id"),
            json.dumps(validated, default=str),
        ),
    )
    aid = int(cursor.lastrowid)
    row = get_activity(cursor, oid, aid) or {}
    return _finalize_completion(
        cursor,
        oid=oid,
        uid=uid,
        activity_id=aid,
        row=row,
        at=at,
        duration=0,
        completion_input=validated,
        interrupt_role=False,
    )


def record_post_complete_choice(
    cursor,
    *,
    organization_id: int,
    user_id: int,
    activity_id: int,
    choice: str,
) -> dict[str, Any]:
    """Audit the post-complete choice. Actual resume/break/role use existing PIN flows."""
    choice_clean = str(choice or "").strip().lower()
    if choice_clean not in {"resume_work", "change_role", "take_break"}:
        raise CleaningTaskError("Choose Resume Work, Change Role, or Take Break.", status=400)
    row = get_activity(cursor, organization_id, int(activity_id))
    if not row or int(row.get("user_id") or 0) != int(user_id):
        raise CleaningTaskError("Task not found.", status=404)
    if str(row.get("status")) not in COMPLETED_STATUSES and str(row.get("status")) != STATUS_COMPLETED:
        raise CleaningTaskError("Complete the task before choosing what to do next.", status=400)
    _record_event(
        cursor,
        organization_id=int(organization_id),
        activity_id=int(activity_id),
        event_type=f"next_{choice_clean}",
        actor_user_id=int(user_id),
        payload={"choice": choice_clean},
    )
    return {
        "ok": True,
        "choice": choice_clean,
        "paused_category_id": int(row["paused_category_id"])
        if row.get("paused_category_id") is not None
        else None,
        "paused_role_id": int(row["paused_role_id"]) if row.get("paused_role_id") is not None else None,
    }


def assert_independent_verifier(
    cursor,
    *,
    organization_id: int,
    activity: Mapping[str, Any],
    verifier_user_id: int,
) -> None:
    """Block self-verify and shared-assignment co-participant verify (PIN + Management)."""
    from backend.task_verification_policy import verifier_is_shared_co_participant

    if int(activity.get("user_id") or 0) == int(verifier_user_id):
        raise CleaningTaskError(
            "You cannot verify your own completed task. Ask an independent authorized reviewer.",
            status=403,
        )
    if verifier_is_shared_co_participant(
        cursor,
        organization_id=int(organization_id),
        activity=activity,
        verifier_user_id=int(verifier_user_id),
    ):
        raise CleaningTaskError(
            "You cannot verify work from a shared assignment you participated in. "
            "Ask an independent authorized reviewer.",
            status=403,
        )


def approve_activity(
    cursor,
    *,
    organization_id: int,
    activity_id: int,
    supervisor_user_id: int,
    supervisor_remark: str | None = None,
) -> dict[str, Any]:
    catalog = _role_catalog(cursor, int(organization_id))
    row = get_activity(cursor, organization_id, int(activity_id))
    if not row:
        raise CleaningTaskError("Task activity not found.", status=404)
    if str(row.get("status")) != STATUS_PENDING_APPROVAL:
        raise CleaningTaskError("Only completed tasks awaiting verification can be verified.", status=400)
    assert_independent_verifier(
        cursor,
        organization_id=int(organization_id),
        activity=row,
        verifier_user_id=int(supervisor_user_id),
    )
    from backend.lost_found_rules import ACTIVITY_CODE

    if str(row.get("role") or "") == ACTIVITY_CODE:
        from backend.lost_found import assert_reconciliation_current_for_approval
        from backend.lost_found_rules import LostFoundError

        try:
            assert_reconciliation_current_for_approval(
                cursor,
                organization_id=int(organization_id),
                business_date=row.get("business_date"),
            )
        except LostFoundError as exc:
            raise CleaningTaskError(
                exc.message,
                status=exc.status,
                payload={"code": exc.code, "blockers": exc.blockers},
            ) from exc
    at = eastern_now_naive()
    if str(supervisor_remark or "").strip():
        from backend.task_activity_remarks import append_remark

        names = _employee_names(cursor, int(organization_id), [int(supervisor_user_id)])
        append_remark(
            cursor,
            organization_id=int(organization_id),
            activity=row,
            author_user_id=int(supervisor_user_id),
            author_name=names.get(int(supervisor_user_id)) or f"User #{int(supervisor_user_id)}",
            author_role="supervisor",
            body=str(supervisor_remark),
            remark_kind="verification",
        )
    merged_input = _merge_supervisor_remark(row.get("completion_input_json"), supervisor_remark, int(supervisor_user_id), at)
    cursor.execute(
        f"""
        UPDATE {TABLE}
        SET status = %s, approved_by_user_id = %s, approved_at = %s, rejection_reason = NULL,
            completion_input_json = %s
        WHERE id = %s AND organization_id = %s
        """,
        (
            STATUS_APPROVED,
            int(supervisor_user_id),
            at,
            json.dumps(merged_input, default=str) if merged_input is not None else row.get("completion_input_json"),
            int(activity_id),
            int(organization_id),
        ),
    )
    _record_event(
        cursor,
        organization_id=int(organization_id),
        activity_id=int(activity_id),
        event_type="approved",
        actor_user_id=int(supervisor_user_id),
    )
    return serialize_activity(get_activity(cursor, organization_id, int(activity_id)) or {}, catalog=catalog)


def resolve_unassigned_schedule_verification(
    cursor,
    *,
    organization_id: int,
    activity_id: int,
    manager_user_id: int,
    reason: str,
    as_of: date | None = None,
    has_supervisor_review: bool = False,
) -> dict[str, Any]:
    """Management resolution when no non-participant holds the verifying schedule role.

    Does not open the activity to every employee. The reason is stored on the
    approval and on a separate audit event. The original activity and business
    date stay in place.
    """
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 3:
        raise CleaningTaskError("A resolution reason is required.", status=400)
    if not has_supervisor_review:
        raise CleaningTaskError("You are not authorized to resolve this verification.", status=403)
    row = get_activity(cursor, organization_id, int(activity_id))
    if not row:
        raise CleaningTaskError("Task activity not found.", status=404)
    if str(row.get("verification_method") or "") != VERIFY_SCHEDULE_ROLE:
        raise CleaningTaskError("This activity does not use schedule-role verification.", status=400)
    assert_independent_verifier(
        cursor,
        organization_id=int(organization_id),
        activity=row,
        verifier_user_id=int(manager_user_id),
    )
    day = as_of or business_today()
    biz_day = _activity_business_date(row, day)
    timing = str(row.get("verification_timing") or "same_shift")
    decision = verification_queue_decision(timing=timing, business_date=biz_day, as_of=day)
    if not decision["eligible"]:
        raise CleaningTaskError("This activity is not ready for verification yet.", status=409)
    config = _activity_verifier_config(
        row, _task_meta_for_role(cursor, int(organization_id), str(row.get("role") or ""))
    )
    on_date = verification_schedule_date(timing, biz_day, day)
    assigned = users_assigned_schedule_role(
        cursor, int(organization_id), schedule_role_code(config), on_date
    )
    participants = activity_participant_ids(cursor, int(organization_id), row)
    if assigned - participants:
        raise CleaningTaskError(
            "An employee assigned the verifying schedule role can verify this activity.",
            status=409,
        )
    approved = approve_activity(
        cursor,
        organization_id=int(organization_id),
        activity_id=int(activity_id),
        supervisor_user_id=int(manager_user_id),
        supervisor_remark=reason_clean,
    )
    _record_event(
        cursor,
        organization_id=int(organization_id),
        activity_id=int(activity_id),
        event_type="schedule_verifier_unassigned_resolved",
        actor_user_id=int(manager_user_id),
        payload={
            "reason": reason_clean,
            "schedule_role": schedule_role_code(config),
            "verification_date": str(on_date),
            "original_business_date": str(biz_day),
        },
    )
    return approved


def reject_activity(
    cursor,
    *,
    organization_id: int,
    activity_id: int,
    supervisor_user_id: int,
    reason: str,
) -> dict[str, Any]:
    catalog = _role_catalog(cursor, int(organization_id))
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 3:
        raise CleaningTaskError("A rejection reason is required.", status=400)
    if len(reason_clean) > 500:
        raise CleaningTaskError("Rejection reason is too long.", status=400)
    row = get_activity(cursor, organization_id, int(activity_id))
    if not row:
        raise CleaningTaskError("Task activity not found.", status=404)
    if str(row.get("status")) != STATUS_PENDING_APPROVAL:
        raise CleaningTaskError("Only completed tasks awaiting verification can be rejected.", status=400)
    assert_independent_verifier(
        cursor,
        organization_id=int(organization_id),
        activity=row,
        verifier_user_id=int(supervisor_user_id),
    )
    at = eastern_now_naive()
    cursor.execute(
        f"""
        UPDATE {TABLE}
        SET status = %s, approved_by_user_id = %s, approved_at = %s, rejection_reason = %s
        WHERE id = %s AND organization_id = %s
        """,
        (
            STATUS_REJECTED,
            int(supervisor_user_id),
            at,
            reason_clean,
            int(activity_id),
            int(organization_id),
        ),
    )
    _record_event(
        cursor,
        organization_id=int(organization_id),
        activity_id=int(activity_id),
        event_type="rejected",
        actor_user_id=int(supervisor_user_id),
        payload={"reason": reason_clean},
    )
    from backend.lost_found_rules import ACTIVITY_CODE

    if str(row.get("role") or "") == ACTIVITY_CODE:
        from backend.lost_found import reopen_reconciliation

        reopen_reconciliation(cursor, int(organization_id), row.get("business_date"))
    return serialize_activity(get_activity(cursor, organization_id, int(activity_id)) or {}, catalog=catalog)


def approve_activity_ids(
    cursor,
    *,
    organization_id: int,
    activity_ids: Sequence[Any],
    supervisor_user_id: int,
    approve_all: bool = False,
    supervisor_remark: str | None = None,
) -> list[dict[str, Any]]:
    """Verify each id once. Already-approved rows are returned without a new event."""
    ordered: list[int] = []
    for raw in activity_ids or []:
        iid = int(raw)
        if iid not in ordered:
            ordered.append(iid)
    if not ordered:
        raise CleaningTaskError("activity_id is required", status=400)
    rows = []
    for iid in ordered:
        row = get_activity(cursor, int(organization_id), iid)
        if not row:
            raise CleaningTaskError("Task activity not found.", status=404)
        rows.append(row)
    if approve_all:
        _assert_approve_all_ready(cursor, int(organization_id), rows)
    catalog = _role_catalog(cursor, int(organization_id))
    approved: list[dict[str, Any]] = []
    wrote_remark = False
    for row in rows:
        if str(row.get("status")) == STATUS_APPROVED:
            approved.append(serialize_activity(row, catalog=catalog))
            continue
        # One section note for the batch. Each item still receives its own approval.
        remark = supervisor_remark if not wrote_remark else None
        approved.append(
            approve_activity(
                cursor,
                organization_id=int(organization_id),
                activity_id=int(row["id"]),
                supervisor_user_id=int(supervisor_user_id),
                supervisor_remark=remark,
            )
        )
        if str(remark or "").strip():
            wrote_remark = True
    return approved


def _assert_approve_all_ready(cursor, organization_id: int, rows: Sequence[Mapping[str, Any]]) -> None:
    """Block overall approval while the shared assignment is still unfinished."""
    group_ids = {str(row.get("assignment_group_id") or "") for row in rows}
    if len(group_ids) != 1:
        raise CleaningTaskError("Approve one assignment at a time.", status=400)
    gid = group_ids.pop()
    if not gid:
        return
    day = _coerce_business_date(rows[0].get("business_date"))
    if day is None:
        raise CleaningTaskError("This assignment cannot be verified yet.", status=400)
    activities = _activities_for_day(cursor, int(organization_id), day)
    assignments = [
        item
        for item in _day_responsibilities(cursor, int(organization_id), business_date=day)
        if str(item.get("assignment_group_id") or "") == gid
    ]
    if len(assignments) < 2 and not any(row.get("parent_activity_id") for row in rows):
        return
    by_resp = _latest_activity_by_resp(activities)
    name_ids = {int(item["user_id"]) for item in assignments}
    name_ids |= {int(row.get("user_id") or 0) for row in activities}
    names = _employee_names(cursor, int(organization_id), sorted(i for i in name_ids if i))
    catalog = _role_catalog(cursor, int(organization_id))
    pending_children = [
        act
        for act in activities
        if str(act.get("assignment_group_id") or "") == gid
        and act.get("parent_activity_id") is not None
        and str(act.get("status")) == STATUS_PENDING_APPROVAL
    ]
    entries = []
    for child in pending_children:
        member = next(
            (item for item in assignments if int(item["user_id"]) == int(child.get("user_id") or 0)),
            assignments[0] if assignments else None,
        )
        if member is None:
            continue
        entries.append(
            _group_item_queue_entry(
                member, child, catalog=catalog, names=names, status=DISPLAY_PENDING_APPROVAL
            )
        )
    if not entries:
        return
    role = str(assignments[0].get("role") or "") if assignments else ""
    cards = build_verification_review_cards(
        entries,
        assignments=assignments,
        activities=activities,
        by_resp=by_resp,
        names=names,
        catalog=catalog,
        templates_by_role={role: _activity_group_item_templates(cursor, int(organization_id), role)},
    )
    card = cards[0] if cards else None
    if not card or not card.get("can_approve_all"):
        raise CleaningTaskError(
            (card or {}).get("block_reason") or "This assignment cannot be verified yet.",
            status=400,
        )


def reject_activity_ids(
    cursor,
    *,
    organization_id: int,
    activity_ids: Sequence[Any],
    supervisor_user_id: int,
    reason: str,
) -> list[dict[str, Any]]:
    """Reject each pending record once. The same reason is stored on each row."""
    reason_clean = (reason or "").strip()
    if len(reason_clean) < 3:
        raise CleaningTaskError("A rejection reason is required.", status=400)
    ordered: list[int] = []
    for raw in activity_ids or []:
        iid = int(raw)
        if iid not in ordered:
            ordered.append(iid)
    if not ordered:
        raise CleaningTaskError("activity_id is required", status=400)
    catalog = _role_catalog(cursor, int(organization_id))
    rejected: list[dict[str, Any]] = []
    pending_found = False
    for iid in ordered:
        row = get_activity(cursor, int(organization_id), iid)
        if not row:
            raise CleaningTaskError("Task activity not found.", status=404)
        status = str(row.get("status") or "")
        if status == STATUS_REJECTED:
            rejected.append(serialize_activity(row, catalog=catalog))
            continue
        if status != STATUS_PENDING_APPROVAL:
            continue
        pending_found = True
        rejected.append(
            reject_activity(
                cursor,
                organization_id=int(organization_id),
                activity_id=iid,
                supervisor_user_id=int(supervisor_user_id),
                reason=reason_clean,
            )
        )
    if not rejected and not pending_found:
        raise CleaningTaskError("Only completed tasks awaiting verification can be rejected.", status=400)
    return rejected


def _group_item_queue_entry(
    item: Mapping[str, Any],
    child: Mapping[str, Any],
    *,
    catalog: Mapping[str, Mapping[str, Any]],
    names: Mapping[int, str],
    status: str,
) -> dict[str, Any]:
    """Queue row for one required group item. Approval must use the child activity."""
    labeled = dict(item)
    labeled["role"] = child.get("role") or item.get("role")
    entry = _contribution_entry(labeled, child, catalog=catalog, names=names, status=status)
    entry["activity_group_label"] = _role_label(item.get("role"), catalog)
    entry["parent_activity_id"] = int(child.get("parent_activity_id") or 0) or None
    return entry


def _queue_category_code(item, act, catalog) -> str | None:
    """Category already known on the assignment, activity, or role catalog."""
    info = (catalog or {}).get(str((item or {}).get("role") or "").strip()) or {}
    activity = act if isinstance(act, Mapping) else {}
    code = str(
        (item or {}).get("category_code")
        or activity.get("category_code")
        or info.get("category_code")
        or info.get("task_category_code")
        or ""
    ).strip()
    return code or None


def _contribution_entry(
    item: Mapping[str, Any],
    act: Mapping[str, Any] | None,
    *,
    catalog: Mapping[str, Mapping[str, Any]],
    names: Mapping[int, str],
    status: str,
) -> dict[str, Any]:
    return {
        "responsibility_id": int(item["id"]),
        "assignment_key": assignment_key(item),
        "assignment_group_id": item.get("assignment_group_id"),
        "shared": len(item.get("user_ids") or []) > 1,
        "role": item.get("role"),
        "role_label": _role_label(item.get("role"), catalog),
        "timing_label": item.get("timing_label")
        or timing_display(item.get("timing_mode"), item.get("start_time")),
        "employee_id": int(item["user_id"]),
        "employee_name": names.get(int(item["user_id"]), f"User #{item['user_id']}"),
        "assigned_employees": [
            names.get(int(x), f"User #{x}") for x in (item.get("user_ids") or [item["user_id"]])
        ],
        "status": status,
        "status_label": friendly_status_label(status, overdue=status == DISPLAY_OVERDUE),
        "category_code": _queue_category_code(item, act, catalog),
        "activity": serialize_activity(act, catalog=catalog) if act else None,
        "can_record_manual": status in {DISPLAY_PENDING, DISPLAY_OVERDUE, DISPLAY_REJECTED}
        or (act is None),
        "can_correct": bool(act) and str((act or {}).get("status") or "") in COMPLETED_STATUSES,
    }


def list_supervisor_queue(
    cursor,
    organization_id: int,
    *,
    business_date: date | None = None,
    status: str | None = None,
    user_id: int | None = None,
    role: str | None = None,
) -> dict[str, Any]:
    """
    Per-employee contribution queue for supervisor approval.

    Shared assignments appear once per member. Approval is always per employee
    contribution (not once for the whole group).
    """
    day = business_date or business_today()
    catalog = _role_catalog(cursor, int(organization_id))
    assignments = _day_responsibilities(cursor, organization_id, business_date=day)
    activities = _activities_for_day(cursor, organization_id, day)
    by_resp = _latest_activity_by_resp(activities)
    name_ids = {int(a["user_id"]) for a in assignments}
    name_ids |= {int(r["user_id"]) for r in activities}
    name_ids |= {
        int(r["approved_by_user_id"])
        for r in activities
        if r.get("approved_by_user_id") is not None
    }
    names = _employee_names(cursor, organization_id, sorted(name_ids))
    now = business_now()
    if getattr(now, "tzinfo", None) is not None:
        now = now.replace(tzinfo=None)

    buckets = {
        "pending_approval": [],
        "approved": [],
        "rejected": [],
        "not_started": [],
        "overdue": [],
        "in_progress": [],
        "excused": [],
        "completed_without_verification": [],
    }
    try:
        from backend.cleaning_task_shared_execution import excused_ids_by_group

        excused_by_group = excused_ids_by_group(cursor, int(organization_id), day)
    except Exception:
        excused_by_group = {}

    for item in assignments:
        if user_id is not None and int(item["user_id"]) != int(user_id):
            continue
        if role and str(item.get("role")) != str(role):
            continue
        rid = int(item["id"])
        act = by_resp.get(rid)
        excused_here = int(item["user_id"]) in excused_by_group.get(str(item.get("assignment_group_id") or "").strip(), set())
        if excused_here and (not act or str(act.get("status") or "") == STATUS_IN_PROGRESS):
            buckets["excused"].append(
                _contribution_entry(item, act, catalog=catalog, names=names, status="excused")
            )
            continue
        if act and str(act.get("status")) == STATUS_IN_PROGRESS:
            buckets["in_progress"].append(
                _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_IN_PROGRESS)
            )
        elif act and str(act.get("status")) == STATUS_PENDING_APPROVAL:
            buckets["pending_approval"].append(
                _contribution_entry(
                    item, act, catalog=catalog, names=names, status=DISPLAY_PENDING_APPROVAL
                )
            )
        elif act and str(act.get("status")) == STATUS_APPROVED:
            buckets["approved"].append(
                _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_APPROVED)
            )
        elif act and str(act.get("status")) == STATUS_COMPLETED:
            # The parent timer closes as completed. Verify the required items, not the parent.
            children = [
                child
                for child in activities
                if child.get("parent_activity_id") is not None
                and int(child.get("parent_activity_id") or 0) == int(act.get("id") or 0)
                and _subject_requires_verification(child)
            ]
            listed = False
            for child in children:
                child_status = str(child.get("status") or "")
                if child_status == STATUS_PENDING_APPROVAL:
                    buckets["pending_approval"].append(
                        _group_item_queue_entry(
                            item, child, catalog=catalog, names=names, status=DISPLAY_PENDING_APPROVAL
                        )
                    )
                    listed = True
                elif child_status == STATUS_REJECTED:
                    buckets["rejected"].append(
                        _group_item_queue_entry(
                            item, child, catalog=catalog, names=names, status=DISPLAY_REJECTED
                        )
                    )
                    listed = True
                elif child_status == STATUS_APPROVED:
                    buckets["approved"].append(
                        _group_item_queue_entry(
                            item, child, catalog=catalog, names=names, status=DISPLAY_APPROVED
                        )
                    )
                    listed = True
            if not listed:
                # Finished with no verification step. Keep it out of the verified bucket
                # so one completion cannot be counted again as an approval.
                buckets["completed_without_verification"].append(
                    _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_COMPLETED)
                )
        elif act and str(act.get("status")) == STATUS_REJECTED:
            buckets["rejected"].append(
                _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_REJECTED)
            )
        else:
            shifts = _day_shifts_for_user(cursor, organization_id, int(item["user_id"]), day)
            anchors = _shift_break_anchors(shifts)
            overdue = _is_overdue(
                timing_mode=str(item.get("timing_mode") or "anytime"),
                planned_start_time=item.get("start_time"),
                now=now,
                business_date=day,
                **anchors,
            )
            if overdue:
                buckets["overdue"].append(
                    _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_OVERDUE)
                )
            else:
                buckets["not_started"].append(
                    _contribution_entry(item, act, catalog=catalog, names=names, status=DISPLAY_PENDING)
                )

    if status:
        key = str(status).strip().lower()
        alias = {
            "pending": "not_started",
            "not_started": "not_started",
            "pending_approval": "pending_approval",
            "approved": "approved",
            "rejected": "rejected",
            "overdue": "overdue",
            "in_progress": "in_progress",
            "started": "in_progress",
        }.get(key)
        if alias:
            buckets = {k: (v if k == alias else []) for k, v in buckets.items()}

    for rows in buckets.values():
        for row in rows:
            if row.get("category_code"):
                continue
            meta = _task_meta_for_role(cursor, int(organization_id), str(row.get("role") or ""))
            row["category_code"] = str(meta.get("category_code") or "intra_day")

    # Shift-end: incomplete / overdue / still waiting on supervisor approval.
    # The closing-day list is End of Day work only. Ordinary open activities stay
    # in the other buckets so their warnings remain, without a closing instruction.
    open_rows = (
        buckets["not_started"]
        + buckets["in_progress"]
        + buckets["overdue"]
        + buckets["pending_approval"]
        + buckets["rejected"]
    )
    shift_end = {
        "incomplete": buckets["not_started"] + buckets["in_progress"] + buckets["rejected"],
        "overdue": buckets["overdue"],
        "pending_approval": buckets["pending_approval"],
        "blocking_close": open_rows,
        "end_of_day_close": [
            row for row in open_rows if str(row.get("category_code") or "") == "end_of_day"
        ],
    }

    return {
        "business_date": str(day),
        "approval_policy": "per_employee_contribution",
        "approval_policy_label": (
            "A shared assignment is one verification. Approve all of its checklist records together. "
            "Expand the card to see who checked off each item. Those records stay separate."
        ),
        "verification_cards": build_verification_review_cards(
            buckets["pending_approval"],
            assignments=_with_shared_checklists(cursor, int(organization_id), assignments, activities),
            activities=activities,
            by_resp=by_resp,
            names=names,
            catalog=catalog,
            excused_by_group=excused_by_group,
            templates_by_role={
                str(item.get("role") or ""): _activity_group_item_templates(
                    cursor, int(organization_id), str(item.get("role") or "")
                )
                for item in assignments
                if str(item.get("role") or "").startswith("agroup_")
            },
        ),
        "shift_end": shift_end,
        **buckets,
    }


def _group_shared_assignments(
    assignments: Sequence[Mapping[str, Any]],
    by_resp: Mapping[int, Mapping[str, Any]],
    *,
    catalog: Mapping[str, Mapping[str, Any]],
    names: Mapping[int, str],
    now: datetime,
    cursor,
    organization_id: int,
    business_date: date,
    user_id: int | None = None,
    role: str | None = None,
    activities: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One dashboard row per shared/solo assignment, with member contributions nested."""
    activities_all = list(activities or [])
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for item in assignments:
        if user_id is not None and int(item["user_id"]) != int(user_id):
            continue
        if role and str(item.get("role")) != str(role):
            continue
        key = assignment_key(item)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(dict(item))

    shift_users = [
        int(member["user_id"])
        for members in groups.values()
        for member in members
        if member.get("user_id")
    ]
    shifts_by_user = _day_shifts_by_user(cursor, int(organization_id), shift_users, business_date)
    shared_checklist_cache: dict[int, list[dict[str, Any]]] = {}

    out: list[dict[str, Any]] = []
    for key in order:
        members = groups[key]
        sample = members[0]
        contributions = []
        member_statuses = []
        for member in members:
            rid = int(member["id"])
            act = by_resp.get(rid)
            if act and str(act.get("status")) == STATUS_IN_PROGRESS:
                st = DISPLAY_IN_PROGRESS
            elif act and str(act.get("status")) == STATUS_PENDING_APPROVAL:
                st = DISPLAY_PENDING_APPROVAL
            elif act and str(act.get("status")) == STATUS_APPROVED:
                st = DISPLAY_APPROVED
            elif act and str(act.get("status")) == STATUS_COMPLETED:
                st = DISPLAY_COMPLETED
            elif act and str(act.get("status")) == STATUS_REJECTED:
                st = DISPLAY_REJECTED
            else:
                anchors = _shift_break_anchors(shifts_by_user.get(int(member["user_id"])) or [])
                overdue = _is_overdue(
                    timing_mode=str(member.get("timing_mode") or "anytime"),
                    planned_start_time=member.get("start_time"),
                    now=now,
                    business_date=business_date,
                    **anchors,
                )
                st = DISPLAY_OVERDUE if overdue else DISPLAY_PENDING
            member_statuses.append(st)
            entry = _contribution_entry(member, act, catalog=catalog, names=names, status=st)
            # Activity-group drill-down: nest item-level child activities under the parent.
            if act and (
                str(act.get("activity_kind") or "") == "group"
                or str(member.get("role") or "").startswith("agroup_")
            ):
                children = [
                    serialize_activity(a, catalog=catalog)
                    for a in activities_all
                    if a.get("parent_activity_id") is not None
                    and int(a.get("parent_activity_id") or 0) == int(act.get("id") or 0)
                    and int(a.get("user_id") or 0) == int(member.get("user_id") or 0)
                ]
                # Shared checklist is one list for the assignment. Per-employee
                # copies hide a partner's check-off and look like "Not checked off".
                entry["group_items"] = [] if act.get("shared_session_id") is not None else children
                entry["is_activity_group"] = True
                entry["execution_mode"] = (
                    "shared" if act.get("shared_session_id") is not None else "individual"
                )
                if act.get("duration_seconds") is not None:
                    entry["group_duration_seconds"] = int(act.get("duration_seconds") or 0)
                # Shared checklist once per assignment (who completed each item).
                if act.get("shared_session_id") is not None:
                    session_id = int(act["shared_session_id"])
                    try:
                        if session_id not in shared_checklist_cache:
                            from backend.cleaning_task_shared_execution import (
                                list_shared_session_items,
                                serialize_shared_item,
                            )

                            shared_items = list_shared_session_items(
                                cursor, int(organization_id), session_id
                            )
                            from backend.cleaning_task_shared_execution import load_employee_checks

                            check_map = load_employee_checks(
                                cursor,
                                int(organization_id),
                                [int(it.get("id") or 0) for it in shared_items],
                            )
                            for it in shared_items:
                                it["employee_checks"] = check_map.get(int(it.get("id") or 0)) or []
                            name_ids = {
                                int(it["completed_by_user_id"])
                                for it in shared_items
                                if it.get("completed_by_user_id") is not None
                            }
                            for rows in check_map.values():
                                name_ids.update(
                                    int(row.get("user_id") or 0) for row in rows if row.get("user_id")
                                )
                            item_names = _employee_names(cursor, int(organization_id), sorted(name_ids))
                            shared_checklist_cache[session_id] = apply_shared_item_verification(
                                [
                                    serialize_shared_item(
                                        it,
                                        catalog=catalog,
                                        meta=_task_meta_for_role(
                                            cursor, int(organization_id), str(it.get("task_code") or "")
                                        ),
                                        names=item_names,
                                    )
                                    for it in shared_items
                                ],
                                activities_all,
                            )
                        entry["shared_checklist_items"] = shared_checklist_cache[session_id]
                        entry["shared_session_id"] = session_id
                        from backend.cleaning_task_shared_execution import excused_user_ids_for_session

                        entry["excused_user_ids"] = excused_user_ids_for_session(
                            cursor, int(organization_id), session_id
                        )
                    except Exception:
                        pass
            subjects = verification_subjects_for_contribution(entry)
            entry["verification_status"] = verification_status_from_subjects(subjects)
            entry["verification_label"] = _VERIFICATION_LABELS[entry["verification_status"]]
            entry["completion_status"] = completion_status_from_members([st])
            entry["completion_label"] = _COMPLETION_LABELS[entry["completion_status"]]
            contributions.append(entry)
            # Only attach shared checklist once on the assignment row (after loop).

        # Assignment-level rollup for display (worst outstanding state first).
        if DISPLAY_OVERDUE in member_statuses:
            rollup = DISPLAY_OVERDUE
        elif DISPLAY_IN_PROGRESS in member_statuses:
            rollup = DISPLAY_IN_PROGRESS
        elif DISPLAY_PENDING_APPROVAL in member_statuses:
            rollup = DISPLAY_PENDING_APPROVAL
        elif DISPLAY_REJECTED in member_statuses:
            rollup = DISPLAY_REJECTED
        elif all(s == DISPLAY_APPROVED for s in member_statuses):
            rollup = DISPLAY_APPROVED
        elif all(s in (DISPLAY_APPROVED, DISPLAY_COMPLETED) for s in member_statuses):
            rollup = (
                DISPLAY_APPROVED
                if all(s == DISPLAY_APPROVED for s in member_statuses)
                else DISPLAY_COMPLETED
            )
        elif any(s == DISPLAY_APPROVED for s in member_statuses) or any(
            s == DISPLAY_PENDING_APPROVAL for s in member_statuses
        ):
            rollup = DISPLAY_PENDING_APPROVAL if DISPLAY_PENDING_APPROVAL in member_statuses else "partial"
        elif any(s == DISPLAY_COMPLETED for s in member_statuses):
            rollup = "partial" if any(s == DISPLAY_PENDING for s in member_statuses) else DISPLAY_COMPLETED
        else:
            rollup = DISPLAY_PENDING

        completion_status = completion_status_from_members(member_statuses)
        verification_status = verification_status_from_subjects(
            [
                subject
                for contrib in contributions
                for subject in verification_subjects_for_contribution(contrib)
            ]
        )
        execution_mode = str(sample.get("execution_mode") or "individual")
        shared_checklist = None
        shared_session_id = None
        for contrib in contributions:
            if contrib.get("shared_checklist_items"):
                shared_checklist = contrib.get("shared_checklist_items")
                shared_session_id = contrib.get("shared_session_id")
                break
        # Shared Floor & Washer style: participation finish ≠ checklist complete.
        # Do not silently treat unfinished required checklist items as checked off.
        checklist_status = None
        checklist_complete = None
        if shared_checklist:
            checklist_complete, checklist_status, completion_status, rollup = (
                apply_shared_checklist_to_assignment_status(
                    shared_checklist,
                    completion_status=completion_status,
                    rollup=rollup,
                    member_statuses=member_statuses,
                )
            )
            # Once required checklist is done, verification children drive waiting/verified.
            if checklist_complete and verification_status == VERIFICATION_WAITING:
                if rollup in {DISPLAY_COMPLETED, DISPLAY_APPROVED}:
                    rollup = DISPLAY_PENDING_APPROVAL
        copy = _assignment_copy(cursor, int(organization_id), sample)
        out.append(
            apply_assignment_reporting(
            {
                "assignment_key": key,
                "assignment_group_id": sample.get("assignment_group_id"),
                "shared": len(members) > 1,
                "execution_mode": execution_mode,
                "role": sample.get("role"),
                "role_label": _role_label(sample.get("role"), catalog),
                "timing_label": sample.get("timing_label")
                or timing_display(sample.get("timing_mode"), sample.get("start_time")),
                "assigned_employees": sorted(
                    {
                        names.get(int(m["user_id"]), f"User #{m['user_id']}")
                        for m in members
                    },
                    key=lambda s: s.lower(),
                ),
                "status": rollup,
                "status_label": friendly_status_label(rollup, overdue=rollup == DISPLAY_OVERDUE),
                "completion_status": completion_status,
                "completion_label": _COMPLETION_LABELS[completion_status],
                "verification_status": verification_status,
                "verification_label": _VERIFICATION_LABELS[verification_status],
                "checklist_status": checklist_status,
                "checklist_complete": checklist_complete if shared_checklist else None,
                "category_code": (
                    _task_meta_for_role(cursor, int(organization_id), str(sample.get("role") or "")).get(
                        "category_code"
                    )
                    or "intra_day"
                ),
                "contributions": contributions,
                "shared_session_id": shared_session_id,
                "excused_user_ids": sorted(
                    {
                        int(uid)
                        for contrib in contributions
                        for uid in (contrib.get("excused_user_ids") or [])
                    }
                ),
                "shared_checklist_items": shared_checklist,
                "has_manual_completion": any(
                    (c.get("activity") or {}).get("is_manual_completion") for c in contributions
                ),
                "instructions": copy.get("instructions"),
                "instructions_es": copy.get("instructions_es"),
                "name_es": copy.get("name_es"),
                "activity_group_items": _activity_group_item_templates(
                    cursor, int(organization_id), str(sample.get("role") or "")
                ),
                "checklist_sections": [],
                "remarks": [],
                "remark_count": 0,
                "members": [
                    {
                        "employee_id": int(m["user_id"]),
                        "employee_name": names.get(int(m["user_id"]), f"User #{m['user_id']}"),
                        "responsibility_id": int(m["id"]),
                    }
                    for m in members
                ],
            }
            )
        )
    from backend.task_section_verification import section_rollups

    for row in out:
        row["checklist_sections"] = section_rollups(row.get("shared_checklist_items") or [])
    try:
        from backend.task_activity_remarks import attach_remarks, remarks_index_for_assignments

        attach_remarks(out, remarks_index_for_assignments(cursor, int(organization_id), out))
    except Exception:
        pass
    return out


def _assignment_copy(cursor, organization_id: int, sample: Mapping[str, Any]) -> dict[str, str | None]:
    """Live group copy. Historical checklist snapshots stay on the session item."""
    role = str(sample.get("role") or "")
    try:
        from backend.task_activity_groups import get_activity_group, is_activity_group_code

        if is_activity_group_code(role):
            group = get_activity_group(cursor, int(organization_id), role_code=role) or {}
            text = str(group.get("instructions") or "").strip()
            spanish = str(group.get("instructions_es") or "").strip()
            name_es = str(group.get("name_es") or "").strip()
            if text or spanish or name_es:
                return {
                    "instructions": text or None,
                    "instructions_es": spanish or None,
                    "name_es": name_es or None,
                }
    except Exception:
        pass
    return {"instructions": None, "instructions_es": None, "name_es": None}


def _assignment_instructions(cursor, organization_id: int, sample: Mapping[str, Any]) -> str | None:
    """Group instructions, otherwise the assignment instructions already stored on the schedule."""
    return _assignment_copy(cursor, organization_id, sample).get("instructions")


def _activity_group_item_templates(cursor, organization_id: int, role: str) -> list[dict[str, Any]]:
    """Catalog items for an activity-group role (for manual shared attribution UI)."""
    try:
        from backend.task_activity_groups import get_activity_group, is_activity_group_code

        if not is_activity_group_code(role):
            return []
        group = get_activity_group(cursor, int(organization_id), role_code=str(role))
        if not group:
            return []
        return [
            {
                "task_code": str(it.get("task_code") or ""),
                "task_name": str(it.get("task_name") or it.get("name") or it.get("task_code") or ""),
                "required": bool(it.get("required", True)),
                "display_order": int(it.get("display_order") or 0),
            }
            for it in (group.get("items") or [])
            if it.get("task_code")
        ]
    except Exception:
        return []


_SUCCESS_DISPLAY = frozenset({DISPLAY_COMPLETED, DISPLAY_APPROVED, DISPLAY_PENDING_APPROVAL})
_STARTED_DISPLAY = _SUCCESS_DISPLAY | frozenset({DISPLAY_IN_PROGRESS, DISPLAY_REJECTED})


def partner_participation_state(status: Any) -> str:
    """Assigned partner vs someone whose own timer is running vs finished."""
    st = str(status or "")
    if st == STATUS_IN_PROGRESS:
        return "working"
    if st in COMPLETED_STATUSES:
        return "finished"
    return "assigned"


def _shared_partner_rows(
    item: Mapping[str, Any],
    viewer_user_id: int,
    names: Mapping[int, str],
    by_resp: Mapping[int, Mapping[str, Any]],
    excused_ids: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Other employees on a Shared Execution assignment, including those who have not started."""
    if str(item.get("execution_mode") or "") != "shared":
        return []
    if len(item.get("user_ids") or []) < 2:
        return []
    labels = {
        "working": "Working now",
        "assigned": "Not started",
        "finished": "Finished",
        "excused": "Excused",
    }
    excused = {int(uid) for uid in (excused_ids or set())}
    out: list[dict[str, Any]] = []
    for member in item.get("members") or []:
        mid = int(member.get("user_id") or 0)
        if not mid or mid == int(viewer_user_id):
            continue
        act = by_resp.get(int(member.get("id") or 0))
        if mid in excused:
            state = "excused"
        else:
            state = partner_participation_state(None if not act else act.get("status"))
        out.append(
            {
                "user_id": mid,
                "name": names.get(mid, f"User #{mid}"),
                "state": state,
                "state_label": labels[state],
            }
        )
    out.sort(key=lambda row: str(row["name"]).lower())
    return out


def partners_for_activity(cursor, organization_id: int, activity: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Partners for one open shared activity. Individual and standalone tasks get none."""
    day = _coerce_business_date(activity.get("business_date"))
    if day is None:
        return []
    group = str(activity.get("assignment_group_id") or "").strip()
    role = str(activity.get("role") or "")
    if not group:
        return []
    rows = _day_responsibilities(cursor, int(organization_id), business_date=day)
    members = [
        row
        for row in rows
        if str(row.get("assignment_group_id") or "").strip() == group
        and str(row.get("role") or "") == role
    ]
    if len(members) < 2 or str(members[0].get("execution_mode") or "") != "shared":
        return []
    names = _employee_names(cursor, int(organization_id), [int(row["user_id"]) for row in members])
    by_resp = _latest_activity_by_resp(_activities_for_day(cursor, int(organization_id), day))
    sample = dict(members[0])
    sample["members"] = members
    sample["user_ids"] = [int(row["user_id"]) for row in members]
    sample["execution_mode"] = "shared"
    excused: set[int] = set()
    try:
        from backend.cleaning_task_shared_execution import excused_ids_by_group, excused_user_ids_for_session

        if activity.get("shared_session_id"):
            excused = set(excused_user_ids_for_session(cursor, int(organization_id), int(activity["shared_session_id"])))
        else:
            excused = excused_ids_by_group(cursor, int(organization_id), day).get(group, set())
    except Exception:
        excused = set()
    return _shared_partner_rows(sample, int(activity.get("user_id") or 0), names, by_resp, excused)


COMPLETION_NOT_STARTED = "not_started"
COMPLETION_IN_PROGRESS = "in_progress"
COMPLETION_COMPLETED = "completed"
VERIFICATION_NOT_REQUIRED = "not_required"
VERIFICATION_WAITING = "waiting"
VERIFICATION_PARTIAL = "partial"
VERIFICATION_VERIFIED = "verified"
VERIFICATION_NEEDS_CORRECTION = "needs_correction"

_SHARED_CHECKLIST_DONE = frozenset(
    {
        STATUS_COMPLETED,
        STATUS_APPROVED,
        STATUS_PENDING_APPROVAL,
        "completed",
        "approved",
        "verified",
        "pending_approval",
        "pending_verification",
    }
)


def shared_required_checklist_progress(
    shared_checklist: Sequence[Mapping[str, Any]] | None,
) -> tuple[bool, str | None, int, int]:
    """Return (complete, checklist_status, done_count, required_count).

    Participation finish is independent; required checklist gates assignment Completed.
    """
    items = [item for item in (shared_checklist or []) if isinstance(item, Mapping)]
    required = []
    for item in items:
        if not item.get("required", True):
            continue
        checks = [check for check in (item.get("employee_checks") or []) if isinstance(check, Mapping)]
        if checks:
            live = [check for check in checks if str(check.get("status") or "").lower() != "excused"]
            if live:
                required.extend(live)
            elif str(item.get("status") or "").lower() not in _SHARED_CHECKLIST_DONE:
                required.append(item)
        else:
            required.append(item)
    if not required:
        return True, None, 0, 0
    done = [
        item
        for item in required
        if str(item.get("status") or "").lower() in _SHARED_CHECKLIST_DONE
    ]
    complete = len(done) == len(required)
    if complete:
        status = COMPLETION_COMPLETED
    elif done:
        status = COMPLETION_IN_PROGRESS
    else:
        status = COMPLETION_NOT_STARTED
    return complete, status, len(done), len(required)


def apply_shared_checklist_to_assignment_status(
    shared_checklist: Sequence[Mapping[str, Any]] | None,
    *,
    completion_status: str,
    rollup: str,
    member_statuses: Sequence[str] | None = None,
) -> tuple[bool | None, str | None, str, str]:
    """Gate assignment Completed on required shared checklist items.

    Returns (checklist_complete, checklist_status, completion_status, rollup).
    Historical activity rows are not rewritten — display/totals only.
    """
    if shared_checklist is None:
        return None, None, completion_status, rollup
    complete, checklist_status, done_n, req_n = shared_required_checklist_progress(
        shared_checklist
    )
    if req_n == 0:
        return True, checklist_status, completion_status, rollup
    if not complete:
        # Timers may be finished; assignment stays In Progress until checklist done.
        # A pending-approval rollup is the same hole: a finished timer is not checklist completion.
        if done_n or any(
            str(s) in _STARTED_DISPLAY or str(s) in _FINISHED_WORK_DISPLAY
            for s in (member_statuses or [])
        ):
            checklist_status = COMPLETION_IN_PROGRESS
        if completion_status == COMPLETION_COMPLETED:
            completion_status = COMPLETION_IN_PROGRESS
        if rollup in {DISPLAY_COMPLETED, DISPLAY_APPROVED, DISPLAY_PENDING_APPROVAL}:
            rollup = DISPLAY_IN_PROGRESS
    return complete, checklist_status, completion_status, rollup

_COMPLETION_LABELS = {
    COMPLETION_NOT_STARTED: "Not Started",
    COMPLETION_IN_PROGRESS: "In Progress",
    COMPLETION_COMPLETED: "Completed",
}
_VERIFICATION_LABELS = {
    VERIFICATION_NOT_REQUIRED: "Not Required",
    VERIFICATION_WAITING: "Waiting for Verification",
    VERIFICATION_PARTIAL: "Partially Verified",
    VERIFICATION_VERIFIED: "Verified",
    VERIFICATION_NEEDS_CORRECTION: "Needs Correction",
}
_FINISHED_WORK_DISPLAY = frozenset(
    {DISPLAY_COMPLETED, DISPLAY_APPROVED, DISPLAY_PENDING_APPROVAL, DISPLAY_REJECTED}
)


def _subject_requires_verification(item: Mapping[str, Any] | None) -> bool:
    if not item:
        return False
    required = item.get("verification_required")
    method = str(item.get("verification_method") or "").strip().lower()
    if required in (0, False, "0") or method == "none":
        return False
    if required in (1, True, "1"):
        return True
    return method in {"supervisor", "employee", "role"}


def _subject_verification_state(item: Mapping[str, Any]) -> str:
    status = str(item.get("display_status") or item.get("status") or "").strip().lower()
    if status in {STATUS_PENDING_APPROVAL, DISPLAY_PENDING_APPROVAL, "pending_verification"}:
        return VERIFICATION_WAITING
    if status in {STATUS_APPROVED, DISPLAY_APPROVED, "verified"}:
        return VERIFICATION_VERIFIED
    if status in {STATUS_REJECTED, DISPLAY_REJECTED}:
        return VERIFICATION_NEEDS_CORRECTION
    return "other"


def verification_status_from_subjects(subjects: Sequence[Mapping[str, Any]]) -> str:
    """Roll verification up from the items that actually require it.

    Activity-group parents are stored as completed with verification not required.
    The required task items carry the verification state.
    """
    required = [item for item in subjects or [] if _subject_requires_verification(item)]
    if not required:
        return VERIFICATION_NOT_REQUIRED
    states = [_subject_verification_state(item) for item in required]
    if any(state == VERIFICATION_NEEDS_CORRECTION for state in states):
        return VERIFICATION_NEEDS_CORRECTION
    verified = sum(state == VERIFICATION_VERIFIED for state in states)
    if verified == len(states):
        return VERIFICATION_VERIFIED
    if verified:
        return VERIFICATION_PARTIAL
    return VERIFICATION_WAITING


def apply_shared_item_verification(
    items: Sequence[Mapping[str, Any]],
    activities: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Copy each checklist item's approval row onto the shared item.

    The shared item row stays ``completed`` after check-off. The child activity
    is the verification record.
    """
    status_by_id = {
        int(row["id"]): str(row.get("status") or "")
        for row in activities or []
        if isinstance(row, Mapping) and row.get("id") is not None
    }
    out: list[dict[str, Any]] = []
    for item in items or []:
        copied = dict(item)
        child_id = copied.get("child_activity_id")
        child_status = status_by_id.get(int(child_id)) if child_id is not None else None
        if child_status:
            copied["records"] = [{"activity_id": int(child_id), "status": child_status}]
            if child_status in {STATUS_APPROVED, STATUS_REJECTED, STATUS_PENDING_APPROVAL}:
                copied["status"] = child_status
        out.append(copied)
    return out


def verification_subjects_for_contribution(contrib: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    items = [item for item in (contrib.get("group_items") or []) if isinstance(item, Mapping)]
    if items:
        return items
    shared = [
        item for item in (contrib.get("shared_checklist_items") or []) if isinstance(item, Mapping)
    ]
    if shared:
        return shared
    activity = contrib.get("activity") or {}
    if activity:
        return [activity]
    return []


def completion_status_from_members(statuses: Sequence[str]) -> str:
    values = [str(status or "") for status in statuses]
    if values and all(status in _FINISHED_WORK_DISPLAY for status in values):
        return COMPLETION_COMPLETED
    if any(status in _STARTED_DISPLAY or status in _FINISHED_WORK_DISPLAY for status in values):
        return COMPLETION_IN_PROGRESS
    return COMPLETION_NOT_STARTED


def assignment_completion_status(row: Mapping[str, Any]) -> str:
    return completion_status_from_members(
        [str(contrib.get("status") or "") for contrib in (row.get("contributions") or [])]
    )


def assignment_verification_status(row: Mapping[str, Any]) -> str:
    subjects: list[Mapping[str, Any]] = []
    for contrib in row.get("contributions") or []:
        subjects.extend(verification_subjects_for_contribution(contrib))
    return verification_status_from_subjects(subjects)


def assignment_is_started(row: Mapping[str, Any]) -> bool:
    return any(str(c.get("status") or "") in _STARTED_DISPLAY for c in (row.get("contributions") or []))


def assignment_is_completed(row: Mapping[str, Any]) -> bool:
    """One required assignment is complete when every member has finished the work.

    Shared Execution is still one assignment: two finished timers do not make two completions.
    A partner who has not finished keeps the assignment incomplete. A finished submission
    that needs correction is still complete; it is not verified.
    Required shared checklist items must also be complete — participation alone is not enough.
    """
    if str(row.get("overall_status") or "") in {
        COMPLETION_NOT_STARTED,
        COMPLETION_IN_PROGRESS,
        DISPLAY_OVERDUE,
    }:
        return False
    if row.get("checklist_complete") is False:
        return False
    if str(row.get("execution_mode") or "") == "shared":
        items = row.get("shared_checklist_items")
        if items is not None:
            complete, _, _, req_n = shared_required_checklist_progress(items)
            if req_n and not complete:
                return False
    recorded = str(row.get("completion_status") or "")
    if recorded:
        return recorded == COMPLETION_COMPLETED
    contribs = list(row.get("contributions") or [])
    if not contribs:
        return False
    return all(str(c.get("status") or "") in _SUCCESS_DISPLAY for c in contribs)


def _contribution_verification_satisfied(contrib: Mapping[str, Any]) -> bool:
    status = str(contrib.get("status") or "")
    if status not in _SUCCESS_DISPLAY:
        return False
    rolled = verification_status_from_subjects(verification_subjects_for_contribution(contrib))
    if rolled == VERIFICATION_VERIFIED:
        return True
    if rolled != VERIFICATION_NOT_REQUIRED:
        return False
    activity = contrib.get("activity") if isinstance(contrib.get("activity"), Mapping) else {}
    approved = {STATUS_APPROVED, DISPLAY_APPROVED, "approved", "verified"}
    return status in approved or str(activity.get("status") or "") in approved


def assignment_is_verified(row: Mapping[str, Any]) -> bool:
    """Supervisor approval counts only after the shared work is actually finished.

    An open required checklist, or a participant who has not finished, keeps the
    group unverified even if a contribution status says approved.
    """
    if row.get("checklist_complete") is False:
        return False
    if str(row.get("overall_status") or "") in {
        COMPLETION_NOT_STARTED,
        COMPLETION_IN_PROGRESS,
        DISPLAY_OVERDUE,
    }:
        return False
    contribs = list(row.get("contributions") or [])
    participation = [str(c.get("participation_status") or "") for c in contribs]
    if any(p in {PARTICIPATION_NOT_STARTED, PARTICIPATION_IN_PROGRESS} for p in participation):
        return False
    if not assignment_is_completed(row):
        return False
    return bool(contribs) and all(_contribution_verification_satisfied(c) for c in contribs)


PARTICIPATION_NOT_STARTED = "not_started"
PARTICIPATION_IN_PROGRESS = "in_progress"
PARTICIPATION_FINISHED = "finished"
OVERALL_PENDING_VERIFICATION = "pending_verification"


def employee_participation_counts(assignments: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    """Count employee participations, not unique people and not assignments.

    An employee on two activities counts twice. A shared group still contributes
    one row per assigned employee.
    """
    assigned = 0
    started = 0
    for row in assignments or []:
        if not isinstance(row, Mapping):
            continue
        for contrib in row.get("contributions") or []:
            if not isinstance(contrib, Mapping):
                continue
            assigned += 1
            part = str(contrib.get("participation_status") or "")
            if part not in {
                PARTICIPATION_NOT_STARTED,
                PARTICIPATION_IN_PROGRESS,
                PARTICIPATION_FINISHED,
            }:
                part = participation_status_from_display(contrib.get("status"))
            if part in {PARTICIPATION_IN_PROGRESS, PARTICIPATION_FINISHED}:
                started += 1
    return assigned, started


def _review_wall(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value).replace("T", " ")[:19]


def _with_shared_checklists(
    cursor,
    organization_id: int,
    assignments: Sequence[Mapping[str, Any]],
    activities: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Attach the one shared checklist so review cards can show responsibility."""
    session_by_group: dict[str, int] = {}
    for act in activities or []:
        session_id = act.get("shared_session_id")
        group_id = str(act.get("assignment_group_id") or "").strip()
        if session_id is not None and group_id and group_id not in session_by_group:
            session_by_group[group_id] = int(session_id)
    if not session_by_group:
        return [dict(row) for row in assignments or []]
    from backend.cleaning_task_shared_execution import list_shared_session_items, serialize_shared_item
    from backend.task_activity_item_responsibility import parse_user_ids

    serialized: dict[str, list[dict[str, Any]]] = {}
    for group_id, session_id in session_by_group.items():
        try:
            shared_items = list_shared_session_items(cursor, int(organization_id), session_id)
        except Exception:
            continue
        name_ids = {
            int(it["completed_by_user_id"])
            for it in shared_items
            if it.get("completed_by_user_id") is not None
        }
        for it in shared_items:
            raw = it.get("responsibility_snapshot_json")
            if not raw:
                continue
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                name_ids.update(parse_user_ids(parsed.get("user_ids")))
        item_names = _employee_names(cursor, int(organization_id), sorted(name_ids)) if name_ids else {}
        serialized[group_id] = [
            serialize_shared_item(
                it,
                catalog=_role_catalog(cursor, int(organization_id)),
                meta=_task_meta_for_role(cursor, int(organization_id), str(it.get("task_code") or "")),
                names=item_names,
            )
            for it in shared_items
        ]
    out = []
    for row in assignments or []:
        item = dict(row)
        item["assignment_key"] = assignment_key(item)
        group_id = str(item.get("assignment_group_id") or "").strip()
        if group_id in serialized:
            item["shared_checklist_items"] = serialized[group_id]
        out.append(item)
    return out


def _review_item_from_shared(item: Mapping[str, Any], shared: Mapping[str, Any]) -> dict[str, Any]:
    """One shared check-off. Responsibility and the actual checker both stay visible."""
    checked = str(shared.get("status") or "") in {"completed", "approved", "verified"}
    record = None
    if shared.get("completed_by_name") or shared.get("completed_at") or shared.get("child_activity_id"):
        record = {
            "activity_id": shared.get("child_activity_id"),
            "employee_id": shared.get("completed_by_user_id"),
            "employee_name": shared.get("completed_by_name"),
            "checked_off_at": shared.get("completed_at"),
            "status": shared.get("status"),
            "rejection_reason": None,
        }
    out = dict(item)
    out["task_code"] = shared.get("task_code") or out.get("task_code")
    out["task_label"] = shared.get("task_name") or out.get("task_label")
    out["checked_off"] = checked
    out["responsibility_label"] = shared.get("responsibility_label") or "Any assigned employee"
    out["responsibility_mode"] = shared.get("responsibility_mode") or "team"
    out["completed_by_name"] = shared.get("completed_by_name")
    out["checked_off_at"] = shared.get("completed_at")
    out["completion_input"] = shared.get("completion_input")
    out["section_label"] = shared.get("section_label")
    out["section_order"] = shared.get("section_order") or 0
    out["instructions"] = shared.get("instructions")
    out["instructions_es"] = shared.get("instructions_es")
    out["task_name_es"] = shared.get("task_name_es")
    out["section_label_es"] = shared.get("section_label_es")
    out["display_order"] = shared.get("display_order") or 0
    out["input_schema"] = shared.get("input_schema") or []
    out["records"] = [record] if record else []
    return out


def build_verification_review_cards(
    pending_entries: Sequence[Mapping[str, Any]],
    *,
    assignments: Sequence[Mapping[str, Any]],
    activities: Sequence[Mapping[str, Any]],
    by_resp: Mapping[int, Mapping[str, Any]],
    names: Mapping[int, str],
    catalog: Mapping[str, Mapping[str, Any]],
    templates_by_role: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    excused_by_group: Mapping[str, set[int]] | None = None,
) -> list[dict[str, Any]]:
    """One review card per assignment. Underlying checklist rows are not merged."""
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    order: list[str] = []
    for entry in pending_entries or []:
        if not isinstance(entry, Mapping):
            continue
        key = str(entry.get("assignment_key") or f"solo:{entry.get('responsibility_id')}")
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(entry)

    cards: list[dict[str, Any]] = []
    done_states = {STATUS_PENDING_APPROVAL, STATUS_APPROVED, STATUS_COMPLETED}
    for key in order:
        entries = grouped[key]
        members = [row for row in assignments or [] if assignment_key(row) == key]
        parent_role = str((members[0].get("role") if members else entries[0].get("role")) or "")
        title = entries[0].get("activity_group_label") or entries[0].get("role_label") or _role_label(
            parent_role, catalog
        )
        participation: list[dict[str, Any]] = []
        unfinished = False
        parent_ids: set[int] = set()
        member_rows = members or []
        if member_rows:
            for member in member_rows:
                act = by_resp.get(int(member["id"])) if by_resp else None
                uid = int(member["user_id"])
                group_id = str(member.get("assignment_group_id") or "").strip()
                excused_ids = (excused_by_group or {}).get(group_id, set())
                if uid in excused_ids:
                    part = "excused"
                else:
                    part = participation_status_from_display(None if not act else act.get("status"))
                if part not in {PARTICIPATION_FINISHED, "excused"}:
                    unfinished = True
                if act and act.get("id") is not None and act.get("parent_activity_id") is None:
                    parent_ids.add(int(act["id"]))
                participation.append(
                    {
                        "employee_id": uid,
                        "employee_name": names.get(uid, f"User #{uid}"),
                        "participation_status": part,
                        "participation_label": {
                            PARTICIPATION_NOT_STARTED: "Not Started",
                            PARTICIPATION_IN_PROGRESS: "In Progress",
                            PARTICIPATION_FINISHED: "Finished",
                            "excused": "Excused",
                        }.get(part, "Not Started"),
                        "started_at": _review_wall(None if not act else act.get("started_at")),
                        "finished_at": _review_wall(None if not act else act.get("ended_at"))
                        if part in {PARTICIPATION_FINISHED, "excused"}
                        else None,
                    }
                )
        else:
            entry = entries[0]
            act = entry.get("activity") if isinstance(entry.get("activity"), Mapping) else {}
            part = participation_status_from_display(entry.get("status") or act.get("status"))
            unfinished = part != PARTICIPATION_FINISHED
            uid = int(entry.get("employee_id") or act.get("user_id") or 0)
            participation.append(
                {
                    "employee_id": uid,
                    "employee_name": entry.get("employee_name") or names.get(uid, f"User #{uid}"),
                    "participation_status": part,
                    "participation_label": {
                        PARTICIPATION_NOT_STARTED: "Not Started",
                        PARTICIPATION_IN_PROGRESS: "In Progress",
                        PARTICIPATION_FINISHED: "Finished",
                    }.get(part, "Not Started"),
                    "started_at": _review_wall(act.get("started_at")),
                    "finished_at": _review_wall(act.get("ended_at")) if part == PARTICIPATION_FINISHED else None,
                }
            )

        children = [
            act
            for act in activities or []
            if act.get("parent_activity_id") is not None and int(act.get("parent_activity_id") or 0) in parent_ids
        ]
        if not children:
            for entry in entries:
                act = entry.get("activity")
                if isinstance(act, Mapping) and act.get("id") is not None:
                    children.append(act)

        shared_items = []
        for member in members:
            if member.get("shared_checklist_items"):
                shared_items = list(member.get("shared_checklist_items") or [])
                break
        templates = list((templates_by_role or {}).get(parent_role) or [])
        if shared_items:
            required_source = shared_items
        else:
            required_source = templates
        required_codes = [
            str(item.get("task_code"))
            for item in required_source
            if item.get("task_code") and bool(item.get("required", True))
        ]
        by_code: dict[str, dict[str, Any]] = {}
        for child in children:
            code = str(child.get("role") or "")
            bucket = by_code.setdefault(
                code,
                {
                    "task_code": code,
                    "task_label": _role_label(code, catalog) if code else str(entries[0].get("role_label") or "Task"),
                    "records": [],
                },
            )
            uid = int(child.get("user_id") or 0)
            bucket["records"].append(
                {
                    "activity_id": int(child["id"]) if child.get("id") is not None else None,
                    "employee_id": uid,
                    "employee_name": names.get(uid, f"User #{uid}"),
                    "checked_off_at": _review_wall(child.get("started_at") or child.get("ended_at")),
                    "status": str(child.get("status") or ""),
                    "rejection_reason": child.get("rejection_reason"),
                }
            )
        for code in required_codes:
            by_code.setdefault(
                code,
                {"task_code": code, "task_label": _role_label(code, catalog), "records": []},
            )

        member_ids = {int(member["user_id"]) for member in member_rows}
        checklist_incomplete = False
        codes_to_check = required_codes or [
            code for code, bucket in by_code.items() if bucket.get("records") and member_rows
        ]
        checked_states = done_states | {STATUS_REJECTED}
        per_employee_copies = False
        shared_logical = any(child.get("shared_session_id") is not None for child in children)
        if not shared_logical:
            for code in codes_to_check:
                records = list((by_code.get(code) or {}).get("records") or [])
                recorders = {int(rec.get("employee_id") or 0) for rec in records}
                if len(recorders) > 1 or (member_ids and member_ids <= recorders):
                    per_employee_copies = True
                    break
        for code in codes_to_check:
            records = list((by_code.get(code) or {}).get("records") or [])
            done = [rec for rec in records if str(rec.get("status")) in checked_states]
            recorders = {int(rec.get("employee_id") or 0) for rec in records}
            if per_employee_copies and member_ids:
                for mid in member_ids:
                    if not any(
                        int(rec.get("employee_id") or 0) == mid and str(rec.get("status")) in checked_states
                        for rec in records
                    ):
                        checklist_incomplete = True
            elif not done:
                checklist_incomplete = True

        any_rejected = any(str(child.get("status")) == STATUS_REJECTED for child in children)
        pending_ids: list[int] = []
        seen_ids: set[int] = set()
        for child in children:
            if str(child.get("status")) == STATUS_PENDING_APPROVAL and child.get("id") is not None:
                iid = int(child["id"])
                if iid not in seen_ids:
                    seen_ids.add(iid)
                    pending_ids.append(iid)

        if unfinished:
            overall = COMPLETION_IN_PROGRESS
            overall_label = "In Progress"
            block = "Assigned participants have not all finished."
        elif any_rejected:
            overall = VERIFICATION_NEEDS_CORRECTION
            overall_label = "Needs Correction"
            block = "A checklist item needs correction before this assignment can be verified."
        elif checklist_incomplete:
            overall = COMPLETION_IN_PROGRESS
            overall_label = "In Progress"
            block = "Required checklist items are still incomplete."
        elif pending_ids:
            overall = OVERALL_PENDING_VERIFICATION
            overall_label = "Waiting for Verification"
            block = None
        else:
            overall = VERIFICATION_VERIFIED
            overall_label = "Verified"
            block = None

        assigned_names = []
        for person in participation:
            name = str(person.get("employee_name") or "")
            if name and name not in assigned_names:
                assigned_names.append(name)
        checklist = []
        for code, bucket in by_code.items():
            records = list(bucket.get("records") or [])
            checklist.append(
                {
                    "task_code": bucket.get("task_code"),
                    "task_label": bucket.get("task_label"),
                    "checked_off": any(str(rec.get("status")) in done_states for rec in records),
                    "needs_correction": any(str(rec.get("status")) == STATUS_REJECTED for rec in records),
                    "records": records,
                }
            )
        shared_items = []
        for assignment in assignments or []:
            if str(assignment.get("assignment_key") or "") != str(key):
                continue
            shared_items = list(assignment.get("shared_checklist_items") or [])
            break
        if shared_items:
            shared_by_code = {str(item.get("task_code") or ""): item for item in shared_items}
            seen_codes = set()
            merged = []
            for item in checklist:
                code = str(item.get("task_code") or "")
                shared = shared_by_code.get(code)
                if shared:
                    seen_codes.add(code)
                    item["task_label"] = shared.get("task_name") or item.get("task_label")
                    if item.get("records"):
                        item["responsibility_label"] = shared.get("responsibility_label") or "Any assigned employee"
                        item["responsibility_mode"] = shared.get("responsibility_mode") or "team"
                        item["completed_by_name"] = shared.get("completed_by_name") or item.get("completed_by_name")
                        item["completion_input"] = shared.get("completion_input")
                        item["section_label"] = shared.get("section_label")
                        item["section_order"] = shared.get("section_order") or 0
                        item["instructions"] = shared.get("instructions")
                        item["instructions_es"] = shared.get("instructions_es")
                        item["task_name_es"] = shared.get("task_name_es")
                        item["section_label_es"] = shared.get("section_label_es")
                        item["display_order"] = shared.get("display_order") or 0
                        item["input_schema"] = shared.get("input_schema") or []
                    else:
                        item = _review_item_from_shared(item, shared)
                merged.append(item)
            for code, shared in shared_by_code.items():
                if code in seen_codes:
                    continue
                merged.append(_review_item_from_shared({}, shared))
            checklist = merged
        checklist.sort(
            key=lambda it: (
                int(it.get("section_order") or 0),
                int(it.get("display_order") or 0),
                str(it.get("task_label") or ""),
            )
        )
        from backend.task_section_verification import section_rollups

        remarks: list[dict[str, Any]] = []
        instructions = None
        instructions_es = None
        name_es = None
        group_key = str((members[0].get("assignment_group_id") if members else "") or "")
        for assignment in assignments or []:
            same_key = str(assignment.get("assignment_key") or "") == str(key)
            same_group = group_key and str(assignment.get("assignment_group_id") or "") == group_key
            if same_key or same_group:
                remarks = [dict(item) for item in (assignment.get("remarks") or [])]
                instructions = assignment.get("instructions")
                instructions_es = assignment.get("instructions_es")
                name_es = assignment.get("name_es")
                if remarks or instructions or name_es:
                    break
        cards.append(
            {
                "assignment_key": key,
                "role_label": title,
                "name_es": name_es,
                "instructions": instructions,
                "instructions_es": instructions_es,
                "timing_label": (members[0].get("timing_label") if members else None)
                or entries[0].get("timing_label"),
                "assigned_employees": assigned_names,
                "participation": participation,
                "checklist": checklist,
                "checklist_sections": section_rollups(checklist),
                "remarks": remarks,
                "remark_count": len(remarks),
                "overall_status": overall,
                "overall_label": overall_label,
                "pending_activity_ids": pending_ids,
                "can_approve_all": bool(pending_ids) and block is None,
                "block_reason": block,
            }
        )
    return cards


def participation_status_from_display(status: Any) -> str:
    """This employee's timer only. Another employee's timer does not count."""
    st = str(status or "")
    if st in {DISPLAY_IN_PROGRESS, STATUS_IN_PROGRESS, "in_progress"}:
        return PARTICIPATION_IN_PROGRESS
    if st in _FINISHED_WORK_DISPLAY or st in {
        STATUS_COMPLETED,
        STATUS_APPROVED,
        STATUS_PENDING_APPROVAL,
        STATUS_REJECTED,
        "completed",
        "approved",
        "pending_approval",
        "pending_verification",
        "verified",
        "rejected",
    }:
        return PARTICIPATION_FINISHED
    return PARTICIPATION_NOT_STARTED


def apply_assignment_reporting(row: dict[str, Any]) -> dict[str, Any]:
    """Separate participation, checklist, overall completion, and verification.

    Display and totals only. Nested activity rows are not rewritten.
    """
    contributions: list[dict[str, Any]] = []
    for contrib in row.get("contributions") or []:
        if not isinstance(contrib, Mapping):
            continue
        copy = dict(contrib)
        copy["participation_status"] = participation_status_from_display(copy.get("status"))
        contributions.append(copy)
    excused_ids = set()
    for raw in row.get("excused_user_ids") or []:
        try:
            excused_ids.add(int(raw))
        except (TypeError, ValueError):
            continue
    for copy in contributions:
        try:
            uid = int(copy.get("employee_id") or copy.get("user_id") or 0)
        except (TypeError, ValueError):
            uid = 0
        if uid and uid in excused_ids:
            copy["participation_status"] = "excused"
            copy["participation_requirement"] = "excused"
        else:
            copy["participation_requirement"] = copy.get("participation_requirement") or "required"
    row["contributions"] = contributions

    finished_n = sum(
        1 for c in contributions if c["participation_status"] == PARTICIPATION_FINISHED
    )
    excused_n = sum(1 for c in contributions if c["participation_status"] == "excused")
    progress_n = sum(
        1 for c in contributions if c["participation_status"] == PARTICIPATION_IN_PROGRESS
    )
    assigned_n = len(contributions)
    required_n = max(0, assigned_n - excused_n)
    all_finished = required_n > 0 and finished_n >= required_n
    is_shared = bool(row.get("shared")) or str(row.get("execution_mode") or "") == "shared"

    items = row.get("shared_checklist_items")
    if isinstance(items, list):
        complete, checklist_status, done_n, req_n = shared_required_checklist_progress(items)
    else:
        complete, checklist_status, done_n, req_n = True, None, 0, 0
    has_required = req_n > 0
    if has_required:
        row["checklist_complete"] = complete
        row["checklist_status"] = checklist_status
    row["employees_finished"] = finished_n
    row["employees_assigned"] = assigned_n
    row["checklist_done"] = done_n
    row["checklist_required"] = req_n

    checklist_open = has_required and not complete
    participation_open = is_shared and assigned_n > 0 and not all_finished
    if has_required and assigned_n > 0 and not all_finished:
        participation_open = True
    blocked = checklist_open or participation_open
    anyone = bool(finished_n or progress_n or done_n)

    if is_shared or has_required:
        if blocked:
            row["verification_status"] = VERIFICATION_NOT_REQUIRED
            row["verification_eligible"] = False
            if anyone:
                row["completion_status"] = COMPLETION_IN_PROGRESS
                row["overall_status"] = COMPLETION_IN_PROGRESS
                if str(row.get("status") or "") in {
                    DISPLAY_COMPLETED,
                    DISPLAY_APPROVED,
                    DISPLAY_PENDING_APPROVAL,
                    "partial",
                }:
                    row["status"] = DISPLAY_IN_PROGRESS
            else:
                row["completion_status"] = COMPLETION_NOT_STARTED
                if str(row.get("status") or "") == DISPLAY_OVERDUE:
                    row["overall_status"] = DISPLAY_OVERDUE
                else:
                    row["overall_status"] = COMPLETION_NOT_STARTED
                    row["status"] = DISPLAY_PENDING
        else:
            verification = str(row.get("verification_status") or VERIFICATION_NOT_REQUIRED)
            if verification == VERIFICATION_NEEDS_CORRECTION:
                overall = VERIFICATION_NEEDS_CORRECTION
            elif verification == VERIFICATION_VERIFIED:
                overall = VERIFICATION_VERIFIED
            elif verification == VERIFICATION_PARTIAL:
                overall = VERIFICATION_PARTIAL
            elif verification == VERIFICATION_WAITING:
                overall = OVERALL_PENDING_VERIFICATION
                row["completion_status"] = COMPLETION_COMPLETED
            else:
                overall = COMPLETION_COMPLETED
                row["completion_status"] = COMPLETION_COMPLETED
            row["overall_status"] = overall
            row["verification_eligible"] = verification in {
                VERIFICATION_WAITING,
                VERIFICATION_PARTIAL,
                VERIFICATION_NEEDS_CORRECTION,
                VERIFICATION_VERIFIED,
            }

    # A finished activity with no checklist still waits for verification.
    # The collapsed card and printed status use this row, so they must match the KPI.
    verification_now = str(row.get("verification_status") or VERIFICATION_NOT_REQUIRED)
    if (
        not row.get("overall_status")
        and verification_now == VERIFICATION_WAITING
        and str(row.get("status") or "") in {DISPLAY_COMPLETED, DISPLAY_APPROVED}
    ):
        row["overall_status"] = OVERALL_PENDING_VERIFICATION
        row["status"] = DISPLAY_PENDING_APPROVAL
        row["completion_status"] = COMPLETION_COMPLETED

    completion = str(row.get("completion_status") or COMPLETION_NOT_STARTED)
    verification = str(row.get("verification_status") or VERIFICATION_NOT_REQUIRED)
    rollup = str(row.get("status") or "")
    row["completion_label"] = _COMPLETION_LABELS.get(completion, "Not Started")
    row["verification_label"] = _VERIFICATION_LABELS.get(verification, "Not Required")
    row["status_label"] = friendly_status_label(rollup, overdue=rollup == DISPLAY_OVERDUE)

    return row


def assignment_needs_correction(row: Mapping[str, Any]) -> bool:
    if str(row.get("verification_status") or "") == VERIFICATION_NEEDS_CORRECTION:
        return True
    return any(
        str(c.get("status") or "") == DISPLAY_REJECTED for c in (row.get("contributions") or [])
    ) and not assignment_is_completed(row)


def dashboard_summary(
    cursor,
    organization_id: int,
    *,
    business_date: date | None = None,
    user_id: int | None = None,
    role: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    ensure_cleaning_task_activity_tables(cursor)
    try:
        from backend.cleaning_task_manual_completion import ensure_manual_completion_schema

        ensure_manual_completion_schema(cursor)
    except Exception:
        pass
    try:
        from backend.cleaning_task_record_management import ensure_record_management_schema

        ensure_record_management_schema(cursor)
    except Exception:
        pass
    day = business_date or business_today()
    queue = list_supervisor_queue(
        cursor,
        organization_id,
        business_date=day,
        status=None,
        user_id=user_id,
        role=role,
    )
    catalog = _role_catalog(cursor, int(organization_id))
    assignments = _day_responsibilities(cursor, organization_id, business_date=day)
    activities = _activities_for_day(cursor, organization_id, day, user_id=user_id)
    if role:
        activities = [a for a in activities if str(a.get("role")) == str(role)]
    by_resp = _latest_activity_by_resp(activities)
    name_ids = {int(a["user_id"]) for a in assignments}
    name_ids |= {int(r["user_id"]) for r in activities}
    name_ids |= {
        int(r["approved_by_user_id"])
        for r in activities
        if r.get("approved_by_user_id") is not None
    }
    names = _employee_names(cursor, organization_id, sorted(name_ids))
    now = business_now()
    if getattr(now, "tzinfo", None) is not None:
        now = now.replace(tzinfo=None)

    shared_assignments = _group_shared_assignments(
        assignments,
        by_resp,
        catalog=catalog,
        names=names,
        now=now,
        cursor=cursor,
        organization_id=int(organization_id),
        business_date=day,
        user_id=user_id,
        role=role,
        activities=activities,
    )

    # Headline counts are distinct required assignments. A shared group is one assignment
    # no matter how many employees or activity rows it has. Contribution rows stay on the
    # drill-down (queue, durations, activity log) and are not added into these totals.
    assigned_unique = len(shared_assignments)
    overdue_unique = sum(1 for row in shared_assignments if row["status"] == DISPLAY_OVERDUE)
    started = sum(1 for row in shared_assignments if assignment_is_started(row))
    completed = sum(1 for row in shared_assignments if assignment_is_completed(row))
    verified = sum(1 for row in shared_assignments if assignment_is_verified(row))
    pending_verification = sum(
        1
        for row in shared_assignments
        if str(row.get("verification_status") or "") in {VERIFICATION_WAITING, VERIFICATION_PARTIAL}
    )
    rejected_assignments = sum(1 for row in shared_assignments if assignment_needs_correction(row))
    completion_rate = round((completed / assigned_unique) * 100, 1) if assigned_unique else None
    verification_rate = round((verified / assigned_unique) * 100, 1) if assigned_unique else None
    # Count group timer once (parent only); ignore group_item children (duration NULL / excluded).
    time_spent = sum(
        int(a.get("duration_seconds") or 0)
        for a in activities
        if a.get("duration_seconds") is not None
        and a.get("parent_activity_id") is None
        and str(a.get("activity_kind") or "") != "group_item"
    )
    try:
        cats = list_categories(cursor, int(organization_id), include_inactive=False)
    except Exception:
        cats = []
    by_cat: dict[str, dict[str, int]] = {
        c["code"]: {
            "assigned": 0,
            "started": 0,
            "completed": 0,
            "pending_verification": 0,
            "verified": 0,
            "rejected": 0,
            "overdue": 0,
        }
        for c in cats
    }
    for row in shared_assignments:
        meta = _task_meta_for_role(cursor, int(organization_id), str(row.get("role") or ""))
        code = str(meta.get("category_code") or "intra_day")
        bucket = by_cat.setdefault(
            code,
            {
                "assigned": 0,
                "started": 0,
                "completed": 0,
                "pending_verification": 0,
                "verified": 0,
                "rejected": 0,
                "overdue": 0,
            },
        )
        bucket["assigned"] += 1
        if assignment_is_started(row):
            bucket["started"] += 1
        if assignment_is_completed(row):
            bucket["completed"] += 1
        if assignment_is_verified(row):
            bucket["verified"] += 1
        if str(row.get("verification_status") or "") in {VERIFICATION_WAITING, VERIFICATION_PARTIAL}:
            bucket["pending_verification"] += 1
        if assignment_needs_correction(row):
            bucket["rejected"] += 1
        if row.get("status") == DISPLAY_OVERDUE:
            bucket["overdue"] += 1
    metrics = {
        "total_assigned": assigned_unique,
        "started": started,
        "completed": completed,
        "approved": len(queue["approved"]),
        "verified": verified,
        "pending_approval": len(queue["pending_approval"]),
        "pending_verification": pending_verification,
        "overdue": overdue_unique,
        "rejected": rejected_assignments,
        "in_progress": len(queue["in_progress"]),
        "not_started": len(queue["not_started"]),
        "completed_no_verification": len(queue.get("completed_without_verification") or []),
        "completion_rate": completion_rate,
        "verification_rate": verification_rate,
        "time_spent_seconds": time_spent,
        # Per-employee drill-down. Headline Assigned/Started use these employee counts.
        # Completed, pending verification, and verified stay one per assignment.
        "contributions_assigned": sum(len(row.get("contributions") or []) for row in shared_assignments),
        "employees_assigned": employee_participation_counts(shared_assignments)[0],
        "employees_started": employee_participation_counts(shared_assignments)[1],
        "completed_activities": completed,
        "verified_activities": verified,
    }
    category_breakdown = []
    for c in cats:
        bucket = dict(by_cat.get(c["code"]) or {})
        assigned_n = int(bucket.get("assigned") or 0)
        completed_n = int(bucket.get("completed") or 0)
        bucket["completion_rate"] = round((completed_n / assigned_n) * 100, 1) if assigned_n else None
        category_breakdown.append(
            {
                "category_code": c["code"],
                "category_name": c["name"],
                **bucket,
            }
        )

    log = []
    for row in sorted(activities, key=lambda r: int(r.get("id") or 0), reverse=True):
        if status and str(row.get("status")) != str(status):
            continue
        item = serialize_activity(row, catalog=catalog)
        item["employee_name"] = names.get(item["user_id"], f"User #{item['user_id']}")
        item["supervisor_name"] = (
            names.get(item["approved_by_user_id"]) if item.get("approved_by_user_id") else None
        )
        item["verified"] = item["status"] == STATUS_APPROVED
        group_id = item.get("assignment_group_id")
        item["assignment_key"] = (
            f"g:{item.get('business_date')}:{group_id}" if group_id else f"solo:{item['responsibility_id']}"
        )
        log.append(item)

    durations = [
        {
            "employee_id": item["user_id"],
            "employee_name": item["employee_name"],
            "role": item["role"],
            "role_label": item["role_label"],
            "duration_seconds": item.get("duration_seconds"),
            "status": item["status"],
            "verified": item["verified"],
            "activity_id": item["id"],
            "completion_input": item.get("completion_input"),
            "category_code": item.get("category_code"),
        }
        for item in log
        if item.get("duration_seconds") is not None
    ]

    checklist_reports: list[dict[str, Any]] = []
    try:
        from backend.task_checklist import build_checklist_day_status, list_checklists

        for cl in list_checklists(cursor, int(organization_id), include_inactive=False):
            if not cl.get("active"):
                continue
            checklist_reports.append(
                build_checklist_day_status(cursor, int(organization_id), cl, day)
            )
    except Exception:
        checklist_reports = []

    return {
        "business_date": str(day),
        "approval_policy": queue.get("approval_policy"),
        "approval_policy_label": queue.get("approval_policy_label"),
        "metrics": metrics,
        "category_breakdown": category_breakdown,
        "shared_assignments": shared_assignments,
        "durations": durations,
        "activity_log": log,
        "queue": queue,
        "shift_end": queue.get("shift_end"),
        "checklists": checklist_reports,
    }


def overview_pending_verification(
    cursor,
    organization_id: int,
    *,
    business_date: date | None = None,
) -> dict[str, Any]:
    """Same pending-verification count as dashboard_summary, without the unused queue."""
    ensure_cleaning_task_activity_tables(cursor)
    try:
        from backend.cleaning_task_manual_completion import ensure_manual_completion_schema

        ensure_manual_completion_schema(cursor)
    except Exception:
        pass
    try:
        from backend.cleaning_task_record_management import ensure_record_management_schema

        ensure_record_management_schema(cursor)
    except Exception:
        pass
    day = business_date or business_today()
    catalog = _role_catalog(cursor, int(organization_id))
    assignments = _day_responsibilities(cursor, organization_id, business_date=day)
    activities = _activities_for_day(cursor, organization_id, day)
    by_resp = _latest_activity_by_resp(activities)
    name_ids = {int(a["user_id"]) for a in assignments}
    name_ids |= {int(r["user_id"]) for r in activities}
    names = _employee_names(cursor, organization_id, sorted(name_ids))
    now = business_now()
    if getattr(now, "tzinfo", None) is not None:
        now = now.replace(tzinfo=None)
    shared_assignments = _group_shared_assignments(
        assignments,
        by_resp,
        catalog=catalog,
        names=names,
        now=now,
        cursor=cursor,
        organization_id=int(organization_id),
        business_date=day,
        activities=activities,
    )
    pending_verification = sum(
        1
        for row in shared_assignments
        if str(row.get("verification_status") or "") in {VERIFICATION_WAITING, VERIFICATION_PARTIAL}
    )
    return {
        "pending_verification": pending_verification,
        "source": "cleaning_task_activity.overview_pending_verification",
    }


def verification_schedule_date(timing: str, business_date: date, as_of: date) -> date:
    """Eastern date used to see who holds the verifying schedule role.

    Next-day verification uses the verification date. Same-day verification uses
    the activity date until that date has passed.
    """
    if str(timing or "") == VERIFY_TIMING_NEXT_DAY or as_of > business_date:
        return as_of
    return business_date


def schedule_role_code(config: Mapping[str, Any] | None) -> str:
    return str((config or {}).get("schedule_role") or "").strip().lower()


def users_assigned_schedule_role(
    cursor,
    organization_id: int,
    role_code: str,
    on_date: date,
) -> set[int]:
    """Employees assigned this weekly schedule role on an Eastern business date."""
    from backend.planned_weekly_schedule import entry_role_assignments, normalize_week_start

    role = str(role_code or "").strip().lower()
    if not role:
        return set()
    week = normalize_week_start(on_date)
    if not week:
        return set()
    dow = _dow_for_date(on_date)
    found: set[int] = set()
    if table_exists(cursor, "planned_weekly_schedule_entries"):
        cursor.execute(
            """
            SELECT user_id, role, role_assignments, start_time, end_time
            FROM planned_weekly_schedule_entries
            WHERE organization_id=%s AND week_start=%s AND day_of_week=%s
            """,
            (int(organization_id), week, dow),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict) or row.get("user_id") is None:
                continue
            codes = {str(row.get("role") or "").strip().lower()}
            try:
                codes.update(
                    str(item.get("role") or "").strip().lower()
                    for item in entry_role_assignments(row)
                    if item.get("role")
                )
            except Exception:
                pass
            if role in codes:
                found.add(int(row["user_id"]))
    if table_exists(cursor, "planned_weekly_schedule_responsibilities"):
        cursor.execute(
            """
            SELECT user_id FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND week_start=%s AND day_of_week=%s AND role=%s
            """,
            (int(organization_id), week, dow, role),
        )
        for row in cursor.fetchall() or []:
            if isinstance(row, dict) and row.get("user_id") is not None:
                found.add(int(row["user_id"]))
    return found


def activity_participant_ids(cursor, organization_id: int, activity: Mapping[str, Any]) -> set[int]:
    from backend.task_verification_policy import shared_assignment_participant_user_ids

    participants = set(
        shared_assignment_participant_user_ids(
            cursor,
            organization_id=int(organization_id),
            assignment_group_id=activity.get("assignment_group_id"),
            business_date=activity.get("business_date"),
        )
    )
    if activity.get("user_id") is not None:
        participants.add(int(activity["user_id"]))
    return participants


def _activity_verifier_config(activity: Mapping[str, Any], meta: Mapping[str, Any]) -> dict[str, Any]:
    snap_config = activity.get("verifier_config")
    if isinstance(snap_config, str):
        try:
            snap_config = json.loads(snap_config)
        except (TypeError, ValueError, json.JSONDecodeError):
            snap_config = None
    if isinstance(snap_config, dict):
        return snap_config
    config = meta.get("verifier_config") or {}
    return config if isinstance(config, dict) else {}


def _activity_business_date(activity: Mapping[str, Any], fallback: date) -> date:
    biz = activity.get("business_date")
    if isinstance(biz, date):
        return biz
    try:
        return date.fromisoformat(str(biz)[:10])
    except (TypeError, ValueError):
        return fallback


def user_can_verify_activity(
    cursor,
    *,
    organization_id: int,
    activity: Mapping[str, Any],
    verifier_user_id: int,
    verifier_roles: Sequence[str] | None = None,
    has_supervisor_review: bool = False,
    as_of: date | None = None,
) -> bool:
    """Backend authorization for verifying a completed contribution.

    Independent-reviewer rule (PIN + Management): never self, never a co-participant
    on the same shared assignment — regardless of supervisor/review grants.
    Uses snapshotted activity verification fields when present (historical preservation).
    """
    from backend.task_verification_policy import verifier_is_shared_co_participant

    if int(activity.get("user_id") or 0) == int(verifier_user_id):
        return False
    if verifier_is_shared_co_participant(
        cursor,
        organization_id=int(organization_id),
        activity=activity,
        verifier_user_id=int(verifier_user_id),
    ):
        return False
    if str(activity.get("status")) != STATUS_PENDING_APPROVAL:
        return False
    method = str(activity.get("verification_method") or VERIFY_SUPERVISOR)
    if activity.get("verification_required") in (0, False) or method == VERIFY_NONE:
        return False
    meta = _task_meta_for_role(cursor, int(organization_id), str(activity.get("role") or ""))
    config = _activity_verifier_config(activity, meta)
    if method == VERIFY_SUPERVISOR:
        return bool(has_supervisor_review)
    if method == VERIFY_EMPLOYEE:
        allowed = {int(x) for x in (config.get("user_ids") or config.get("employee_ids") or []) if x}
        if allowed:
            return int(verifier_user_id) in allowed
        # No explicit list: any other employee with Tasks access may verify.
        return True
    if method == VERIFY_ROLE:
        # Account roles only. Schedule-role verification is a separate method.
        needed = {str(x).upper() for x in (config.get("roles") or config.get("role_codes") or []) if x}
        have = {str(x).upper() for x in (verifier_roles or []) if x}
        return bool(needed & have) or bool(has_supervisor_review)
    if method == VERIFY_SCHEDULE_ROLE:
        role_code = schedule_role_code(config)
        if not role_code:
            return False
        day = as_of or business_today()
        on_date = verification_schedule_date(
            str(activity.get("verification_timing") or "same_shift"),
            _activity_business_date(activity, day),
            day,
        )
        assigned = users_assigned_schedule_role(cursor, int(organization_id), role_code, on_date)
        eligible = assigned - activity_participant_ids(cursor, int(organization_id), activity)
        return int(verifier_user_id) in eligible
    return bool(has_supervisor_review)


def shift_boundary_reached(now_minutes: int | None, start_minutes: int | None, end_minutes: int | None) -> bool:
    """True once the scheduled shift end has passed. No end time means not yet eligible."""
    if now_minutes is None or end_minutes is None:
        return False
    if start_minutes is not None and end_minutes <= start_minutes:
        on_shift = now_minutes >= start_minutes or now_minutes < end_minutes
        return not on_shift
    return now_minutes >= end_minutes


def verification_queue_decision(
    *,
    timing: str,
    business_date: date,
    as_of: date,
    now_minutes: int | None = None,
    shift_start_minutes: int | None = None,
    shift_end_minutes: int | None = None,
) -> dict[str, Any]:
    """Same-shift is eligible now. Later-shift waits for the shift end. Next-day waits for the next Eastern date."""
    mode = str(timing or "same_shift")
    if mode == VERIFY_TIMING_NEXT_DAY:
        eligible = business_date < as_of
        return {
            "eligible": eligible,
            "queue_kind": "previous_shift" if eligible else None,
            "verification_overdue": eligible and business_date < as_of,
            "awaiting_shift_boundary": not eligible,
        }
    if mode == VERIFY_TIMING_LATER_SHIFT:
        if business_date > as_of:
            return {
                "eligible": False,
                "queue_kind": None,
                "verification_overdue": False,
                "awaiting_shift_boundary": True,
            }
        if business_date < as_of:
            return {
                "eligible": True,
                "queue_kind": "previous_shift",
                "verification_overdue": True,
                "awaiting_shift_boundary": False,
            }
        reached = shift_boundary_reached(now_minutes, shift_start_minutes, shift_end_minutes)
        return {
            "eligible": reached,
            "queue_kind": None,
            "verification_overdue": False,
            "awaiting_shift_boundary": not reached,
        }
    return {
        "eligible": True,
        "queue_kind": None,
        "verification_overdue": business_date < as_of,
        "awaiting_shift_boundary": False,
    }


def list_tasks_to_verify(
    cursor,
    organization_id: int,
    verifier_user_id: int,
    *,
    as_of: date | None = None,
    verifier_roles: Sequence[str] | None = None,
    has_supervisor_review: bool = False,
    lookback_days: int = 7,
) -> dict[str, Any]:
    """Pending verification items this employee is authorized to verify (incl. prior days)."""
    ensure_cleaning_task_activity_tables(cursor)
    try:
        seed_builtin_categories(cursor, int(organization_id))
    except Exception:
        pass
    day = as_of or business_today()
    catalog = _role_catalog(cursor, int(organization_id))
    start = day - timedelta(days=max(0, int(lookback_days)))
    cursor.execute(
        f"""
        SELECT * FROM {TABLE}
        WHERE organization_id = %s
          AND status = %s
          AND business_date >= %s
          AND business_date <= %s
        ORDER BY business_date ASC, id ASC
        """,
        (int(organization_id), STATUS_PENDING_APPROVAL, start, day),
    )
    rows = [r for r in (cursor.fetchall() or []) if isinstance(r, dict)]
    name_ids = {int(r["user_id"]) for r in rows}
    names = _employee_names(cursor, organization_id, sorted(name_ids))
    pending = []
    awaiting = []
    for row in rows:
        timing = str(row.get("verification_timing") or "same_shift")
        biz = row.get("business_date")
        if isinstance(biz, date):
            biz_day = biz
        else:
            try:
                biz_day = date.fromisoformat(str(biz)[:10])
            except ValueError:
                biz_day = day
        now = business_now()
        now_minutes = int(getattr(now, "hour", 0) or 0) * 60 + int(getattr(now, "minute", 0) or 0)
        anchors = _shift_break_anchors(_day_shifts_for_user(cursor, int(organization_id), int(row["user_id"]), biz_day))
        decision = verification_queue_decision(
            timing=timing,
            business_date=biz_day,
            as_of=day,
            now_minutes=now_minutes,
            shift_start_minutes=_minutes(anchors.get("shift_start")),
            shift_end_minutes=_minutes(anchors.get("shift_end")),
        )
        if not decision["eligible"]:
            continue
        if str(row.get("verification_method") or "") == VERIFY_SCHEDULE_ROLE:
            config = _activity_verifier_config(
                row, _task_meta_for_role(cursor, int(organization_id), str(row.get("role") or ""))
            )
            on_date = verification_schedule_date(timing, biz_day, day)
            assigned = users_assigned_schedule_role(
                cursor, int(organization_id), schedule_role_code(config), on_date
            )
            participants = activity_participant_ids(cursor, int(organization_id), row)
            if not (assigned - participants):
                if has_supervisor_review and int(verifier_user_id) not in participants:
                    ser = serialize_activity(row, catalog=catalog)
                    ser["employee_name"] = names.get(int(row["user_id"]), f"User #{row['user_id']}")
                    ser["original_business_date"] = ser["business_date"]
                    ser["verification_queue_kind"] = decision["queue_kind"]
                    ser["verification_overdue"] = bool(decision["verification_overdue"])
                    ser["awaiting_schedule_verifier"] = True
                    ser["verifying_schedule_role"] = schedule_role_code(config)
                    ser["verification_date"] = str(on_date)
                    if decision["queue_kind"] == "previous_shift":
                        ser["verification_queue_label"] = "Previous Shift Verification"
                    awaiting.append(ser)
                continue
        if not user_can_verify_activity(
            cursor,
            organization_id=int(organization_id),
            activity=row,
            verifier_user_id=int(verifier_user_id),
            verifier_roles=verifier_roles,
            has_supervisor_review=has_supervisor_review,
            as_of=day,
        ):
            continue
        ser = serialize_activity(row, catalog=catalog)
        ser["employee_name"] = names.get(int(row["user_id"]), f"User #{row['user_id']}")
        ser["original_business_date"] = ser["business_date"]
        ser["verification_queue_kind"] = decision["queue_kind"]
        ser["verification_overdue"] = bool(decision["verification_overdue"])
        if decision["queue_kind"] == "previous_shift":
            ser["verification_queue_label"] = "Previous Shift Verification"
        meta = _task_meta_for_role(cursor, int(organization_id), str(row.get("role") or ""))
        ser["category_code"] = ser.get("category_code") or meta.get("category_code")
        ser["category_name"] = meta.get("category_name")
        pending.append(ser)
    return {
        "as_of": str(day),
        "verifier_user_id": int(verifier_user_id),
        "pending_verification": pending,
        "awaiting_schedule_verifier": awaiting,
        "count": len(pending),
    }


def attendance_cleaning_snapshot(cursor, organization_id: int, user_id: int) -> dict[str, Any]:
    """Fields merged into PIN hub attendance for active cleaning task."""
    catalog = _role_catalog(cursor, int(organization_id))
    open_row = get_open_activity(cursor, organization_id, user_id)
    if not open_row:
        return {
            "on_cleaning_task": False,
            "cleaning_task_started_at": None,
            "cleaning_task_label": None,
            "cleaning_activity_id": None,
        }
    ser = serialize_activity(open_row, catalog=catalog)
    return {
        "on_cleaning_task": True,
        "cleaning_task_started_at": ser.get("started_at"),
        "cleaning_task_label": ser.get("role_label") or ser.get("role"),
        "cleaning_activity_id": ser.get("id"),
    }


_RINSE_TASK_DURATION_KEYS = (
    "duration_seconds",
    "group_duration_seconds",
    "time_spent_seconds",
    "total_time_seconds",
)

_RINSE_CLOCK_KEYS = frozenset(
    {
        "started_at",
        "ended_at",
        "finished_at",
        "completed_at",
        "checked_off_at",
    }
)


def _strip_task_duration_fields(row: Any) -> Any:
    """Remove labor/duration fields from nested dashboard structures (Rinse viewers)."""
    if isinstance(row, list):
        return [_strip_task_duration_fields(item) for item in row]
    if not isinstance(row, Mapping):
        return row
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key in _RINSE_TASK_DURATION_KEYS:
            continue
        out[key] = _strip_task_duration_fields(value)
    return out


_RINSE_HIDDEN_KEYS = frozenset(
    {
        "source",
        "completion_source",
        "completion_source_label",
        "recorded_by_user_id",
        "manual_reason",
        "manual_remarks",
        "employee_remark",
        "supervisor_remark",
        "remarks",
        "remark_count",
        "times_manual",
        "is_manual_completion",
        "has_manual_completion",
        "voided_at",
        "voided_by_user_id",
        "void_reason",
        "is_voided",
        "superseded_by_activity_id",
        "can_correct",
        "can_approve",
        "can_manual_complete",
        "can_manage_tasks",
        "revision_history",
        "audit_events",
        "corrections",
        "participation_sessions",
        "participation_sessions_json",
    }
)


def _activity_mapping_rinse_eligible(row: Mapping[str, Any] | None) -> bool:
    if not row:
        return False
    try:
        from backend.cleaning_task_record_management import activity_is_rinse_eligible

        return activity_is_rinse_eligible(row)
    except Exception:
        # Fail closed for Rinse if schema helpers are unavailable.
        source = str(row.get("completion_source") or "pin").lower()
        if source != "pin":
            return False
        if row.get("voided_at") not in (None, ""):
            return False
        if row.get("times_manual") in (1, True, "1"):
            return False
        return True


def _earliest_activity_start(row: Mapping[str, Any]) -> str | None:
    stamps: list[str] = []
    for contrib in row.get("contributions") or []:
        if not isinstance(contrib, Mapping):
            continue
        act = contrib.get("activity") if isinstance(contrib.get("activity"), Mapping) else {}
        for source in (act, contrib):
            raw = source.get("started_at") if isinstance(source, Mapping) else None
            text = str(raw or "").strip()
            if text:
                stamps.append(text[:19])
    if not stamps:
        return None
    return min(stamps)


def _strip_rinse_management_fields(row: Any) -> Any:
    if isinstance(row, list):
        return [_strip_rinse_management_fields(item) for item in row]
    if not isinstance(row, Mapping):
        return row
    activity_start = None
    if "contributions" in row or "shared_checklist_items" in row:
        activity_start = _earliest_activity_start(row)
    out: dict[str, Any] = {}
    for key, value in row.items():
        if key in _RINSE_HIDDEN_KEYS or key in _RINSE_TASK_DURATION_KEYS or key in _RINSE_CLOCK_KEYS:
            continue
        out[key] = _strip_rinse_management_fields(value)
    if activity_start:
        out["activity_started_at"] = activity_start
    return out


def _filter_rinse_assignment(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Drop manual/voided contributions; drop assignment if nothing PIN-eligible remains."""
    contribs_in = list(row.get("contributions") or [])
    kept: list[dict[str, Any]] = []
    for contrib in contribs_in:
        act = contrib.get("activity") if isinstance(contrib, Mapping) else None
        if act is None and isinstance(contrib, Mapping):
            # Some payloads nest lightly — treat contrib itself as activity-like.
            if not _activity_mapping_rinse_eligible(contrib):
                continue
            kept.append(dict(contrib))
            continue
        if not _activity_mapping_rinse_eligible(act if isinstance(act, Mapping) else None):
            continue
        kept.append(dict(contrib))
    if not kept and contribs_in:
        return None
    out = dict(row)
    out["contributions"] = kept
    if kept:
        out["has_manual_completion"] = False
    return out


def apply_rinse_task_dashboard_scope(payload: Mapping[str, Any]) -> dict[str, Any]:
    """API-level Rinse filter: PIN-original only; no labor, audit, or management actions.

    Excludes manually created/corrected/voided/superseded activities from assignments,
    totals, activity log, queue, and exports. Strips durations and management fields.
    """
    out = dict(payload)
    raw_assignments = list(out.get("shared_assignments") or [])
    filtered_assignments: list[dict[str, Any]] = []
    for row in raw_assignments:
        if not isinstance(row, Mapping):
            continue
        if row.get("has_manual_completion"):
            continue
        kept = _filter_rinse_assignment(row)
        if kept is None:
            continue
        filtered_assignments.append(kept)

    # Recompute headline metrics from Rinse-visible assignments only.
    started = sum(1 for row in filtered_assignments if assignment_is_started(row))
    completed = sum(1 for row in filtered_assignments if assignment_is_completed(row))
    verified = sum(1 for row in filtered_assignments if assignment_is_verified(row))
    pending_verification = sum(
        1
        for row in filtered_assignments
        if str(row.get("verification_status") or "")
        in {VERIFICATION_WAITING, VERIFICATION_PARTIAL}
    )
    rejected = sum(1 for row in filtered_assignments if assignment_needs_correction(row))
    total = len(filtered_assignments)
    employees_assigned, employees_started = employee_participation_counts(filtered_assignments)
    metrics = {
        "total_assigned": total,
        "started": started,
        "completed": completed,
        "verified": verified,
        "pending_verification": pending_verification,
        "rejected": rejected,
        "completion_rate": round((100.0 * completed / total), 1) if total else 0.0,
        "verification_rate": round((100.0 * verified / total), 1) if total else 0.0,
        "contributions_assigned": employees_assigned,
        "employees_assigned": employees_assigned,
        "employees_started": employees_started,
        "completed_activities": completed,
        "verified_activities": verified,
    }
    out["metrics"] = metrics
    out["durations"] = []
    out["shared_assignments"] = _strip_rinse_management_fields(
        _strip_task_duration_fields(filtered_assignments)
    )
    # Activity log / internal audit never exposed to Rinse.
    out["activity_log"] = []
    out.pop("queue", None)
    shift_end = out.get("shift_end")
    if isinstance(shift_end, Mapping):
        out["shift_end"] = _strip_rinse_management_fields(
            _strip_task_duration_fields(shift_end)
        )
    if "checklists" in out:
        out["checklists"] = _strip_rinse_management_fields(
            _strip_task_duration_fields(out.get("checklists") or [])
        )
    out["hide_labor_metrics"] = True
    out["labor_fields_hidden"] = True
    out["rinse_scope"] = {
        "pin_original_only": True,
        "activity_log_hidden": True,
        "manual_and_voided_excluded": True,
        "labor_hidden": True,
    }
    out["can_approve"] = False
    out["can_manual_complete"] = False
    out["can_manage_tasks"] = False
    out["read_only"] = True
    return out
