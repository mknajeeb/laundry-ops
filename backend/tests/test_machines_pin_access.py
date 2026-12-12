"""Machines stays on its own Mobile PIN grant and the company maintenance module.

CLOCK, CHECKOUT, and Task Review do not open it. A management role does, while
maintenance is enabled. These profiles stand in for Washpro and VeeWash. They
do not read or write production permission rows.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from backend.employee_pin_hub import resolve_hub_features
from backend.facility_operations_routes import register_facility_operations_routes
from backend.management_pin_access import machines_module_allowed
from backend.tests.test_employee_mobile_pin_access import FakeCursor


def _decision(org_id, user_id, roles, grant, rows):
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    with patch(
        "backend.management_pin_access.employee_allows_module", return_value=grant
    ) as allows:
        allowed = machines_module_allowed(cursor, org_id, user_id, roles)
    return allowed, allows


def _entitlements(maintenance):
    return [
        {"module_key": "maintenance", "enabled": maintenance},
        {"module_key": "issues", "enabled": 1},
        {"module_key": "checkout", "enabled": 1},
    ]


@pytest.mark.parametrize("org_id", [1, 3])
@pytest.mark.parametrize(
    ("roles", "grant", "maintenance", "expected"),
    [
        (["CLOCK"], False, 1, False),
        (["CHECKOUT"], False, 1, False),
        (["CLOCK"], True, 1, True),
        (["CHECKOUT"], False, 1, False),
        (["SUPERVISOR"], False, 1, True),
        (["ADMIN"], False, 1, True),
        (["ADMIN"], False, 0, False),
        (["FINANCE"], False, 1, True),
        (["UPLOAD"], False, 1, False),
        (["ACCOUNTANT"], False, 1, False),
    ],
)
def test_machines_profiles_for_both_companies(org_id, roles, grant, maintenance, expected):
    allowed, allows = _decision(org_id, 40, roles, grant, _entitlements(maintenance))
    assert allowed is expected
    if expected and roles[0] in {"SUPERVISOR", "ADMIN", "FINANCE"} and maintenance:
        allows.assert_not_called()


def test_task_review_grant_does_not_open_machines():
    allowed, _allows = _decision(1, 28, ["CLOCK"], False, _entitlements(1))
    assert allowed is False


def test_missing_maintenance_key_closes_machines_once_the_company_has_rows():
    allowed, _allows = _decision(
        1, 1, ["ADMIN"], True, [{"module_key": "issues", "enabled": 1}]
    )
    assert allowed is False


def test_company_with_no_entitlement_rows_keeps_management_and_denies_floor_staff():
    managers, _ = _decision(2, 1, ["ADMIN"], False, [])
    floor, _ = _decision(2, 9, ["CLOCK"], False, [])
    assert managers is True
    assert floor is False


def _matched(roles):
    return {"id": 40, "_roles": roles}


def test_hub_tiles_follow_the_grant_and_close_when_maintenance_is_off():
    menu = {
        "enabled": True,
        "features": {"machines": True, "switch_role": True, "checkout": True, "rush_checkout": True},
    }
    with patch("backend.employee_pin_hub.load_pin_menu_settings", return_value=menu), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_modules_enabled",
        return_value={"maintenance": True, "inventory": True, "finance": True, "checkout": True, "issues": True, "scoreboard": True, "payroll": True},
    ), patch("backend.employee_pin_hub._permission_keys", return_value=set()), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": True, "tasks": True, "task_review": True},
    ):
        for org_id in (1, 3):
            clock = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["CLOCK"]),
                employee_module_access={"switch_role": True, "machines": False, "cleaning_task_review": True},
            )
            checkout = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["CHECKOUT"]),
                employee_module_access={"switch_role": True, "checkout": True, "rush_checkout": True},
            )
            granted = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["CLOCK"]),
                employee_module_access={"machines": True},
            )
            denied = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["CLOCK"]),
                employee_module_access={"machines": False},
            )
            supervisor = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["SUPERVISOR"]),
                employee_module_access={"machines": False},
            )
            admin = resolve_hub_features(
                MagicMock(),
                org_id=org_id,
                matched=_matched(["ADMIN"]),
                employee_module_access={},
            )
            assert clock["machines"]["allowed"] is False
            assert clock["cleaning_task_review"]["allowed"] is True
            assert checkout["machines"]["allowed"] is False
            assert checkout["checkout"]["allowed"] is True
            assert granted["machines"]["allowed"] is True
            assert denied["machines"]["allowed"] is False
            assert supervisor["machines"]["allowed"] is True
            assert admin["machines"]["allowed"] is True

    with patch("backend.employee_pin_hub.load_pin_menu_settings", return_value=menu), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_modules_enabled",
        return_value={"maintenance": False},
    ), patch("backend.employee_pin_hub._permission_keys", return_value=set()), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": True, "tasks": True, "task_review": True},
    ):
        closed = resolve_hub_features(
            MagicMock(),
            org_id=1,
            matched=_matched(["ADMIN"]),
            employee_module_access={"machines": True},
        )
    assert closed["machines"]["allowed"] is False


def test_saved_machines_grant_is_visible_on_the_next_login():
    from backend.employee_mobile_pin_access import (
        employee_allows_module,
        save_employee_mobile_pin_access,
    )

    cur = FakeCursor()
    cur.users.add((1, 13))
    cur.backfill_orgs[1] = 0
    cur.access[(1, 13)] = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "machines": False,
    }
    assert employee_allows_module(cur, 1, 13, "machines") is False
    save_employee_mobile_pin_access(
        cur,
        1,
        13,
        grants={
            "switch_role": True,
            "take_break": True,
            "checklist": False,
            "inventory": False,
            "revenue_cost": False,
            "team_status": False,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "checkout": False,
            "rush_checkout": False,
            "machines": True,
        },
        actor_user_id=1,
    )
    assert employee_allows_module(cur, 1, 13, "machines") is True
    menu = {"enabled": True, "features": {"machines": True}}
    with patch("backend.employee_pin_hub.load_pin_menu_settings", return_value=menu), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_modules_enabled",
        return_value={"maintenance": True},
    ), patch("backend.employee_pin_hub._permission_keys", return_value=set()), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": False, "tasks": False, "task_review": False},
    ):
        opened = resolve_hub_features(
            MagicMock(),
            org_id=1,
            matched={"id": 13, "_roles": ["CLOCK"]},
            employee_module_access={"machines": True, "switch_role": True},
        )
    assert opened["machines"]["allowed"] is True


def _client(user):
    app = Flask(__name__)
    register_facility_operations_routes(
        app,
        require_user=lambda _cursor: (user, None, None),
        user_org_id=lambda current: int(current["organization_id"]),
        fetch_user_roles=lambda _cursor, _uid: user["roles"],
    )
    return app.test_client()


def test_direct_machine_urls_and_updates_follow_the_same_permission():
    conn = MagicMock()
    user = {"id": 13, "organization_id": 1, "roles": ["CLOCK"]}
    client = _client(user)
    with patch("backend.facility_operations_routes.get_db", return_value=conn), patch(
        "backend.facility_operations_routes.machines_module_allowed", return_value=False
    ), patch("backend.facility_operations_routes.list_machines") as listed, patch(
        "backend.facility_operations_routes.update_machine"
    ) as updated:
        denied = client.get("/api/facility-machines")
        detail = client.get("/api/facility-machines/W1")
        patched = client.patch("/api/facility-machines/W1", json={"operational_status": "retired"})
        assert denied.status_code == 403
        assert detail.status_code == 403
        assert patched.status_code == 403
        listed.assert_not_called()
        updated.assert_not_called()

    with patch("backend.facility_operations_routes.get_db", return_value=conn), patch(
        "backend.facility_operations_routes.machines_module_allowed", return_value=True
    ), patch(
        "backend.facility_operations_routes.holds_pin_management_role", return_value=False
    ), patch(
        "backend.facility_operations_routes.list_machines",
        return_value=[{"machine_code": "W1", "operational_status": "operational"}],
    ) as listed, patch("backend.facility_operations_routes.update_machine") as updated:
        allowed = client.get("/api/facility-machines")
        still_denied = client.patch("/api/facility-machines/W1", json={"operational_status": "retired"})
        assert allowed.status_code == 200
        assert listed.call_args.args[1] == 1
        assert still_denied.status_code == 403
        updated.assert_not_called()

    admin = {"id": 1, "organization_id": 3, "roles": ["ADMIN"]}
    admin_client = _client(admin)
    with patch("backend.facility_operations_routes.get_db", return_value=conn), patch(
        "backend.facility_operations_routes.machines_module_allowed", return_value=True
    ), patch(
        "backend.facility_operations_routes.holds_pin_management_role", return_value=True
    ), patch(
        "backend.facility_operations_routes.list_machines",
        return_value=[{"machine_code": "D1", "operational_status": "operational"}],
    ) as listed, patch(
        "backend.facility_operations_routes.update_machine",
        return_value={"machine_code": "D1"},
    ) as updated:
        veewash = admin_client.get("/api/facility-machines")
        changed = admin_client.patch("/api/facility-machines/D1", json={"operational_status": "under_repair"})
        assert veewash.status_code == 200
        assert listed.call_args.args[1] == 3
        assert changed.status_code == 200
        assert updated.call_args.args[1] == 3
