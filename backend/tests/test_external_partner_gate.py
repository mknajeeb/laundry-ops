from unittest.mock import MagicMock, Mock

import pytest
from flask import Flask

from backend import external_partner_gate as gate

AUTH = {"Authorization": "Bearer same-session"}


@pytest.fixture
def api(monkeypatch):
    app = Flask(__name__)
    state = {"roles": ["RINSE"], "organization_id": 3, "blocked": set()}
    conn = Mock()

    def require_user(_):
        return {
            "user_id": 42, "username": "partner", "organization_id": state["organization_id"],
            "roles": state["roles"],
        }, None, None

    def allowed(_cursor, me, module):
        return (me["organization_id"], module) not in state["blocked"]

    monkeypatch.setattr(gate, "partner_module_allowed", allowed)
    gate.register_external_partner_gate(app, get_db=lambda: conn, require_user=require_user)
    paths = (
        ("/api/rinse-dashboard/performance/employees/<employee_id>/roles/<role_key>", ["GET"]),
        ("/rinse/shift-analysis/weekly-schedule", ["GET", "POST"]),
        ("/rinse/shift-analysis/weekly-schedule/future-weeks", ["GET"]),
        ("/api/management/task-dashboard/monthly", ["GET"]),
        ("/api/management/task-completion-photos/<token>", ["GET"]),
        ("/inventory/rinse/shared", ["GET"]),
        ("/inventory/orders/<int:order_id>/files/<file_id>", ["GET"]),
        ("/api/management/recording-equipment", ["GET"]),
        ("/api/management/recording-equipment/<int:phone>/reservation-history", ["GET"]),
        ("/api/management/recording-equipment/exceptional-return", ["POST"]),
        ("/api/maintenance/recording-equipment/<int:phone>", ["PUT"]),
        ("/api/ta/payroll/periods", ["GET"]),
        ("/api/ta/sessions/current", ["GET"]),
        ("/api/ta/bootstrap", ["GET"]),
        ("/auth/users/<int:user_id>", ["PUT"]),
        ("/auth/organization/external-partner-access", ["GET", "PUT"]),
        ("/auth/external-partner-access/me", ["GET"]),
    )
    for i, (path, methods) in enumerate(paths):
        app.add_url_rule(path, f"endpoint_{i}", lambda **kwargs: {"handler": True}, methods=methods)
    return app.test_client(), state


def test_legacy_modules_have_independent_per_request_revocation(api):
    client, state = api
    reads = {
        "performance": "/api/rinse-dashboard/performance/employees/2/roles/FOLDER",
        "weekly_schedule": "/rinse/shift-analysis/weekly-schedule",
        "task_review": "/api/management/task-dashboard/monthly",
        "inventory": "/inventory/rinse/shared",
    }
    for module, path in reads.items():
        expected = 403 if module == "performance" else 200
        assert client.get(path, headers=AUTH).status_code == expected
        state["blocked"].add((3, module))
        assert client.get(path, headers=AUTH).status_code == 403
        for other in set(reads) - {module}:
            other_expected = 403 if other == "performance" else 200
            assert client.get(reads[other], headers=AUTH).status_code == other_expected
        state["organization_id"] = 1
        assert client.get(path, headers=AUTH).status_code == 200
        state["organization_id"] = 3
        state["blocked"].clear()
    state["blocked"] = {(3, "inventory"), (3, "task_review")}
    assert client.get("/inventory/orders/1/files/invoice.pdf", headers=AUTH).status_code == 403
    assert client.get("/api/management/task-completion-photos/abc", headers=AUTH).status_code == 403
    state["organization_id"] = 1
    assert client.get("/inventory/orders/1/files/invoice.pdf", headers=AUTH).status_code == 200
    assert client.get("/api/management/task-completion-photos/abc", headers=AUTH).status_code == 200


def test_rinse_partner_performance_api_is_gated_without_blocking_other_modules(api):
    client, state = api
    performance = "/api/rinse-dashboard/performance/employees/2/roles/FOLDER"
    assert client.get(performance, headers=AUTH).status_code == 403
    assert client.get("/rinse/shift-analysis/weekly-schedule", headers=AUTH).status_code == 200
    assert client.get("/api/management/task-dashboard/monthly", headers=AUTH).status_code == 200
    assert client.get("/inventory/rinse/shared", headers=AUTH).status_code == 200
    assert client.get("/api/management/recording-equipment", headers=AUTH).status_code == 200
    state["roles"] = ["ADMIN"]
    assert client.get(performance, headers=AUTH).status_code == 200


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/rinse/shift-analysis/weekly-schedule"),
        ("GET", "/rinse/shift-analysis/weekly-schedule/future-weeks"),
        ("GET", "/api/management/recording-equipment/1/reservation-history"),
        ("POST", "/api/management/recording-equipment/exceptional-return"),
        ("PUT", "/api/maintenance/recording-equipment/1"),
        ("GET", "/api/ta/payroll/periods"),
        ("GET", "/api/ta/sessions/current"),
        ("PUT", "/auth/users/2"),
        ("GET", "/auth/organization/external-partner-access"),
        ("PUT", "/auth/organization/external-partner-access"),
    ],
)
def test_external_sessions_cannot_reach_staff_handlers(api, method, path):
    client, state = api
    res = client.open(path, headers=AUTH, method=method)
    assert res.status_code == 403
    assert res.cache_control.no_store
    state["roles"] = ["ADMIN"]
    assert client.open(path, headers=AUTH, method=method).status_code == 200


def test_external_bootstrap_does_not_run_clock_or_payroll_initialization(api):
    client, _ = api
    assert client.get("/api/ta/bootstrap", headers=AUTH).json == {
        "user": {
            "id": 42, "washpro_user_id": 42, "username": "partner", "display_name": None,
            "organization_id": 3, "roles": ["RINSE"],
        },
        "permissions": [],
    }


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize("organization_id", [1, 3])
def test_linked_ta_partner_restriction_only_applies_in_veewash(monkeypatch, unified, organization_id):
    from backend import app as main_app, ta_routes

    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.fetchone.return_value = {"organization_id": organization_id}
    monkeypatch.setattr(ta_routes, "get_db", lambda: conn)
    monkeypatch.setattr(ta_routes, "payroll_profiles_active", lambda _: unified)
    monkeypatch.setattr(ta_routes, "_ta_users_table_exists", lambda _: True)
    monkeypatch.setattr(ta_routes, "fetch_user_row", lambda *_: {"active": 1, "washpro_user_id": 42})
    monkeypatch.setattr(main_app, "fetch_user_roles", lambda _c, _uid: ["RINSE"])
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "ta-test-key"
    with app.app_context():
        token = ta_routes.create_token(42)
    with app.test_request_context(headers={"Authorization": f"Bearer {token}"}):
        expected = {"active": 1, "washpro_user_id": 42}
        assert ta_routes.resolve_user_from_token() == (None if organization_id == 3 else expected)
        monkeypatch.setattr(main_app, "fetch_user_roles", lambda _c, _uid: ["FOLDER"])
        assert ta_routes.resolve_user_from_token() == expected
