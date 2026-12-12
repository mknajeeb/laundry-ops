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
from backend.ta_helpers import invalidate_table_schema, once_per_cursor, table_exists

OCCURRENCES = "task_schedule_occurrences"
MACHINE_CLEANINGS = "task_machine_cleanings"

PROTECTED_STATUSES = frozenset({"completed", "verified", "skipped", "cancelled"})
OPEN_STATUSES = frozenset({"due", "scheduled"})


def normalize_recurrence(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, Mapping) else {}
    mode = str(data.get("mode") or "manual").strip().lower()
    if mode not in ("manual", "recurring"):
        mode = "manual"
    try:
        frequency = int(data.get("weekly_frequency") or 1)
    except (TypeError, ValueError):
        frequency = 1
    frequency = min(14, max(1, frequency))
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
    if cadence in ("times_per_week", "ongoing"):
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
        "temporary_exceptions": exceptions,
        "assignee_overrides": _assignee_overrides(data),
    }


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
    if rule["cadence"] in ("times_per_week", "ongoing"):
        week_end = week_start + timedelta(days=6)
        if rule["effective_start"] and date.fromisoformat(rule["effective_start"]) > week_end:
            return []
        if rule["effective_end"] and date.fromisoformat(rule["effective_end"]) < week_start:
            return []
        return [{
            "day_of_week": None,
            "slot_index": 1,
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
        slots.append({"day_of_week": dow, "slot_index": len(slots) + 1, "scheduled": True})
    target = rule["weekly_frequency"]
    while len(slots) < target:
        slots.append({"day_of_week": None, "slot_index": len(slots) + 1, "scheduled": False})
    return slots[: max(target, len(rule["weekdays"]))] if rule["weekdays"] else slots


def cancelled_slot_may_return(row: Mapping[str, Any]) -> bool:
    """A dropped weekday can be restored. A manager removal stays removed."""
    if str(row.get("status") or "") != "cancelled":
        return False
    reason = str(row.get("skip_reason") or "")
    return reason in ("", "No longer required")


def generation_week_starts(today: date, anchor: date | None = None) -> list[date]:
    """Sunday week starts that materialize_schedule_weeks would generate."""
    seeds: list[date] = [today, today - timedelta(days=7), today + timedelta(days=7)]
    if isinstance(anchor, date):
        seeds.append(anchor)
    weeks: list[date] = []
    for parsed in seeds:
        week = parsed - timedelta(days=(parsed.weekday() + 1) % 7)
        if week not in weeks:
            weeks.append(week)
        if parsed.weekday() == 0:
            ending = parsed + timedelta(days=6)
            if ending not in weeks:
                weeks.append(ending)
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
    return f"{task_code}:{week_start.isoformat()}:slot:{int(slot.get('slot_index') or 1)}"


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


def role_cadence_map(cursor, organization_id: int, codes: Sequence[str]) -> dict[str, dict[str, Any]]:
    """Times-per-week and ongoing rules for the given task codes. Other codes are omitted."""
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
        rule = normalize_recurrence(raw)
        if rule.get("cadence") not in ("times_per_week", "ongoing"):
            continue
        out[str(row.get("code") or "")] = {
            "cadence": rule["cadence"],
            "weekly_frequency": int(rule.get("weekly_frequency") or 0),
        }
    return out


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
        "active": rule.get("active", True),
        "paused": rule.get("paused", False),
        "weekdays": list(rule.get("weekdays") or []),
        "assignee_user_ids": [int(item) for item in (rule.get("assignee_user_ids") or [])],
        "time_window": rule.get("time_window"),
        "effective_start": rule.get("effective_start"),
        "effective_end": rule.get("effective_end"),
        "execution_mode": rule.get("execution_mode"),
        "allocated_minutes": rule.get("allocated_minutes"),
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
    actor_id: int | None = None,
) -> dict[str, Any]:
    """Store recurrence on one existing task definition. Other definitions stay manual."""
    rule = normalize_recurrence(raw)
    code = str(task_code or "").strip()
    if not code:
        raise ValueError("A task is required.")
    if rule["mode"] == "recurring" and rule["cadence"] == "weekdays" and not rule["weekdays"]:
        raise ValueError("Choose the days this task repeats.")
    if rule["cadence"] == "times_per_week" and int(rule["weekly_frequency"] or 0) < 1:
        raise ValueError("Choose how many times this task is required each week.")
    cursor.execute(
        "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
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
        blocked = recurrence_retirement_block(existing, rule)
        if blocked:
            raise ValueError(blocked)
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


def _retire_open_recurring_responsibility(cursor, organization_id: int, recurrence_key: str) -> None:
    """Remove an open recurring placement. Completed or in-progress work stays."""
    from backend.ta_helpers import table_exists

    remarks = f"recurring:{recurrence_key}"
    cursor.execute(
        """
        SELECT id FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND remarks=%s
        """,
        (int(organization_id), remarks),
    )
    ids = []
    for row in cursor.fetchall() or []:
        ids.append(int(row.get("id") if isinstance(row, dict) else row[0]))
    if not ids:
        return
    if table_exists(cursor, "cleaning_task_activities"):
        marks = ",".join(["%s"] * len(ids))
        cursor.execute(
            f"""
            SELECT status FROM cleaning_task_activities
            WHERE organization_id=%s AND responsibility_id IN ({marks})
            """,
            (int(organization_id), *ids),
        )
        locked = {"in_progress", "pending_approval", "completed", "approved", "rejected"}
        for row in cursor.fetchall() or []:
            status = str((row.get("status") if isinstance(row, dict) else row[0]) or "")
            if status in locked:
                return
    marks = ",".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        DELETE FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND id IN ({marks})
        """,
        (int(organization_id), *ids),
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
        existing = list_occurrences(cursor, organization_id, week, code)
        for update in reconcile_open_slots(existing, planned, task_code=code, week_start=week):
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
            if update["status"] == "cancelled":
                _retire_open_recurring_responsibility(cursor, organization_id, update["recurrence_key"])
        existing = list_occurrences(cursor, organization_id, week, code)
        by_key = {str(row.get("recurrence_key") or ""): row for row in existing}
        for slot in planned:
            if slot.get("day_of_week") is None and rule.get("cadence") not in ("times_per_week", "ongoing"):
                continue
            key = occurrence_key(code, week, slot)
            row = by_key.get(key)
            if row and cancelled_slot_may_return(row):
                cursor.execute(
                    f"""
                    UPDATE {OCCURRENCES}
                       SET status='scheduled', day_of_week=%s, skip_reason=NULL
                     WHERE organization_id=%s AND recurrence_key=%s AND status='cancelled'
                    """,
                    (slot.get("day_of_week"), int(organization_id), key),
                )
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
    if rule.get("cadence") in ("times_per_week", "ongoing"):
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

    assignees = list(rule["assignee_user_ids"])
    execution_shared = rule.get("execution_mode") == "shared" and len(assignees) > 1
    group = str(row["recurrence_key"])[:36] if execution_shared else None
    remarks = f"recurring:{row['recurrence_key']}"
    rows = [
        (uid, 1, code, remarks, group, "anytime", None, None, None)
        for uid in assignees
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
    group = row["recurrence_key"][:36] if execution_shared else None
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
    categories = {item["code"]: item for item in list_categories(cursor, oid)}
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
    for day, dow in opened_week_assignment_dates(normalized, monday):
        storage = storage_week_for_dow(monday, dow)
        cursor.execute(
            """
            SELECT user_id
            FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND week_start=%s AND day_of_week=%s AND role=%s
            """,
            (int(organization_id), storage, dow, task_code),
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

    weeks: list[date] = []
    seeds: list[Any] = [business_today(), business_today() - timedelta(days=7), business_today() + timedelta(days=7)]
    seeds.extend(anchors)
    parsed_seeds: list[date] = []
    for raw in seeds:
        if isinstance(raw, datetime):
            parsed_seeds.append(raw.date())
        elif isinstance(raw, date):
            parsed_seeds.append(raw)
        else:
            text = str(raw or "")[:10]
            try:
                parsed_seeds.append(date.fromisoformat(text))
            except ValueError:
                continue
    for parsed in parsed_seeds:
        week = normalize_week_start(parsed)
        if week and week not in weeks:
            weeks.append(week)
        if parsed.weekday() == 0:
            ending = parsed + timedelta(days=6)
            if ending not in weeks:
                weeks.append(ending)
    tasks = generation_task_definitions(cursor, int(organization_id))
    created = 0
    for week in weeks:
        created += len(generate_week(cursor, int(organization_id), week, tasks))
    return created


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
    choice = classify_removal_rows(
        loaded,
        user_ids=user_ids,
        scope=scope,
        anchor=anchor,
        recurrence_key=recurrence_key,
    )
    cursor.execute(
        "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
        (int(organization_id), code),
    )
    found = cursor.fetchone() or {}
    current = found.get("recurrence_json") if isinstance(found, dict) else None
    stored = current if isinstance(current, dict) else json.loads(current or "{}")
    rule = normalize_recurrence(stored)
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
    assert_removal_matches_rows(plan)
    scope = str(plan.get("scope") or "")
    code = str(plan.get("task_code") or "")
    user_ids = [int(item) for item in plan.get("user_ids") or []]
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
        rule["assignee_user_ids"] = [uid for uid in rule.get("assignee_user_ids") or [] if uid not in wanted]
        rule["assignee_overrides"] = [
            item for item in rule.get("assignee_overrides") or []
            if int(item.get("user_id") or 0) not in wanted
        ]
        if len(rule["assignee_user_ids"]) < 2:
            rule["execution_mode"] = "individual"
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
            if scope == "series":
                cursor.execute(
                    f"""
                    UPDATE {OCCURRENCES}
                       SET status='cancelled', skip_reason=%s
                     WHERE organization_id=%s AND task_code=%s
                       AND status IN ('due', 'scheduled', 'adjusted')
                    """,
                    ("Removed from series", int(organization_id), code),
                )
            else:
                cursor.execute(
                    f"""
                    UPDATE {OCCURRENCES}
                       SET status='cancelled', skip_reason=%s
                     WHERE organization_id=%s AND task_code=%s
                       AND status IN ('due', 'scheduled', 'adjusted')
                       AND DATE_ADD(week_start, INTERVAL COALESCE(day_of_week, 0) DAY) >= %s
                    """,
                    ("Removed from series", int(organization_id), code, plan.get("anchor")),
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
    key = str(plan.get("recurrence_key") or "")
    if scope == "this" and key and plan.get("remove_ids"):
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
    for row_id in plan.get("change_ids") or []:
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
