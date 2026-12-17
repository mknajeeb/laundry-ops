"""Copy a saved Monday–Sunday schedule without replacing destination data."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta

from backend.operations_planner_v2 import LOCKED_STATUSES, active_pattern, find_exception
from backend.operations_planner_v2_store import LINKS, require_schema, save_state, write_planner_audit
from backend.planned_weekly_schedule import serialize_entry
from backend.planned_weekly_schedule_responsibilities import serialize_responsibility
from backend.weekly_schedule_week import current_schedule_monday, display_monday_for_storage, display_week_storage, storage_week_for_dow

SHIFT_TABLE = "planned_weekly_schedule_entries"
TASK_TABLE = "planned_weekly_schedule_responsibilities"
SHIFT_FIELDS = ("role", "start_time", "end_time", "break_minutes", "employer_affiliation", "role_assignments", "break_slots")
TASK_FIELDS = ("role", "remarks", "assignment_group_id", "timing_mode", "start_time", "end_time", "estimated_minutes", "execution_mode", "display_order")
MAX_SELECTED_WEEKS = 52
COPY_PATTERN = "schedule_copy"


def _monday(raw):
    try:
        day = date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
    return day if day and day.weekday() == 0 and day.isoformat() == raw else None


def copy_dates(body, today):
    """Dates are Eastern business dates. Selected weeks must be actual Mondays."""
    source = _monday(body.get("source_week"))
    if source is None or source.year < 1000 or source.year == 9999:
        raise ValueError("Choose a valid source Monday.")
    current = current_schedule_monday(today)
    next_week = source + timedelta(days=7)
    choice = body.get("destination")
    if choice == "next_week":
        weeks = [next_week]
    elif choice == "all_future":
        weeks = [max(next_week, current)]
    elif choice == "selected_weeks":
        values = body.get("selected_weeks")
        if not isinstance(values, list) or not 1 <= len(values) <= MAX_SELECTED_WEEKS:
            raise ValueError(f"Select between 1 and {MAX_SELECTED_WEEKS} Mondays.")
        parsed = [_monday(value) for value in values]
        if any(day is None or day.year == 9999 for day in parsed):
            raise ValueError("Each selected week must start on a valid Monday.")
        weeks = sorted(set(parsed))
    else:
        raise ValueError("Choose next week, all future, or selected weeks.")
    if weeks[0] <= source or weeks[0] < current:
        raise ValueError("Destination weeks must be after the source and cannot be in the past.")
    return source, weeks, choice == "all_future"


def _jsonable(value):
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, (list, dict)):
        return json.dumps(value, separators=(",", ":"), sort_keys=True)
    return value if value is None or isinstance(value, (str, int)) else str(value)


def _cell(row):
    return int(row["user_id"]), int(row["day_of_week"])


def _stored_week(row):
    stamp = row["week_start"]
    return stamp if isinstance(stamp, date) else date.fromisoformat(str(stamp)[:10])


def _row_monday(row, *, task=False):
    storage = _stored_week(row)
    # Older planner task saves briefly stored assignments under the display Monday.
    return storage if task and storage.weekday() == 0 else display_monday_for_storage(storage, int(row["day_of_week"]))


def source_payload(shift_rows, task_rows, *, open_week_task_ids=()):
    shifts = []
    for row in shift_rows:
        shift = serialize_entry(row)
        shifts.append({
            "user_id": shift["user_id"],
            "day_of_week": shift["day_of_week"],
            "start_time": shift["start_time"],
            "end_time": shift["end_time"],
            "flexible_end": shift["flexible_end"],
            "role": shift["role"],
            "role_assignments": shift["role_assignments"],
            "break_minutes": shift["break_minutes"],
            "break_slots": shift["break_slots"],
            # Keep source storage values verbatim, including older break encodings.
            "stored": {field: _jsonable(row.get(field)) for field in SHIFT_FIELDS},
        })
    tasks, seen = [], set()
    skipped = set(open_week_task_ids)
    for row in task_rows:
        if row["id"] in skipped:
            continue
        key = (*_cell(row), row["role"])
        if key in seen:
            raise ValueError("The source has duplicate assignments for the same employee, day and task.")
        seen.add(key)
        task = serialize_responsibility(row)
        task = {field: task[field] for field in ("user_id", "day_of_week", *TASK_FIELDS)}
        if str(task["remarks"] or "").startswith("recurring:"):
            task["remarks"] = None
        tasks.append(task)
    return {"shifts": shifts, "tasks": tasks, "open_week_tasks": len(skipped)}


def _read_rows(cursor, org, table, columns, date_sql, dates, *, user_ids=(), lock=False):
    users = f" AND user_id IN ({','.join(['%s'] * len(user_ids))})" if user_ids else ""
    cursor.execute(
        f"SELECT {columns} FROM {table} WHERE organization_id=%s AND {date_sql}{users} "
        f"ORDER BY week_start, user_id, day_of_week, id{' FOR UPDATE' if lock else ''}",
        (int(org), *dates, *user_ids),
    )
    return cursor.fetchall() or []


def copy_tasks_enabled(cursor, org):
    from backend.ta_helpers import table_exists
    from backend.tenant_entitlements import effective_company_module

    if not table_exists(cursor, "tenant_entitlements"):
        return False
    cursor.execute(
        "SELECT module_key, enabled FROM tenant_entitlements WHERE organization_id=%s AND module_key=%s",
        (org, "tasks"),
    )
    return effective_company_module(cursor.fetchall() or [], "tasks")


def load_copy_source(cursor, org, monday, *, lock=False, include_tasks=True):
    from backend.task_recurrence import open_week_responsibilities

    shift_rows = _read_rows(cursor, org, SHIFT_TABLE, f"id, week_start, user_id, day_of_week, {', '.join(SHIFT_FIELDS)}",
                            "week_start IN (%s,%s)", display_week_storage(monday), lock=lock)
    shifts = [row for row in shift_rows if _row_monday(row) == monday]
    if not include_tasks:
        return source_payload(shifts, [])
    task_rows = _read_rows(cursor, org, TASK_TABLE, f"id, week_start, user_id, day_of_week, {', '.join(TASK_FIELDS)}",
                           "week_start IN (%s,%s,%s)", (*display_week_storage(monday), monday), lock=lock)
    tasks = [row for row in task_rows if _row_monday(row, task=True) == monday]
    return source_payload(shifts, tasks, open_week_task_ids=open_week_responsibilities(cursor, org, tasks))


def copy_conflicts(state, payload, weeks, future, shift_rows=(), task_rows=()):
    """Discover persisted conflicts for the whole requested range, not just its start."""
    shift_cells = {_cell(row) for row in payload["shifts"]}
    task_keys = {(*_cell(row), row["role"]) for row in payload["tasks"]}
    plan_cells = shift_cells | {key[:2] for key in task_keys}
    selected = set(weeks)
    first = weeks[0]
    conflicts = set()

    def in_scope(week):
        return week >= first if future else week in selected

    def add(week, reason, user=None, day=None):
        conflicts.add((week.isoformat(), reason, user or 0, -1 if day is None else day))

    for key, status in (state.get("weeks") or {}).items():
        week = _monday(key)
        if week and in_scope(week) and status.get("status") in LOCKED_STATUSES:
            add(week, status["status"])
    for row in shift_rows:
        week = _row_monday(row)
        if in_scope(week) and _cell(row) in shift_cells:
            add(week, "shift", *_cell(row))
    for row in task_rows:
        week = _row_monday(row, task=True)
        if in_scope(week) and (*_cell(row), row["role"]) in task_keys:
            add(week, "task", *_cell(row))
    for row in state.get("exceptions") or []:
        week = row["week_monday"]
        if in_scope(week) and _cell(row) in (plan_cells if future else shift_cells):
            add(week, "exception", *_cell(row))
    for pattern in state.get("patterns") or []:
        start, end = pattern["effective_from"], pattern.get("effective_until")
        stored = pattern.get("shift") or {}
        relevant = plan_cells if future or stored.get(COPY_PATTERN) else shift_cells
        if _cell(pattern) not in relevant:
            continue
        if future:
            if end is None or end > max(first, start):
                add(max(first, start), "pattern", *_cell(pattern))
        else:
            for week in weeks:
                if start <= week and (end is None or week < end):
                    add(week, "pattern", *_cell(pattern))
    return [
        {"week": week, "kind": reason, "user_id": user or None, "day_of_week": day if day >= 0 else None}
        for week, reason, user, day in sorted(conflicts)
    ]


def load_destination_rows(cursor, org, payload, weeks, future, *, lock=False):
    def rows(table, fields, source):
        users = sorted({row["user_id"] for row in source})
        if not users:
            return []
        if future:
            dates = (weeks[0] - timedelta(days=1),)
            sql = "week_start >= %s"
        else:
            dates = sorted({day for week in weeks for day in (*display_week_storage(week), week)})
            sql = f"week_start IN ({','.join(['%s'] * len(dates))})"
        return _read_rows(cursor, org, table, f"id, week_start, user_id, day_of_week{fields}", sql,
                          dates, user_ids=users, lock=lock)

    return (
        rows(SHIFT_TABLE, "", payload["shifts"]),
        rows(TASK_TABLE, ", role", payload["tasks"]),
    )


def planned_task_conflicts(cursor, org, payload, weeks, future):
    """Protect scheduled task recurrence even when its weeks are not generated yet."""
    from backend.ta_helpers import table_has_column
    from backend.task_recurrence import OPEN_WEEK_CADENCES, normalize_recurrence, opened_week_assignment_dates, open_week_overlaps

    roles = sorted({row["role"] for row in payload["tasks"]})
    if not roles or not table_has_column(cursor, "weekly_schedule_roles", "recurrence_json"):
        return []
    cursor.execute(
        "SELECT code, recurrence_json FROM weekly_schedule_roles "
        f"WHERE organization_id=%s AND active=1 AND code IN ({','.join(['%s'] * len(roles))})",
        (org, *roles),
    )
    rules = {}
    for row in cursor.fetchall() or []:
        raw = row["recurrence_json"]
        try:
            rule = normalize_recurrence(json.loads(raw) if isinstance(raw, (str, bytes)) and raw else raw)
        except ValueError:
            continue
        if rule["mode"] == "recurring" and rule["active"] and not rule["paused"]:
            rules[row["code"]] = rule
    conflicts = set()
    for item in payload["tasks"]:
        rule = rules.get(item["role"])
        if not rule or item["user_id"] not in rule["assignee_user_ids"]:
            continue
        user, day = _cell(item)
        open_week = rule["cadence"] in OPEN_WEEK_CADENCES
        if day not in ([1] if open_week else rule["weekdays"]):
            continue
        candidates = weeks
        if future:
            floor = max(filter(None, (rule["effective_start"], rule["restart_start"], weeks[0].isoformat())))
            start = date.fromisoformat(floor)
            first = start - timedelta(days=start.weekday())
            # At most the partial opening week and the rule's explicit skips can
            # prevent the first weekly match. This does not materialize any rows.
            candidates = [first + timedelta(weeks=offset) for offset in range(2 + len(rule["temporary_exceptions"]))]
        for week in candidates:
            if open_week:
                overlaps = open_week_overlaps(rule, week, week + timedelta(days=6))
            else:
                overlaps = any(
                    dow == day and (not rule["restart_start"] or stamp.isoformat() >= rule["restart_start"])
                    for stamp, dow in opened_week_assignment_dates(rule, week)
                )
            if overlaps:
                conflicts.add((week.isoformat(), user, day))
                if future:
                    break
    return [
        {"week": week, "kind": "task_recurrence", "user_id": user, "day_of_week": day}
        for week, user, day in sorted(conflicts)
    ]


def copy_preview(org, source, weeks, future, payload, conflicts):
    report = {
        "source_week": source.isoformat(),
        "weeks": [week.isoformat() for week in weeks],
        "future": future,
        "shift_count": len(payload["shifts"]),
        "task_count": len(payload["tasks"]),
        "tasks_enabled": payload.get("tasks_enabled", True),
        "open_week_tasks": payload["open_week_tasks"],
        "conflicts": conflicts[:50],
        "conflict_count": len(conflicts),
    }
    fingerprint = json.dumps([int(org), report, payload, conflicts], sort_keys=True, separators=(",", ":"))
    return {**report, "token": hashlib.sha256(fingerprint.encode()).hexdigest()}


def add_copy_patterns(state, start, payload):
    """Store open-ended Planner patterns, including task-only employee-days."""
    by_cell = defaultdict(lambda: {"shifts": [], "tasks": []})
    group_ids = {}
    for field in ("shifts", "tasks"):
        for row in payload[field]:
            item = deepcopy(row)
            group = item.get("assignment_group_id")
            if group:
                if group not in group_ids:
                    group_ids[group] = uuid.uuid4().hex
                item["assignment_group_id"] = group_ids[group]
            by_cell[_cell(row)][field].append(item)
    for (user, day), content in by_cell.items():
        state["patterns"].append({
            "id": state["next_pattern_id"],
            "user_id": user,
            "day_of_week": day,
            "effective_from": start,
            "effective_until": None,
            "shift": {**content, COPY_PATTERN: True},
        })
        state["next_pattern_id"] += 1


def _insert_copy(cursor, org, monday, payload, *, remember=False):
    if payload["shifts"]:
        values = [
            (org, storage_week_for_dow(monday, row["day_of_week"]), *_cell(row), *(row["stored"][key] for key in SHIFT_FIELDS))
            for row in payload["shifts"]
        ]
        cursor.executemany(
            f"INSERT INTO {SHIFT_TABLE} (organization_id, week_start, user_id, day_of_week, {', '.join(SHIFT_FIELDS)}) "
            f"VALUES ({','.join(['%s'] * (4 + len(SHIFT_FIELDS)))})", values,
        )
    groups = {}
    if payload["tasks"]:
        values = []
        for row in payload["tasks"]:
            group = row["assignment_group_id"]
            if group and group not in groups:
                groups[group] = uuid.uuid4().hex
            canonical = {**row, "assignment_group_id": groups.get(group)}
            values.append((org, storage_week_for_dow(monday, row["day_of_week"]), *_cell(row), *(canonical[key] for key in TASK_FIELDS)))
        cursor.executemany(
            f"INSERT INTO {TASK_TABLE} (organization_id, week_start, user_id, day_of_week, {', '.join(TASK_FIELDS)}) "
            f"VALUES ({','.join(['%s'] * (4 + len(TASK_FIELDS)))})", values,
        )
    if remember:
        cells = sorted({_cell(row) for field in ("shifts", "tasks") for row in payload[field]})
        cursor.executemany(
            f"INSERT INTO {LINKS} (organization_id, week_monday, user_id, day_of_week, entry_id) "
            "VALUES (%s,%s,%s,%s,NULL)",
            [(org, monday, user, day) for user, day in cells],
        )


def apply_copy(cursor, org, state, source, weeks, future, payload, actor):
    for week in weeks:
        _insert_copy(cursor, org, week, payload, remember=future)
    if future:
        add_copy_patterns(state, weeks[0], payload)
        save_state(cursor, org, state, None, actor)
    write_planner_audit(cursor, org, actor, {
        "action": "copy_schedule",
        "employees": sorted({row["user_id"] for field in ("shifts", "tasks") for row in payload[field]}),
        "dates": [week.isoformat() for week in weeks],
        "previous": {"source_week": source.isoformat()},
        "new": {"shifts": len(payload["shifts"]), "task_assignments": len(payload["tasks"])},
        "scope": "all_future" if future else "selected_weeks",
    })


def pending_copy_week(state, monday, consumed, *, scoped=None):
    payload = {"shifts": [], "tasks": []}
    visited = set()
    for pattern in state["patterns"]:
        content = pattern.get("shift") or {}
        cell = _cell(pattern)
        if not content.get(COPY_PATTERN) or cell in visited or cell in consumed:
            continue
        if scoped is not None and bool(content.get("scoped_shift_save")) != scoped:
            continue
        if active_pattern(state, *cell, monday) is not pattern or find_exception(state, *cell, monday):
            continue
        visited.add(cell)
        for field in payload:
            payload[field].extend(content.get(field) or [])
    # A shared assignment is copied only as a whole; another edit may have
    # explicitly replaced one member's cell since the pattern was saved.
    expected_group_sizes = defaultdict(set)
    actual_group_sizes = defaultdict(set)
    for pattern in state["patterns"]:
        content = pattern.get("shift") or {}
        if content.get(COPY_PATTERN) and pattern["effective_from"] <= monday:
            for row in content["tasks"]:
                if row["assignment_group_id"]:
                    expected_group_sizes[row["assignment_group_id"]].add(row["user_id"])
    for row in payload["tasks"]:
        if row["assignment_group_id"]:
            actual_group_sizes[row["assignment_group_id"]].add(row["user_id"])
    payload["tasks"] = [
        row for row in payload["tasks"]
        if not row["assignment_group_id"] or actual_group_sizes[row["assignment_group_id"]] == expected_group_sizes[row["assignment_group_id"]]
    ]
    return payload


def load_pending_copy_week(cursor, org, state, monday, *, scoped=None):
    if not any((pattern.get("shift") or {}).get(COPY_PATTERN)
               and pattern["effective_from"] <= monday
               and (not pattern.get("effective_until") or monday < pattern["effective_until"])
               for pattern in state["patterns"]):
        return {"shifts": [], "tasks": []}
    cursor.execute(f"SELECT user_id, day_of_week FROM {LINKS} WHERE organization_id=%s AND week_monday=%s", (org, monday))
    return pending_copy_week(state, monday, {_cell(row) for row in cursor.fetchall() or []}, scoped=scoped)


def remember_shift_cells(cursor, org, cells):
    """Mark these specific weeks as handled without disturbing existing links."""
    if cells:
        cursor.executemany(
            f"INSERT INTO {LINKS} (organization_id, week_monday, user_id, day_of_week, entry_id) "
            "VALUES (%s,%s,%s,%s,NULL) ON DUPLICATE KEY UPDATE entry_id=entry_id",
            [(org, week, user, day) for week, user, day in sorted(set(cells))],
        )


def _materialize_scoped_week(conn, cursor, org, state, monday, actor):
    from backend.payroll_schedule import worker_exists_in_schedule_grid
    from backend.planner_shift_save_scope import row_specs, same_shifts

    pending = load_pending_copy_week(cursor, org, state, monday, scoped=True)
    if not pending["shifts"]:
        return []
    proposed = defaultdict(list)
    for row in pending["shifts"]:
        proposed[_cell(row)].append(row)
    existing = defaultdict(list)
    users = sorted({user for user, _ in proposed})
    for row in _read_rows(cursor, org, SHIFT_TABLE, f"id, week_start, user_id, day_of_week, {', '.join(SHIFT_FIELDS)}",
                          "week_start IN (%s,%s)", display_week_storage(monday), user_ids=users, lock=True):
        if _row_monday(row) == monday:
            existing[_cell(row)].append(row)
    to_insert, consumed, conflicts = [], [], []
    status = (state["weeks"].get(monday.isoformat()) or {}).get("status")
    for (user, day), shifts in proposed.items():
        rows = existing[user, day]
        if rows and same_shifts(row_specs(rows), shifts):
            consumed.append((monday, user, day))
        else:
            reason = status if status in LOCKED_STATUSES else "shift" if rows else None
            if not reason and not worker_exists_in_schedule_grid(conn, org, user):
                reason = "unavailable_employee"
            if reason:
                conflicts.append({"week": monday.isoformat(), "kind": reason, "user_id": user, "day_of_week": day,
                                  "scoped_shift_save": True})
            else:
                to_insert.extend(shifts)
    remember_shift_cells(cursor, org, consumed)
    if to_insert:
        _insert_copy(cursor, org, monday, {"shifts": to_insert, "tasks": []}, remember=True)
        write_planner_audit(cursor, org, actor, {
            "action": "materialize_repeating_shift", "dates": [monday.isoformat()],
            "employees": sorted({row["user_id"] for row in to_insert}), "new": {"shifts": len(to_insert)},
        })
    return conflicts


def materialize_copy_week(conn, cursor, org, state, monday, actor):
    """Seed only a requested week. Existing rows/edits/publications win."""
    from backend.payroll_schedule import worker_exists_in_schedule_grid

    scoped_conflicts = _materialize_scoped_week(conn, cursor, org, state, monday, actor)
    payload = load_pending_copy_week(cursor, org, state, monday, scoped=False)
    if payload["tasks"] and not copy_tasks_enabled(cursor, org):
        payload["tasks"] = []
    if not any(payload.values()):
        return scoped_conflicts
    require_schema(cursor)
    rows = load_destination_rows(cursor, org, payload, [monday], False, lock=True)
    conflicts = copy_conflicts({"weeks": state["weeks"]}, payload, [monday], False, *rows)
    conflicts.extend(planned_task_conflicts(cursor, org, payload, [monday], False))
    for user in sorted({item["user_id"] for field in payload for item in payload[field]}):
        if not worker_exists_in_schedule_grid(conn, org, user):
            conflicts.append({"week": monday.isoformat(), "kind": "unavailable_employee", "user_id": user})
    if conflicts:
        return [*scoped_conflicts, *conflicts]
    _insert_copy(cursor, org, monday, payload, remember=True)
    write_planner_audit(cursor, org, actor, {
        "action": "materialize_schedule_copy",
        "employees": sorted({row["user_id"] for field in payload for row in payload[field]}),
        "dates": [monday.isoformat()],
        "new": {"shifts": len(payload["shifts"]), "task_assignments": len(payload["tasks"])},
        "scope": "automatic",
    })
    return scoped_conflicts
