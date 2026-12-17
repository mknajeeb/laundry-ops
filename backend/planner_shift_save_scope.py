"""Preview and protect multi-week Planner shift edits. No task writes."""

import hashlib
import json
from collections import defaultdict

from backend.operations_planner_schedule_copy import (
    COPY_PATTERN,
    LINKS,
    SHIFT_FIELDS,
    SHIFT_TABLE,
    _read_rows,
    _row_monday,
    load_copy_source,
    source_payload,
)
from backend.operations_planner_v2 import LOCKED_STATUSES, active_pattern, cell_shifts, clock_minutes, find_exception, normalize_shift, plan_cell_scopes, span_minutes
from backend.weekly_schedule_week import current_schedule_monday, display_week_storage, parse_schedule_date


def _cell(row):
    return int(row["user_id"]), int(row["day_of_week"])


def _monday(value):
    stamp = parse_schedule_date(value)
    return stamp if stamp and stamp.weekday() == 0 else None


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _shift_spec(row):
    shift, error = normalize_shift({**row, "tasks": None}, allow_parallel_fixed=True)
    if error:
        return None
    assignments = shift["role_assignments"]
    if len(assignments) == 1:
        role = assignments[0]
        if (not role.get("remarks") and role["role"] == shift["role"]
                and role["start_time"] == shift["start_time"] and role["end_time"] == shift["end_time"]):
            # Older shifts stored a full-shift role implicitly. The editor now
            # writes an explicit initial segment; both represent the same assignment.
            shift["role_assignments"] = []
    for item in shift["role_assignments"]:
        item.pop("effective_end_time", None)
    return shift


def _normalized(rows):
    keys = []
    for row in rows:
        shift = _shift_spec(row)
        if shift is None:
            return None
        shift["role"] = sorted(set(shift["role"].split(",")))
        keys.append(_fingerprint({**shift, "tasks": None, "employer_affiliation": _affiliation(row) or ""}))
    return sorted(keys)


def _affiliation(row):
    return row.get("employer_affiliation") or (row.get("stored") or {}).get("employer_affiliation")


def row_specs(rows):
    return [{**spec, "id": row["id"], "employer_affiliation": _affiliation(spec)}
            for row, spec in zip(rows, source_payload(rows, [])["shifts"])]


def same_shifts(left, right):
    a, b = _normalized(left), _normalized(right)
    return a is not None and a == b


def _clean(row):
    return {key: value for key, value in row.items() if key not in {"tasks", "stored", "employer_affiliation"}}


def _delta_destination(base, desired, destination):
    """Project just the source shift edits. Never guess which of several rows to replace."""
    if not destination:
        return desired
    result = list(destination)
    used = set()
    before_ids = {str(row["id"]) for row in base}
    after = {str(row.get("id")): row for row in desired}

    def match(row, fallback=False):
        indexes = [i for i in range(len(result)) if i not in used]
        exact = [i for i in indexes if same_shifts([result[i]], [row])]
        if exact:
            return exact[0]
        if fallback:
            by_start = [i for i in indexes if result[i]["start_time"] == row["start_time"]]
            if len(by_start) == 1:
                return by_start[0]
            by_role = [i for i in indexes if result[i]["role"] == row["role"]]
            if len(by_role) == 1:
                return by_role[0]
            if len(base) == len(destination) == 1:
                return indexes[0] if indexes else None
        return None

    for row in base:
        replacement = after.get(str(row["id"]))
        if replacement is not None and same_shifts([row], [replacement]):
            index = match(row)
            if index is not None:
                used.add(index)
    for row in base:
        replacement = after.get(str(row["id"]))
        if replacement is not None and same_shifts([row], [replacement]):
            continue
        index = match(row)
        if index is None and replacement is not None:
            already = match(replacement)
            if already is not None:
                used.add(already)
                continue
        if index is None:
            index = match(row, fallback=True)
        if index is None:
            return None
        used.add(index)
        if replacement is None:
            result[index] = None
        else:
            changed, original = _shift_spec(replacement), _shift_spec(row)
            if original is None:
                return None
            actual, _ = normalize_shift(replacement)
            groups = (("start_time",), ("end_time", "flexible_end"), ("role", "role_assignments"),
                      ("break_minutes", "break_slots"))
            patch = {key: actual[key] for group in groups if any(changed[key] != original[key] for key in group) for key in group}
            updated = {**result[index], **patch}
            source_start = clock_minutes(changed["start_time"])
            target_start = clock_minutes(updated["start_time"])
            new_clocks = [clock_minutes(item.get("start_time"))
                          for key in ("role_assignments", "break_slots") for item in patch.get(key, [])]
            flips_day = any(clock is not None and (clock < source_start) != (clock < target_start) for clock in new_clocks)
            if flips_day or (normalize_shift(updated)[1] and any(key in patch for key in ("start_time", "end_time", "role_assignments", "break_slots"))):
                # Keep added role/break clocks on the intended day when an
                # independent destination shift starts later. Preserve untouched breaks.
                updated.update({key: changed[key] for key in ("start_time", "end_time", "flexible_end")})
            result[index] = updated

    for row in desired:
        if str(row.get("id")) not in before_ids:
            match_index = match(row)
            if match_index is None:
                result.append({**row, "id": None})
                used.add(len(result) - 1)
            else:
                used.add(match_index)
    return [row for row in result if row is not None]


def _describe(rows):
    fields = ("role", "start_time", "end_time", "flexible_end", "role_assignments", "break_slots", "break_minutes")
    return [{key: spec.get(key) for key in fields} for row in rows if (spec := _shift_spec(row) or row)]


def _introduces_overlap(before, after):
    def pairs(rows):
        windows = []
        for row in rows:
            start = clock_minutes(row.get("start_time"))
            duration = None if row.get("flexible_end") else span_minutes(row.get("start_time"), row.get("end_time"))
            if start is not None:
                windows.append((str(row.get("id")), start, start + duration if duration else start))
        return {tuple(sorted((uid, vid))) for i, (uid, start, end) in enumerate(windows)
                for vid, begin, stop in windows[i + 1:] if start == begin or (start < stop and begin < end)}

    return bool(pairs(after) - pairs(before))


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

    if any(not isinstance(shift, dict) for shifts in desired.values() for shift in shifts):
        raise ValueError("Each shift must be an object.")
    base = {cell: row_specs(grouped[anchor, cell]) for cell in desired}
    if future and cursor is not None:
        cursor.execute(f"SELECT week_monday, user_id, day_of_week FROM {LINKS} WHERE organization_id=%s "
                       f"AND week_monday >= %s AND user_id IN ({','.join(['%s'] * len(users))})"
                       + (" FOR UPDATE" if lock else ""), (org, anchor, *users))
        for row in cursor.fetchall() or []:
            cell = _cell(row)
            if cell in desired:
                grouped.setdefault((row["week_monday"], cell), [])

    conflicts, entries, patterns = [], [], []
    statuses = state.get("weeks") or {}
    source_affiliation = {str(row["id"]): (cell[0], row["employer_affiliation"]) for cell, rows in base.items() for row in rows}
    for cell, shifts in sorted(desired.items()):
        user, day = cell
        src = base[cell]
        wanted = []
        for raw in shifts:
            body = _clean(raw)
            _, error = normalize_shift(body)
            if error:
                raise ValueError(error)
            owner, affiliation = source_affiliation.get(str(body.get("id")), (None, None))
            if owner == user and affiliation:
                body["employer_affiliation"] = affiliation
            wanted.append(body)

        covering = active_pattern(state, user, day, anchor)
        later = [row for row in state.get("patterns") or [] if _cell(row) == cell and row["effective_from"] > anchor
                 and (not row.get("effective_until") or row["effective_until"] > row["effective_from"])]
        boundary = min((row["effective_from"] for row in later), default=None) if future else None
        candidates = set(selected)
        if future:
            candidates.update(week for week, key in grouped if key == cell and week >= anchor)
            candidates.update(row["week_monday"] for row in state.get("exceptions") or [] if _cell(row) == cell and in_scope(row["week_monday"]))
            candidates.update(week for stamp, row in statuses.items() if (week := _monday(stamp)) and in_scope(week)
                              and row.get("status") in LOCKED_STATUSES)
            if boundary:
                candidates.add(boundary)
        for week in sorted(candidates):
            rows = row_specs(grouped[week, cell])
            exception = find_exception(state, user, day, week)
            pattern = active_pattern(state, user, day, week)
            content = (pattern or {}).get("shift") or {}
            scope_copy = content.get(COPY_PATTERN) and not content.get("scoped_shift_save")
            status = (statuses.get(str(week)) or {}).get("status")
            recorded = (week, cell) in grouped and bool(grouped[week, cell])
            visible = rows if recorded else cell_shifts(state, user, day, week)
            reasons = []
            update = True
            outside_pattern = bool(future and boundary and week >= boundary)
            if outside_pattern:
                # The later rule stays authoritative; a confirmed concrete edit
                # to a materialized week is an exception, never a rule rewrite.
                reasons.append("later schedule pattern")
                update = bool(rows) and not scope_copy
            elif scope_copy and (future or not rows):
                reasons.append("separate repeating schedule copy")
                update = False

            proposed = wanted if week == anchor else _delta_destination(src, wanted, rows)
            if not reasons and proposed is not None and same_shifts(rows, proposed) and (rows or not visible) and not (future and week == anchor):
                entries.append((week, cell, "identical", rows, rows, bool(exception), visible))
                continue
            if proposed is None or _normalized(proposed) is None:
                reasons.append("cannot match the edited shift unambiguously")
                update = False
            elif week != anchor and _introduces_overlap(rows, proposed):
                reasons.append("would overlap another shift")
                update = False
            if status in LOCKED_STATUSES and (not same_shifts(visible, proposed or []) or (future and week == anchor)):
                reasons.append(status)
            if week != anchor:
                if exception:
                    reasons.append("one-time schedule exception")
                elif rows and not same_shifts(rows, src) and not same_shifts(rows, wanted):
                    reasons.append("different shifts")
                elif not rows and pattern and pattern is not covering:
                    reasons.append("different recurring shifts")
            if reasons:
                conflicts.append({"week": str(week), "kind": ", ".join(reasons), "user_id": user, "day_of_week": day,
                                  "can_update": update, "existing": _describe(visible), "proposed": _describe(proposed if proposed is not None else wanted)})
            entries.append((week, cell, "conflict" if reasons else "ready", rows, proposed, bool(exception) or outside_pattern, visible))
        if future:
            patterns.append((cell, wanted, covering, later))

    conflict_weeks = {row["week"] for row in conflicts}
    preview = {
        "dates": sorted({str(week) for week, _, status, *_ in entries if status == "ready"} - conflict_weeks),
        "identical_weeks": sorted({str(week) for week, _, status, *_ in entries if status == "identical"}),
        "future": future,
        "cells": len(desired),
        "conflicts": sorted(conflicts, key=lambda row: (row["week"], row["user_id"], row["day_of_week"])),
        "conflict_count": len(conflicts),
    }
    preview["token"] = _fingerprint([org, scope, anchor, preview, entries, patterns,
                                     [(str(week), statuses.get(str(week))) for week in sorted({item[0] for item in entries})]])
    return preview, {**command, "entries": entries}


def plan_scoped_resolution(state, command, preview, decisions):
    """Resolve reviewed weeks. Every shift write, rule change and skip marker commits together."""
    from copy import deepcopy

    choices = defaultdict(list)
    if not isinstance(decisions, dict):
        raise ValueError("Choose Update or Skip for each conflicting week.")
    for row in preview["conflicts"]:
        choices[row["week"]].append(row)
    if set(decisions) != set(choices) or any(
        decisions[week] not in ("update", "skip") or (
            decisions[week] == "update" and not all(item["can_update"] for item in rows)
        ) for week, rows in choices.items()
    ):
        raise ValueError("Choose Update or Skip for each conflicting week. Separate rules and ambiguous shifts can only be skipped here.")
    anchor = _monday(command["anchor"])
    future = command["scope"] == "this_and_future"
    draft = deepcopy(state)
    plans, marks, wrote, identical, skipped, reopened = [], [], set(), set(), set(), set()
    pattern_cells = []
    skip_weeks = {week for week, decision in decisions.items() if decision == "skip"}
    anchor_skipped = future and str(anchor) in skip_weeks
    for week, cell, status, rows, proposed, had_exception, visible in sorted(command["entries"]):
        user, day = cell
        stamp = str(week)
        if anchor_skipped or stamp in skip_weeks:
            skipped.add(stamp)
            continue
        if status == "identical":
            identical.add(stamp)
            if future:
                marks.append((week, user, day))
            continue
        shifts = proposed
        same = same_shifts(rows, shifts) and (bool(rows) or not visible)
        # Decide per cell using the persisted source and destination, not row ordering.
        # Anchor adjustments use the normal pattern timeline, cutting history at the anchor.
        if future and week == anchor:
            result = plan_cell_scopes(draft, {**command, "cells": [{"user_id": user, "day_of_week": day, "shifts": shifts}],
                                      "_scoped_materialize_weeks": [week], "include_published": True,
                                      "replace_exceptions": True, "replace_later_patterns": False})
            if not result["ok"]:
                raise ValueError(result.get("error") or "Could not update the repeating pattern.")
            draft = result["state"]
            pattern_cells.append(cell)
        elif not future or had_exception:
            result = plan_cell_scopes(draft, {**command, "scope": "selected_weeks", "selected_weeks": [stamp],
                                      "cells": [{"user_id": user, "day_of_week": day, "shifts": shifts}],
                                      "_scoped_materialize_weeks": [week], "include_published": True,
                                      "replace_exceptions": True, "replace_later_patterns": False})
            if not result["ok"]:
                raise ValueError(result.get("error") or "Could not update the selected week.")
            draft = result["state"]
        if future:
            marks.append((week, user, day))
        if same:
            identical.add(stamp)
        else:
            wrote.add(stamp)
            plans.append({"week_monday": stamp, "user_id": user, "day_of_week": day, "shifts": shifts,
                          "_preserve_matching_shifts": True, "_match_persisted_ids": True})
        previous = (state.get("weeks") or {}).get(stamp) or {}
        if not same and previous.get("status") in LOCKED_STATUSES:
            draft["weeks"][stamp] = {**previous, "status": "draft", "revision": int(previous.get("revision") or 1) + 1}
            reopened.add(stamp)
        elif same and previous.get("status") in LOCKED_STATUSES and stamp not in reopened:
            draft["weeks"][stamp] = previous

    # A week-level Skip also applies to cells with no stored destination row.
    # Otherwise opening that week would lazily materialize the skipped change.
    for stamp in sorted(skip_weeks):
        week = _monday(stamp)
        for user, day in pattern_cells:
            active = active_pattern(draft, user, day, week)
            if active and active["effective_from"] == anchor:
                marks.append((week, user, day))

    summary = {"current_week_saved": str(anchor) in wrote,
               "pattern_saved": bool(pattern_cells), "write_weeks": sorted(wrote),
               "future_weeks_updated": sorted(wrote - {str(anchor)}),
               "identical_weeks": sorted(identical - wrote - skipped),
               "skipped_weeks": sorted(skipped), "republish_required": sorted(reopened)}
    return {"state": draft, "plans": plans, "marks": marks, "pattern_cells": pattern_cells, "summary": summary}


def mark_lazy_shift_patterns(cursor, org, result, command):
    """Use the existing on-demand pattern materializer, with no task payload."""
    if command["scope"] != "this_and_future":
        return
    anchor = _monday(command["anchor"])
    groups = defaultdict(list)
    for shift in load_copy_source(cursor, org, anchor, lock=True, include_tasks=False)["shifts"]:
        groups[_cell(shift)].append({**shift, "employer_affiliation": shift["stored"]["employer_affiliation"]})
    cells = set(result["pattern_cells"])
    for row in result["state"]["patterns"]:
        cell = _cell(row)
        if cell in cells and row["effective_from"] == anchor and groups[cell]:
            content = row.get("shift") or {}
            # Only wrap the active replacement, never an older retired row.
            if row.get("effective_until") is None or row["effective_until"] > anchor:
                row["shift"] = {**content, COPY_PATTERN: True, "scoped_shift_save": True,
                                "shifts": groups[cell], "tasks": []}
