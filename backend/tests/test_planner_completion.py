"""Planner completion rules that do not need a database."""

from datetime import date

import pytest

from backend.payroll_schedule import _employment_as_of
from backend.planned_weekly_schedule_responsibilities import (
    _GROUP_COLUMNS,
    allocated_minutes_for_storage,
    stored_allocated_minutes,
    validate_assignment_timing,
)
from backend.task_recurrence import normalize_recurrence, occurrence_in_display_week


def test_missing_minutes_stay_missing():
    assert stored_allocated_minutes(None) is None
    assert stored_allocated_minutes("") is None
    assert stored_allocated_minutes(0) is None
    assert stored_allocated_minutes("20") == 20


def test_timed_tasks_do_not_store_a_second_duration():
    assert allocated_minutes_for_storage({
        "timing_mode": "specific_time",
        "start_time": "10:00",
        "end_time": "10:30",
        "estimated_minutes": 20,
    }) is None


def test_duration_only_minutes_are_kept_and_anytime_without_minutes_is_empty():
    assert allocated_minutes_for_storage({"timing_mode": "anytime", "estimated_minutes": 20}) == 20
    assert allocated_minutes_for_storage({"timing_mode": "anytime"}) is None
    with pytest.raises(ValueError):
        allocated_minutes_for_storage({"timing_mode": "anytime", "estimated_minutes": "soon"})


def test_timed_task_requires_both_clocks():
    with pytest.raises(ValueError):
        validate_assignment_timing({"timing_mode": "specific_time", "start_time": "10:00"})


def test_manual_definitions_are_not_turned_into_recurrence():
    rule = normalize_recurrence(None)
    assert rule["mode"] == "manual"
    assert rule["allocated_minutes"] is None
    assert rule["weekdays"] == []


def test_page_load_does_not_own_the_minutes_column():
    assert all(name != "estimated_minutes" for name, _ddl in _GROUP_COLUMNS)


def test_clearing_a_termination_does_not_reactivate_or_pick_a_date():
    as_of, deactivate = _employment_as_of(
        active=1,
        active_provided=True,
        termination_date=None,
        termination_provided=True,
    )
    assert as_of is None
    assert deactivate is False


def test_display_week_keeps_its_sunday_and_drops_the_previous_one():
    monday = date(2026, 12, 7)
    previous_sunday = {"week_start": "2026-12-06", "day_of_week": 0}
    this_sunday = {"week_start": "2026-12-13", "day_of_week": 0}
    monday_row = {"week_start": "2026-12-06", "day_of_week": 1}
    assert occurrence_in_display_week(previous_sunday, monday) is False
    assert occurrence_in_display_week(this_sunday, monday) is True
    assert occurrence_in_display_week(monday_row, monday) is True
