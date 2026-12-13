"""Mandatory release gate for the December 10, 2026 employee-app regression.

The prior release hid Role during a break and the resume button treated that
hide as "role tracking is off". VeeWash employees could start a break and
could not return. Report Issue was also tied to the manager Issues tile, so
floor employees could not open it while the company module stayed on.

These tests must pass before a production deploy.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.attendance_pin_break import perform_pin_break_resume
from backend.employee_pin_hub import perform_pin_hub_open, resolve_hub_features


def _matched(roles):
    return {
        "id": 60,
        "first_name": "Jassi",
        "display_name": "Jassi",
        "roles": roles,
    }


def _gate_ctx():
    return {
        "org_id": 3,
        "org_slug": "veewash",
        "matched": _matched(["FRONT_DESK"]),
        "user_id": 60,
        "session": {"id": 2742},
    }


def test_role_tracking_resume_without_a_role_keeps_the_break_open():
    conn = MagicMock()
    with patch("backend.attendance_pin_break._gate_common", return_value=(_gate_ctx(), None)), patch(
        "backend.attendance_pin_break.get_open_break", return_value={"id": 939}
    ), patch(
        "backend.attendance_pin_break.is_category_role_tracking_enabled", return_value=True
    ), patch("backend.attendance_pin_break.end_break_on_session") as end_break, patch(
        "backend.attendance_pin_break.record_pin_attempt"
    ), patch(
        "backend.shift_job_tracking.list_active_selection_tree", return_value=[{"id": 1, "roles": []}]
    ), patch("backend.shift_job_tracking.seed_default_categories_and_roles"):
        body, status = perform_pin_break_resume(
            conn, "veewash", "", lambda *_: ["FRONT_DESK"], "127.0.0.1", hub_token="hub"
        )
    assert status == 200
    assert body["ok"] is True
    assert body["needs_selection"] is True
    assert body["on_break"] is True
    end_break.assert_not_called()


def test_role_tracking_off_resume_ends_the_break_without_a_role():
    conn = MagicMock()
    closed = {"id": 1, "break_end_at": "2026-12-10 10:05:00"}
    with patch("backend.attendance_pin_break._gate_common", return_value=(_gate_ctx(), None)), patch(
        "backend.attendance_pin_break.get_open_break", return_value={"id": 1}
    ), patch(
        "backend.attendance_pin_break.is_category_role_tracking_enabled", return_value=False
    ), patch(
        "backend.attendance_pin_break.end_break_on_session", return_value=(closed, None)
    ) as end_break, patch("backend.attendance_pin_break.record_pin_attempt"):
        body, status = perform_pin_break_resume(
            conn, "washpro", "", lambda *_: ["FRONT_DESK"], "127.0.0.1", hub_token="hub"
        )
    assert status == 200
    assert body["ok"] is True
    assert body["on_break"] is False
    assert body["needs_selection"] is False
    assert body["segment"] is None
    end_break.assert_called_once()
    assert end_break.call_args.kwargs["require_role_when_tracking"] is False


def test_floor_employee_does_not_receive_management_issue_access():
    conn = MagicMock()
    menu = {
        "enabled": True,
        "features": {"switch_role": True, "issues": True, "ops_dashboard": True, "payroll": True},
    }
    with patch("backend.employee_pin_hub.load_pin_menu_settings", return_value=menu), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch("backend.employee_pin_hub._tenant_module_enabled", return_value=True), patch(
        "backend.employee_pin_hub._tenant_modules_enabled",
        return_value={"inventory": True, "finance": True, "checkout": True, "issues": True},
    ), patch("backend.employee_pin_hub._permission_keys", return_value=set()):
        staff = resolve_hub_features(
            conn,
            org_id=3,
            matched=_matched(["FRONT_DESK"]),
            employee_module_access={"switch_role": True, "take_break": True},
        )
    assert staff["issues"]["allowed"] is False
    assert staff["ops_dashboard"]["allowed"] is False
    assert staff["payroll"]["allowed"] is False


def test_company_issue_module_is_separate_from_the_manager_tile():
    conn = MagicMock()
    matched = _matched(["FRONT_DESK"])
    with patch("backend.employee_pin_hub.payroll_profiles_active", return_value=True), patch(
        "backend.employee_pin_hub.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch("backend.employee_pin_hub.is_rate_limited", return_value=False), patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={"enabled": True, "features": {"switch_role": True}},
    ), patch(
        "backend.employee_pin_hub.resolve_user_by_attendance_pin", return_value=matched
    ), patch("backend.employee_pin_hub.record_pin_attempt"), patch(
        "backend.employee_mobile_pin_access.resolve_employee_mobile_pin_access",
        return_value={"switch_role": True, "take_break": True},
    ), patch(
        "backend.employee_pin_hub.resolve_hub_features",
        return_value={"issues": {"id": "issues", "allowed": False, "label": "Issues", "path": "/pin-issues"}},
    ), patch(
        "backend.employee_pin_hub.attendance_snapshot_for_hub",
        return_value={"clocked_in": True, "on_break": False, "shared_device_enabled": True},
    ), patch("backend.employee_pin_hub.issue_hub_session_token", return_value="hub-token"), patch(
        "backend.employee_pin_hub.issue_pin_session_token", return_value="mtl"
    ), patch("backend.employee_pin_hub._tenant_modules_enabled", return_value={"issues": True}), patch(
        "backend.tenant_entitlements.organization_module_enabled", return_value=True
    ) as notification_gate:
        enabled, status = perform_pin_hub_open(
            conn, "veewash", "1234", lambda *_: ["FRONT_DESK"], "127.0.0.1"
        )
    assert status == 200
    assert enabled["features"]["issues"]["allowed"] is False
    assert enabled["issue_reports_enabled"] is True
    assert enabled["notifications_enabled"] is True
    notification_gate.assert_called_once_with(conn.cursor.return_value, 3, "notifications", explicit_only=True)
    assert enabled["report_issue_allowed"] is False

    with patch("backend.employee_pin_hub.payroll_profiles_active", return_value=True), patch(
        "backend.employee_pin_hub.fetch_organization_by_slug",
        return_value={"id": 1, "slug": "washpro"},
    ), patch("backend.employee_pin_hub.is_rate_limited", return_value=False), patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={"enabled": True, "features": {"switch_role": True}},
    ), patch(
        "backend.employee_pin_hub.resolve_user_by_attendance_pin", return_value=matched
    ), patch("backend.employee_pin_hub.record_pin_attempt"), patch(
        "backend.employee_mobile_pin_access.resolve_employee_mobile_pin_access",
        return_value={"switch_role": True, "take_break": True},
    ), patch(
        "backend.employee_pin_hub.resolve_hub_features",
        return_value={"issues": {"id": "issues", "allowed": False, "label": "Issues", "path": "/pin-issues"}},
    ), patch(
        "backend.employee_pin_hub.attendance_snapshot_for_hub",
        return_value={"clocked_in": True, "on_break": False, "shared_device_enabled": True},
    ), patch("backend.employee_pin_hub.issue_hub_session_token", return_value="hub-token"), patch(
        "backend.employee_pin_hub.issue_pin_session_token", return_value="mtl"
    ), patch("backend.employee_pin_hub._tenant_modules_enabled", return_value={"issues": False}), patch(
        "backend.tenant_entitlements.organization_module_enabled", return_value=False
    ) as notification_gate:
        disabled, disabled_status = perform_pin_hub_open(
            conn, "washpro", "1234", lambda *_: ["FRONT_DESK"], "127.0.0.1"
        )
    assert disabled_status == 200
    assert disabled["issue_reports_enabled"] is False
    assert disabled["notifications_enabled"] is False
    notification_gate.assert_called_once_with(conn.cursor.return_value, 1, "notifications", explicit_only=True)
    assert disabled["features"]["issues"]["allowed"] is False


def test_pin_report_submit_is_not_gated_by_the_management_issues_role():
    routes = Path("backend/lost_found_routes.py").read_text(encoding="utf-8")
    start = routes.find("def pin_lost_found_report")
    end = routes.find("@app.route", start + 10)
    pin_report = routes[start:end]
    assert "issues_module_allowed" not in pin_report
    assert "def _supervisor" in routes
    supervisor = routes[routes.find("def _supervisor"): routes.find("def _member")]
    assert "issues_module_allowed" in supervisor
