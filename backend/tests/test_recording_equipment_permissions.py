"""Recording Equipment authorization checks with mock cursors only."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from mysql.connector import ProgrammingError, errorcode

from backend import recording_equipment_permissions as equipment, ta_routes


@pytest.mark.parametrize("tenant", [1, 3])
def test_explicit_query_checks_account_activity_and_same_tenant_role(tenant):
    cursor = Mock()
    cursor.fetchall.return_value = [{"perm_key": equipment.VIEW}, (equipment.VIEW,)]

    assert equipment.explicit_permission_keys(cursor, tenant, 42) == {equipment.VIEW}
    sql, params = cursor.execute.call_args.args
    sql = " ".join(sql.split())
    assert "FROM users u JOIN user_roles ur ON ur.user_id = u.id" in sql
    assert "JOIN roles r ON r.id = ur.role_id AND r.organization_id = u.organization_id" in sql
    assert "JOIN role_permissions rp ON rp.role_id = r.id" in sql
    assert "JOIN permissions p ON p.id = rp.permission_id" in sql
    assert "u.id = %s AND u.active = 1 AND u.organization_id > 0" in sql
    assert "p.perm_key IN (%s, %s, %s) AND u.organization_id = %s" in sql
    assert params == (42, equipment.VIEW, equipment.RETURNS, equipment.MANAGE, tenant)


def test_template_scope_is_not_a_valid_tenant_and_missing_scope_fails_closed():
    cursor = Mock()
    assert equipment.explicit_permission_keys(cursor, 0, 42) == set()
    cursor.execute.assert_not_called()

    cursor.execute.side_effect = ProgrammingError(errno=errorcode.ER_BAD_FIELD_ERROR)
    assert equipment.explicit_permission_keys(cursor, 3, 42) == set()

    cursor.execute.side_effect = ProgrammingError(errno=errorcode.ER_PARSE_ERROR)
    with pytest.raises(ProgrammingError):
        equipment.explicit_permission_keys(cursor, 3, 42)


@pytest.mark.parametrize("tenant,grant", [(1, equipment.VIEW), (3, equipment.MANAGE), (3, None)])
@pytest.mark.parametrize("unified", [True, False])
def test_auth_resolvers_ignore_nonexplicit_equipment_keys(monkeypatch, tenant, grant, unified):
    app_user_id = 42
    ta_id = app_user_id if unified else 77
    active_user = {"id": ta_id, "washpro_user_id": app_user_id, "organization_id": tenant}
    conn = Mock()
    cursor = conn.cursor.return_value
    scoped_calls = []

    def execute(sql, params):
        if "r.organization_id = u.organization_id" in sql:
            scoped_calls.append(params)
            cursor.fetchall.return_value = [{"perm_key": grant}] if grant else []
        elif sql.startswith("SELECT id FROM ta_users"):
            assert params == (app_user_id,)
            cursor.fetchone.return_value = {"id": ta_id}
        else:
            assert params == (ta_id,)
            cursor.fetchall.return_value = [
                {"perm_key": "ta.reports"},
                {"perm_key": equipment.VIEW},
                {"perm_key": equipment.MANAGE},
            ]

    def extend_as_admin(conn, uid, keys):
        keys.extend(("users.view", equipment.RETURNS))

    cursor.execute.side_effect = execute
    monkeypatch.setattr(ta_routes, "get_db", lambda: conn)
    monkeypatch.setattr(ta_routes, "resolve_user_from_token", lambda: active_user)
    monkeypatch.setattr(ta_routes, "payroll_profiles_active", lambda _: unified)
    monkeypatch.setattr(ta_routes, "extend_permissions_for_platform_operator", extend_as_admin)
    monkeypatch.setattr(ta_routes, "extend_permissions_for_tenant_admin", lambda *_: None)
    monkeypatch.setattr(ta_routes, "fetch_user_row", lambda *_: active_user.copy())
    monkeypatch.setattr(ta_routes, "user_clock_in_gate_exempt", lambda *_: False)
    monkeypatch.setattr(ta_routes, "user_has_perm", lambda *_: False)
    monkeypatch.setattr(ta_routes, "load_clock_payroll_ui", lambda *_: {})
    monkeypatch.setattr(ta_routes, "get_ops_ui_flags", lambda *_: {})
    monkeypatch.setitem(
        sys.modules, "backend.app", SimpleNamespace(load_tenant_modules_map=lambda *_: {})
    )

    app = Flask(__name__)
    app.register_blueprint(ta_routes.ta_bp, url_prefix="/api/ta")
    client = app.test_client()
    expected = {"ta.reports"}
    if grant:
        expected.add(grant)
    if unified:
        expected.add("users.view")
    for path in ("/api/ta/bootstrap", "/api/ta/auth/me"):
        response = client.get(path)
        assert response.status_code == 200
        assert set(response.json["permissions"]) == expected

    assert ta_routes.effective_washpro_permission_keys(conn, app_user_id) == expected
    grant_params = (app_user_id, equipment.VIEW, equipment.RETURNS, equipment.MANAGE)
    assert scoped_calls == [(*grant_params, tenant), (*grant_params, tenant), grant_params]
