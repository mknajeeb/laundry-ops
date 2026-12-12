"""Scan Chronology keeps a management role and can be granted on its own.

Task Review does not open the tile. These profiles use the stored VeeWash and
Washpro shapes. They do not read production and they do not write grants.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from backend.employee_pin_hub import resolve_hub_features


def _matched(roles):
    return {"id": 16, "_roles": roles}


def _resolve(org_id, roles, access, scoreboard):
    menu = {"enabled": True, "features": {"scan_chronology": True, "issues": True, "switch_role": True}}
    modules = {
        "inventory": True,
        "finance": True,
        "checkout": True,
        "issues": True,
        "scoreboard": scoreboard,
        "payroll": True,
    }
    with patch("backend.employee_pin_hub.load_pin_menu_settings", return_value=menu), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch("backend.employee_pin_hub._tenant_modules_enabled", return_value=modules), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": True, "tasks": True, "task_review": True},
    ):
        return resolve_hub_features(
            MagicMock(),
            org_id=org_id,
            matched=_matched(roles),
            employee_module_access=access,
        )


@pytest.mark.parametrize("org_id", [1, 3])
def test_task_review_does_not_open_scan_and_an_explicit_grant_does(org_id):
    clock = _resolve(
        org_id,
        ["CLOCK"],
        {"cleaning_task_review": True, "scan_chronology": False},
        True,
    )
    granted = _resolve(
        org_id,
        ["CLOCK"],
        {"cleaning_task_review": True, "scan_chronology": True},
        True,
    )
    closed_company = _resolve(
        org_id,
        ["ADMIN"],
        {"scan_chronology": True},
        False,
    )
    assert clock["scan_chronology"]["allowed"] is False
    assert clock["cleaning_task_review"]["allowed"] is True
    assert granted["scan_chronology"]["allowed"] is True
    assert closed_company["scan_chronology"]["allowed"] is False


def test_veewash_management_keeps_scan_without_the_checkbox():
    supervisor = _resolve(3, ["SUPERVISOR"], {"scan_chronology": False}, True)
    finance = _resolve(3, ["FINANCE"], {}, True)
    admin = _resolve(3, ["ADMIN"], {}, True)
    assert supervisor["scan_chronology"]["allowed"] is True
    assert finance["scan_chronology"]["allowed"] is True
    assert admin["scan_chronology"]["allowed"] is True
    assert supervisor["machines"]["allowed"] is False
    assert finance["machines"]["allowed"] is False
    assert admin["machines"]["allowed"] is False


def test_explicit_issues_allow_does_not_open_scan():
    issues_only = _resolve(3, ["CLOCK"], {"issues": True, "scan_chronology": False}, True)
    assert issues_only["issues"]["allowed"] is True
    assert issues_only["scan_chronology"]["allowed"] is False


def test_saved_scan_grant_is_visible_on_the_next_login():
    from backend.employee_mobile_pin_access import employee_allows_module, save_employee_mobile_pin_access
    from backend.tests.test_employee_mobile_pin_access import FakeCursor

    cur = FakeCursor()
    cur.users.add((3, 33))
    cur.backfill_orgs[3] = 0
    cur.access[(3, 33)] = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": True,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
    }
    assert employee_allows_module(cur, 3, 33, "scan_chronology") is False
    save_employee_mobile_pin_access(
        cur,
        3,
        33,
        grants={
            "switch_role": True,
            "take_break": True,
            "checklist": False,
            "inventory": False,
            "revenue_cost": False,
            "team_status": False,
            "cleaning_tasks": False,
            "cleaning_task_review": True,
            "checkout": False,
            "rush_checkout": False,
            "scan_chronology": True,
        },
        actor_user_id=15,
    )
    assert employee_allows_module(cur, 3, 33, "scan_chronology") is True
    assert cur.access[(3, 33)]["cleaning_task_review"] is True
