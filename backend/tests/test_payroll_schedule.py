"""Tests for payroll scheduling Phase 1."""

from datetime import date, time
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from backend.payroll_schedule import (
    compute_scheduled_hours,
    DEFAULT_ROLES,
    DEFAULT_SHIFTS,
    DEFAULT_STREAMS,
)


def test_compute_scheduled_hours_standard():
    hrs = compute_scheduled_hours(time(7, 0), time(15, 0), break_minutes=30)
    assert float(hrs) == 7.5


def test_compute_scheduled_hours_overnight():
    hrs = compute_scheduled_hours(time(23, 0), time(7, 0), break_minutes=0)
    assert float(hrs) == 8.0


def test_default_shifts_not_hardcoded_in_logic():
    names = [s[0] for s in DEFAULT_SHIFTS]
    assert "Morning" in names
    assert "Afternoon" in names


def test_default_streams():
    names = [s[0] for s in DEFAULT_STREAMS]
    assert "Rinse" in names
    assert "Drop Off" in names
    assert "Both" in names


def test_default_roles_operator_folder_active():
    active = [r[0] for r in DEFAULT_ROLES if r[1] <= 20]
    assert "Operator" in active
    assert "Folder" in active


def test_worker_profile_gaps_detects_missing_data():
    from backend.payroll_schedule import worker_profile_gaps

    gaps = worker_profile_gaps(
        {"active": True, "worker_category": "w2", "default_hourly_rate": None},
        availability=[],
        role_skills=[],
    )
    assert "Missing hourly rate" in gaps
    assert "No role skill assigned" in gaps
    assert "No availability set" in gaps


def test_worker_profile_gaps_inactive():
    from backend.payroll_schedule import worker_profile_gaps

    gaps = worker_profile_gaps({"active": False, "worker_category": "w2", "default_hourly_rate": 20})
    assert "Worker inactive" in gaps


def test_profile_completeness_score():
    from backend.payroll_schedule import profile_completeness

    worker = {
        "active": True,
        "worker_category": "w2",
        "default_hourly_rate": 20,
        "role_skills": [{"role_id": 1, "work_stream_id": 2, "active": True}],
        "can_work_rinse": True,
        "availability": [{"day_of_week": 0, "unavailable_flag": 0}],
        "preferred_shift_id": 1,
        "performance_preview": {"available": True},
    }
    out = profile_completeness(worker)
    assert out["score"] == 100
    assert out["missing"] == []


def test_scheduling_readiness_ready():
    from backend.payroll_schedule import scheduling_readiness_badge

    worker = {
        "active": True,
        "worker_category": "w2",
        "default_hourly_rate": 20,
        "role_skills": [{"role_id": 1, "work_stream_id": 2, "active": True}],
        "can_work_rinse": True,
        "availability": [{"day_of_week": 0, "unavailable_flag": 0}],
        "preferred_shift_id": 1,
        "geofence_ids": [1],
        "profile_gaps": [],
    }
    badge = scheduling_readiness_badge(worker)
    assert badge["ready"] is True
    assert badge["label"] == "Ready for Scheduling"


def test_nullable_int_coerces_empty_string():
    from backend.payroll_schedule import _nullable_int

    assert _nullable_int("") is None
    assert _nullable_int(None) is None
    assert _nullable_int(5) == 5
    assert _nullable_int("3") == 3


def test_users_list_filter_without_users_active_column():
    from unittest.mock import MagicMock

    from backend.payroll_schedule import _users_list_filter

    c = MagicMock()
    with __import__("unittest.mock", fromlist=["patch"]).patch(
        "backend.payroll_schedule.table_has_column",
        side_effect=lambda _c, table, col: not (table == "users" and col == "active"),
    ):
        assert _users_list_filter(c) == "pp.user_id IS NOT NULL"


@pytest.mark.parametrize("org, user", [(1, 45), (3, 69)])
def test_new_schedule_stamp_uses_work_date_history_and_profile_rate(monkeypatch, org, user):
    from backend.payroll_schedule import apply_profile_to_entry

    entry = {
        "work_date": "2027-01-03", "scheduled_hours": 8, "shift_id": 1, "role_id": 2,
        "work_stream_id": 3, "worker_category_snapshot": "temp",
    }
    prof = {"user_id": user, "default_hourly_rate": Decimal("18.00"), "worker_category": "contractor_1099"}
    conn = MagicMock()
    c = conn.cursor.return_value
    c.fetchone.return_value = None
    history = [
        {"effective_from": date(2026, 12, 1), "effective_to": date(2027, 1, 2),
         "worker_category": "contractor_1099"},
        {"effective_from": date(2027, 1, 3), "effective_to": None, "worker_category": "w2"},
    ]
    monkeypatch.setattr("backend.portal_system_users.is_portal_system_user", lambda *_: False)
    load = MagicMock(return_value=history)
    monkeypatch.setattr("backend.employment_category_history.load_user_employment_assignments", load)
    merged = apply_profile_to_entry(conn, org, entry, prof)
    assert float(merged["hourly_rate_snapshot"]) == 18.0
    assert merged["worker_category_snapshot"] == "w2"
    assert float(merged["estimated_cost"]) == 144.0
    load.assert_called_once_with(conn, user)
    assert prof["worker_category"] == "contractor_1099"


@pytest.mark.parametrize("org", [1, 3])
def test_saving_existing_schedule_does_not_rewrite_category_snapshot(monkeypatch, org):
    from backend.payroll_schedule import update_schedule_entry

    conn = MagicMock()
    cursor = conn.cursor.return_value
    original = {"id": 91, "worker_profile_id": 14, "worker_category_snapshot": "contractor_1099",
                "start_time": "08:00", "end_time": "16:00", "work_date": "2026-10-10"}
    cursor.fetchone.side_effect = [
        original, {"user_id": 36, "default_hourly_rate": Decimal("18.00")}, original,
    ]
    monkeypatch.setattr("backend.payroll_schedule._enrich_entry", lambda _, __, row: row)
    resolve = MagicMock(return_value="w2")
    monkeypatch.setattr("backend.payroll_schedule.worker_category_for_user", resolve)
    result = update_schedule_entry(conn, org, 91, {"notes": "Review", "worker_category_snapshot": "w2"})
    assert result["worker_category_snapshot"] == "contractor_1099"
    resolve.assert_not_called()
    updates = [args[0] for args, _ in cursor.execute.call_args_list if args[0].startswith("UPDATE")]
    assert len(updates) == 1 and "worker_category_snapshot" not in updates[0]
