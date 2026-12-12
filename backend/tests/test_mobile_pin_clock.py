"""Clock-in requirements and the Task Review boundary."""

from unittest.mock import MagicMock, patch

from flask import Flask

from backend.mobile_pin_clock import (
    clock_requirement_blocks,
    normalize_clock_requirements,
    pin_clock_error,
)


def test_defaults_match_current_production_and_take_a_break_stays_required():
    defaults = normalize_clock_requirements(None)
    assert defaults["switch_role"] is True
    assert defaults["take_break"] is True
    assert defaults["checkout"] is False
    assert defaults["machines"] is False
    assert defaults["inventory"] is False
    assert defaults["scan_chronology"] is False
    assert defaults["issues"] is False
    assert defaults["payroll"] is False
    forced = normalize_clock_requirements({"take_break": False, "checkout": True, "switch_role": False})
    assert forced["take_break"] is True
    assert forced["checkout"] is True
    assert forced["switch_role"] is False


def test_clock_requirement_uses_the_open_shift_and_not_the_role():
    assert clock_requirement_blocks("checkout", True, clocked_in=False) is True
    assert clock_requirement_blocks("checkout", True, clocked_in=True) is False
    assert clock_requirement_blocks("checkout", False, clocked_in=False) is False
    assert clock_requirement_blocks("take_break", False, clocked_in=False) is True
    app = Flask(__name__)
    with app.app_context():
        blocked = pin_clock_error("machines", True, clocked_in=False)
        assert blocked[1] == 403
        assert blocked[0].get_json()["code"] == "clock_in_required"
        assert pin_clock_error("machines", False, clocked_in=False) is None


def test_task_review_does_not_open_payroll_dashboard_or_issues():
    from backend.management_pin_access import (
        dashboard_pin_allowed,
        issues_module_allowed,
        payroll_pin_allowed,
    )

    cursor = MagicMock()
    cursor.fetchall.return_value = [
        {"module_key": "scoreboard", "enabled": 1},
        {"module_key": "payroll", "enabled": 1},
        {"module_key": "issues", "enabled": 1},
    ]
    with patch(
        "backend.management_pin_access.employee_allows_module", return_value=False
    ), patch(
        "backend.management_pin_access.holds_pin_management_role", return_value=False
    ), patch(
        "backend.employee_mobile_pin_access.explicit_issues_grant", return_value=None
    ):
        assert payroll_pin_allowed(cursor, 3, 16, ["CLOCK"]) is False
        assert dashboard_pin_allowed(cursor, 3, 16, ["CLOCK"]) is False
        assert issues_module_allowed(cursor, 3, 16, ["CLOCK"]) is False
