from datetime import date, timedelta

import pytest

from backend import planner_shift_save_scope as guarded
from backend.operations_planner_v2 import active_pattern, cell_shifts, empty_state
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
    assert {reason for row in preview["conflicts"] for reason in row["kind"].split(", ")} == {"different shifts", "published"}
    assert {row["week"] for row in preview["conflicts"]} == {LATER.isoformat()}
    [conflict] = preview["conflicts"]
    assert conflict["can_update"] and conflict["existing"][0]["start_time"] == "06:45"
    assert conflict["proposed"][0]["start_time"] == "05:00"
    _, plan = guarded.prepare_scoped_shift_save(None, org, state, cmd, lock=True)
    with pytest.raises(ValueError, match="Update or Skip"):
        guarded.plan_scoped_resolution(state, plan, preview, {})
    skipped = guarded.plan_scoped_resolution(state, plan, preview, {str(LATER): "skip"})
    assert skipped["summary"]["pattern_saved"] and skipped["summary"]["skipped_weeks"] == [str(LATER)]
    assert skipped["state"]["weeks"][str(LATER)]["status"] == "published"
    updated = guarded.plan_scoped_resolution(state, plan, preview, {str(LATER): "update"})
    assert updated["summary"]["republish_required"] == [str(LATER)]
    assert updated["plans"][-1]["shifts"][0]["id"] == 11
    # A matching persisted copy of the source can be updated; unopened weeks
    # only get the pattern and are not materialized by this write.
    state["weeks"].clear()
    rows[1] = stored(user, LATER, identifier=11)
    compatible, planned = guarded.prepare_scoped_shift_save(None, org, state, cmd, lock=True)
    assert compatible["token"] != preview["token"]
    assert compatible["conflicts"] == []
    assert compatible["dates"] == [ANCHOR.isoformat(), LATER.isoformat()]
    result = guarded.plan_scoped_resolution(state, planned, compatible, {})
    assert len(result["plans"]) == 2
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
    result = guarded.plan_scoped_resolution(empty_state(), planned, preview, {})
    assert {row["week_monday"] for row in result["plans"]} == {str(next_week), str(LATER)}
    assert not result["state"]["patterns"]
    with pytest.raises(ValueError, match="Monday"):
        guarded.prepare_scoped_shift_save(None, org, empty_state(), request(user, "selected_weeks", [str(ANCHOR - timedelta(weeks=1))]))


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 307)])
def test_existing_repeating_shift_updates_its_own_rule_including_a_consumed_empty_week(monkeypatch, org, user):
    source = {**stored(user, ANCHOR), "end_time": "05:00:00", "break_slots": '[{"flexible_end":true}]',
              "employer_affiliation": "washpro" if org == 1 else "veewash"}
    desired = {"id": 10, "role": "wash", "start_time": "05:00", "flexible_end": True}
    identical = {**source, "id": 11, "role": "wash", "week_start": storage_week_for_dow(LATER, 1)}
    next_week = ANCHOR + timedelta(weeks=1)

    class Cursor:
        def execute(self, *_):
            pass

        def fetchall(self):
            return [{"week_monday": next_week, "user_id": user, "day_of_week": 1}]

    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [source, identical])
    state = empty_state()
    state["patterns"] = [{"id": 4, "user_id": user, "day_of_week": 1,
                          "effective_from": ANCHOR - timedelta(weeks=1), "effective_until": None,
                          "shift": {"schedule_copy": True, "scoped_shift_save": True,
                                    "shifts": guarded.row_specs([source]), "tasks": []}}]
    state["next_pattern_id"] = 5
    cmd = request(user, "this_and_future")
    cmd["cells"][0]["shifts"] = [desired]
    preview, prepared = guarded.prepare_scoped_shift_save(Cursor(), org, state, cmd)
    assert preview["conflicts"] == []
    assert preview["identical_weeks"] == [str(LATER)]
    result = guarded.plan_scoped_resolution(state, prepared, preview, {})
    assert result["summary"]["current_week_saved"]
    assert result["summary"]["pattern_saved"]
    assert result["summary"]["future_weeks_updated"] == [str(next_week)]
    assert result["summary"]["identical_weeks"] == [str(LATER)]
    assert active_pattern(result["state"], user, 1, ANCHOR - timedelta(weeks=1))["id"] == 4
    assert cell_shifts(result["state"], user, 1, ANCHOR)[0]["role"] == "wash"
    assert (ANCHOR, user, 1) in result["marks"]


def test_explicit_update_preserves_unedited_breaks_and_other_shifts(monkeypatch):
    base = stored(7, ANCHOR)
    target = {**stored(7, LATER, identifier=21), "break_minutes": 12, "break_slots": '[{"minutes":12}]'}
    extra = {**stored(7, LATER, start="15:00:00", identifier=22), "end_time": "18:00:00"}
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [base, target, extra])
    cmd = request(7, "selected_weeks", [str(LATER)])
    cmd["cells"][0]["shifts"] = [{"id": 10, "role": "wash", "start_time": "05:00", "end_time": "12:00"}]
    preview, prepared = guarded.prepare_scoped_shift_save(None, 1, empty_state(), cmd)
    [change] = preview["conflicts"]
    assert change["can_update"]
    result = guarded.plan_scoped_resolution(empty_state(), prepared, preview, {str(LATER): "update"})
    [plan] = result["plans"]
    updated, unchanged = plan["shifts"]
    assert updated["id"] == 21 and updated["role"] == "wash" and updated["break_slots"] == [{"minutes": 12}]
    assert unchanged == guarded.row_specs([extra])[0]


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 307)])
@pytest.mark.parametrize("scope", ["selected_weeks", "this_and_future"])
def test_skip_preserves_the_entire_conflicting_week(monkeypatch, org, user, scope):
    other = user + 1
    empty_destination = user + 2
    ready = ANCHOR + timedelta(weeks=1)
    rows = [
        stored(user, ANCHOR), stored(other, ANCHOR, identifier=20), stored(empty_destination, ANCHOR, identifier=30),
        stored(user, LATER, start="06:45:00", identifier=11),
        stored(other, LATER, identifier=21),
    ]
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: rows)
    state = empty_state()
    cmd = request(user, scope, [str(ready), str(LATER)])
    cmd["cells"].extend(request(other, scope)["cells"])
    cmd["cells"][1]["shifts"][0]["id"] = 20
    cmd["cells"].extend(request(empty_destination, scope)["cells"])
    cmd["cells"][2]["shifts"][0]["id"] = 30
    preview, prepared = guarded.prepare_scoped_shift_save(None, org, state, cmd)
    assert [(row["week"], row["user_id"]) for row in preview["conflicts"]] == [(str(LATER), user)]
    skipped = guarded.plan_scoped_resolution(state, prepared, preview, {str(LATER): "skip"})
    assert skipped["summary"]["skipped_weeks"] == [str(LATER)]
    assert str(LATER) not in skipped["summary"]["write_weeks"]
    assert not any(plan["week_monday"] == str(LATER) for plan in skipped["plans"])
    assert str(LATER) not in preview["dates"]
    if scope == "this_and_future":
        assert skipped["summary"]["pattern_saved"]
        assert (LATER, other, 1) in skipped["marks"]
        assert (LATER, empty_destination, 1) in skipped["marks"]
    else:
        assert skipped["summary"]["write_weeks"] == [str(ready)]
    updated = guarded.plan_scoped_resolution(state, prepared, preview, {str(LATER): "update"})
    expected_update = {user, other, empty_destination} if scope == "selected_weeks" else {user, other}
    assert {plan["user_id"] for plan in updated["plans"] if plan["week_monday"] == str(LATER)} == expected_update
    assert not updated["summary"]["skipped_weeks"]


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 307)])
def test_selected_delete_suppresses_an_unopened_recurring_occurrence(monkeypatch, org, user):
    source = stored(user, ANCHOR)
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [source])
    state = empty_state()
    state["patterns"] = [{"id": 4, "user_id": user, "day_of_week": 1,
                          "effective_from": ANCHOR, "effective_until": None,
                          "shift": {"schedule_copy": True, "scoped_shift_save": True,
                                    "shifts": guarded.row_specs([source]), "tasks": []}}]
    state["next_pattern_id"] = 5
    cmd = request(user, "selected_weeks", [str(LATER)])
    cmd["cells"][0]["shifts"] = []
    preview, prepared = guarded.prepare_scoped_shift_save(None, org, state, cmd)
    assert preview["dates"] == [str(LATER)]
    result = guarded.plan_scoped_resolution(state, prepared, preview, {})
    assert result["summary"]["write_weeks"] == [str(LATER)]
    assert not cell_shifts(result["state"], user, 1, LATER)
    assert cell_shifts(result["state"], user, 1, LATER + timedelta(weeks=1))


def test_later_independent_pattern_can_only_be_overridden_for_concrete_week(monkeypatch):
    source = stored(7, ANCHOR)
    target = stored(7, LATER, start="06:45:00", identifier=21)
    start = LATER - timedelta(weeks=1)
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [source, target])
    state = empty_state()
    state["patterns"] = [{"id": 4, "user_id": 7, "day_of_week": 1,
                          "effective_from": start, "effective_until": None,
                          "shift": guarded.row_specs([target])[0]}]
    state["next_pattern_id"] = 5
    cmd = request(7, "this_and_future")
    preview, prepared = guarded.prepare_scoped_shift_save(None, 1, state, cmd)
    assert [(row["week"], row["can_update"]) for row in preview["conflicts"]] == [(str(start), False), (str(LATER), True)]
    result = guarded.plan_scoped_resolution(state, prepared, preview, {str(start): "skip", str(LATER): "update"})
    assert result["summary"]["future_weeks_updated"] == [str(LATER)]
    assert active_pattern(result["state"], 7, 1, LATER)["id"] == 4
    assert cell_shifts(result["state"], 7, 1, LATER)[0]["role"] == "fold,wash"
    assert cell_shifts(result["state"], 7, 1, LATER + timedelta(weeks=1))[0]["start_time"] == "06:45"


@pytest.mark.parametrize(("org", "user", "flexible"), [(1, 7, True), (3, 307, False)])
def test_legacy_implicit_role_matches_explicit_full_shift_role(monkeypatch, org, user, flexible):
    source = stored(user, ANCHOR)
    if flexible:
        source.update(end_time="05:00:00", break_slots='[{"flexible_end":true}]')
    identical = {**source, "id": 21, "role": "wash", "week_start": storage_week_for_dow(LATER, 1)}
    monkeypatch.setattr(guarded, "_read_rows", lambda *_args, **_kwargs: [source, identical])
    cmd = request(user, "this_and_future")
    role = {"role": "wash", "start_time": "05:00", "end_time": None if flexible else "12:00", "flexible_end": flexible}
    cmd["cells"][0]["shifts"] = [{"id": 10, **role, "role_assignments": [role]}]
    preview, prepared = guarded.prepare_scoped_shift_save(None, org, empty_state(), cmd)
    assert preview["conflicts"] == []
    assert preview["identical_weeks"] == [str(LATER)]
    result = guarded.plan_scoped_resolution(empty_state(), prepared, preview, {})
    assert result["summary"]["future_weeks_updated"] == []
    assert result["summary"]["current_week_saved"]
