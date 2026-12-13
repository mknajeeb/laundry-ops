"""Recurring requirements on the existing task definition and weekly schedule.

Task definition (weekly_schedule_roles) says what the activity is.
Recurrence on that definition says how often it is required.
task_schedule_occurrences is the stable weekly slot. Employee placement stays
on planned_weekly_schedule_responsibilities. Completed and skipped slots are
not rewritten when the definition changes later.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Sequence

from backend.planned_weekly_schedule import normalize_week_start
from backend.ta_helpers import invalidate_table_schema, once_per_cursor, table_exists, table_has_column

OCCURRENCES = "task_schedule_occurrences"
MACHINE_CLEANINGS = "task_machine_cleanings"

PROTECTED_STATUSES = frozenset({"completed", "verified", "skipped", "cancelled"})
OPEN_STATUSES = frozenset({"due", "scheduled"})
OPEN_WEEK_CADENCES = frozenset({"times_per_week", "ongoing"})


def normalize_recurrence(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, Mapping) else {}
    mode = str(data.get("mode") or "manual").strip().lower()
    if mode not in ("manual", "recurring"):
        mode = "manual"
    try:
        frequency = int(data.get("weekly_frequency") or 1)
    except (TypeError, ValueError, OverflowError):
        frequency = 1
    frequency = max(1, frequency)
    cadence = str(data.get("cadence") or "weekdays").strip().lower()
    if cadence not in ("weekdays", "daily", "times_per_week", "ongoing"):
        cadence = "weekdays"
    weekdays: list[int] = []
    for item in data.get("weekdays") or []:
        try:
            dow = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= dow <= 6 and dow not in weekdays:
            weekdays.append(dow)
    if cadence == "daily":
        weekdays = [0, 1, 2, 3, 4, 5, 6]
        frequency = len(weekdays)
    if cadence in OPEN_WEEK_CADENCES:
        weekdays = []
    if cadence == "ongoing":
        frequency = 0
    window = data.get("time_window") if isinstance(data.get("time_window"), Mapping) else None
    if window:
        start = str(window.get("start") or "").strip()[:5]
        end = str(window.get("end") or "").strip()[:5]
        window = {"start": start, "end": end} if start or end else None
    assignees: list[int] = []
    for item in data.get("assignee_user_ids") or []:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in assignees:
            assignees.append(uid)
    exceptions: list[dict[str, str]] = []
    for item in data.get("temporary_exceptions") or []:
        if not isinstance(item, Mapping):
            continue
        day = str(item.get("date") or "")[:10]
        reason = " ".join(str(item.get("reason") or "").split())[:255]
        if day and reason:
            exceptions.append({"date": day, "reason": reason})
    role = " ".join(str(data.get("assignee_role") or "").split())[:40] or None
    execution = str(data.get("execution_mode") or "individual").strip().lower()
    if execution not in ("individual", "shared"):
        execution = "individual"
    allocated = None
    if data.get("allocated_minutes") not in (None, "", 0, "0"):
        try:
            allocated = int(data.get("allocated_minutes"))
        except (TypeError, ValueError):
            allocated = None
        if allocated is not None and not 1 <= allocated <= 12 * 60:
            allocated = None
    try:
        generation = max(0, int(data.get("generation") or 0))
    except (TypeError, ValueError, OverflowError):
        generation = 0
    return {
        "mode": mode,
        "cadence": cadence,
        "weekly_frequency": frequency,
        "weekdays": weekdays,
        "time_window": window,
        "effective_start": _ymd(data.get("effective_start")),
        "effective_end": _ymd(data.get("effective_end")),
        "assignee_user_ids": assignees,
        "assignee_role": role,
        "execution_mode": execution,
        "allocated_minutes": allocated,
        "paused": bool(data.get("paused")),
        "active": bool(data.get("active", True)),
        "generation": generation,
        "restart_start": _ymd(data.get("restart_start")),
        "temporary_exceptions": exceptions,
        "assignee_overrides": _assignee_overrides(data),
        "open_week_exclusions": _open_week_exclusions(data),
    }


def _open_week_exclusions(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    exclusions = []
    for item in data.get("open_week_exclusions") or []:
        if not isinstance(item, Mapping):
            continue
        key = str(item.get("recurrence_key") or "")
        try:
            uid = int(item.get("user_id"))
        except (TypeError, ValueError):
            continue
        pair = {"recurrence_key": key, "user_id": uid}
        if key and uid > 0 and pair not in exclusions:
            exclusions.append(pair)
    return exclusions


def open_week_assignee_excluded(rule: Mapping[str, Any], recurrence_key: str, user_id: int) -> bool:
    return {"recurrence_key": recurrence_key, "user_id": int(user_id)} in (rule.get("open_week_exclusions") or [])


def _assignee_overrides(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Per-employee clocks. A future edit for one person must not rewrite the shared series."""
    cleaned: list[dict[str, Any]] = []
    for item in data.get("assignee_overrides") or []:
        if not isinstance(item, Mapping):
            continue
        try:
            uid = int(item.get("user_id"))
        except (TypeError, ValueError):
            continue
        if uid <= 0:
            continue
        window = item.get("time_window") if isinstance(item.get("time_window"), Mapping) else None
        if window:
            start = str(window.get("start") or "").strip()[:5]
            end = str(window.get("end") or "").strip()[:5]
            window = {"start": start, "end": end} if start or end else None
        allocated = None
        if item.get("allocated_minutes") not in (None, "", 0, "0"):
            try:
                allocated = int(item.get("allocated_minutes"))
            except (TypeError, ValueError):
                allocated = None
            if allocated is not None and not 1 <= allocated <= 12 * 60:
                allocated = None
        cleaned.append({
            "user_id": uid,
            "effective_start": _ymd(item.get("effective_start")),
            "time_window": window,
            "allocated_minutes": allocated,
        })
    return cleaned


def assignee_clock(rule: Mapping[str, Any], user_id: int, calendar: date) -> dict[str, Any]:
    """Clock for one person on one date. A personal override applies from its start date forward."""
    chosen = None
    chosen_start = None
    for item in rule.get("assignee_overrides") or []:
        if int(item.get("user_id") or 0) != int(user_id):
            continue
        start = item.get("effective_start")
        if start and calendar < date.fromisoformat(start):
            continue
        marker = start or ""
        if chosen is None or marker >= (chosen_start or ""):
            chosen = item
            chosen_start = marker
    source = chosen if chosen is not None else rule
    window = source.get("time_window") or {}
    start = str(window.get("start") or "")[:5] or None
    end = str(window.get("end") or "")[:5] or None
    minutes = source.get("allocated_minutes")
    timed = bool(start and end)
    return {
        "timing_mode": "specific_time" if timed else "anytime",
        "start_time": start if timed else None,
        "end_time": end if timed else None,
        "estimated_minutes": None if timed else minutes,
        "personal": chosen is not None,
    }


def _ymd(raw: Any) -> str | None:
    text = str(raw or "").strip()[:10]
    if len(text) != 10:
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        return None
    return text


def schedule_dow(day: date) -> int:
    """Sunday = 0, matching the weekly schedule."""
    return (day.weekday() + 1) % 7


def plan_slots(recurrence: Mapping[str, Any], week_start: date) -> list[dict[str, Any]]:
    """Dates come only from selected weekdays. Extra frequency stays unscheduled.

    A times-per-week or ongoing rule has no weekday. It is one open requirement
    for the organization week. Expected minutes stay on the rule. They are not
    written onto a guessed day, so productive hours and coverage are not reduced
    until an employee records a completion.
    """
    rule = normalize_recurrence(recurrence)
    if rule["mode"] != "recurring" or not rule["active"] or rule["paused"]:
        return []
    if rule["cadence"] in OPEN_WEEK_CADENCES:
        # The key remains the Sunday before the displayed Monday. The actual
        # availability range is Monday through the following Sunday.
        if not open_week_overlaps(rule, week_start + timedelta(days=1), week_start + timedelta(days=7)):
            return []
        return [{
            "day_of_week": None,
            "slot_index": 1,
            "generation": rule["generation"],
            "scheduled": False,
            "cadence": rule["cadence"],
            "required_count": rule["weekly_frequency"] if rule["cadence"] == "times_per_week" else None,
        }]
    week_end = week_start + timedelta(days=6)
    if rule["effective_start"] and date.fromisoformat(rule["effective_start"]) > week_end:
        return []
    if rule["effective_end"] and date.fromisoformat(rule["effective_end"]) < week_start:
        return []
    exception_days = {item["date"] for item in rule["temporary_exceptions"]}
    slots: list[dict[str, Any]] = []
    for dow in rule["weekdays"]:
        day = week_start + timedelta(days=dow)
        if rule["effective_start"] and day < date.fromisoformat(rule["effective_start"]):
            continue
        if rule["effective_end"] and day > date.fromisoformat(rule["effective_end"]):
            continue
        if day.isoformat() in exception_days:
            continue
        slots.append({
            "day_of_week": dow, "slot_index": len(slots) + 1,
            "generation": rule["generation"], "scheduled": True,
        })
    # A date limit or exception removes that dated requirement. Only genuine
    # surplus frequency on a legacy rule creates an undated placeholder.
    target = len(slots) + max(0, rule["weekly_frequency"] - len(rule["weekdays"]))
    while len(slots) < target:
        slots.append({
            "day_of_week": None, "slot_index": len(slots) + 1,
            "generation": rule["generation"], "scheduled": False,
        })
    return slots[: max(target, len(rule["weekdays"]))] if rule["weekdays"] else slots


def cancelled_slot_may_return(row: Mapping[str, Any]) -> bool:
    """A dropped weekday can be restored. A manager removal stays removed."""
    if str(row.get("status") or "") != "cancelled":
        return False
    reason = str(row.get("skip_reason") or "")
    return reason in ("", "No longer required")


def generation_week_starts(today: date, *anchors: Any) -> list[date]:
    """Sunday week starts that materialize_schedule_weeks would generate."""
    weeks: list[date] = []
    for seed in (today, today - timedelta(days=7), today + timedelta(days=7), *anchors):
        parsed = _week_date(seed)
        if parsed is None:
            continue
        week = normalize_week_start(parsed)
        if week not in weeks:
            weeks.append(week)
        if parsed.weekday() == 0:
            ending = parsed + timedelta(days=6)
            if ending not in weeks:
                weeks.append(ending)
        elif parsed.weekday() == 6:
            preceding = parsed - timedelta(days=7)
            if preceding not in weeks:
                weeks.append(preceding)
    return weeks


def materialized_assignment_dates(raw: Mapping[str, Any], today: date, anchor: date | None) -> list[str]:
    """Dates this rule would place on the weeks generation actually writes."""
    rule = normalize_recurrence(raw)
    found: list[str] = []
    for week in generation_week_starts(today, anchor):
        for slot in plan_slots(rule, week):
            dow = slot.get("day_of_week")
            if dow is None:
                continue
            iso = (week + timedelta(days=int(dow))).isoformat()
            if iso not in found:
                found.append(iso)
    found.sort()
    return found


def classify_removal_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    user_ids: Sequence[int],
    scope: str,
    anchor: date,
    recurrence_key: str = "",
) -> dict[str, list[int]]:
    """Choose open recurring rows for one scope. Other employees and history stay."""
    from backend.operations_planner_v2 import ACTIVITY_LOCKED

    wanted = {int(item) for item in user_ids}
    remove_ids: list[int] = []
    protected_ids: list[int] = []
    untouched_ids: list[int] = []
    for row in rows:
        row_id = int(row.get("id") or 0)
        uid = int(row.get("user_id") or 0)
        remarks = str(row.get("remarks") or "")
        key = remarks.split(":", 1)[1] if remarks.startswith("recurring:") else ""
        calendar = row.get("calendar")
        if not isinstance(calendar, date):
            calendar = date.fromisoformat(str(calendar)[:10])
        status = str(row.get("activity_status") or "")
        if uid not in wanted or not key:
            untouched_ids.append(row_id)
            continue
        if scope == "this":
            in_scope = bool(recurrence_key) and key == recurrence_key
        elif scope == "future":
            in_scope = calendar >= anchor
        elif scope == "series":
            in_scope = True
        else:
            in_scope = False
        if not in_scope:
            untouched_ids.append(row_id)
        elif status in ACTIVITY_LOCKED:
            protected_ids.append(row_id)
        else:
            remove_ids.append(row_id)
    return {
        "remove_ids": remove_ids,
        "protected_ids": protected_ids,
        "untouched_ids": untouched_ids,
    }


def occurrence_key(task_code: str, week_start: date, slot: Mapping[str, Any]) -> str:
    """Stable for the week and slot. Moving the day does not create another requirement."""
    key = f"{task_code}:{week_start.isoformat()}:slot:{int(slot.get('slot_index') or 1)}"
    generation = int(slot.get("generation") or 0)
    return f"{key}:run:{generation}" if generation else key


def _occurrence_in_generation(key: str, rule: Mapping[str, Any]) -> bool:
    generation = str(rule.get("generation") or 0)
    return key.endswith(f":run:{generation}") if generation != "0" else ":run:" not in key


def apply_generation(
    existing: Sequence[Mapping[str, Any]],
    planned: Sequence[Mapping[str, Any]],
    *,
    task_code: str,
    week_start: date,
) -> list[dict[str, Any]]:
    """Return only new slots. Existing keys, including completed and skipped, stay."""
    known = {str(row.get("recurrence_key") or "") for row in existing}
    created: list[dict[str, Any]] = []
    for slot in planned:
        key = occurrence_key(task_code, week_start, slot)
        if key in known:
            continue
        created.append(
            {
                "task_code": task_code,
                "week_start": week_start.isoformat(),
                "day_of_week": slot.get("day_of_week"),
                "slot_index": int(slot["slot_index"]),
                "recurrence_key": key,
                "status": "scheduled" if slot.get("scheduled") else "due",
            }
        )
        known.add(key)
    return created


def reconcile_open_slots(
    existing: Sequence[Mapping[str, Any]],
    planned: Sequence[Mapping[str, Any]],
    *,
    task_code: str,
    week_start: date,
) -> list[dict[str, Any]]:
    """Move or retire open slots when frequency or weekdays change. Completed slots stay."""
    planned_by_key = {occurrence_key(task_code, week_start, slot): slot for slot in planned}
    updates: list[dict[str, Any]] = []
    for row in existing:
        key = str(row.get("recurrence_key") or "")
        status = str(row.get("status") or "")
        if status not in OPEN_STATUSES:
            continue
        slot = planned_by_key.get(key)
        if not slot:
            updates.append(
                {
                    "recurrence_key": key,
                    "status": "cancelled",
                    "day_of_week": row.get("day_of_week"),
                    "skip_reason": "No longer required",
                }
            )
            continue
        new_day = slot.get("day_of_week")
        new_status = "scheduled" if slot.get("scheduled") else "due"
        old_day = row.get("day_of_week")
        if old_day != new_day or status != new_status:
            updates.append(
                {
                    "recurrence_key": key,
                    "status": new_status,
                    "day_of_week": new_day,
                    "skip_reason": None,
                }
            )
    return updates


def reschedule_slot(row: Mapping[str, Any], day_of_week: int, reason: str) -> dict[str, Any]:
    if str(row.get("status") or "") in {"completed", "verified"}:
        raise ValueError("A completed occurrence cannot be replaced by a new requirement")
    updated = dict(row)
    updated["day_of_week"] = int(day_of_week)
    # Adjusted slots stay put when the series is generated again.
    updated["status"] = "adjusted"
    updated["schedule_reason"] = " ".join(str(reason or "").split())[:255]
    updated["recurrence_key"] = row.get("recurrence_key")
    return updated


def skip_slot(row: Mapping[str, Any], reason: str) -> dict[str, Any]:
    text = " ".join(str(reason or "").split())
    if not text:
        raise ValueError("A skip reason is required")
    if str(row.get("status") or "") in {"completed", "verified"}:
        raise ValueError("A completed occurrence cannot be skipped")
    updated = dict(row)
    updated["status"] = "skipped"
    updated["skip_reason"] = text[:255]
    return updated


def unique_machine_codes(selected: Sequence[Any]) -> list[str]:
    """One task occurrence records each machine once, in selection order."""
    seen: set[str] = set()
    out: list[str] = []
    for item in selected or []:
        if isinstance(item, Mapping):
            code = str(item.get("code") or item.get("id") or "").strip()
        else:
            code = str(item or "").strip()
        if not code or code.lower() in seen:
            continue
        seen.add(code.lower())
        out.append(code)
    return out


def machine_codes_from_completion(completion_input: Any, *, machine_kind: str | None = None) -> list[str]:
    values = {}
    if isinstance(completion_input, Mapping):
        values = completion_input.get("values") if isinstance(completion_input.get("values"), Mapping) else completion_input
    found: list[str] = []
    for key, raw in (values or {}).items():
        if isinstance(raw, list):
            found.extend(unique_machine_codes(raw))
        elif "machine" in str(key) and isinstance(raw, str) and raw.strip():
            found.extend(unique_machine_codes([part.strip() for part in raw.split(",")]))
    return unique_machine_codes(found)


def exclusion_covers(exclusion: Mapping[str, Any], week_start: date) -> bool:
    start = _ymd(exclusion.get("effective_start"))
    end = _ymd(exclusion.get("effective_end"))
    if not start or date.fromisoformat(start) > week_start:
        return False
    if end and date.fromisoformat(end) < week_start:
        return False
    return True


def weekly_task_progress(
    *,
    frequency: int,
    occurrences: Sequence[Mapping[str, Any]],
    today: date,
) -> dict[str, int]:
    completed = 0
    verified = 0
    pending = 0
    skipped = 0
    overdue = 0
    for row in occurrences:
        status = str(row.get("status") or "")
        if status == "verified":
            verified += 1
            completed += 1
        elif status in ("completed", "pending_verification"):
            completed += 1
            if status == "pending_verification":
                pending += 1
        elif status == "skipped":
            skipped += 1
        else:
            dow = row.get("day_of_week")
            week = _ymd(row.get("week_start"))
            if dow is not None and week:
                day = date.fromisoformat(week) + timedelta(days=int(dow))
                if day < today and status in OPEN_STATUSES:
                    overdue += 1
    required = max(0, int(frequency or 0))
    return {
        "required": required,
        "completed": completed,
        "verified": verified,
        "pending_verification": pending,
        "skipped": skipped,
        "overdue": overdue,
        "remaining": max(0, required - completed - skipped),
    }


def open_week_overlaps(rule: Mapping[str, Any], start: date, end: date) -> bool:
    return (
        rule.get("mode") == "recurring"
        and bool(rule.get("active", True))
        and not rule.get("paused")
        and (not rule.get("effective_start") or rule["effective_start"] <= end.isoformat())
        and (not rule.get("effective_end") or rule["effective_end"] >= start.isoformat())
    )


def responsibility_recurrence_key(row: Mapping[str, Any]) -> str:
    remarks = str(row.get("remarks") or "")
    return remarks.removeprefix("recurring:") if remarks.startswith("recurring:") else ""


def _role_recurrence_map(cursor, organization_id: int, codes: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Current rules for the given task codes, including those that changed cadence."""
    wanted = sorted({str(code or "").strip() for code in codes if str(code or "").strip()})
    if not wanted:
        return {}
    placeholders = ", ".join(["%s"] * len(wanted))
    try:
        cursor.execute(
            f"""
            SELECT code, recurrence_json
            FROM weekly_schedule_roles
            WHERE organization_id=%s AND code IN ({placeholders})
            """,
            (int(organization_id), *wanted),
        )
        rows = cursor.fetchall() or []
    except Exception:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = row.get("recurrence_json")
        if isinstance(raw, str) and raw.strip():
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = {}
        out[str(row.get("code") or "")] = normalize_recurrence(raw)
    return out


def open_week_responsibilities(cursor, organization_id: int, rows, occurrences=None) -> dict[int, dict[str, Any]]:
    """Resolve cadence by the persisted undated occurrence, never by role alone."""
    recurring = {int(row["id"]): row for row in rows if responsibility_recurrence_key(row)}
    if not recurring:
        return {}
    keys = sorted({responsibility_recurrence_key(row) for row in recurring.values()})
    if occurrences is None:
        if not table_exists(cursor, OCCURRENCES):
            return {}
        cursor.execute(
            f"""
            SELECT recurrence_key, task_code, week_start, status FROM {OCCURRENCES}
            WHERE organization_id=%s AND day_of_week IS NULL
              AND recurrence_key IN ({', '.join('%s' for _ in keys)})
            """,
            (int(organization_id), *keys),
        )
        occurrences = cursor.fetchall() or []
    by_key = {
        row["recurrence_key"]: row for row in occurrences
        if isinstance(row, dict) and row.get("day_of_week") is None
    }
    rules = _role_recurrence_map(cursor, organization_id, [row.get("task_code") for row in by_key.values()])
    result = {}
    for rid, row in recurring.items():
        marker = by_key.get(responsibility_recurrence_key(row))
        if marker is None or marker["task_code"] != row.get("role"):
            continue
        week = _week_date(marker["week_start"])
        if week is None or _week_date(row.get("week_start")) != week or row.get("day_of_week") != 1:
            continue
        rule = rules.get(marker["task_code"], {})
        current_generation = _occurrence_in_generation(marker["recurrence_key"], rule)
        result[rid] = {
            **(rule if current_generation and rule.get("cadence") in OPEN_WEEK_CADENCES else {}),
            "week_start": week + timedelta(days=1),
            "status": marker["status"],
            "recurrence_key": marker["recurrence_key"],
            "current_generation": current_generation,
        }
    return result


def machine_week_targets(
    machines: Sequence[Mapping[str, Any]],
    cleanings: Sequence[Mapping[str, Any]],
    exclusions: Sequence[Mapping[str, Any]],
    *,
    frequency: int,
    week_start: date,
) -> dict[str, Any]:
    """Each eligible machine has its own frequency. One shared occurrence counts once per machine."""
    excluded_ids = set()
    for row in exclusions:
        if exclusion_covers(row, week_start):
            excluded_ids.add(str(row.get("machine_code") or ""))
    eligible = [
        row
        for row in machines
        if row.get("cleaning_eligible", True)
        and str(row.get("operational_status") or "operational") != "retired"
        and str(row.get("machine_code") or "") not in excluded_ids
    ]
    seen: set[tuple[str, str]] = set()
    completed_by: dict[str, int] = {}
    verified_by: dict[str, int] = {}
    employees: dict[str, list[int]] = {}
    for row in cleanings:
        code = str(row.get("machine_code") or "")
        occurrence = str(row.get("occurrence_key") or row.get("activity_id") or "")
        pair = (code, occurrence)
        if not code or pair in seen:
            continue
        seen.add(pair)
        completed_by[code] = completed_by.get(code, 0) + 1
        if row.get("verified"):
            verified_by[code] = verified_by.get(code, 0) + 1
        uid = row.get("user_id")
        if uid:
            employees.setdefault(code, [])
            if int(uid) not in employees[code]:
                employees[code].append(int(uid))
    per_machine = []
    required_total = 0
    completed_total = 0
    verified_total = 0
    freq = max(1, int(frequency or 1))
    for machine in eligible:
        code = str(machine.get("machine_code") or "")
        done = min(freq, completed_by.get(code, 0))
        verified = min(done, verified_by.get(code, 0))
        required_total += freq
        completed_total += done
        verified_total += verified
        per_machine.append(
            {
                "machine_code": code,
                "required": freq,
                "completed": done,
                "verified": verified,
                "remaining": max(0, freq - done),
                "employees": employees.get(code, []),
            }
        )
    return {
        "eligible_machines": len(eligible),
        "required": required_total,
        "completed": completed_total,
        "verified": verified_total,
        "remaining": max(0, required_total - completed_total),
        "machines": per_machine,
    }


@once_per_cursor("task_recurrence")
def ensure_recurrence_tables(cursor) -> None:
    if not table_exists(cursor, OCCURRENCES):
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {OCCURRENCES} (
              id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              task_code VARCHAR(40) NOT NULL,
              week_start DATE NOT NULL,
              day_of_week TINYINT NULL,
              slot_index INT NOT NULL,
              recurrence_key VARCHAR(80) NOT NULL,
              status VARCHAR(32) NOT NULL DEFAULT 'due',
              assignment_group_id VARCHAR(36) NULL,
              skip_reason VARCHAR(255) NULL,
              schedule_reason VARCHAR(255) NULL,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
              UNIQUE KEY uq_task_occ (organization_id, recurrence_key),
              INDEX idx_task_occ_week (organization_id, week_start, task_code)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        invalidate_table_schema(OCCURRENCES)
    if not table_exists(cursor, MACHINE_CLEANINGS):
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {MACHINE_CLEANINGS} (
              id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
              organization_id INT NOT NULL,
              task_code VARCHAR(40) NOT NULL,
              machine_code VARCHAR(40) NOT NULL,
              occurrence_key VARCHAR(80) NOT NULL,
              activity_id BIGINT NULL,
              user_id INT NULL,
              completed_at DATETIME NULL,
              verified TINYINT(1) NOT NULL DEFAULT 0,
              created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_machine_cleaning (organization_id, task_code, machine_code, occurrence_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        invalidate_table_schema(MACHINE_CLEANINGS)


def _week_date(raw: Any) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw or "")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _rule_snapshot(rule: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not rule:
        return None
    return {
        "mode": rule.get("mode"),
        "cadence": rule.get("cadence"),
        "weekly_frequency": rule.get("weekly_frequency"),
        "active": rule.get("active", True),
        "paused": rule.get("paused", False),
        "weekdays": list(rule.get("weekdays") or []),
        "assignee_user_ids": [int(item) for item in (rule.get("assignee_user_ids") or [])],
        "time_window": rule.get("time_window"),
        "effective_start": rule.get("effective_start"),
        "effective_end": rule.get("effective_end"),
        "generation": rule.get("generation"),
        "restart_start": rule.get("restart_start"),
        "execution_mode": rule.get("execution_mode"),
        "allocated_minutes": rule.get("allocated_minutes"),
        "assignee_overrides": rule.get("assignee_overrides"),
        "temporary_exceptions": rule.get("temporary_exceptions"),
    }


def recurrence_audit_events(
    previous: Mapping[str, Any] | None,
    proposed: Mapping[str, Any],
    *,
    task_code: str,
) -> list[dict[str, Any]]:
    """Describe creation, edits, assignee changes, and deactivation. This does not write."""
    prev = previous if isinstance(previous, Mapping) else None
    nxt = proposed if isinstance(proposed, Mapping) else {}
    prev_mode = str((prev or {}).get("mode") or "manual")
    next_mode = str(nxt.get("mode") or "manual")
    prev_people = [int(item) for item in ((prev or {}).get("assignee_user_ids") or [])]
    next_people = [int(item) for item in (nxt.get("assignee_user_ids") or [])]
    dates = [item for item in (nxt.get("effective_start"), nxt.get("effective_end")) if item]
    before = _rule_snapshot(prev)
    after = _rule_snapshot(nxt)
    events: list[dict[str, Any]] = []

    def add(action: str, employees: list[int]) -> None:
        events.append({
            "action": action,
            "task_code": task_code,
            "employees": employees,
            "dates": dates,
            "previous": before,
            "new": after,
        })

    if prev and not prev.get("active", True) and nxt.get("active", True) and next_mode == "recurring":
        add("recurrence_restored", next_people)
    elif next_mode == "recurring" and prev_mode != "recurring":
        add("recurrence_created", next_people)
    elif before != after:
        add("recurrence_modified", next_people)
    added = [uid for uid in next_people if uid not in prev_people]
    removed = [uid for uid in prev_people if uid not in next_people]
    if added:
        add("assignee_added", added)
    if removed:
        add("assignee_removed", removed)
    if prev and prev.get("active", True) and not nxt.get("active", True):
        add("series_deactivated", prev_people)
    return events


def recurrence_retirement_block(
    existing: Mapping[str, Any] | None,
    proposed: Mapping[str, Any],
) -> str | None:
    """A normal save may not clear every assignee or turn a live series off.

    Those two outcomes belong to the removal action, after it has matched an
    open assignment. Washpro and VeeWash use the same check.
    """
    if not existing or str(existing.get("mode") or "") != "recurring":
        return None
    if existing.get("assignee_user_ids") and not proposed.get("assignee_user_ids"):
        return "Removing every assignee requires the removal action."
    if existing.get("active", True) and not proposed.get("active", True):
        return "Deactivating a recurring task requires the removal action."
    return None


def recurring_series_stopped(rule: Mapping[str, Any] | None) -> bool:
    return bool(rule and rule.get("mode") == "recurring" and not rule.get("active", True))


def preserve_recurrence_lifecycle(
    existing: Mapping[str, Any] | None, rule: dict[str, Any],
) -> None:
    """Normal definition edits cannot change which run owns future work."""
    previous = existing or {}
    if recurring_series_stopped(previous) and not recurring_series_stopped(rule):
        raise ValueError("This recurring series was stopped. Use Restart recurrence to schedule it again.")
    rule["generation"] = previous.get("generation", 0)
    rule["restart_start"] = previous.get("restart_start")
    if rule["restart_start"] and (
        not rule["effective_start"] or rule["effective_start"] < rule["restart_start"]
    ):
        raise ValueError("This series cannot start before its restart date.")


def stopped_library_series(cursor, organization_id: int) -> dict[str, dict[str, Any]]:
    """Only stopped task rules need restart metadata in the planner library."""
    if not table_has_column(cursor, "weekly_schedule_roles", "recurrence_json"):
        return {}
    cursor.execute(
        """
        SELECT code, recurrence_json FROM weekly_schedule_roles
        WHERE organization_id=%s AND uses_time_slots=0 AND active=1 AND recurrence_json IS NOT NULL
        """,
        (int(organization_id),),
    )
    stopped = {}
    for row in cursor.fetchall():
        raw = row["recurrence_json"]
        try:
            rule = normalize_recurrence(raw if isinstance(raw, dict) else json.loads(raw or "{}"))
        except (TypeError, ValueError):
            continue
        if recurring_series_stopped(rule):
            stopped[row["code"]] = {
                "generation": rule["generation"],
                "cadence": rule["cadence"],
                "weekdays": rule["weekdays"],
                "weekly_frequency": rule["weekly_frequency"],
            }
    return stopped


def assert_removal_matches_rows(plan: Mapping[str, Any]) -> None:
    """A future or series removal with no matching row must leave the rule alone."""
    scope = str(plan.get("scope") or "")
    if scope not in ("future", "series"):
        return
    if plan.get("remove_ids") or plan.get("protected_ids"):
        return
    raise ValueError(
        "No open recurring assignment was found for this employee. The series was left unchanged."
    )


def save_task_recurrence(
    cursor,
    organization_id: int,
    task_code: str,
    raw: Any,
    *,
    allow_retirement: bool = False,
    restart_generation: int | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Store recurrence on one existing task definition. Other definitions stay manual."""
    rule = normalize_recurrence(raw)
    code = str(task_code or "").strip()
    if not code:
        raise ValueError("A task is required.")
    if rule["mode"] == "recurring" and rule["cadence"] == "weekdays" and not rule["weekdays"]:
        raise ValueError("Choose the days this task repeats.")
    if rule["effective_start"] and rule["effective_end"] and rule["effective_end"] < rule["effective_start"]:
        raise ValueError("The end date must be on or after the start date.")
    if rule["mode"] == "recurring" and rule["cadence"] == "times_per_week":
        supplied = raw.get("weekly_frequency")
        try:
            count = int(supplied or 0)
        except (TypeError, ValueError, OverflowError):
            count = 0
        if count < 1 or isinstance(supplied, bool) or (count != supplied and str(count) != str(supplied)):
            raise ValueError("Choose a positive whole number of times this task is required each week.")
    cursor.execute(
        "SELECT recurrence_json, active, uses_time_slots FROM weekly_schedule_roles "
        "WHERE organization_id=%s AND code=%s FOR UPDATE",
        (int(organization_id), code),
    )
    found = cursor.fetchone()
    if not found:
        raise ValueError("That task definition was not found. Existing tasks were left unchanged.")
    current = found.get("recurrence_json") if isinstance(found, dict) else None
    existing = None
    if current not in (None, ""):
        stored = current if isinstance(current, dict) else json.loads(current or "{}")
        existing = normalize_recurrence(stored)
        if not allow_retirement:
            rule["open_week_exclusions"] = existing["open_week_exclusions"]
    if restart_generation is None:
        preserve_recurrence_lifecycle(existing, rule)
    else:
        from backend.business_time import business_today

        if not found["active"] or found["uses_time_slots"]:
            raise ValueError("Choose an active task from this organization's library.")
        if not existing or rule["mode"] != "recurring" or not rule["active"] or rule["paused"]:
            raise ValueError("Choose an active repeat schedule to restart this series.")
        if not rule["assignee_user_ids"]:
            raise ValueError("Choose at least one employee for the restarted series.")
        rule["generation"] = restart_generation + 1
        rule["restart_start"] = rule["effective_start"]
        rule["assignee_overrides"] = []
        if existing == rule:
            return existing  # a successful identical request may be retried
        if existing["generation"] != restart_generation or not recurring_series_stopped(existing):
            raise ValueError("This series has changed. Reload the planner before restarting it.")
        if not rule["restart_start"] or rule["restart_start"] < business_today().isoformat():
            raise ValueError("Choose a restart date of today or later (ET).")
    if not allow_retirement:
        blocked = recurrence_retirement_block(existing, rule)
        if blocked:
            raise ValueError(blocked)
    assignees = rule["assignee_user_ids"]
    if assignees and not allow_retirement:
        cursor.execute(
            f"SELECT id FROM users WHERE organization_id=%s AND id IN ({', '.join('%s' for _ in assignees)})",
            (int(organization_id), *assignees),
        )
        if {int(row["id"]) for row in cursor.fetchall()} != set(assignees):
            raise ValueError("Choose employees from this organization.")
    cursor.execute(
        """
        UPDATE weekly_schedule_roles
           SET recurrence_json = %s
         WHERE organization_id = %s AND code = %s
        """,
        (json.dumps(rule), int(organization_id), code),
    )
    from backend.operations_planner_v2_store import write_planner_audit

    for event in recurrence_audit_events(existing, rule, task_code=code):
        write_planner_audit(cursor, int(organization_id), actor_id, event)
    return rule


def list_occurrences(cursor, organization_id: int, week_start: date, task_code: str | None = None) -> list[dict[str, Any]]:
    ensure_recurrence_tables(cursor)
    sql = f"SELECT * FROM {OCCURRENCES} WHERE organization_id=%s AND week_start=%s"
    params: list[Any] = [int(organization_id), week_start]
    if task_code:
        sql += " AND task_code=%s"
        params.append(task_code)
    sql += " ORDER BY task_code, slot_index"
    cursor.execute(sql, tuple(params))
    return [dict(row) for row in (cursor.fetchall() or []) if isinstance(row, dict)]


def _recurring_placement_can_change(cursor, organization_id: int, recurrence_key: str) -> bool:
    if not table_exists(cursor, "cleaning_task_activities"):
        return True
    cursor.execute(
        """
        SELECT 1
        FROM planned_weekly_schedule_responsibilities r
        JOIN cleaning_task_activities a
          ON a.organization_id=r.organization_id AND a.responsibility_id=r.id
        WHERE r.organization_id=%s AND r.remarks=%s
          AND a.status IN ('in_progress','pending_approval','completed','approved','rejected')
        LIMIT 1
        """,
        (int(organization_id), f"recurring:{recurrence_key}"),
    )
    return not cursor.fetchone()


def _retire_open_recurring_responsibility(cursor, organization_id: int, recurrence_key: str) -> None:
    cursor.execute(
        """
        DELETE FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND remarks=%s
        """,
        (int(organization_id), f"recurring:{recurrence_key}"),
    )


def generate_week(cursor, organization_id: int, week_start: date, tasks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Insert missing slots for this week. Re-running does not add duplicates."""
    ensure_recurrence_tables(cursor)
    week = normalize_week_start(week_start) or week_start
    created: list[dict[str, Any]] = []
    for task in tasks:
        code = str(task.get("code") or "")
        rule = normalize_recurrence(task.get("recurrence"))
        if not code or rule["mode"] != "recurring":
            continue
        if rule["paused"] or not rule["active"]:
            continue
        planned = plan_slots(rule, week)
        existing = [
            row for row in list_occurrences(cursor, organization_id, week, code)
            if _occurrence_in_generation(row["recurrence_key"], rule)
        ]
        for update in reconcile_open_slots(existing, planned, task_code=code, week_start=week):
            if not _recurring_placement_can_change(cursor, organization_id, update["recurrence_key"]):
                continue
            cursor.execute(
                f"""
                UPDATE {OCCURRENCES}
                SET status=%s, day_of_week=%s, skip_reason=%s
                WHERE organization_id=%s AND recurrence_key=%s
                  AND status IN ('due', 'scheduled')
                """,
                (
                    update["status"],
                    update.get("day_of_week"),
                    update.get("skip_reason"),
                    int(organization_id),
                    update["recurrence_key"],
                ),
            )
            if cursor.rowcount:
                _retire_open_recurring_responsibility(cursor, organization_id, update["recurrence_key"])
                if update["status"] != "cancelled":
                    _place_slot_employees(cursor, organization_id, week, code, rule, update)
        existing = [
            row for row in list_occurrences(cursor, organization_id, week, code)
            if _occurrence_in_generation(row["recurrence_key"], rule)
        ]
        by_key = {str(row.get("recurrence_key") or ""): row for row in existing}
        for slot in planned:
            if slot.get("day_of_week") is None and rule.get("cadence") not in OPEN_WEEK_CADENCES:
                continue
            key = occurrence_key(code, week, slot)
            row = by_key.get(key)
            if row and row["status"] in OPEN_STATUSES and row.get("day_of_week") is None and rule["cadence"] in OPEN_WEEK_CADENCES:
                # Retry missing placements for a live or future open week without
                # touching existing rows or re-adding a removed assignee.
                from backend.business_time import business_today

                if week + timedelta(days=7) >= business_today():
                    _place_slot_employees(cursor, organization_id, week, code, rule, row)
            elif row and cancelled_slot_may_return(row):
                cursor.execute(
                    f"""
                    UPDATE {OCCURRENCES}
                       SET status=%s, day_of_week=%s, skip_reason=NULL
                     WHERE organization_id=%s AND recurrence_key=%s AND status='cancelled'
                       AND (skip_reason IS NULL OR skip_reason IN ('', 'No longer required'))
                    """,
                    ("scheduled" if slot.get("scheduled") else "due", slot.get("day_of_week"), int(organization_id), key),
                )
                if cursor.rowcount:
                    _place_slot_employees(cursor, organization_id, week, code, rule, {
                        "day_of_week": slot.get("day_of_week"),
                        "recurrence_key": key,
                    })
        existing = list_occurrences(cursor, organization_id, week, code)
        fresh = apply_generation(existing, planned, task_code=code, week_start=week)
        for row in fresh:
            cursor.execute(
                f"""
                INSERT IGNORE INTO {OCCURRENCES} (
                  organization_id, task_code, week_start, day_of_week, slot_index,
                  recurrence_key, status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    int(organization_id),
                    code,
                    week,
                    row["day_of_week"],
                    row["slot_index"],
                    row["recurrence_key"],
                    row["status"],
                ),
            )
            if int(getattr(cursor, "rowcount", 0) or 0):
                created.append(row)
                _place_slot_employees(cursor, organization_id, week, code, rule, row)
    return created


def _place_slot_employees(cursor, organization_id, week, code, rule, row) -> None:
    if rule.get("cadence") in OPEN_WEEK_CADENCES:
        _assign_open_week_employees(cursor, organization_id, week, code, rule, row)
        return
    _assign_defined_employees(cursor, organization_id, week, code, rule, row)


def _assign_open_week_employees(cursor, organization_id, week, code, rule, row) -> None:
    """One anytime row for the organization week.

    The responsibility table requires a weekday, so the row is stored on Monday.
    It carries no allocated minutes and no clock span. Productive hours are not
    deducted from Monday or from any other day. The employee list shows this
    same row every day until the weekly target is met, or, for an ongoing task,
    until the series is stopped. Actual duration is the sum of each completion's
    duration_seconds. Coverage changes only when a completion is recorded.
    """
    if row.get("recurrence_key") is None or not rule.get("assignee_user_ids"):
        return
    from backend.planned_weekly_schedule_responsibilities import insert_responsibility_rows

    assignees = [
        uid for uid in rule["assignee_user_ids"] if not open_week_assignee_excluded(rule, row["recurrence_key"], uid)
    ]
    execution_shared = rule.get("execution_mode") == "shared" and len(assignees) > 1
    if execution_shared:
        from uuid import NAMESPACE_OID, uuid5

        group = uuid5(NAMESPACE_OID, f"{organization_id}:{row['recurrence_key']}").hex
    else:
        group = None
    remarks = f"recurring:{row['recurrence_key']}"
    cursor.execute(
        """
        SELECT user_id FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND week_start=%s AND role=%s AND remarks=%s
        """,
        (int(organization_id), week, code, remarks),
    )
    existing = {int(item["user_id"]) for item in cursor.fetchall()}
    rows = [
        (uid, 1, code, remarks, group, "anytime", None, None, None, "shared" if execution_shared else "individual")
        for uid in assignees if uid not in existing
    ]
    insert_responsibility_rows(cursor, int(organization_id), week_start=week, rows=rows)


def _assign_defined_employees(cursor, organization_id, week, code, rule, row) -> None:
    """Place the definition's employees on a dated slot through the existing responsibility table."""
    if row.get("day_of_week") is None or not rule.get("assignee_user_ids"):
        return
    from backend.planned_weekly_schedule_responsibilities import insert_responsibility_rows
    from backend.weekly_schedule_week import schedule_monday_containing, storage_week_for_dow

    assignees = list(rule["assignee_user_ids"])
    execution_shared = rule.get("execution_mode") == "shared" and len(assignees) > 1
    dow = int(row["day_of_week"])
    calendar = week + timedelta(days=dow)
    display = schedule_monday_containing(calendar)
    storage = storage_week_for_dow(display, dow) if display is not None else week
    group = None
    if execution_shared:
        if rule["generation"]:
            from uuid import NAMESPACE_OID, uuid5

            group = uuid5(NAMESPACE_OID, f"{organization_id}:{row['recurrence_key']}").hex
        else:
            group = row["recurrence_key"][:36]
    rows = []
    for uid in assignees:
        clock = assignee_clock(rule, uid, calendar)
        rows.append(
            (
                uid,
                dow,
                code,
                f"recurring:{row['recurrence_key']}",
                group,
                clock["timing_mode"],
                clock["start_time"],
                clock["end_time"],
                clock["estimated_minutes"],
                "shared" if execution_shared else "individual",
            )
        )
    insert_responsibility_rows(cursor, int(organization_id), week_start=storage, rows=rows)


def record_machine_cleanings(
    cursor,
    *,
    organization_id: int,
    task_code: str,
    activity_id: int,
    user_id: int,
    completed_at: datetime,
    completion_input: Any,
    verified: bool = False,
    occurrence_key: str | None = None,
) -> list[str]:
    """Store one row per machine on this activity. Repeating a machine does not add another cleaning."""
    codes = machine_codes_from_completion(completion_input)
    if not codes:
        return []
    ensure_recurrence_tables(cursor)
    occurrence_key = str(occurrence_key or "").strip() or f"activity:{int(activity_id)}"
    for code in codes:
        cursor.execute(
            f"""
            INSERT IGNORE INTO {MACHINE_CLEANINGS} (
              organization_id, task_code, machine_code, occurrence_key, activity_id,
              user_id, completed_at, verified
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                int(organization_id),
                task_code,
                code,
                occurrence_key,
                int(activity_id),
                int(user_id) if user_id else None,
                completed_at,
                1 if verified else 0,
            ),
        )
    return codes


def occurrence_in_display_week(row: Mapping[str, Any], monday: date) -> bool:
    """Keep a storage-Sunday occurrence only when its calendar day is in this Monday week."""
    from backend.weekly_schedule_week import display_week_storage, parse_schedule_date, row_in_display_week

    stored = parse_schedule_date(row.get("week_start"))
    if stored is None:
        return False
    day = row.get("day_of_week")
    if day is None:
        mon_sat, _sunday = display_week_storage(monday)
        return stored == mon_sat
    return row_in_display_week({"week_start": stored, "day_of_week": day}, monday)


def generation_task_definitions(cursor, organization_id: int) -> list[dict[str, Any]]:
    """Tasks whose recurrence can write a week, including activity-group roles.

    The normal task list omits ``agroup_`` roles. Those roles are real assignments
    on the planner, so a saved recurrence has to generate their occurrences too.
    """
    from backend.task_catalog import (
        clear_task_read_cache,
        list_categories,
        list_task_definitions,
        task_definition_from_role,
    )

    clear_task_read_cache(cursor)
    oid = int(organization_id)
    tasks = list(list_task_definitions(cursor, oid))
    known = {str(item.get("code") or "") for item in tasks}
    categories = {item["code"]: item for item in list_categories(cursor, oid)}
    cursor.execute(
        """
        SELECT code, task_category_code, completion_type, timer_enabled, verification_required,
               verification_method, verification_timing, verifier_config_json, input_schema_json,
               checklist_id, active, name, display_order, uses_time_slots, verification_inherits,
               recurrence_json
        FROM weekly_schedule_roles
        WHERE organization_id=%s AND LEFT(code, 7)='agroup_'
        """,
        (oid,),
    )
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "")
        if not code or code in known:
            continue
        tasks.append(task_definition_from_role(row, categories_by_code=categories))
        known.add(code)
    return tasks


def opened_week_assignment_dates(rule: Mapping[str, Any], monday: date) -> list[tuple[date, int]]:
    """Selected weekdays of the opened Monday week that this rule should place."""
    from backend.weekly_schedule_week import storage_week_for_dow

    normalized = normalize_recurrence(rule)
    if normalized["mode"] != "recurring" or not normalized["active"] or normalized["paused"]:
        return []
    week_end = monday + timedelta(days=6)
    exceptions = {item["date"] for item in normalized["temporary_exceptions"]}
    found: list[tuple[date, int]] = []
    for dow in normalized["weekdays"]:
        storage = storage_week_for_dow(monday, int(dow))
        day = storage + timedelta(days=int(dow))
        if day < monday or day > week_end:
            continue
        if normalized["effective_start"] and day < date.fromisoformat(normalized["effective_start"]):
            continue
        if normalized["effective_end"] and day > date.fromisoformat(normalized["effective_end"]):
            continue
        if day.isoformat() in exceptions:
            continue
        found.append((day, int(dow)))
    return found


def missing_opened_week_assignees(
    cursor,
    organization_id: int,
    task_code: str,
    monday: date,
    rule: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Assignees who still have no row on a date this opened week should show."""
    from backend.weekly_schedule_week import storage_week_for_dow

    normalized = normalize_recurrence(rule)
    missing: list[dict[str, Any]] = []
    if normalized["cadence"] in OPEN_WEEK_CADENCES:
        storage = monday - timedelta(days=1)
        if not open_week_overlaps(normalized, monday, monday + timedelta(days=6)):
            return []
        key = occurrence_key(task_code, storage, {"slot_index": 1, "generation": normalized["generation"]})
        occurrence = next((row for row in list_occurrences(cursor, organization_id, storage, task_code)
                           if row["recurrence_key"] == key), None)
        if occurrence and occurrence["status"] == "skipped":
            return []
        cursor.execute(
            """
            SELECT user_id FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND week_start=%s AND day_of_week=1 AND role=%s AND remarks=%s
            """,
            (int(organization_id), storage, task_code, f"recurring:{key}"),
        )
        rows = cursor.fetchall()
        present = {int(row["user_id"]) for row in rows} if occurrence and occurrence["day_of_week"] is None else set()
        previously_removed = bool(
            occurrence and occurrence["status"] == "cancelled" and not cancelled_slot_may_return(occurrence)
        )
        return [
            {
                "date": monday.isoformat(), "user_id": uid, "day_of_week": None,
                "previously_removed": previously_removed,
            }
            for uid in normalized["assignee_user_ids"] if uid not in present
            and not open_week_assignee_excluded(normalized, key, uid)
        ]
    for day, dow in opened_week_assignment_dates(normalized, monday):
        storage = storage_week_for_dow(monday, dow)
        key_filter = ""
        key_params = ()
        if normalized["generation"]:
            slot = next(slot for slot in plan_slots(normalized, storage) if slot["day_of_week"] == dow)
            key = occurrence_key(task_code, storage, slot)
            occurrence = next((row for row in list_occurrences(cursor, organization_id, storage, task_code)
                               if row["recurrence_key"] == key), None)
            if occurrence and occurrence["status"] in ("skipped", "cancelled", "adjusted"):
                continue
            key_filter = "AND remarks=%s"
            key_params = (f"recurring:{key}",)
        cursor.execute(
            f"""
            SELECT user_id
            FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND week_start=%s AND day_of_week=%s AND role=%s
            {key_filter}
            """,
            (int(organization_id), storage, dow, task_code, *key_params),
        )
        present = set()
        for row in cursor.fetchall() or []:
            value = row.get("user_id") if isinstance(row, dict) else row[0]
            try:
                present.add(int(value))
            except (TypeError, ValueError):
                continue
        for uid in normalized["assignee_user_ids"]:
            if uid not in present:
                missing.append({"date": day.isoformat(), "user_id": uid, "day_of_week": dow})
    return missing


def materialize_schedule_weeks(cursor, organization_id: int, *anchors: Any) -> int:
    """Create missing occurrences for the current, previous, next, and viewed weeks.

    A display Monday also generates the Sunday that ends that week. Re-running
    inserts nothing that already has a recurrence key.
    """
    from backend.business_time import business_today

    weeks = generation_week_starts(business_today(), *anchors)
    tasks = generation_task_definitions(cursor, int(organization_id))
    created = 0
    for week in weeks:
        created += len(generate_week(cursor, int(organization_id), week, tasks))
    return created


def materialize_task_day(cursor, organization_id: int, business_date: date) -> None:
    """Keep live PIN tasks working when a manager has not opened the week."""
    if not table_exists(cursor, OCCURRENCES):
        return
    key = (int(organization_id), business_date)
    loaded = getattr(cursor, "_vw_materialized_task_days", set())
    if key in loaded:
        return
    week = normalize_week_start(business_date)
    tasks = generation_task_definitions(cursor, int(organization_id))
    generate_week(cursor, organization_id, week, tasks)
    if business_date.weekday() == 6:
        generate_week(cursor, organization_id, week - timedelta(days=7), tasks)
    loaded.add(key)
    cursor._vw_materialized_task_days = loaded


def reconcile_materialized_task_weeks(cursor, organization_id: int, task_code: str, rule: Mapping[str, Any]) -> None:
    """Reconcile open slots already written outside the ordinary generation window."""
    cursor.execute(
        f"SELECT DISTINCT week_start FROM {OCCURRENCES} WHERE organization_id=%s AND task_code=%s",
        (int(organization_id), task_code),
    )
    for row in cursor.fetchall():
        generate_week(cursor, organization_id, row["week_start"], [{"code": task_code, "recurrence": rule}])


def schedule_occurrence_rows(
    occurrences: Sequence[Mapping[str, Any]],
    responsibilities: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Unassigned recurring slots for the planner. Assigned slots stay on responsibility rows."""
    placed = set()
    for item in responsibilities:
        remarks = str(item.get("remarks") or "")
        if remarks.startswith("recurring:"):
            placed.add(remarks.split(":", 1)[1])
            item_copy = item
            if isinstance(item_copy, dict):
                item_copy["recurring"] = True
    rows: list[dict[str, Any]] = []
    for occ in occurrences:
        status = str(occ.get("status") or "")
        key = str(occ.get("recurrence_key") or "")
        if status in ("cancelled", "skipped") or not key or key in placed:
            continue
        day = occ.get("day_of_week")
        activity = None
        if status == "verified":
            activity = "approved"
        elif status == "completed":
            activity = "completed"
        elif status == "pending_verification":
            activity = "pending_approval"
        rows.append(
            {
                "id": None,
                "user_id": 0,
                "day_of_week": int(day) if day is not None else None,
                "role": occ.get("task_code"),
                "remarks": f"recurring:{key}",
                "assignment_group_id": key,
                "timing_mode": "anytime",
                "timing_label": "Unscheduled" if day is None else "Any time",
                "execution_mode": "individual",
                "activity_status": activity,
                "recurring": True,
                "unassigned_occurrence": True,
                "occurrence_status": status,
                "recurrence_key": key,
                "display_order": 0,
            }
        )
    return rows


def project_open_week_tasks(cursor, organization_id: int, responsibilities, occurrences=None):
    """Week payload metadata is computed from assignments and their actual activity rows."""
    from backend.cleaning_task_activity import _completions_by_responsibility

    assigned = open_week_responsibilities(cursor, organization_id, responsibilities, occurrences)
    completions = _completions_by_responsibility(cursor, organization_id, list(assigned), include_rejected=True)
    for row in responsibilities:
        key = responsibility_recurrence_key(row)
        if not key:
            continue
        row["recurring"] = True
        row["recurrence_key"] = key
        rid = int(row["id"])
        rule = assigned.get(rid)
        if not rule:
            continue
        activity_rows = completions.get(rid, [])
        done = [item for item in activity_rows if item["status"] != "rejected"]
        start = rule["week_start"]
        row["completion_history"] = [
            {
                "id": int(item["id"]),
                "status": item["status"],
                "business_date": str(item["business_date"])[:10],
                "started_at": str(item["started_at"])[:19] if item.get("started_at") else None,
                "ended_at": str(item["ended_at"])[:19] if item.get("ended_at") else None,
                "duration_seconds": item.get("duration_seconds"),
            }
            for item in activity_rows
        ]
        if not rule.get("cadence"):
            # A historical open-week anchor is not a new task on its stored Monday.
            row["open_week_history_only"] = True
            row["recurrence_active"] = False
            continue
        preferred = assignee_clock(rule, int(row["user_id"]), start)
        row.update({
            "cadence": rule["cadence"],
            "weekly_frequency": rule["weekly_frequency"],
            "effective_start": rule.get("effective_start"),
            "effective_end": rule.get("effective_end"),
            "time_window": (
                {"start": preferred["start_time"], "end": preferred["end_time"]}
                if preferred["timing_mode"] == "specific_time" else None
            ),
            "allocated_minutes": preferred["estimated_minutes"],
            "weekly_progress": {
                "completed": len(done),
                "required": rule["weekly_frequency"] if rule["cadence"] == "times_per_week" else None,
            },
            "actual_duration_seconds": sum(int(item.get("duration_seconds") or 0) for item in done),
            "recurrence_active": (
                rule["status"] in OPEN_STATUSES
                and rule["current_generation"]
                and int(row["user_id"]) in rule["assignee_user_ids"]
                and not open_week_assignee_excluded(rule, key, row["user_id"])
                and open_week_overlaps(rule, start, start + timedelta(days=6))
            ),
        })
    if occurrences is None:
        return responsibilities
    unassigned = schedule_occurrence_rows(occurrences, responsibilities)
    by_key = {row["recurrence_key"]: row for row in occurrences}
    rules = _role_recurrence_map(cursor, organization_id, [row["role"] for row in unassigned if row["day_of_week"] is None])
    for row in unassigned:
        rule = rules.get(row["role"]) if row["day_of_week"] is None else None
        if rule is not None:
            occurrence = by_key[row["recurrence_key"]]
            start = _week_date(occurrence["week_start"]) + timedelta(days=1)
            if (
                not _occurrence_in_generation(row["recurrence_key"], rule)
                or rule["cadence"] not in OPEN_WEEK_CADENCES
                or not open_week_overlaps(rule, start, start + timedelta(days=6))
                or rule["assignee_user_ids"]
            ):
                # Assigned rules whose placements were removed or could not be written
                # must not reappear as new unassigned work.
                continue
            row.update({
                "cadence": rule["cadence"],
                "weekly_frequency": rule["weekly_frequency"],
                "effective_start": rule.get("effective_start"),
                "effective_end": rule.get("effective_end"),
                "time_window": rule.get("time_window"),
                "allocated_minutes": rule.get("allocated_minutes"),
                "weekly_progress": {
                    "completed": 0,
                    "required": rule["weekly_frequency"] if rule["cadence"] == "times_per_week" else None,
                },
                "recurrence_active": True,
            })
        responsibilities.append(row)
    return responsibilities


def _calendar_from_storage(week_start: Any, day_of_week: Any) -> date:
    stored = week_start if isinstance(week_start, date) else date.fromisoformat(str(week_start)[:10])
    return stored + timedelta(days=int(day_of_week))


def plan_task_removal(cursor, organization_id: int, body: Mapping[str, Any]) -> dict[str, Any]:
    """Describe one removal scope. This does not write."""
    scope = str(body.get("scope") or "")
    code = str(body.get("task_code") or "").strip()
    if scope not in ("this", "future", "series") or not code:
        return {"ok": False, "error": "Choose this occurrence, future occurrences, or the whole series."}
    user_ids = []
    for item in body.get("user_ids") or body.get("assignee_user_ids") or []:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in user_ids:
            user_ids.append(uid)
    if not user_ids:
        return {"ok": False, "error": "Choose the employee this change applies to."}
    anchor_text = str(body.get("calendar_date") or body.get("anchor") or "")[:10]
    try:
        anchor = date.fromisoformat(anchor_text)
    except ValueError:
        return {"ok": False, "error": "This change needs the assignment date."}
    recurrence_key = str(body.get("recurrence_key") or "")
    if scope == "this" and not recurrence_key:
        return {"ok": False, "error": "This occurrence needs its recurring key."}
    loaded, rule = _load_task_rows(cursor, int(organization_id), code)
    open_rows = open_week_responsibilities(cursor, organization_id, loaded)
    from backend.weekly_schedule_week import schedule_monday_containing

    anchor_week = schedule_monday_containing(anchor)
    for row in loaded:
        if not _occurrence_in_generation(responsibility_recurrence_key(row), rule):
            row["remarks"] = None
            continue
        opened = open_rows.get(int(row["id"]))
        if opened:
            if scope == "future":
                # An undated assignment covers the week containing the anchor.
                row["calendar"] = anchor if opened["week_start"] == anchor_week else opened["week_start"]
            if open_week_assignee_excluded(rule, opened["recurrence_key"], row["user_id"]):
                row["remarks"] = None
    choice = classify_removal_rows(
        loaded,
        user_ids=user_ids,
        scope=scope,
        anchor=anchor,
        recurrence_key=recurrence_key,
    )
    remaining = [uid for uid in rule.get("assignee_user_ids") or [] if uid not in set(user_ids)]
    if scope == "this":
        remaining = list(rule.get("assignee_user_ids") or [])
    return {
        "ok": True,
        "scope": scope,
        "task_code": code,
        "user_ids": user_ids,
        "anchor": anchor.isoformat(),
        "recurrence_key": recurrence_key,
        "open_week": any(row["recurrence_key"] == recurrence_key for row in open_rows.values()),
        "remove_ids": choice["remove_ids"],
        "protected_ids": choice["protected_ids"],
        "remove_count": len(choice["remove_ids"]),
        "protected_count": len(choice["protected_ids"]),
        "remaining_assignee_ids": remaining,
        "rule_active_after": bool(remaining) if scope != "this" else bool(rule.get("active", True)),
        "definition_changes": scope != "this",
    }


def apply_task_removal(
    cursor,
    organization_id: int,
    plan: Mapping[str, Any],
    *,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Remove only the open rows in the plan. Completed rows are not deleted."""
    if not plan.get("ok"):
        raise ValueError(plan.get("error") or "This removal cannot be saved.")
    scope = str(plan.get("scope") or "")
    code = str(plan.get("task_code") or "")
    user_ids = [int(item) for item in plan.get("user_ids") or []]
    key = str(plan.get("recurrence_key") or "")
    if scope in ("series", "future") and not (plan.get("remove_ids") or plan.get("protected_ids")):
        # A retry after deleting every open row has no placement left to match.
        # Only an exact, previously audited removal may turn that into success.
        from backend.operations_planner_v2_store import AUDIT

        if table_exists(cursor, AUDIT):
            cursor.execute(
                f"""
                SELECT detail_json FROM {AUDIT}
                WHERE organization_id=%s
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.task_code'))=%s
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.scope'))=%s
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.dates[0]'))=%s
                """,
                (int(organization_id), code, scope, plan.get("anchor")),
            )
            for record in cursor.fetchall():
                raw = record["detail_json"]
                previous = raw if isinstance(raw, dict) else json.loads(raw)
                if previous.get("action") in ("series_removed", "future_removed") and set(previous["employees"]) == set(user_ids):
                    return {"ok": True, "removed": []}
    assert_removal_matches_rows(plan)
    if scope == "this" and not (plan.get("remove_ids") or plan.get("protected_ids")):
        return {"ok": True, "removed": []}
    if scope == "this" and plan.get("open_week"):
        _, rule = _load_task_rows(cursor, int(organization_id), code)
        for uid in user_ids:
            if not open_week_assignee_excluded(rule, key, uid):
                rule["open_week_exclusions"].append({"recurrence_key": key, "user_id": uid})
        save_task_recurrence(cursor, organization_id, code, rule, allow_retirement=True, actor_id=actor_id)
    if scope in ("future", "series"):
        cursor.execute(
            "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
            (int(organization_id), code),
        )
        found = cursor.fetchone() or {}
        current = found.get("recurrence_json") if isinstance(found, dict) else None
        stored = current if isinstance(current, dict) else json.loads(current or "{}")
        rule = normalize_recurrence(stored)
        wanted = set(user_ids)
        if not (wanted.intersection(rule["assignee_user_ids"]) or plan.get("remove_ids")):
            return {"ok": True, "removed": []}
        rule["assignee_user_ids"] = [uid for uid in rule.get("assignee_user_ids") or [] if uid not in wanted]
        rule["assignee_overrides"] = [
            item for item in rule.get("assignee_overrides") or []
            if int(item.get("user_id") or 0) not in wanted
        ]
        if len(rule["assignee_user_ids"]) < 2:
            rule["execution_mode"] = "individual"
        if not rule["assignee_user_ids"] and scope == "future" and rule.get("cadence") in OPEN_WEEK_CADENCES:
            from backend.weekly_schedule_week import schedule_monday_containing

            cutoff = schedule_monday_containing(plan.get("anchor")) - timedelta(days=1)
            if not rule["effective_start"] or rule["effective_start"] <= cutoff.isoformat():
                rule["effective_end"] = min(rule["effective_end"] or cutoff.isoformat(), cutoff.isoformat())
        if not rule["assignee_user_ids"]:
            rule["active"] = False
        rule["mode"] = "recurring"
        save_task_recurrence(
            cursor,
            int(organization_id),
            code,
            rule,
            allow_retirement=True,
            actor_id=actor_id,
        )
        if not rule["assignee_user_ids"]:
            cursor.execute(
                f"""
                SELECT recurrence_key, day_of_week FROM {OCCURRENCES}
                WHERE organization_id=%s AND task_code=%s
                  AND status IN ('due', 'scheduled', 'adjusted')
                  AND (%s='series' OR DATE_ADD(week_start, INTERVAL COALESCE(day_of_week, 7) DAY) >= %s)
                """,
                (int(organization_id), code, scope, plan.get("anchor")),
            )
            for row in cursor.fetchall():
                if not _occurrence_in_generation(row["recurrence_key"], rule):
                    continue
                if row["day_of_week"] is None and not _recurring_placement_can_change(cursor, organization_id, row["recurrence_key"]):
                    continue
                cursor.execute(
                    f"""
                    UPDATE {OCCURRENCES}
                       SET status='cancelled', skip_reason=%s
                     WHERE organization_id=%s AND recurrence_key=%s
                       AND status IN ('due', 'scheduled', 'adjusted')
                    """,
                    ("Removed from series", int(organization_id), row["recurrence_key"]),
                )
    from backend.operations_planner_v2_store import remove_unlocked_assignment

    removed = []
    for row_id in plan.get("remove_ids") or []:
        try:
            remove_unlocked_assignment(cursor, int(organization_id), int(row_id))
        except ValueError:
            continue
        removed.append(int(row_id))
    from backend.operations_planner_v2_store import write_planner_audit

    scope_action = {
        "this": "occurrence_removed",
        "future": "future_removed",
        "series": "series_removed",
    }.get(scope, "occurrence_removed")
    write_planner_audit(cursor, int(organization_id), actor_id, {
        "action": scope_action,
        "task_code": code,
        "employees": user_ids,
        "dates": [plan.get("anchor")] if plan.get("anchor") else [],
        "previous": {
            "remove_ids": list(plan.get("remove_ids") or []),
            "protected_ids": list(plan.get("protected_ids") or []),
        },
        "new": {"removed": removed},
        "scope": scope,
        "recurrence_key": plan.get("recurrence_key"),
    })
    if scope == "this" and key and removed and not plan.get("open_week"):
        cursor.execute(
            f"""
            UPDATE {OCCURRENCES}
               SET status='skipped', skip_reason=%s, schedule_reason=%s
             WHERE organization_id=%s AND recurrence_key=%s
               AND status IN ('due', 'scheduled', 'adjusted')
            """,
            ("Removed this occurrence", "Removed this occurrence", int(organization_id), key),
        )
    return {"ok": True, "removed": removed}


def timing_change(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Clock fields for one series edit. Weekdays and assignees are not part of this change."""
    placement = str(raw.get("placement") or "anytime")
    if placement == "timed":
        start = str(raw.get("start") or "")[:5]
        end = str(raw.get("end") or "")[:5]
        if len(start) != 5 or len(end) != 5 or end <= start:
            raise ValueError("A timed change needs a start and a later end.")
        return {
            "timing_mode": "specific_time",
            "start_time": start,
            "end_time": end,
            "estimated_minutes": None,
            "time_window": {"start": start, "end": end},
            "allocated_minutes": None,
        }
    if placement == "duration":
        try:
            minutes = int(raw.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if not 1 <= minutes <= 12 * 60:
            raise ValueError("Duration needs allocated minutes.")
        return {
            "timing_mode": "anytime",
            "start_time": None,
            "end_time": None,
            "estimated_minutes": minutes,
            "time_window": None,
            "allocated_minutes": minutes,
        }
    return {
        "timing_mode": "anytime",
        "start_time": None,
        "end_time": None,
        "estimated_minutes": None,
        "time_window": None,
        "allocated_minutes": None,
    }


def _load_task_rows(cursor, organization_id: int, code: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cursor.execute(
        """
        SELECT id, user_id, week_start, day_of_week, role, remarks
        FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND role=%s
        """,
        (int(organization_id), code),
    )
    from backend.operations_planner_v2_store import _activity_status

    loaded = []
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item["calendar"] = _calendar_from_storage(item.get("week_start"), item.get("day_of_week"))
        item["activity_status"] = _activity_status(cursor, int(organization_id), int(item["id"]))
        loaded.append(item)
    cursor.execute(
        "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
        (int(organization_id), code),
    )
    found = cursor.fetchone() or {}
    current = found.get("recurrence_json") if isinstance(found, dict) else None
    stored = current if isinstance(current, dict) else json.loads(current or "{}")
    return loaded, normalize_recurrence(stored)


def plan_task_timing(cursor, organization_id: int, body: Mapping[str, Any]) -> dict[str, Any]:
    """Describe a timing change. This does not write."""
    scope = str(body.get("scope") or "")
    code = str(body.get("task_code") or "").strip()
    if scope not in ("future", "series") or not code:
        return {"ok": False, "error": "Choose future occurrences or the whole series."}
    try:
        timing = timing_change(body)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    user_ids = []
    for item in body.get("user_ids") or []:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in user_ids:
            user_ids.append(uid)
    if not user_ids:
        return {"ok": False, "error": "Choose the employee this change applies to."}
    try:
        anchor = date.fromisoformat(str(body.get("calendar_date") or "")[:10])
    except ValueError:
        return {"ok": False, "error": "This change needs the assignment date."}
    loaded, rule = _load_task_rows(cursor, int(organization_id), code)
    loaded = [row for row in loaded if _occurrence_in_generation(responsibility_recurrence_key(row), rule)]
    assignees = [int(item) for item in rule.get("assignee_user_ids") or []]
    targets = assignees if scope == "series" and assignees else user_ids
    choice = classify_removal_rows(loaded, user_ids=targets, scope=scope, anchor=anchor)
    others = [uid for uid in assignees if uid not in set(user_ids)]
    definition_changes = scope == "series" or not others
    personal = scope == "future" and bool(others)
    return {
        "ok": True,
        "scope": scope,
        "task_code": code,
        "user_ids": user_ids,
        "target_user_ids": targets,
        "anchor": anchor.isoformat(),
        "change_ids": choice["remove_ids"],
        "protected_ids": choice["protected_ids"],
        "change_count": len(choice["remove_ids"]),
        "protected_count": len(choice["protected_ids"]),
        "other_assignees": others,
        "definition_changes": definition_changes,
        "personal_override": personal,
        "timing": timing,
        "exceptions_preserved": True,
    }


def _upsert_override(rule: dict[str, Any], user_id: int, effective_start: str, timing: Mapping[str, Any]) -> None:
    kept = []
    for item in rule.get("assignee_overrides") or []:
        if int(item.get("user_id") or 0) == int(user_id) and (item.get("effective_start") or None) == (effective_start or None):
            continue
        kept.append(item)
    kept.append({
        "user_id": int(user_id),
        "effective_start": effective_start or None,
        "time_window": timing.get("time_window"),
        "allocated_minutes": timing.get("allocated_minutes"),
    })
    rule["assignee_overrides"] = kept


def apply_task_timing(
    cursor,
    organization_id: int,
    plan: Mapping[str, Any],
    *,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Update the series clock and open rows. Completed rows and moved dates stay."""
    if not plan.get("ok"):
        raise ValueError(plan.get("error") or "This timing change cannot be saved.")
    code = str(plan.get("task_code") or "")
    timing = plan.get("timing") or {}
    _, rule = _load_task_rows(cursor, int(organization_id), code)
    rule["mode"] = "recurring"
    if plan.get("personal_override"):
        for uid in plan.get("user_ids") or []:
            _upsert_override(rule, int(uid), str(plan.get("anchor") or ""), timing)
    elif plan.get("definition_changes"):
        rule["time_window"] = timing.get("time_window")
        rule["allocated_minutes"] = timing.get("allocated_minutes")
        if str(plan.get("scope") or "") == "series":
            rule["assignee_overrides"] = []
        else:
            wanted = {int(uid) for uid in plan.get("user_ids") or []}
            rule["assignee_overrides"] = [
                item for item in rule.get("assignee_overrides") or []
                if int(item.get("user_id") or 0) not in wanted
            ]
    save_task_recurrence(cursor, int(organization_id), code, rule, actor_id=actor_id)
    changed = []
    for row_id in ([] if rule.get("cadence") in OPEN_WEEK_CADENCES else plan.get("change_ids")) or []:
        cursor.execute(
            """
            UPDATE planned_weekly_schedule_responsibilities
               SET timing_mode=%s, start_time=%s, end_time=%s, estimated_minutes=%s
             WHERE organization_id=%s AND id=%s
            """,
            (
                timing.get("timing_mode") or "anytime",
                timing.get("start_time"),
                timing.get("end_time"),
                timing.get("estimated_minutes"),
                int(organization_id),
                int(row_id),
            ),
        )
        changed.append(int(row_id))
    return {"ok": True, "changed": changed, "definition_changes": bool(plan.get("definition_changes"))}
