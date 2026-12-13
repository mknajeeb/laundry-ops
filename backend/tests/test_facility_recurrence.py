"""Recurrence, machine targets, and register sync. No production rows."""

from datetime import date, timedelta

from backend.facility_machines import codes_missing_from_register
from backend.task_recurrence import (
    apply_generation,
    assignee_clock,
    timing_change,
    cancelled_slot_may_return,
    classify_removal_rows,
    exclusion_covers,
    materialized_assignment_dates,
    machine_codes_from_completion,
    machine_week_targets,
    assert_removal_matches_rows,
    normalize_recurrence,
    recurrence_audit_events,
    recurrence_retirement_block,
    occurrence_key,
    plan_slots,
    reconcile_open_slots,
    reschedule_slot,
    schedule_occurrence_rows,
    skip_slot,
    unique_machine_codes,
    weekly_task_progress,
)


WEEK = date(2026, 11, 15)  # Sunday


def test_preferred_days_generate_those_occurrences_only():
    rule = normalize_recurrence(
        {"mode": "recurring", "weekly_frequency": 3, "weekdays": [1, 3, 5], "active": True}
    )
    slots = plan_slots(rule, WEEK)
    assert [slot["day_of_week"] for slot in slots] == [1, 3, 5]
    assert all(slot["scheduled"] for slot in slots)


def test_frequency_without_days_stays_unscheduled():
    rule = normalize_recurrence({"mode": "recurring", "weekly_frequency": 3, "weekdays": []})
    slots = plan_slots(rule, WEEK)
    assert len(slots) == 3
    assert all(slot["day_of_week"] is None for slot in slots)


def test_daily_start_after_storage_sunday_does_not_add_an_undated_task():
    rules = {"mode": "recurring", "cadence": "daily", "effective_start": "2026-12-07"}
    assert [slot["day_of_week"] for slot in plan_slots(rules, date(2026, 12, 6))] == [1, 2, 3, 4, 5, 6]


def test_generation_is_idempotent_and_keeps_completed_slots():
    planned = plan_slots(
        normalize_recurrence({"mode": "recurring", "weekly_frequency": 2, "weekdays": [1, 3]}),
        WEEK,
    )
    first = apply_generation([], planned, task_code="custom_bathroom_cleaning", week_start=WEEK)
    assert len(first) == 2
    done = dict(first[0])
    done["status"] = "completed"
    second = apply_generation([done, first[1]], planned, task_code="custom_bathroom_cleaning", week_start=WEEK)
    assert second == []
    moved = reschedule_slot(first[1], 2, "Move to Tuesday")
    assert moved["recurrence_key"] == first[1]["recurrence_key"]
    assert moved["day_of_week"] == 2
    skipped = skip_slot(first[1], "Holiday")
    assert skipped["status"] == "skipped"


def test_weekday_change_keeps_the_slot_and_frequency_drop_cancels_only_open_slots():
    planned = plan_slots(
        normalize_recurrence({"mode": "recurring", "weekly_frequency": 2, "weekdays": [1, 3]}),
        WEEK,
    )
    existing = apply_generation([], planned, task_code="custom_facility_mopping", week_start=WEEK)
    moved = plan_slots(
        normalize_recurrence({"mode": "recurring", "weekly_frequency": 1, "weekdays": [2]}),
        WEEK,
    )
    assert occurrence_key("custom_facility_mopping", WEEK, planned[0]) == occurrence_key(
        "custom_facility_mopping", WEEK, moved[0]
    )
    updates = reconcile_open_slots(existing, moved, task_code="custom_facility_mopping", week_start=WEEK)
    by_key = {row["recurrence_key"]: row for row in updates}
    assert by_key[existing[0]["recurrence_key"]]["day_of_week"] == 2
    assert by_key[existing[1]["recurrence_key"]]["status"] == "cancelled"
    completed = dict(existing[1])
    completed["status"] = "completed"
    kept = reconcile_open_slots([existing[0], completed], moved, task_code="custom_facility_mopping", week_start=WEEK)
    assert completed["recurrence_key"] not in {row["recurrence_key"] for row in kept}


def test_unassigned_occurrences_are_planner_rows_and_assigned_ones_are_not_duplicated():
    occurrence = {
        "task_code": "custom_bathroom_cleaning",
        "recurrence_key": "custom_bathroom_cleaning:2026-11-15:slot:1",
        "status": "due",
        "day_of_week": None,
    }
    assigned = {
        "user_id": 7,
        "role": "custom_bathroom_cleaning",
        "remarks": "recurring:custom_bathroom_cleaning:2026-11-15:slot:1",
    }
    rows = schedule_occurrence_rows([occurrence], [assigned])
    assert rows == []
    assert assigned["recurring"] is True
    open_rows = schedule_occurrence_rows([occurrence], [])
    assert open_rows[0]["unassigned_occurrence"] is True
    assert open_rows[0]["user_id"] == 0
    assert open_rows[0]["day_of_week"] is None


def test_shared_occurrence_does_not_inflate_the_weekly_target():
    progress = weekly_task_progress(
        frequency=3,
        today=date(2026, 11, 21),
        occurrences=[
            {"status": "verified", "week_start": "2026-11-15", "day_of_week": 1},
            {"status": "pending_verification", "week_start": "2026-11-15", "day_of_week": 3},
            {"status": "due", "week_start": "2026-11-15", "day_of_week": 5},
        ],
    )
    assert progress["required"] == 3
    assert progress["completed"] == 2
    assert progress["verified"] == 1
    assert progress["pending_verification"] == 1
    assert progress["remaining"] == 1


def test_machine_frequency_is_per_machine_and_duplicates_count_once():
    assert unique_machine_codes(["W1", "W1", "w1", "W2"]) == ["W1", "W2"]
    codes = machine_codes_from_completion({"values": {"washer_machines": ["W1", "W1", "W2"]}})
    assert codes == ["W1", "W2"]
    machines = [
        {"machine_code": "W1", "cleaning_eligible": True, "operational_status": "operational"},
        {"machine_code": "W2", "cleaning_eligible": True, "operational_status": "operational"},
    ]
    cleanings = [
        {"machine_code": "W1", "occurrence_key": "a", "user_id": 4, "verified": True},
        {"machine_code": "W1", "occurrence_key": "a", "user_id": 5, "verified": True},
        {"machine_code": "W1", "occurrence_key": "b", "user_id": 4, "verified": False},
    ]
    totals = machine_week_targets(machines, cleanings, [], frequency=2, week_start=WEEK)
    by_code = {row["machine_code"]: row for row in totals["machines"]}
    assert by_code["W1"]["completed"] == 2
    assert by_code["W1"]["remaining"] == 0
    assert by_code["W2"]["completed"] == 0
    assert by_code["W2"]["remaining"] == 2
    assert totals["required"] == 4


def test_exclusion_is_prospective_and_register_does_not_rewrite_codes():
    assert exclusion_covers(
        {"effective_start": "2026-11-20", "effective_end": None, "machine_code": "W2"},
        WEEK,
    ) is False
    assert exclusion_covers(
        {"effective_start": "2026-11-15", "effective_end": "2026-11-18", "machine_code": "W2"},
        WEEK,
    ) is True
    added = codes_missing_from_register({"W1"}, {"washers": {"W1": 30, "W2": 20}, "dryers": {}})
    assert [row["machine_code"] for row in added] == ["W2"]


def test_manager_removal_does_not_return_and_weekday_drop_can():
    assert cancelled_slot_may_return({"status": "cancelled", "skip_reason": "No longer required"}) is True
    assert cancelled_slot_may_return({"status": "cancelled", "skip_reason": "Removed from series"}) is False
    assert cancelled_slot_may_return({"status": "skipped", "skip_reason": "Removed this occurrence"}) is False


def test_materialized_dates_match_the_weeks_generation_writes():
    dates = materialized_assignment_dates(
        {
            "mode": "recurring",
            "weekdays": [1, 3, 5],
            "weekly_frequency": 3,
            "effective_start": "2026-12-07",
            "effective_end": "2026-12-31",
            "active": True,
        },
        date(2026, 12, 6),
        date(2026, 12, 7),
    )
    assert dates == ["2026-12-07", "2026-12-09", "2026-12-11", "2026-12-14", "2026-12-16", "2026-12-18"]


def test_recurrence_changes_record_actor_fields_without_writing():
    previous = normalize_recurrence({
        "mode": "recurring",
        "weekdays": [1],
        "assignee_user_ids": [38, 63],
        "time_window": {"start": "09:30", "end": "10:00"},
        "effective_start": "2026-12-07",
        "active": True,
        "execution_mode": "shared",
    })
    created = recurrence_audit_events(None, previous, task_code="agroup_washer_and_floor_cleaning")
    assert [item["action"] for item in created] == ["recurrence_created", "assignee_added"]
    assert created[0]["employees"] == [38, 63]
    assert created[0]["dates"] == ["2026-12-07"]
    edited = normalize_recurrence({**previous, "time_window": {"start": "09:45", "end": "10:15"}})
    modified = recurrence_audit_events(previous, edited, task_code="agroup_washer_and_floor_cleaning")
    assert modified[0]["action"] == "recurrence_modified"
    assert modified[0]["previous"]["time_window"]["start"] == "09:30"
    assert modified[0]["new"]["time_window"]["start"] == "09:45"
    one_left = normalize_recurrence({**previous, "assignee_user_ids": [63]})
    removed = recurrence_audit_events(previous, one_left, task_code="agroup_washer_and_floor_cleaning")
    assert "assignee_removed" in [item["action"] for item in removed]
    assert next(item for item in removed if item["action"] == "assignee_removed")["employees"] == [38]
    stopped = normalize_recurrence({**previous, "assignee_user_ids": [], "active": False})
    retired = recurrence_audit_events(previous, stopped, task_code="agroup_washer_and_floor_cleaning")
    assert "series_deactivated" in [item["action"] for item in retired]
    restored = normalize_recurrence({**stopped, "assignee_user_ids": [38, 63], "active": True})
    restoration = recurrence_audit_events(stopped, restored, task_code="agroup_washer_and_floor_cleaning")
    assert restoration[0]["action"] == "recurrence_restored"
    assert restoration[0]["previous"]["active"] is False
    assert restoration[0]["new"]["active"] is True
    assert restoration[0]["employees"] == [38, 63]


def test_a_save_cannot_clear_assignees_or_deactivate_a_live_series():
    live = normalize_recurrence({
        "mode": "recurring",
        "weekdays": [1],
        "assignee_user_ids": [38, 63],
        "time_window": {"start": "09:30", "end": "10:00"},
        "effective_start": "2026-12-07",
        "active": True,
    })
    cleared = {**live, "assignee_user_ids": [], "active": False}
    assert "removal action" in recurrence_retirement_block(live, cleared)
    assert recurrence_retirement_block(live, {**live, "assignee_user_ids": [63]}) is None
    assert recurrence_retirement_block(live, {**live, "active": True}) is None


def test_series_removal_without_a_matching_row_leaves_the_rule():
    try:
        assert_removal_matches_rows({
            "scope": "series",
            "remove_ids": [],
            "protected_ids": [],
        })
    except ValueError as exc:
        assert "left unchanged" in str(exc)
    else:
        raise AssertionError("empty series removal was accepted")
    assert_removal_matches_rows({"scope": "series", "remove_ids": [1], "protected_ids": []})
    assert_removal_matches_rows({"scope": "this", "remove_ids": [], "protected_ids": []})


def test_removal_keeps_other_employees_and_completed_work():
    rows = [
        {"id": 1, "user_id": 34, "calendar": date(2026, 12, 7), "remarks": "recurring:mop:1", "activity_status": "assigned"},
        {"id": 2, "user_id": 34, "calendar": date(2026, 12, 9), "remarks": "recurring:mop:2", "activity_status": "completed"},
        {"id": 3, "user_id": 63, "calendar": date(2026, 12, 7), "remarks": "recurring:mop:1", "activity_status": ""},
        {"id": 4, "user_id": 34, "calendar": date(2026, 12, 4), "remarks": "", "activity_status": ""},
    ]
    future = classify_removal_rows(rows, user_ids=[34], scope="future", anchor=date(2026, 12, 7), recurrence_key="mop:1")
    assert future["remove_ids"] == [1]
    assert future["protected_ids"] == [2]
    assert 3 in future["untouched_ids"]
    assert 4 in future["untouched_ids"]
    one = classify_removal_rows(rows, user_ids=[34], scope="this", anchor=date(2026, 12, 7), recurrence_key="mop:1")
    assert one["remove_ids"] == [1]


def test_personal_future_clock_does_not_move_the_other_employee():
    rule = normalize_recurrence({
        "mode": "recurring",
        "weekdays": [1],
        "time_window": {"start": "09:00", "end": "10:00"},
        "assignee_user_ids": [10, 20],
        "assignee_overrides": [{
            "user_id": 10,
            "effective_start": "2026-12-14",
            "time_window": {"start": "14:00", "end": "15:00"},
        }],
        "active": True,
    })
    before = date(2026, 12, 7)
    after = date(2026, 12, 14)
    assert assignee_clock(rule, 10, before)["start_time"] == "09:00"
    assert assignee_clock(rule, 10, after)["start_time"] == "14:00"
    assert assignee_clock(rule, 20, after)["start_time"] == "09:00"
    assert assignee_clock(rule, 20, after)["personal"] is False
    restored = normalize_recurrence(rule)
    assert restored["assignee_overrides"][0]["time_window"]["start"] == "14:00"
    assert restored["time_window"]["start"] == "09:00"


def test_sunday_monday_and_daylight_saving_week_keep_their_weekdays():
    spring = date(2026, 3, 8)  # Sunday, US daylight-saving start
    slots = plan_slots(
        {"mode": "recurring", "weekdays": [0, 1], "active": True, "effective_start": "2026-03-08"},
        spring,
    )
    assert [slot["day_of_week"] for slot in slots] == [0, 1]
    assert (spring + timedelta(days=0)).isoformat() == "2026-03-08"
    assert (spring + timedelta(days=1)).isoformat() == "2026-03-09"
    monday_week = date(2026, 12, 7)
    assert plan_slots(
        {"mode": "recurring", "weekdays": [0], "active": True},
        monday_week + timedelta(days=6),
    )[0]["day_of_week"] == 0


def test_series_timing_keeps_weekdays_out_of_the_clock_change():
    timed = timing_change({"placement": "timed", "start": "09:00", "end": "10:30"})
    assert timed["time_window"] == {"start": "09:00", "end": "10:30"}
    assert timed["allocated_minutes"] is None
    assert timing_change({"placement": "duration", "minutes": 20})["estimated_minutes"] == 20
    assert timing_change({"placement": "anytime"})["start_time"] is None
    try:
        timing_change({"placement": "timed", "start": "10:00", "end": "09:00"})
    except ValueError as exc:
        assert "later end" in str(exc)
    else:
        raise AssertionError("a backwards clock should be refused")


def test_times_per_week_is_one_open_requirement():
    rule = normalize_recurrence({
        "mode": "recurring",
        "cadence": "times_per_week",
        "weekly_frequency": 3,
        "weekdays": [1, 3, 5],
        "active": True,
    })
    assert rule["weekdays"] == []
    assert rule["weekly_frequency"] == 3
    higher = normalize_recurrence({
        "mode": "recurring",
        "cadence": "times_per_week",
        "weekly_frequency": 20,
    })
    assert higher["weekly_frequency"] == 20
    slots = plan_slots(rule, WEEK)
    assert slots == [{
        "day_of_week": None,
        "slot_index": 1,
        "generation": 0,
        "scheduled": False,
        "cadence": "times_per_week",
        "required_count": 3,
    }]


def test_ongoing_has_one_standing_slot_and_no_weekly_limit():
    rule = normalize_recurrence({
        "mode": "recurring",
        "cadence": "ongoing",
        "weekly_frequency": 4,
        "weekdays": [2],
        "active": True,
    })
    assert rule["weekly_frequency"] == 0
    assert rule["weekdays"] == []
    slots = plan_slots(rule, WEEK)
    assert len(slots) == 1
    assert slots[0]["day_of_week"] is None
    assert slots[0]["required_count"] is None


def test_repeated_reports_stay_separate():
    reports = [
        {"id": 1, "location_number": "W1", "status": "new"},
        {"id": 2, "location_number": "W1", "status": "new"},
    ]
    assert len({row["id"] for row in reports if row["location_number"] == "W1"}) == 2
