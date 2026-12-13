from datetime import date, timedelta

import pytest

from backend import planner_shift_save_scope as guarded
from backend.operations_planner_v2 import cell_shifts, empty_state, plan_cell_scopes
from backend.weekly_schedule_week import storage_week_for_dow


ANCHOR = date(2027, 1, 4)
LATER = ANCHOR + timedelta(weeks=20)


def stored(user, week, start="05:00:00", identifier=10):
    return {
        "id": identifier, "week_start": storage_week_for_dow(week, 1), "user_id": user, "day_of_week": 1,
        "role": "fold", "start_time": start, "end_time": "12:00:00", "break_minutes": 0,
        "break_slots": None, "role_assignments": None, "employer_affiliation": None,
    }


def request(user, scope, weeks=None):
    shift = {
        "id": 10, "role": "fold,wash", "start_time": "05:00", "flexible_end": True,
        "role_assignments": [
            {"role": "fold", "start_time": "05:00", "end_time": "06:00"},
            {"role": "wash", "start_time": "06:00", "flexible_end": True},
        ],
        "break_slots": [{"start_time": "07:00", "end_time": "07:20"}, {"minutes": 10}],
        "tasks": [{"role": "floor_cleaning"}],
    }
    return {"scope": scope, "today": ANCHOR, "anchor": ANCHOR.isoformat(), "selected_weeks": weeks,
            "cells": [{"user_id": user, "day_of_week": 1, "shifts": [shift]}]}


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 307)])
def test_guarded_recurrence_conflicts_check_all_future_weeks_and_do_not_touch_tasks(monkeypatch, org, user):
    rows = [stored(user, ANCHOR), stored(user, LATER, start="06:45:00", identifier=11)]

    def read(_cursor, organization, _table, _columns, sql, dates, *, user_ids, lock):
        assert organization == org and user_ids == [user] and sql == "week_start >= %s" and lock
        return rows

    monkeypatch.setattr(guarded, "_read_rows", read)
    state = empty_state()
    state["weeks"][LATER.isoformat()] = {"status": "published"}
    cmd = request(user, "this_and_future")
    preview, _ = guarded.prepare_scoped_shift_save(None, org, state, cmd, lock=True)
    assert {row["kind"] for row in preview["conflicts"]} == {"different shifts", "published"}
    assert {row["week"] for row in preview["conflicts"]} == {LATER.isoformat()}
    # A matching persisted copy of the source can be updated; unopened weeks
    # only get the pattern and are not materialized by this write.
    state["weeks"].clear()
    rows[1] = stored(user, LATER, identifier=11)
    compatible, planned = guarded.prepare_scoped_shift_save(None, org, state, cmd, lock=True)
    assert compatible["token"] != preview["token"]
    assert compatible["conflicts"] == []
    assert compatible["dates"] == [ANCHOR.isoformat(), LATER.isoformat()]
    result = plan_cell_scopes(state, planned)
    assert result["ok"] and len(result["cell_plans"]) == 2
    [future] = cell_shifts(result["state"], user, 1, LATER + timedelta(weeks=1))
    assert future["end_time"] is None and future["role_assignments"][-1]["flexible_end"]
    assert future["break_slots"] == [{"start_time": "07:00", "end_time": "07:20", "timed": True}, {"minutes": 10}]
    assert future["tasks"] is None


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 307)])
def test_selected_shift_scopes_write_only_selected_weeks_and_reject_history(monkeypatch, org, user):
    next_week = ANCHOR + timedelta(weeks=1)
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [stored(user, ANCHOR)])
    selected = [str(next_week), str(LATER), str(next_week)]
    preview, planned = guarded.prepare_scoped_shift_save(None, org, empty_state(), request(user, "selected_weeks", selected))
    assert preview["dates"] == [str(next_week), str(LATER)]
    result = plan_cell_scopes(empty_state(), planned)
    assert result["ok"]
    assert {row["week_monday"] for row in result["cell_plans"]} == {str(next_week), str(LATER)}
    assert not result["state"]["patterns"]
    with pytest.raises(ValueError, match="Monday"):
        guarded.prepare_scoped_shift_save(None, org, empty_state(), request(user, "selected_weeks", [str(ANCHOR - timedelta(weeks=1))]))
