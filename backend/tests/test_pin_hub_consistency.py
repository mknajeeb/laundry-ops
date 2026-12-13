"""PIN Hub consistency: Role visibility, current role, Inventory + Revenue / Cash gates."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend.employee_pin_hub import (
    PIN_HUB_FEATURE_DEFS,
    apply_attendance_gates_to_features,
    resolve_hub_features,
)


def _pin_menu(**feats):
    base = {
        "switch_role": True,
        "revenue_cost": True,
        "checklist": True,
        "inventory": True,
        "team_status": True,
    }
    base.update(feats)
    return {"enabled": True, "allow_clock_from_hub": True, "features": base}


def test_feature_defs_include_revenue_and_inventory_labels():
    ids = [d["id"] for d in PIN_HUB_FEATURE_DEFS]
    assert ids == [
        "switch_role",
        "cleaning_tasks",
        "cleaning_task_review",
        "revenue_cost",
        "checklist",
        "inventory",
        "checkout",
        "rush_checkout",
        "team_status",
        "recording_equipment",
        "issues",
        "ops_dashboard",
        "scan_chronology",
        "payroll",
        "machines",
        "my_schedule",
        "my_hours",
        "my_paystubs",
    ]
    by_id = {d["id"]: d for d in PIN_HUB_FEATURE_DEFS}
    assert by_id["revenue_cost"]["label"] == "Revenue / Cash"
    assert by_id["revenue_cost"]["path"] == "/revenue-cash"
    assert by_id["inventory"]["label"] == "Inventory"
    assert by_id["team_status"]["label"] == "Team Status"
    assert by_id["team_status"]["path"] == "/team-status"
    assert by_id["recording_equipment"]["label"] == "Recording Equipment"
    assert "hang_dry" not in ids


def test_role_follows_the_company_category_role_tracking_setting():
    emp = {"switch_role": True, "take_break": True}
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=False
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        hidden = resolve_hub_features(
            MagicMock(),
            org_id=1,
            matched={"id": 1, "_roles": ["ADMIN"]},
            employee_module_access=emp,
        )
    assert hidden["switch_role"]["allowed"] is False
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        shown = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched={"id": 16, "_roles": ["CLOCK"]},
            employee_module_access=emp,
        )
    assert shown["switch_role"]["allowed"] is True


def test_role_stays_allowed_when_clocked_out():
    feats = {"switch_role": {"id": "switch_role", "allowed": True}}
    gated = apply_attendance_gates_to_features(feats, {"clocked_in": False})
    assert gated["switch_role"]["allowed"] is True
    assert gated["switch_role"]["requires_clock_in"] is True


def test_hub_hides_inventory_and_revenue_when_employee_off():
    emp = {
        "clock": False,
        "switch_role": True,
        "checklist": True,
        "inventory": False,
        "revenue_cost": False,
    }
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched={"id": 23, "_roles": []},
            employee_module_access=emp,
        )
    assert feats["switch_role"]["allowed"] is True
    assert feats["inventory"]["allowed"] is False
    assert feats["revenue_cost"]["allowed"] is False
    assert "hang_dry" not in feats


def test_my_schedule_follows_the_planner_employee_grant():
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=False
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": True, "tasks": True, "task_review": True},
    ), patch(
        "backend.operations_planner_v2_store.employee_pin_feature_allowed", return_value=True
    ):
        allowed = resolve_hub_features(
            MagicMock(),
            org_id=1,
            matched={"id": 7, "_roles": []},
            employee_module_access={},
        )
    assert allowed["my_schedule"]["allowed"] is True
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=False
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ), patch(
        "backend.employee_pin_hub._planner_module_flags",
        return_value={"operations_planner": True, "tasks": True, "task_review": True},
    ), patch(
        "backend.operations_planner_v2_store.employee_pin_feature_allowed", return_value=False
    ):
        denied = resolve_hub_features(
            MagicMock(),
            org_id=1,
            matched={"id": 8, "_roles": []},
            employee_module_access={},
        )
    assert denied["my_schedule"]["allowed"] is False


def test_hub_shows_inventory_and_revenue_when_employee_on():
    emp = {
        "clock": False,
        "switch_role": True,
        "checklist": False,
        "inventory": True,
        "revenue_cost": True,
    }
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings", return_value=_pin_menu()
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched={"id": 23, "_roles": []},
            employee_module_access=emp,
        )
    assert feats["inventory"]["allowed"] is True
    assert feats["inventory"]["label"] == "Inventory"
    assert feats["revenue_cost"]["allowed"] is True
    assert feats["revenue_cost"]["label"] == "Revenue / Cash"
    assert "hang_dry" not in feats
