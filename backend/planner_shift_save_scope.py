"""Preview and protect multi-week Planner shift edits. No task writes."""

import hashlib
import json
from collections import defaultdict

from backend.operations_planner_schedule_copy import (
    COPY_PATTERN,
    SHIFT_FIELDS,
    SHIFT_TABLE,
    _read_rows,
    _row_monday,
    load_copy_source,
    source_payload,
)
from backend.operations_planner_v2 import LOCKED_STATUSES, cell_shifts, normalize_shift
from backend.weekly_schedule_week import current_schedule_monday, display_week_storage, parse_schedule_date


def _cell(row):
    return int(row["user_id"]), int(row["day_of_week"])


def _monday(value):
    stamp = parse_schedule_date(value)
    return stamp if stamp and stamp.weekday() == 0 else None


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _normalized(rows):
    keys = []
    for row in rows:
        shift, error = normalize_shift({**row, "tasks": None}, allow_parallel_fixed=True)
        if error:
            return None
        keys.append(_fingerprint({**shift, "tasks": None, "employer_affiliation": row.get("employer_affiliation") or ""}))
    return sorted(keys)


def prepare_scoped_shift_save(cursor, org, state, command, *, lock=False):
    anchor = _monday(command.get("anchor"))
    floor = current_schedule_monday(command["today"])
    scope = command.get("scope")
    values = command.get("selected_weeks")
    future = scope == "this_and_future"
    if not anchor or anchor < floor or scope not in {"this_and_future", "selected_weeks"}:
        raise ValueError("Choose a current or future schedule week.")
    if not future and (not isinstance(values, list) or not 1 <= len(values) <= 52):
        raise ValueError("Select between one and 52 weeks.")
    weeks = [anchor] if future else [_monday(value) for value in values]
    if any(week is None or week < floor for week in weeks):
        raise ValueError("Each selected week must be a Monday and cannot be in the past.")
    weeks = sorted(set(weeks))
    edits = command.get("cells")
    if not isinstance(edits, list) or not edits or len(edits) > 500:
        raise ValueError("Select at least one changed employee and day.")
    try:
        desired = {_cell(row): row.get("shifts") for row in edits}
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError("Each edit needs an employee and day.") from exc
    if len(desired) != len(edits) or any(
        user <= 0 or day not in range(7) or not isinstance(shifts, list)
        for (user, day), shifts in desired.items()
    ):
        raise ValueError("Each edit needs a unique employee and day and a shift list.")

    users = sorted({user for user, _ in desired})
    dates = sorted({store for week in [*weeks, anchor] for store in display_week_storage(week)})
    if future:
        dates = [dates[0]]
    sql = "week_start >= %s" if future else f"week_start IN ({','.join(['%s'] * len(dates))})"
    stored = _read_rows(
        cursor, org, SHIFT_TABLE, f"id, week_start, user_id, day_of_week, {', '.join(SHIFT_FIELDS)}",
        sql, dates, user_ids=users, lock=lock,
    )
    grouped = defaultdict(list)
    selected = set(weeks)

    def in_scope(week):
        return week >= anchor if future else week in selected

    for row in stored:
        week, cell = _row_monday(row), _cell(row)
        if cell in desired and (week == anchor or in_scope(week)):
            grouped[week, cell].append(row)

    def specs(rows):
        return [{**row, "employer_affiliation": row["stored"]["employer_affiliation"]}
                for row in source_payload(rows, [])["shifts"]]

    base = {cell: _normalized(specs(grouped[anchor, cell])) for cell in desired}
    conflicts = set()
    scoped_statuses = {}
    scoped_exceptions = []
    scoped_patterns = []

    def conflict(week, kind, cell=None):
        conflicts.add((week.isoformat(), kind, *(cell or (0, -1))))

    for stamp, status in (state.get("weeks") or {}).items():
        week = _monday(stamp)
        if week and in_scope(week):
            scoped_statuses[stamp] = (status["status"], status.get("revision"))
            if status["status"] in LOCKED_STATUSES:
                conflict(week, status["status"])
    for (week, cell), rows in grouped.items():
        if week != anchor and rows:
            existing = _normalized(specs(rows))
            if existing is None or existing != base[cell]:
                conflict(week, "different shifts", cell)
    for row in state.get("exceptions") or []:
        week, cell = row["week_monday"], _cell(row)
        if cell in desired and in_scope(week):
            scoped_exceptions.append(row)
            if week != anchor:
                conflict(week, "one-time schedule exception", cell)
    for row in state.get("patterns") or []:
        cell = _cell(row)
        if cell not in desired:
            continue
        start, end = row["effective_from"], row.get("effective_until")
        if future:
            candidates = [max(start, anchor)] if end is None or end > max(start, anchor) else []
        else:
            candidates = [week for week in weeks if start <= week and (end is None or week < end)]
        if candidates:
            scoped_patterns.append(row)
        for week in candidates:
            content = row.get("shift") or {}
            if content.get(COPY_PATTERN) and not content.get("scoped_shift_save"):
                if future or week != anchor:
                    conflict(week, "repeating schedule copy", cell)
            elif future and start > anchor:
                conflict(week, "later schedule pattern", cell)
            elif week != anchor and _normalized(cell_shifts(state, *cell, week)) != base[cell]:
                conflict(week, "different recurring shifts", cell)

    if any(not isinstance(shift, dict) for shifts in desired.values() for shift in shifts):
        raise ValueError("Each shift must be an object.")
    source_by_id = {str(row["id"]): row for (week, _), rows in grouped.items() if week == anchor for row in rows}

    def clean_shift(shift, user):
        body = {key: value for key, value in shift.items() if key not in {"tasks", "employer_affiliation"}}
        source = source_by_id.get(str(shift.get("id")))
        if source and source["user_id"] == user and source.get("employer_affiliation"):
            body["employer_affiliation"] = source["employer_affiliation"]
        return body

    clean = [{"user_id": user, "day_of_week": day, "shifts": [clean_shift(shift, user) for shift in shifts]}
             for (user, day), shifts in desired.items()]
    materialize = sorted(selected | {week for (week, _), rows in grouped.items() if future and rows and week >= anchor})
    preview = {
        "dates": [week.isoformat() for week in materialize],
        "future": future,
        "cells": len(clean),
        "conflicts": [
            {"week": week, "kind": kind, "user_id": user or None, "day_of_week": day if day >= 0 else None}
            for week, kind, user, day in sorted(conflicts)[:50]
        ],
        "conflict_count": len(conflicts),
    }
    preview["token"] = _fingerprint([org, scope, anchor, clean, preview,
                                     [(week, cell, rows) for (week, cell), rows in sorted(grouped.items()) if rows],
                                     scoped_patterns, scoped_exceptions, scoped_statuses])
    return preview, {**command, "cells": clean, "_scoped_materialize_weeks": materialize}


def mark_lazy_shift_patterns(cursor, org, result, command):
    """Use the existing on-demand pattern materializer, with no task payload."""
    if command["scope"] != "this_and_future":
        return
    anchor = _monday(command["anchor"])
    groups = defaultdict(list)
    for shift in load_copy_source(cursor, org, anchor, lock=True, include_tasks=False)["shifts"]:
        groups[_cell(shift)].append({**shift, "employer_affiliation": shift["stored"]["employer_affiliation"]})
    cells = {_cell(row) for row in command["cells"]}
    for row in result["state"]["patterns"]:
        cell = _cell(row)
        if cell in cells and row["effective_from"] == anchor and groups[cell]:
            content = row.get("shift") or {}
            # Only wrap the active replacement, never an older retired row.
            if row.get("effective_until") is None or row["effective_until"] > anchor:
                row["shift"] = {**content, COPY_PATTERN: True, "scoped_shift_save": True,
                                "shifts": groups[cell], "tasks": []}
