"""Management PIN access — hub managers or MPA module employees."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend.management_pin_access import (
    allows_management_revenue_pin,
    is_hub_manager,
)


def test_hub_manager_allowed_without_mpa_lookup():
    me = {"user_id": 9, "roles": ["MANAGER"]}
    assert is_hub_manager(me) is True
    with patch("backend.management_pin_access.employee_allows_module") as mock_emp:
        assert allows_management_revenue_pin(MagicMock(), me, org_id=3) is True
        mock_emp.assert_not_called()


def test_employee_requires_revenue_cost_mpa():
    me = {"user_id": 42, "roles": ["EMPLOYEE"]}
    cur = MagicMock()
    with patch(
        "backend.management_pin_access.employee_allows_module", return_value=True
    ) as mock_emp:
        assert allows_management_revenue_pin(cur, me, org_id=3) is True
        mock_emp.assert_called_once_with(cur, 3, 42, "revenue_cost")
    with patch(
        "backend.management_pin_access.employee_allows_module", return_value=False
    ):
        assert allows_management_revenue_pin(cur, me, org_id=3) is False


def test_payroll_pin_preserves_management_role_summary_fallback_within_entitlement():
    from backend.management_pin_access import payroll_pin_allowed

    for oid in (1, 3):
        with patch("backend.management_pin_access._entitlement_rows", return_value=[{"module_key": "payroll", "enabled": 1}]), patch(
            "backend.management_pin_access.employee_allows_module", return_value=False
        ):
            assert payroll_pin_allowed(MagicMock(), oid, 50, ["SUPERVISOR"]) is True
            assert payroll_pin_allowed(MagicMock(), oid, 50, ["ADMIN"]) is True
            assert payroll_pin_allowed(MagicMock(), oid, 50, ["MANAGER"]) is True
            assert payroll_pin_allowed(MagicMock(), oid, 50, ["FRONT_DESK"]) is False
        with patch("backend.management_pin_access._entitlement_rows", return_value=[{"module_key": "payroll", "enabled": 0}]), patch(
            "backend.management_pin_access.employee_allows_module", return_value=True
        ):
            assert payroll_pin_allowed(MagicMock(), oid, 50, ["ADMIN"]) is False
