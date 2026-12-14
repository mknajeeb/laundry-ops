"""Partner policy unit tests and optional disposable MySQL contract tests."""

from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

from flask import Flask, jsonify, request
import mysql.connector
from mysql.connector import ProgrammingError, errorcode
import pytest

from backend import external_partner_access as access
from backend.ta_helpers import invalidate_schema_cache


MODULE = access.EQUIPMENT
RINSE = {"user_id": 41, "organization_id": 3, "roles": ["RINSE"]}
ADMIN = {"user_id": 10, "organization_id": 3, "roles": ["ADMIN"], "display_name": "Company Admin"}
BASE_COMPANY = (
    {"module_key": "scoreboard", "enabled": 1},
    {"module_key": "task_review", "enabled": 1},
    {"module_key": "inventory", "enabled": 1},
    {"module_key": MODULE, "enabled": 1},
)


def enabled_config(*, accounts=(41,), phones=(2, 4), equipment_accounts=None, include_history=False):
    config = access.default_config()
    config["account_ids"] = None if accounts is None else list(accounts)
    config["modules"][MODULE] = True
    config["equipment"] = {
        "phone_numbers": list(phones),
        "account_ids": list(equipment_accounts if equipment_accounts is not None else accounts or (41,)),
        "include_history": include_history,
    }
    return config


def change(config, *path_value):
    output = deepcopy(config)
    current = output
    for key in path_value[:-2]:
        current = current[key]
    current[path_value[-2]] = path_value[-1]
    return output


def stored(config, version=1):
    return {"config_json": json.dumps(config), "version": version}


def test_normalization_preserves_inherit_vs_revoke_all_and_sorts():
    assert access.normalize_config(access.default_config())["account_ids"] is None
    assert access.normalize_config(enabled_config(accounts=()))["account_ids"] == []
    assert access.normalize_config(enabled_config(accounts=None)) == enabled_config(accounts=None)
    supplied = enabled_config(accounts=(45, 41), phones=(20, 1))
    out = access.normalize_config(supplied)
    assert out == enabled_config(accounts=(41, 45), phones=(1, 20))
    assert supplied["account_ids"] == [45, 41]
    assert supplied["equipment"]["phone_numbers"] == [20, 1]


def test_original_equipment_shape_uses_only_an_explicit_shared_roster():
    supplied = enabled_config()
    supplied["equipment"].pop("account_ids")
    supplied["equipment"].pop("include_history")
    supplied["equipment"]["customer_key"] = "rinse"
    assert access.normalize_config(supplied) == enabled_config()
    with pytest.raises(access.InvalidConfig):
        access.normalize_config(change(supplied, "account_ids", None))


def test_legacy_named_dashboard_ignores_customer_and_does_not_opt_in_to_history():
    supplied = enabled_config(equipment_accounts=(42,))
    supplied["equipment"].pop("include_history")
    for customer in ("rinse", None):
        supplied["equipment"]["customer_key"] = customer
        assert access.normalize_config(supplied) == enabled_config(equipment_accounts=(42,))
    supplied["equipment"]["customer_key"] = "washpro"
    with pytest.raises(access.InvalidConfig):
        access.normalize_config(supplied)


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"account_ids": None, "modules": {}, "equipment": {}},
        {**access.default_config(), "role": "ADMIN"},
        change(enabled_config(), "modules", "performance", 1),
        change(enabled_config(), "modules", MODULE, None),
        change(enabled_config(), "equipment", "account_ids", []),
        change(enabled_config(), "equipment", "account_ids", None),
        change(enabled_config(), "account_ids", [True]),
        change(enabled_config(), "account_ids", [41, 41]),
        change(enabled_config(), "account_ids", [2**53]),
        change(enabled_config(), "equipment", "include_history", "true"),
        change(enabled_config(), "equipment", "include_history", None),
        change(enabled_config(), "equipment", "phone_numbers", [21]),
        change(enabled_config(), "equipment", "phone_numbers", ["2"]),
        change(enabled_config(), "equipment", "phone_numbers", [2, 2]),
        change(enabled_config(), "equipment", "phone_numbers", []),
    ],
)
def test_normalization_rejects_bad_types_and_scope(config):
    with pytest.raises(access.InvalidConfig):
        access.normalize_config(config)


@pytest.mark.parametrize("module", access.LEGACY_MODULES)
def test_legacy_overlay_only_removes_access(module):
    cursor = Mock()
    cursor.fetchone.return_value = None
    mixed = {**RINSE, "roles": "RINSE,OPS"}
    assert access.partner_for_user(mixed) is None
    assert access.partner_for_user({**RINSE, "roles": f"RINSE,{access.EQUIPMENT_ROLE}"}) == "rinse"
    assert access.partner_for_user(ADMIN) is None
    assert access.partner_module_allowed(cursor, RINSE, module)

    cursor.fetchone.return_value = stored(change(access.default_config(), "modules", module, False))
    assert not access.partner_module_allowed(cursor, RINSE, module)
    assert access.partner_module_allowed(cursor, mixed, module)
    cursor.reset_mock()
    assert access.partner_module_allowed(cursor, {**RINSE, "organization_id": 1}, module)
    assert access.partner_module_allowed(cursor, ADMIN, module)
    assert not access.partner_module_allowed(cursor, RINSE, MODULE)
    cursor.execute.assert_not_called()

    cursor.fetchone.return_value = stored(change(enabled_config(), "modules", module, True))
    assert access.partner_module_allowed(cursor, RINSE, module)
    assert not access.partner_module_allowed(cursor, {**RINSE, "user_id": 42}, module)
    assert access.partner_module_allowed(cursor, mixed, module)


def test_missing_schema_inherits_legacy_but_never_equipment():
    cursor = Mock()
    cursor.execute.side_effect = ProgrammingError(errno=errorcode.ER_NO_SUCH_TABLE)
    assert access.partner_module_allowed(cursor, RINSE, "performance")
    assert access.equipment_scope(cursor, RINSE) is None

    cursor.execute.side_effect = ProgrammingError(errno=errorcode.ER_PARSE_ERROR)
    with pytest.raises(ProgrammingError):
        access.partner_module_allowed(cursor, RINSE, "performance")


def test_company_modules_use_existing_resolution():
    assert access._company_modules([]) == dict.fromkeys(access.MODULE_ENTITLEMENTS, False) | {"inventory": True}
    assert access._company_modules(BASE_COMPANY) == dict.fromkeys(access.MODULE_ENTITLEMENTS, True)
    inventory_only = [{"module_key": "inventory", "enabled": 1}]
    assert access._company_modules(inventory_only) == access._company_modules([])


def test_me_intersects_company_permissions_and_configuration_without_hiding_legacy_inventory(monkeypatch):
    config = enabled_config()
    config["modules"].update({module: True for module in access.LEGACY_MODULES})
    monkeypatch.setattr(access, "_runtime_config", lambda _: config)
    monkeypatch.setattr(access, "_entitlements", lambda *_: BASE_COMPANY)
    monkeypatch.setattr(access, "_has_equipment_grant", lambda *_: True)
    monkeypatch.setattr("backend.inventory_v3.require_inventory_v3_schema", lambda *_: None)
    monkeypatch.setattr("backend.inventory_v3.rinse_sharing_allowed", lambda *_: True)
    monkeypatch.setattr("backend.inventory_access.load_inventory_grants", lambda *_: set())
    assert all(access._my_modules(Mock(), RINSE).values())

    monkeypatch.setattr("backend.inventory_access.load_inventory_grants", lambda *_: {"inventory.dashboard.view"})
    assert not access._my_modules(Mock(), RINSE)["inventory"]
    monkeypatch.setattr("backend.inventory_access.load_inventory_grants", lambda *_: {"inventory.rinse.view"})
    monkeypatch.setattr("backend.inventory_v3.rinse_sharing_allowed", lambda *_: False)
    assert access._my_modules(Mock(), RINSE)["inventory"]
    assert not access._my_modules(
        Mock(), RINSE, config=change(config, "modules", "inventory", False)
    )["inventory"]

    monkeypatch.setattr(access, "_entitlements", lambda *_: [{"module_key": "dashboard", "enabled": 1}])
    assert not any(access._my_modules(Mock(), RINSE).values())
    monkeypatch.setattr(access, "_entitlements", lambda *_: BASE_COMPANY)
    assert not any(access._my_modules(Mock(), {**RINSE, "user_id": 42}).values())


@pytest.mark.parametrize("entitled, granted, expected", [(True, True, True), (False, True, False), (True, False, False)])
def test_equipment_is_independent_and_requires_explicit_tenant_grant(entitled, granted, expected, monkeypatch):
    cursor = Mock()
    changed_at = datetime(2026, 12, 12)
    cursor.fetchone.side_effect = [stored(enabled_config()), {} if granted else None, {"changed_at": changed_at}]
    cursor.fetchall.return_value = [{"module_key": MODULE, "enabled": entitled}]
    monkeypatch.setattr(access, "table_exists", lambda *args: False)
    scope = access.equipment_scope(cursor, RINSE)
    assert (scope is not None) is expected
    if expected:
        assert scope == {"phone_numbers": [2, 4], "viewer_user_id": 41,
                         "shared_since": {2: changed_at, 4: changed_at}, "include_history": False}
        sql, params = cursor.execute.call_args_list[2].args
        assert "r.organization_id=u.organization_id" in sql
        assert "recording_equipment.status.view" not in params
        assert params == (access.EQUIPMENT_ROLE, access.EQUIPMENT_PARTNER_PERMISSION, 3, 41)
    cursor.reset_mock()
    assert access.equipment_scope(cursor, {**RINSE, "roles": ["RINSE", "ADMIN"]}) is None
    assert access.equipment_scope(cursor, {**RINSE, "organization_id": 1}) is None
    cursor.execute.assert_not_called()


def test_audit_changed_at_converts_utc_to_eastern():
    cursor = Mock()
    cursor.fetchall.return_value = [
        {
            "version": 1, "actor_name": "Operator", "changed_at": datetime(2026, 11, 1, 6, 30),
            "previous_json": json.dumps(access.default_config()),
            "current_json": json.dumps(enabled_config()),
        },
    ]
    assert access._history(cursor) == [
        {
            "version": 1, "actor_name": "Operator", "changed_at": "2026-11-01T01:30:00-05:00",
            "previous": access.default_config(), "current": enabled_config(),
        },
    ]


@pytest.fixture
def db(request):
    keys = ("HOST", "PORT", "SERVER_UUID", "DATABASE", "USER", "PASSWORD")
    config = {k: os.environ.get(f"TEST_MYSQL_{k}") for k in keys}
    if not any(config.values()):
        pytest.skip("explicit isolated Recording Equipment database not supplied")
    schema = "laundry_test_recording_equipment"
    assert all(config.values()) and config["DATABASE"] == schema
    assert config["HOST"] in ("127.0.0.1", "::1") and config["USER"] != "root"
    assert 1 <= int(config["PORT"]) <= 65535
    expected_uuid = UUID(config["SERVER_UUID"])
    assert expected_uuid.int

    def connect():
        connection = mysql.connector.connect(
            host=config["HOST"], port=int(config["PORT"]), database=schema,
            user=config["USER"], password=config["PASSWORD"], connection_timeout=3,
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT @@GLOBAL.server_uuid, DATABASE()")
                assert cursor.fetchone() == (str(expected_uuid), schema)
            connection.rollback()
            return connection
        except BaseException:
            connection.close()
            raise

    lock_db = connect()
    request.addfinalizer(lock_db.close)
    with lock_db.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 10)", (schema,))
        assert cursor.fetchone() == (1,), "Another process is using the isolated Recording Equipment schema"
        cursor.execute("SHOW TABLES")
        assert not cursor.fetchall(), "Expected an empty, dedicated Recording Equipment test schema"

    def cleanup():
        with connect() as connection, connection.cursor() as cursor:
            for table in (
                access.DASHBOARD_WINDOWS, access.AUDIT_TABLE, access.CONFIG_TABLE,
                "tenant_entitlements", "role_permissions", "permissions", "user_roles", "roles",
                "users", "organizations",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS `{table}`")

    request.addfinalizer(cleanup)

    with connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """CREATE TABLE organizations (
               id INT PRIMARY KEY, slug VARCHAR(50), display_name VARCHAR(50), active BOOLEAN)"""
        )
        cursor.execute("INSERT INTO organizations VALUES (1,'washpro','Washpro',1),(3,'veewash','VeeWash',1)")
        cursor.execute(
            """CREATE TABLE users (
               id INT PRIMARY KEY, organization_id INT, active BOOLEAN,
               username VARCHAR(80), display_name VARCHAR(80))"""
        )
        cursor.execute(
            """INSERT INTO users VALUES
               (10,3,1,'admin','Company Admin'), (11,1,1,'washadmin','Washpro Admin'),
               (41,3,1,'rinse.local','Local Rinse'), (42,3,1,'rinse.global','Global Rinse'),
               (43,3,1,'mixed','Mixed'), (44,3,0,'inactive','Inactive'),
               (45,1,1,'washrinse','Washpro Rinse'), (46,3,1,'','Unnamed')"""
        )
        cursor.execute(
            """CREATE TABLE roles (
               id INT AUTO_INCREMENT PRIMARY KEY, organization_id INT, code VARCHAR(80),
               name VARCHAR(100), is_system BOOLEAN DEFAULT 0, UNIQUE (organization_id,code))"""
        )
        cursor.execute(
            """INSERT INTO roles (id,organization_id,code) VALUES
               (1,0,'RINSE'),(2,3,'RINSE'),(3,3,'ADMIN'),(4,1,'ADMIN')"""
        )
        cursor.execute("CREATE TABLE user_roles (user_id INT, role_id INT, PRIMARY KEY (user_id,role_id))")
        cursor.execute(
            """INSERT INTO user_roles VALUES
               (10,3),(11,4),(41,2),(42,1),(43,2),(43,3),(44,2),(45,1),(46,2)"""
        )
        cursor.execute(
            """CREATE TABLE permissions (
               id INT AUTO_INCREMENT PRIMARY KEY, perm_key VARCHAR(100) UNIQUE, description VARCHAR(255))"""
        )
        cursor.execute("CREATE TABLE role_permissions (role_id INT, permission_id INT, PRIMARY KEY (role_id,permission_id))")
        cursor.execute(
            """CREATE TABLE tenant_entitlements
               (organization_id INT, module_key VARCHAR(100), enabled BOOLEAN, PRIMARY KEY (organization_id,module_key))"""
        )
        cursor.executemany(
            "INSERT INTO tenant_entitlements VALUES (3,%s,%s)",
            [(row["module_key"], row["enabled"]) for row in BASE_COMPANY],
        )
        for name in ("external_partner_access_v1.sql", "external_partner_equipment_dashboard_v2.sql"):
            migration = Path(__file__).parents[1] / "sql" / name
            for _ in range(2):
                cursor.execute(migration.read_text())
                for _result in cursor.fetchsets():
                    pass
        cursor.execute(f"SELECT COUNT(*) FROM {access.CONFIG_TABLE}")
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT COUNT(*) FROM role_permissions")
        assert cursor.fetchone()[0] == 0
        cursor.execute(f"SELECT COUNT(*) FROM {access.DASHBOARD_WINDOWS}")
        assert cursor.fetchone()[0] == 0
        connection.commit()
    invalidate_schema_cache()
    return connect


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(access, "get_db", db)
    application = Flask(__name__)
    application.config["TESTING"] = True

    def require_user(cursor):
        cursor.execute(
            """SELECT id AS user_id, organization_id, username, display_name
               FROM users WHERE id=%s AND active=1""",
            (request.headers.get("X-Test-User", "10"),),
        )
        me = cursor.fetchone()
        if not me:
            return None, jsonify({"error": "Unauthorized"}), 401
        cursor.execute(
            """SELECT r.code FROM user_roles ur JOIN roles r ON r.id=ur.role_id
               WHERE ur.user_id=%s""", (me["user_id"],),
        )
        me["roles"] = [row["code"] for row in cursor.fetchall()]
        return me, None, None

    def require_admin(cursor):
        me, error, status = require_user(cursor)
        if error is None and "ADMIN" not in me["roles"]:
            return None, jsonify({"error": "Forbidden"}), 403
        return me, error, status

    access.register_external_partner_access_routes(
        application, require_user=require_user, require_admin=require_admin,
    )
    return application.test_client()


def put(client, config, version=0, **updates):
    return client.put(
        access.ADMIN_PATH,
        json={"company_id": 3, "partner_key": "rinse", "config": config, "version": version, **updates},
    )


def my_modules(client, user_id):
    return client.get(access.ME_PATH, headers={"X-Test-User": str(user_id)}).get_json()["modules"]


def test_mysql_admin_save_revision_and_audit(db, client):
    with db() as connection, connection.cursor() as cursor:
        cursor.executemany(
            f"INSERT INTO {access.CONFIG_TABLE} (organization_id,partner_key,config_json,version) VALUES (%s,%s,%s,1)",
            [(1, "rinse", json.dumps(access.default_config())), (3, "other", json.dumps(access.default_config()))],
        )
        connection.commit()
    initial = client.get(access.ADMIN_PATH)
    assert initial.status_code == 200 and initial.headers["Cache-Control"] == "no-store"
    initial = initial.get_json()
    assert initial["companies"] == [{"id": 3, "name": "VeeWash"}]
    assert initial["partners"] == [{"key": "rinse", "label": "Rinse"}]
    assert [row["id"] for row in initial["accounts"]] == [42, 41]
    assert initial["version"] == 0 and initial["history"] == []
    for account_id in (43, 44, 45, 46, 999):
        assert put(client, enabled_config(accounts=(account_id,))).status_code == 400
    assert put(client, enabled_config(), company_id=1).status_code == 403
    assert put(client, enabled_config(), partner_key="other").status_code == 400
    assert client.get(access.ADMIN_PATH, headers={"X-Test-User": "11"}).status_code == 403
    assert client.get(access.ADMIN_PATH, headers={"X-Test-User": "41"}).status_code == 403
    assert client.get(access.ADMIN_PATH, headers={"X-Test-User": "999"}).status_code == 401
    assert client.get(access.ME_PATH, headers={"X-Test-User": "45"}).status_code == 404

    cfg = enabled_config(accounts=(42, 41))
    saved = put(client, cfg)
    assert saved.status_code == 200
    saved = saved.get_json()
    assert saved["version"] == 1 and saved["config"] == enabled_config(accounts=(41, 42))
    assert saved["history"][0]["actor_name"] == "Company Admin"
    assert saved["history"][0]["previous"] == initial["config"]
    assert saved["history"][0]["current"] == saved["config"]
    assert saved["effective_visibility"][MODULE]
    assert all(account["effective_modules"] == my_modules(client, account["id"]) for account in saved["accounts"])
    assert put(client, cfg, version=1).get_json()["history"] == saved["history"]
    stale = put(client, access.default_config())
    assert stale.status_code == 409 and stale.get_json()["version"] == 1
    with db() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT actor_user_id, ABS(TIMESTAMPDIFF(SECOND,changed_at,UTC_TIMESTAMP())) FROM {access.AUDIT_TABLE}")
        actor_id, elapsed = cursor.fetchone()
        assert actor_id == 10 and elapsed < 30
        cursor.execute(
            f"""SELECT organization_id,partner_key,config_json,version FROM {access.CONFIG_TABLE}
                WHERE organization_id<>3 OR partner_key<>'rinse' ORDER BY organization_id"""
        )
        assert [(oid, key, json.loads(config), version) for oid, key, config, version in cursor.fetchall()] == [
            (1, "rinse", access.default_config(), 1), (3, "other", access.default_config(), 1),
        ]


def test_mysql_scope_obeys_roster_role_company_entitlement_and_revocation(db, client):
    assert put(client, enabled_config(accounts=(41, 42), equipment_accounts=(41,))).status_code == 200
    assert my_modules(client, 41)[MODULE]
    assert my_modules(client, 42)["performance"]
    assert not my_modules(client, 42)[MODULE]  # A global role alone is not the equipment grant.
    assert client.get(access.ME_PATH, headers={"X-Test-User": "43"}).status_code == 404
    with db() as connection, connection.cursor() as cursor:
        cursor.execute("INSERT INTO user_roles (user_id, role_id) VALUES (41,3)")
        connection.commit()
        assert not any(my_modules(client, 41).values())
        cursor.execute("DELETE FROM user_roles WHERE user_id=41 AND role_id=3")
        cursor.execute("UPDATE organizations SET active=0 WHERE id=3")
        connection.commit()
        assert not my_modules(client, 41)[MODULE]
        cursor.execute("UPDATE organizations SET active=1 WHERE id=3")
        connection.commit()
    old_shape = enabled_config(accounts=(41, 42))
    old_shape["equipment"].pop("account_ids")
    old_shape["equipment"].pop("include_history")
    old_shape["equipment"]["customer_key"] = "rinse"
    assert put(client, old_shape, version=1).status_code == 400
    assert not my_modules(client, 42)[MODULE]
    with db() as connection, connection.cursor(dictionary=True) as cursor:
        assert access.equipment_scope(cursor, RINSE)["phone_numbers"] == [2, 4]
        assert access.equipment_scope(cursor, {**RINSE, "organization_id": 1}) is None
        cursor.execute("UPDATE tenant_entitlements SET enabled=0 WHERE organization_id=3 AND module_key=%s", (MODULE,))
        connection.commit()
    assert not my_modules(client, 41)[MODULE]
    with db() as connection, connection.cursor(dictionary=True) as cursor:
        assert access.equipment_scope(cursor, RINSE) is None
        cursor.execute("UPDATE tenant_entitlements SET enabled=1 WHERE organization_id=3 AND module_key=%s", (MODULE,))
        connection.commit()
    assert put(client, enabled_config(accounts=(42,), equipment_accounts=(41,)), version=1).status_code == 200
    assert my_modules(client, 41)[MODULE]
    assert not my_modules(client, 41)["performance"]
    assert put(client, enabled_config(accounts=(42,)), version=2).status_code == 200
    assert not any(my_modules(client, 41).values())
    assert my_modules(client, 42)[MODULE]  # Equipment can grant to a pure global RINSE account.
    assert put(client, access.default_config(), version=3).status_code == 200
    assert my_modules(client, 41)["performance"]
    assert not my_modules(client, 41)[MODULE]
    with db() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT user_id,role_id FROM user_roles ORDER BY user_id,role_id")
        assert cursor.fetchall() == [(10, 3), (11, 4), (41, 2), (42, 1), (43, 2), (43, 3), (44, 2), (45, 1), (46, 2)]


def test_mysql_audit_paginates_and_keeps_company_boundary(client, monkeypatch):
    monkeypatch.setattr(access, "HISTORY_LIMIT", 1)
    assert put(client, enabled_config()).status_code == 200
    assert put(client, access.default_config(), version=1).status_code == 200
    latest = client.get(access.ADMIN_PATH).get_json()
    assert [entry["version"] for entry in latest["history"]] == [2]
    assert latest["history_next_before"] == 2
    endpoint = f"{access.ADMIN_PATH}/history"
    query = {"company_id": 3, "partner_key": "rinse", "before_version": 2}
    older = client.get(endpoint, query_string=query)
    assert older.status_code == 200
    assert [entry["version"] for entry in older.json["history"]] == [1]
    assert older.json["history_next_before"] is None
    assert client.get(endpoint, query_string={**query, "company_id": 1}).status_code == 403
    assert client.get(endpoint, query_string=query, headers={"X-Test-User": "41"}).status_code == 403


def test_mysql_missing_audit_rolls_back_and_missing_config_preserves_legacy(db, client):
    with db() as connection, connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE {access.AUDIT_TABLE}")
        connection.commit()
    assert put(client, enabled_config()).status_code == 503
    with db() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM {access.CONFIG_TABLE}")
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT id FROM roles WHERE code=%s", (access.EQUIPMENT_ROLE,))
        assert cursor.fetchone() is None
        cursor.execute("SELECT COUNT(*) FROM role_permissions")
        assert cursor.fetchone()[0] == 0
        cursor.execute(f"SELECT COUNT(*) FROM {access.DASHBOARD_WINDOWS}")
        assert cursor.fetchone()[0] == 0
        cursor.execute(f"DROP TABLE {access.CONFIG_TABLE}")
        connection.commit()
    assert my_modules(client, 41)["performance"]
    assert not my_modules(client, 41)[MODULE]
    assert client.get(access.ADMIN_PATH).get_json()["available"] is False
    assert put(client, enabled_config()).status_code == 503


def dashboard_scope(db, viewer=41):
    with db() as connection, connection.cursor(dictionary=True) as cursor:
        return access.equipment_scope(cursor, {**RINSE, "user_id": viewer})


def test_mysql_history_windows_follow_each_uninterrupted_viewer_and_phone(db, client):
    original = enabled_config(accounts=(41,), phones=(2, 4))
    assert put(client, original).status_code == 200
    before = dashboard_scope(db)
    assert not before["include_history"] and before["phone_numbers"] == [2, 4]
    assert dashboard_scope(db, 42) is None

    updated = enabled_config(accounts=(41, 42), phones=(2, 6), include_history=True)
    assert put(client, updated, version=1).status_code == 200
    first, second = dashboard_scope(db), dashboard_scope(db, 42)
    assert first["include_history"] and second["include_history"]
    assert first["shared_since"][2] == before["shared_since"][2] < second["shared_since"][2]
    assert first["shared_since"][6] > before["shared_since"][4]

    # Clearing a phone removes its cutoff. Adding it back does not expose
    # assignments created in the gap or revive the previous window.
    readded = change(updated, "equipment", "phone_numbers", [2, 4, 6])
    assert put(client, readded, version=2).status_code == 200
    first = dashboard_scope(db)
    assert first["shared_since"][4] > before["shared_since"][4]
    assert first["shared_since"][2] == before["shared_since"][2]

    assert put(client, change(readded, "modules", MODULE, False), version=3).status_code == 200
    assert dashboard_scope(db) is None
    assert put(client, readded, version=4).status_code == 200
    assert all(at > first["shared_since"][phone] for phone, at in dashboard_scope(db)["shared_since"].items())


def test_mysql_legacy_config_keeps_roster_and_defaults_to_no_history(db, client):
    legacy = enabled_config()
    legacy["equipment"].pop("include_history")
    legacy["equipment"]["customer_key"] = "rinse"
    assert put(client, legacy).status_code == 200
    audited = datetime(2026, 12, 12, 3, 4, 5)
    with db() as connection, connection.cursor() as cursor:
        # Model the deployed v1 document and its original audit with no v2 windows.
        cursor.execute(f"DELETE FROM {access.DASHBOARD_WINDOWS}")
        cursor.execute(f"UPDATE {access.CONFIG_TABLE} SET config_json=%s", (json.dumps(legacy),))
        cursor.execute(f"UPDATE {access.AUDIT_TABLE} SET changed_at=%s, current_json=%s", (audited, json.dumps(legacy)))
        connection.commit()

    assert client.get(access.ADMIN_PATH).json["config"] == enabled_config()
    assert dashboard_scope(db)["shared_since"] == {2: audited, 4: audited}
    assert not dashboard_scope(db)["include_history"]
    assert put(client, enabled_config(include_history=True), version=1).status_code == 200
    assert dashboard_scope(db)["shared_since"] == {2: audited, 4: audited}
    assert dashboard_scope(db)["include_history"]
    # A cached pre-correction client must not reset an explicitly chosen history setting.
    assert put(client, legacy, version=2).json["version"] == 2
    assert dashboard_scope(db)["include_history"]
