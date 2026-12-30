from datetime import date

import pytest

from backend.supervisor_portal.adjustments import reported_employee_day, validate_adjustment
from backend.supervisor_portal.employee_detail import employee_detail
from backend.supervisor_portal.period import aggregate_period
from backend.supervisor_portal.permissions import strip_rinse_summary
from backend.supervisor_portal.service import assemble_supervisor_day


DAY = date(2026, 12, 13)


def _day():
    return {
        "employees": [
            {
                "employee": "Ada",
                "user_id": 7,
                "lbs_per_hour": 40,
                "sessions": [
                    {
                        "session_id": "S1",
                        "start_time": "2026-12-13 08:00:00",
                        "end_time": "2026-12-13 12:00:00",
                        "publication_status": "UNAPPROVED",
                        "orders_completed": 1,
                        "performance_hours": 4,
                        "total_pre_lbs": 40,
                        "lbs_per_hour": 10,
                        "orders": [{"bag_id": "BAG1", "pre_lbs": 40, "completion_at": "2026-12-13 09:15:00"}],
                    }
                ],
            },
            {
                "employee": "Bea",
                "user_id": 8,
                "missing_session": True,
                "review_orders_completed": 1,
                "review_total_pre_lbs": 12.5,
                "sessions": [],
            },
        ],
        "outside_folder_session_orders": [
            {
                "bag_id": "BAG2",
                "employee": "Bea",
                "pre_lbs": 12.5,
                "completion_at": "2026-12-13 14:39:00",
                "order_instance_id": 99,
            }
        ],
        "needs_attribution_orders": [],
    }


def test_internal_day_rate_does_not_change_reported_speed():
    employee = {"employee": "Ada", "user_id": 7, "lbs_per_hour": 40}
    sessions = [{"session_id": "S1", "reported_lbs": 80, "eligible_hours": 2, "excluded": False}]
    day = reported_employee_day(
        employee,
        sessions,
        [{"kind": "internal_day_rate", "employee_user_id": 7, "manual_rate": 12, "reversed_at": None}],
    )
    assert day["reported_rate"] == 40
    assert day["precedence"] == "sum_pounds_over_eligible_hours"


def test_exclude_remarks_are_optional():
    payload = validate_adjustment({
        "kind": "exclude",
        "session_id": "S1",
        "employee_name": "Ada",
    })
    assert payload["kind"] == "exclude"
    assert payload["reason"] == ""


def test_internal_day_rate_requires_an_explicit_zero():
    payload = validate_adjustment({
        "kind": "internal_day_rate",
        "reason": "Reviewed",
        "employee_user_id": 7,
        "employee_name": "Ada",
        "manual_rate": 0,
        "explicit_zero_rate": True,
    })
    assert payload["manual_rate"] == 0
    assert payload["kind"] == "internal_day_rate"


def test_day_assembly_keeps_approved_totals_and_adds_display_counts():
    completed = [
        {"bag_id": "BAG1", "employee": "Ada", "completion_at": "2026-12-13 09:15:00", "credited_weight_lbs": 40, "order_instance_id": 1},
        {"bag_id": "BAG2", "employee": "Bea", "completion_at": "2026-12-13 14:39:00", "credited_weight_lbs": 12.5, "order_instance_id": 99},
    ]
    payload = assemble_supervisor_day(selected_date=DAY, completed=completed, day=_day(), adjustments=[
        {"kind": "internal_day_rate", "employee_user_id": 7, "employee_name": "Ada", "manual_rate": 18, "reason": "Training", "id": 4, "reversed_at": None},
    ])
    ada = next(row for row in payload["employees"] if row["employee"] == "Ada")
    bea = next(row for row in payload["employees"] if row["employee"] == "Bea")
    assert ada["pending_bags"] == 1
    assert ada["reported_rate"] is None
    assert ada["internal_rate"] == 18
    assert ada["first_completion_at"] == "2026-12-13 09:15:00"
    assert bea["missing_session"] is True
    assert bea["outside_session_bags"] == 1
    assert bea["first_completion_at"] == "2026-12-13 14:39:00"
    assert bea["last_completion_at"] == "2026-12-13 14:39:00"
    assert payload["approved_productivity"]["approved_lbs_per_hour"] is None


def test_employee_detail_lists_only_that_employees_orders():
    completed = [
        {"bag_id": "BAG1", "employee": "Ada", "completion_at": "2026-12-13 09:15:00", "credited_weight_lbs": 40},
        {"bag_id": "BAG2", "employee": "Bea", "completion_at": "2026-12-13 14:39:00", "credited_weight_lbs": 12.5},
    ]
    payload = assemble_supervisor_day(selected_date=DAY, completed=completed, day=_day())
    detail = employee_detail(payload, user_id=8, name="Bea")
    assert detail["order_count"] == 1
    assert detail["orders"][0]["bag_id"] == "BAG2"
    assert detail["outside_session_orders"][0]["bag_id"] == "BAG2"
    assert detail["first_completion_at"] == detail["last_completion_at"]
    assert employee_detail(payload, name="Nobody") is None
    assert employee_detail(payload, user_id=7, name="Bea")["employee"]["employee"] == "Ada"


def test_period_keeps_display_counts_and_completion_span_without_changing_rate():
    days = [
        {
            "date_et": "2026-12-13",
            "reconciliation": {"total_completed": 2, "total_accounted": 2, "unaccounted": 0, "categories": {"approved": 1, "outside_session": 1}},
            "approved_productivity": {"approved_hours": 2, "approved_pounds": 80},
            "employees": [{
                "employee": "Ada",
                "user_id": 7,
                "bags": 1,
                "pounds": 80,
                "eligible_hours": 2,
                "completed_bags": 2,
                "completed_pounds": 92.5,
                "excluded_bags": 0,
                "outside_session_bags": 1,
                "outside_session_pounds": 12.5,
                "first_completion_at": "2026-12-13 09:15:00",
                "last_completion_at": "2026-12-13 14:39:00",
            }],
        },
        {
            "date_et": "2026-12-14",
            "reconciliation": {"total_completed": 1, "total_accounted": 1, "unaccounted": 0, "categories": {"approved": 1}},
            "approved_productivity": {"approved_hours": 1, "approved_pounds": 40},
            "employees": [{
                "employee": "Ada",
                "user_id": 7,
                "bags": 1,
                "pounds": 40,
                "eligible_hours": 1,
                "completed_bags": 1,
                "completed_pounds": 40,
                "first_completion_at": "2026-12-14 08:00:00",
                "last_completion_at": "2026-12-14 10:00:00",
            }],
        },
    ]
    combined = aggregate_period(days)
    ada = combined["employees"][0]
    assert ada["reported_rate"] == 40
    assert ada["completed_bags"] == 3
    assert ada["outside_session_bags"] == 1
    assert ada["first_completion_at"] == "2026-12-13 09:15:00"
    assert ada["last_completion_at"] == "2026-12-14 10:00:00"
    assert "internal_rate" not in ada


@pytest.mark.parametrize("organization_id", [1, 3])
def test_internal_rate_stays_out_of_rinse_summary_for_both_companies(organization_id):
    completed = [
        {"bag_id": "BAG1", "employee": "Ada", "completion_at": "2026-12-13 09:15:00", "credited_weight_lbs": 40, "order_instance_id": 1},
    ]
    day = _day()
    day["employees"][0]["sessions"][0]["publication_status"] = "APPROVED"
    payload = assemble_supervisor_day(
        selected_date=DAY,
        completed=completed,
        day=day,
        adjustments=[{
            "kind": "internal_day_rate",
            "employee_user_id": 7,
            "employee_name": "Ada",
            "manual_rate": 18,
            "reason": "Training",
            "id": 4,
            "reversed_at": None,
        }],
    )
    payload["organization_id"] = organization_id
    ada = next(row for row in payload["employees"] if row["employee"] == "Ada")
    assert ada["internal_rate"] == 18
    assert ada["reported_rate"] == 10
    summary = strip_rinse_summary(payload)
    assert "employees" not in summary
    assert "internal_rate" not in summary
    assert summary["approved_productivity"]["approved_lbs_per_hour"] == payload["approved_productivity"]["approved_lbs_per_hour"]
