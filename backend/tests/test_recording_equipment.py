"""Recording Equipment release gate.

To exercise MySQL, explicitly set TEST_MYSQL_{HOST,PORT,SERVER_UUID,DATABASE,
USER,PASSWORD}. Use an empty disposable laundry_test_recording_equipment
schema and an account restricted to it. Never load app credentials.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import mysql.connector
import pytest
from flask import Flask, jsonify, request as flask_request

from backend import employee_pin_hub as hub
from backend import recording_equipment as store
from backend import recording_equipment_routes as routes
from backend import recording_equipment_permissions as perms
from backend.business_time import ET
from backend.employee_mobile_pin_access import (
    PEOPLE_MOBILE_PIN_ACCESS_KEYS,
    ensure_employee_mobile_pin_access_tables,
    manager_mobile_pin_access_payload,
    mobile_pin_access_grants_from_body,
    save_employee_mobile_pin_access,
)
from backend.ta_helpers import invalidate_schema_cache
from backend.tenant_entitlements import effective_company_module, new_company_module_map, resolve_tenant_modules


@pytest.mark.parametrize("rows", [[], [{"module_key": "tasks", "enabled": 1}]])
def test_missing_entitlement_stays_off(rows):
    assert not resolve_tenant_modules(rows, [store.MODULE])[store.MODULE]
    assert not effective_company_module(rows, store.MODULE)
    assert not new_company_module_map([store.MODULE])[store.MODULE]


def test_pin_request_preflight_allows_hub_token():
    from backend.app import _cors_origins_config, app

    origins = _cors_origins_config()
    origin = origins[0] if isinstance(origins, list) and origins[0] != "*" else "http://localhost:5173"
    response = app.test_client().options(
        routes.EMPLOYEE_PATH + "/check-in",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-pin-hub-token",
        },
    )
    assert response.status_code == 200
    assert "x-pin-hub-token" in response.headers["Access-Control-Allow-Headers"].lower()


@pytest.fixture
def lab(monkeypatch, request):
    keys = ("HOST", "PORT", "SERVER_UUID", "DATABASE", "USER", "PASSWORD")
    config = {k: os.environ.get(f"TEST_MYSQL_{k}") for k in keys}
    if not any(config.values()):
        pytest.skip("explicit isolated Recording Equipment database not supplied")
    assert all(config.values()), "Incomplete isolated Recording Equipment DB configuration"
    assert config["HOST"] in ("127.0.0.1", "::1")
    assert 1 <= int(config["PORT"]) <= 65535
    expected_uuid = UUID(config["SERVER_UUID"])
    assert expected_uuid.int
    schema = "laundry_test_recording_equipment"
    assert config["DATABASE"] == schema
    assert config["USER"] != "root"

    def connect():
        db = mysql.connector.connect(
            host=config["HOST"], port=int(config["PORT"]), user=config["USER"],
            password=config["PASSWORD"], database=schema, connection_timeout=3,
        )
        try:
            with db.cursor() as cur:
                cur.execute("SELECT @@GLOBAL.server_uuid, DATABASE()")
                assert cur.fetchone() == (str(expected_uuid), schema)
            db.rollback()
            return db
        except BaseException:
            db.close()
            raise

    lock_db = connect()
    request.addfinalizer(lock_db.close)
    with lock_db.cursor() as cur:
        cur.execute("SELECT GET_LOCK(%s, 10)", (schema,))
        assert cur.fetchone() == (1,), "Another process is using the Recording Equipment test schema"
        cur.execute("SHOW TABLES")
        assert not cur.fetchall(), "Expected an empty, dedicated Recording Equipment test schema"

    try:
        with connect() as db, db.cursor(dictionary=True) as cur:
            cur.execute(
                """CREATE TABLE users (
                   id INT PRIMARY KEY, organization_id INT NOT NULL,
                   username VARCHAR(80), display_name VARCHAR(80), active TINYINT NOT NULL)"""
            )
            cur.execute("""CREATE TABLE roles (
                         id INT PRIMARY KEY, organization_id INT, code VARCHAR(64), name VARCHAR(64))""")
            cur.execute("""CREATE TABLE payroll_profiles (
                           user_id INT PRIMARY KEY, first_name VARCHAR(80), last_name VARCHAR(80),
                           active TINYINT, termination_date DATE NULL)""")
            cur.execute("CREATE TABLE user_roles (user_id INT, role_id INT)")
            cur.execute(
                """CREATE TABLE permissions (id INT AUTO_INCREMENT PRIMARY KEY,
                   perm_key VARCHAR(191) UNIQUE, description VARCHAR(255))"""
            )
            cur.execute("CREATE TABLE role_permissions (role_id INT, permission_id INT)")
            cur.execute(
                """CREATE TABLE tenant_entitlements (
                   organization_id INT NOT NULL, module_key VARCHAR(64) NOT NULL,
                   enabled TINYINT NOT NULL, PRIMARY KEY (organization_id, module_key))"""
            )
            cur.execute(
                """CREATE TABLE shift_sessions (
                   id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL,
                   status VARCHAR(16) NOT NULL, net_work_seconds INT)"""
            )
            cur.execute("CREATE TABLE payroll_sentinel (id INT PRIMARY KEY, cents INT)")
            cur.execute("INSERT INTO payroll_sentinel VALUES (1, 14250)")
            for oid in (1, 3):
                for n in (1, 2, 3, 4, 5, 6):
                    cur.execute(
                        "INSERT INTO users VALUES (%s, %s, %s, %s, 1)",
                        (oid * 10 + n, oid, f"user{n}", f"{oid} Employee {n}"),
                    )
                    if n < 6:
                        cur.execute("INSERT INTO payroll_profiles (user_id,first_name,last_name,active) VALUES (%s,%s,%s,1)",
                                    (oid * 10 + n, f"Payroll{n}", f"Tenant{oid}"))
            ensure_employee_mobile_pin_access_tables(cur)
            for oid in (1, 3):
                # Exercise the migrations with existing tenant ADMIN memberships.
                cur.execute("INSERT INTO roles VALUES (%s, %s, 'ADMIN', 'Existing admin')", (oid * 10 + 6, oid))
                cur.execute("INSERT INTO user_roles VALUES (%s, %s)", (oid * 10 + 6, oid * 10 + 6))
                cur.execute("INSERT INTO employee_mobile_pin_access (organization_id, user_id) VALUES (%s, %s)",
                            (oid, oid * 10 + 1))
            for _ in range(2):
                for version in (1, 2, 3):
                    migration = Path(__file__).parents[1] / "sql" / f"recording_equipment_v{version}.sql"
                    cur.execute(migration.read_text())
                    for _result in cur.fetchsets():
                        pass
            cur.execute("SELECT perm_key FROM permissions")
            assert {row["perm_key"] for row in cur.fetchall()} == perms.PERMISSION_KEYS
            cur.execute("SELECT role_id FROM role_permissions")
            assert cur.fetchall() == []
            cur.execute("SELECT allow_recording_equipment FROM employee_mobile_pin_access ORDER BY organization_id")
            assert cur.fetchall() == [{"allow_recording_equipment": 0}] * 2
            for oid in (1, 3):
                for n, code, grant in (
                    (3, "SUPERVISOR", perms.VIEW),
                    (4, "ADMIN", perms.MANAGE),
                    (5, "OPS", perms.RETURNS),
                ):
                    uid = oid * 10 + n
                    cur.execute("INSERT INTO roles VALUES (%s, %s, %s, %s)", (uid, oid, code, code))
                    cur.execute("INSERT INTO user_roles VALUES (%s, %s)", (uid, uid))
                    if grant:
                        cur.execute(
                            "INSERT INTO role_permissions SELECT %s,id FROM permissions WHERE perm_key=%s",
                            (uid, grant),
                        )
                # A mislinked role from the other tenant must grant nothing.
                cur.execute("INSERT INTO user_roles VALUES (%s,%s)", (oid * 10 + 6, (4 - oid) * 10 + 3))
            db.commit()
        invalidate_schema_cache()

        app = Flask(__name__)
        app.config.update(SECRET_KEY="recording-equipment-local-test", TESTING=True)

        # Isolate the route's actual role gate from the unrelated login system.
        def require_user(_cursor):
            token = flask_request.headers.get("Authorization")
            users = {"employee": {"user_id": 11, "organization_id": 1, "roles": ["FOLDER"]}}
            for oid, slug in ((1, "washpro"), (3, "veewash")):
                for n, profile in ((3, "manager"), (4, "admin"), (5, "returns"), (6, "unrelated")):
                    users[f"{slug}-{profile}"] = {
                        "user_id": oid * 10 + n, "organization_id": oid,
                        "display_name": f"{slug} {profile}",
                        "roles": ["ADMIN"],
                    }
            if token not in users:
                return None, jsonify({"error": "Unauthorized"}), 401
            return users[token], None, None

        monkeypatch.setattr(routes, "get_db", connect)
        routes.register_recording_equipment_routes(app, require_user=require_user)
        yield app, connect
    finally:
        invalidate_schema_cache()
        with connect() as db, db.cursor() as cur:
            for table in (
                store.RESERVATION_AUDIT, store.REGISTER, store.TABLE, "role_permissions", "permissions", "user_roles", "roles",
                "shift_sessions", "payroll_sentinel", "tenant_entitlements", "users",
                "payroll_profiles",
                "employee_mobile_pin_access", "employee_mobile_pin_access_backfill",
                "employee_mobile_pin_access_migrations",
            ):
                cur.execute(f"DROP TABLE IF EXISTS `{table}`")


def _enable(connect, oid, enabled=True):
    with connect() as db, db.cursor() as cur:
        cur.execute(
            "REPLACE INTO tenant_entitlements VALUES (%s, %s, %s)",
            (oid, store.MODULE, enabled),
        )
        db.commit()


def _grant(connect, oid, uid, *, clock=False, allow=True):
    with connect() as db, db.cursor(dictionary=True) as cur:
        body = dict.fromkeys(PEOPLE_MOBILE_PIN_ACCESS_KEYS, False)
        body.update(recording_equipment=allow, clock_in_required={store.MODULE: clock})
        save_employee_mobile_pin_access(
            cur, oid, uid, grants=mobile_pin_access_grants_from_body(body), actor_user_id=99,
        )
        db.commit()


def _headers(app, oid, uid):
    with app.app_context():
        token = hub.issue_hub_session_token(organization_id=oid, employee_id=uid)
    return {"X-Pin-Hub-Token": token}


def _collect(client, headers, phone, request_id=None):
    return client.post(
        routes.EMPLOYEE_PATH + "/check-in", headers=headers,
        json={"phone_number": phone, "request_id": request_id or str(uuid4())},
    )


def _return(client, headers, assignment_id):
    return client.post(
        routes.EMPLOYEE_PATH + "/check-out", headers=headers,
        json={"assignment_id": assignment_id},
    )


def _auth(oid, profile):
    return {"Authorization": f"{'washpro' if oid == 1 else 'veewash'}-{profile}"}


def _management(client, oid, url=None):
    return client.get(url or routes.MANAGEMENT_PATH, headers=_auth(oid, "manager"))


def test_register_seed_is_exactly_scoped_and_preserves_existing_mapping(lab):
    _, connect = lab
    with connect() as db, db.cursor() as cur:
        cur.execute(
            """INSERT INTO recording_equipment_register
               (organization_id,phone_number,recording_username,serial_number,active)
               VALUES (1,2,'already-mapped','original-serial',0), (2,1,NULL,NULL,0)"""
        )
        db.commit()
        cur.execute("SELECT * FROM role_permissions ORDER BY role_id, permission_id")
        role_grants = cur.fetchall()
        seed = Path(__file__).parents[1] / "sql" / "recording_equipment_register_seed_v1.sql"
        for _ in range(2):
            cur.execute(seed.read_text())
            for _result in cur.fetchsets():
                pass
        cur.execute(
            """SELECT organization_id,phone_number,recording_username,serial_number,active
               FROM recording_equipment_register ORDER BY organization_id,phone_number"""
        )
        expected = [(oid, n, None, None, 1) for oid in (1, 3) for n in range(1, 21)]
        expected[1] = (1, 2, "already-mapped", "original-serial", 0)
        expected.insert(20, (2, 1, None, None, 0))
        assert cur.fetchall() == expected
        cur.execute("SELECT * FROM role_permissions ORDER BY role_id, permission_id")
        assert cur.fetchall() == role_grants
        cur.execute("SELECT organization_id FROM tenant_entitlements")
        assert cur.fetchall() == []
        cur.execute("SELECT organization_id, allow_recording_equipment, clock_in_required_json "
                    "FROM employee_mobile_pin_access ORDER BY organization_id")
        assert cur.fetchall() == [(1, 0, None), (3, 0, None)]
        cur.execute("SELECT id FROM recording_equipment_assignments")
        assert cur.fetchall() == []


@pytest.mark.parametrize("oid,other", [(1, 3), (3, 1)])
def test_permissions_clock_out_return_and_company_history(lab, monkeypatch, oid, other):
    app, connect = lab
    uid, coworker = oid * 10 + 1, oid * 10 + 2
    other_uid = other * 10 + 1
    client = app.test_client()
    employee, peer = _headers(app, oid, uid), _headers(app, oid, coworker)
    outsider = _headers(app, other, other_uid)
    assert client.get(routes.EMPLOYEE_PATH).status_code == 401
    assert client.get(routes.EMPLOYEE_PATH, headers={"X-Pin-Hub-Token": "invalid"}).status_code == 401
    assert client.get(routes.MANAGEMENT_PATH, headers={"Authorization": "employee"}).status_code == 403
    assert client.get(routes.MANAGEMENT_PATH, headers=employee).status_code == 401
    assert _management(client, oid).status_code == 403
    assert client.get(routes.EMPLOYEE_PATH, headers=employee).status_code == 403
    _enable(connect, oid, False)
    _grant(connect, oid, uid, clock=True)
    assert _collect(client, employee, 1).get_json()["code"] == "module_disabled"
    _enable(connect, oid)
    assert _management(client, other).status_code == 403
    assert client.get(routes.EMPLOYEE_PATH, headers=peer).get_json()["code"] == "access_denied"
    bad_company = _headers(app, oid, other_uid)
    assert client.get(routes.EMPLOYEE_PATH, headers=bad_company).status_code == 403

    assert not client.get(routes.EMPLOYEE_PATH, headers=employee).get_json()["can_check_in"]
    assert _collect(client, employee, 1).get_json()["code"] == "clock_in_required"
    _enable(connect, other)
    _grant(connect, other, other_uid)
    _grant(connect, oid, coworker)

    # Keep PIN identity, token signing, entitlement/access and launcher gating real;
    # stub only the unrelated kiosk services.
    clock_state = {"clocked_in": False}
    monkeypatch.setattr(hub, "payroll_profiles_active", lambda *_: True)
    monkeypatch.setattr(hub, "fetch_organization_by_slug", lambda *_: {"id": oid})
    monkeypatch.setattr(hub, "is_rate_limited", lambda *_: False)
    monkeypatch.setattr(hub, "record_pin_attempt", lambda *_: None)
    monkeypatch.setattr(hub, "load_pin_menu_settings", lambda *_: {"features": {store.MODULE: False}})
    monkeypatch.setattr(hub, "resolve_user_by_attendance_pin", lambda *_, **_kw: {"id": uid})
    monkeypatch.setattr(hub, "attendance_snapshot_for_hub", lambda *_, **_kw: clock_state)

    def launcher():
        with app.app_context(), connect() as db:
            payload, code = hub.perform_pin_hub_open(db, "company", "1234", None, "127.0.0.1")
        assert code == 200
        assert store.MODULE in payload["feature_order"]
        return payload["features"][store.MODULE]

    assert launcher()["disabled"]
    with connect() as db, db.cursor() as cur:
        cur.execute("INSERT INTO shift_sessions (user_id,status) VALUES (%s,'active')", (uid,))
        db.commit()
    clock_state["clocked_in"] = True
    assert not launcher().get("disabled")
    for phone in (0, 21, True, 1.5, "1"):
        assert _collect(client, employee, phone).status_code == 400
    req = str(uuid4())
    assignment = _collect(client, employee, 20, req).get_json()["assignment"]
    assert assignment["phone_number"] == 20
    assert assignment["collected_at"].endswith(("-04:00", "-05:00"))
    assert _collect(client, employee, 20, req).get_json()["assignment"] == assignment
    assert _collect(client, employee, 19, req).get_json()["code"] == "request_conflict"
    assert _collect(client, peer, 20).get_json()["code"] == "phone_unavailable"
    assert _collect(client, employee, 19).get_json()["code"] == "already_assigned"
    assert _collect(client, outsider, 20).status_code == 200
    assert _return(client, peer, assignment["id"]).status_code == 404
    assert _return(client, outsider, assignment["id"]).status_code == 404
    assert client.get(routes.EMPLOYEE_PATH, headers=peer).get_json()["occupied_phone_numbers"] == [20]
    board = _management(client, oid).get_json()
    assert board["current"][0]["employee_name"] == f"{oid} Employee 1"
    assert len(board["history"]) == 1

    with connect() as db, db.cursor() as cur:
        cur.execute("UPDATE shift_sessions SET status='completed', net_work_seconds=3600 WHERE user_id=%s", (uid,))
        db.commit()
    clock_state["clocked_in"] = False
    assert launcher()["has_active_assignment"] and not launcher().get("disabled")
    returned = _return(client, employee, assignment["id"]).get_json()
    receipt = returned.pop("returned_assignment")
    assert returned == {
        "assignment": None, "can_check_in": False, "occupied_phone_numbers": [],
        "inactive_phone_numbers": [], "reserved_phone_numbers": [],
    }
    assert receipt["id"] == assignment["id"] and receipt["phone_number"] == 20
    assert receipt["employee_name"] == f"{oid} Employee 1"
    assert receipt["collected_at"] == assignment["collected_at"]
    assert receipt["returned_at"] and receipt["duration_seconds"] >= 0
    assert set(receipt) == {"id", "employee_name", "phone_number", "collected_at", "returned_at", "duration_seconds"}
    assert _return(client, employee, assignment["id"]).get_json()["returned_assignment"] == receipt
    assert _collect(client, employee, 20, req).get_json()["assignment"] is None
    assert launcher()["disabled"]
    board = _management(client, oid).get_json()
    assert board["current"] == []
    assert len(board["history"]) == 1
    assert board["history"][0]["returned_at"].endswith(("-04:00", "-05:00"))
    assert _management(client, other).get_json()["current"][0]["employee_name"] == f"{other} Employee 1"
    assert _collect(client, peer, 20).status_code == 200
    _grant(connect, oid, uid, clock=True, allow=False)
    assert client.get(routes.EMPLOYEE_PATH, headers=employee).status_code == 403
    cross = _management(client, oid, f"{routes.MANAGEMENT_PATH}?organization_id={other}").get_json()
    assert {row["employee_name"] for row in cross["history"]} == {f"{oid} Employee 1", f"{oid} Employee 2"}
    with connect() as db, db.cursor() as cur:
        cur.execute("SELECT user_id,status,net_work_seconds FROM shift_sessions")
        assert cur.fetchall() == [(uid, "completed", 3600)]
        cur.execute("SELECT * FROM payroll_sentinel")
        assert cur.fetchall() == [(1, 14250)]


@pytest.mark.parametrize("oid", [1, 3])
@pytest.mark.parametrize("race", ["same_phone", "same_employee", "same_request"])
def test_concurrent_collection_uses_db_constraints(lab, monkeypatch, oid, race):
    app, connect = lab
    uid = oid * 10 + 1
    _enable(connect, oid)
    _grant(connect, oid, uid)
    _grant(connect, oid, uid + 1)
    first = _headers(app, oid, uid)
    second = _headers(app, oid, uid + 1) if race == "same_phone" else first
    phone = 8 if race == "same_employee" else 7
    req1, req2 = str(uuid4()), str(uuid4())
    if race == "same_request":
        req2 = req1
    insert_barrier = Barrier(2, timeout=10)
    original = store.collect

    def simultaneous_insert(*args):
        insert_barrier.wait()
        return original(*args)

    monkeypatch.setattr(store, "collect", simultaneous_insert)

    def run(headers, number, request_id):
        return _collect(app.test_client(), headers, number, request_id)

    with ThreadPoolExecutor(max_workers=2) as ex:
        a = ex.submit(run, first, 7, req1)
        b = ex.submit(run, second, phone, req2)
        results = [a.result(timeout=15), b.result(timeout=15)]
    expected = [200, 200] if race == "same_request" else [200, 409]
    assert sorted(result.status_code for result in results) == expected
    assert len(_management(app.test_client(), oid).get_json()["history"]) == 1


@pytest.mark.parametrize("oid", [1, 3])
def test_people_old_client_save_preserves_grant_and_clock_choice(lab, oid):
    _, connect = lab
    uid = oid * 10 + 1
    with connect() as db, db.cursor(dictionary=True) as cur:
        assert not manager_mobile_pin_access_payload(cur, oid, uid)[store.MODULE]
        assert not manager_mobile_pin_access_payload(cur, oid, uid + 1)[store.MODULE]
        db.commit()
    _grant(connect, oid, uid, clock=True)
    with connect() as db, db.cursor(dictionary=True) as cur:
        old_grants = {k: False for k in PEOPLE_MOBILE_PIN_ACCESS_KEYS if k != store.MODULE}
        old_grants["clock_in_required"] = {"switch_role": False}
        save_employee_mobile_pin_access(cur, oid, uid, grants=mobile_pin_access_grants_from_body(old_grants))
        db.commit()
        persisted = manager_mobile_pin_access_payload(cur, oid, uid)
        assert persisted[store.MODULE]
        assert persisted["clock_in_required"][store.MODULE]
    _grant(connect, oid, uid, clock=False, allow=False)
    with connect() as db, db.cursor(dictionary=True) as cur:
        persisted = manager_mobile_pin_access_payload(cur, oid, uid)
        assert not persisted[store.MODULE]
        assert not persisted["clock_in_required"][store.MODULE]


def test_paginated_history_timestamps_and_late_return_retry(lab):
    app, connect = lab
    client = app.test_client()
    _enable(connect, 1)
    _grant(connect, 1, 11)
    employee = _headers(app, 1, 11)
    first = _collect(client, employee, 4).get_json()["assignment"]["id"]
    assert _return(client, employee, first).status_code == 200
    with connect() as db, db.cursor() as cur:
        for oid in (1, 3):
            cur.executemany(
                f"""INSERT INTO {store.TABLE}
                    (organization_id, employee_id, employee_name, phone_number, request_id, collected_at, returned_at)
                    VALUES (%s, %s, %s, 3, %s, '2026-07-14 02:00:00', '2026-07-14 03:00:00')""",
                [(oid, oid * 10 + 1, f"Company {oid}", str(uuid4())) for _ in range(52)],
            )
        db.commit()
    new = _collect(client, employee, 4).get_json()["assignment"]["id"]
    assert _return(client, employee, first).get_json()["assignment"]["id"] == new
    page1 = _management(client, 1).get_json()
    assert len(page1["history"]) == 50 and page1["current"][0]["id"] == new
    page2 = _management(client, 1, f"{routes.MANAGEMENT_PATH}?before_id={page1['next_before_id']}").get_json()
    assert len(page2["history"]) == 4 and page2["next_before_id"] is None
    assert page2["history"][0]["collected_at"].startswith("2026-07-13T22:00:00")
    assert page2["history"][0]["collected_at"].endswith("-04:00")
    assert all(row["employee_name"] != "Company 3" for row in page1["history"] + page2["history"])
    assert _management(client, 1, f"{routes.MANAGEMENT_PATH}?before_id=-1").status_code == 400


def test_people_saves_still_work_before_explicit_schema_migration(lab):
    _, connect = lab
    with connect() as db, db.cursor(dictionary=True) as cur:
        cur.execute(f"DROP TABLE {store.TABLE}")
        cur.execute("ALTER TABLE employee_mobile_pin_access DROP COLUMN allow_recording_equipment")
        invalidate_schema_cache()
        body = dict.fromkeys(PEOPLE_MOBILE_PIN_ACCESS_KEYS, False)
        body["inventory"] = True
        save_employee_mobile_pin_access(cur, 1, 11, grants=body)
        db.commit()
        assert manager_mobile_pin_access_payload(cur, 1, 11)["inventory"]
        cur.execute("SHOW COLUMNS FROM employee_mobile_pin_access LIKE 'allow_recording_equipment'")
        assert cur.fetchall() == []
        with pytest.raises(ValueError, match="requires the Recording Equipment migration"):
            save_employee_mobile_pin_access(cur, 1, 11, grants={**body, store.MODULE: True})


def _mapping(client, oid, number, *, active=True, username=None, serial=None, profile="admin", **reservation):
    return client.put(
        f"{routes.MAINTENANCE_PATH}/{number}?organization_id={4 - oid}",
        headers=_auth(oid, profile),
        json={"active": active, "recording_username": username, "serial_number": serial, **reservation},
    )


def _exception(client, oid, assignment_id, reason, profile="returns"):
    return client.post(
        routes.MANAGEMENT_PATH + "/exceptional-return",
        headers=_auth(oid, profile),
        json={"assignment_id": assignment_id, "reason": reason, "organization_id": 4 - oid},
    )


@pytest.mark.parametrize("oid", [1, 3])
def test_register_maintenance_replacement_and_isolation(lab, oid):
    app, connect = lab
    c, other = app.test_client(), 4 - oid
    alice = _headers(app, oid, oid * 10 + 1)
    bob = _headers(app, other, other * 10 + 1)
    for company in (oid, other):
        _enable(connect, company)
        _grant(connect, company, company * 10 + 1)
    assert c.get(routes.MAINTENANCE_PATH).status_code == 401
    for profile in ("manager", "returns", "unrelated"):
        assert c.get(routes.MAINTENANCE_PATH, headers=_auth(oid, profile)).status_code == 403
        assert _mapping(c, oid, 5, profile=profile).status_code == 403
    for profile in ("admin", "returns", "unrelated"):
        assert c.get(routes.MANAGEMENT_PATH, headers=_auth(oid, profile)).status_code == 403
    assert _mapping(c, oid, 21).status_code == 400
    assert _mapping(c, oid, 5, active="false").status_code == 400
    assert _mapping(c, oid, 5, username="x" * 192).status_code == 400
    assert _mapping(c, oid, 5, username=" Recorder ", serial=" Serial-A ").status_code == 200
    assert _mapping(c, oid, 6, username="recorder", serial="different").get_json()["code"] == "mapping_conflict"
    assert _mapping(c, oid, 6, username="different", serial="serial-a").get_json()["code"] == "mapping_conflict"
    assert _mapping(c, other, 5, username="Recorder", serial="Serial-A").status_code == 200
    admin_data = c.get(routes.MAINTENANCE_PATH, headers=_auth(oid, "admin")).get_json()
    assert len(admin_data["phones"]) == 20
    assert admin_data["phones"][4]["recording_username"] == "Recorder"
    assert admin_data["phones"][5]["serial_number"] is None

    assert _mapping(c, oid, 5, active=False, username="Recorder", serial="Serial-A").status_code == 200
    assert c.get(routes.EMPLOYEE_PATH, headers=alice).get_json()["inactive_phone_numbers"] == [5]
    assert _collect(c, alice, 5).get_json()["code"] == "phone_inactive"
    assert _collect(c, bob, 5).status_code == 200
    assert _mapping(c, oid, 5, username="Recorder", serial="Serial-A").status_code == 200
    first = _collect(c, alice, 5).get_json()["assignment"]
    assert "recording_username" not in first and "employee_name" not in first
    assert _mapping(c, oid, 5, username="Recorder", serial="Serial-A").status_code == 200
    for kwargs in ({"active": False}, {"serial": "replacement"}, {"username": "new-recorder"}):
        assert _mapping(c, oid, 5, **kwargs).get_json()["code"] == "phone_in_use"
    maint_busy = c.get(routes.MAINTENANCE_PATH, headers=_auth(oid, "admin")).get_json()["phones"][4]
    assert maint_busy["status"] in ("in_use", "overdue") and maint_busy["assignment"] is None
    assert _return(c, alice, first["id"]).status_code == 200
    assert _mapping(c, oid, 5, username="Recorder-2", serial="Serial-B").status_code == 200
    second = _collect(c, alice, 5).get_json()["assignment"]
    assert _return(c, alice, second["id"]).status_code == 200
    assert _mapping(c, oid, 5, active=False).status_code == 200

    board = _management(c, oid).get_json()
    history = board["history"]
    assert [(r["recording_username"], r["serial_number"]) for r in history] == [
        ("Recorder-2", "Serial-B"), ("Recorder", "Serial-A"),
    ]
    assert board["history_recording_usernames"] == ["Recorder", "Recorder-2"]
    assert _management(c, other).get_json()["history_recording_usernames"] == ["Recorder"]
    by_username = _management(c, oid, f"{routes.MANAGEMENT_PATH}?recording_username=Recorder&phone_number=5")
    assert [row["id"] for row in by_username.json["history"]] == [first["id"]]
    other_board = _management(c, other).get_json()
    assert other_board["phones"][4]["serial_number"] == "Serial-A"
    assert other_board["phones"][4]["assignment"]["employee_id"] == other * 10 + 1
    assert _collect(c, alice, 6).status_code == 200  # optional, blank mapping


@pytest.mark.parametrize("oid", [1, 3])
def test_overnight_et_filter_and_exceptional_return_audit(lab, monkeypatch, oid):
    app, connect = lab
    c, other = app.test_client(), 4 - oid
    for company in (oid, other):
        _enable(connect, company)
        _grant(connect, company, company * 10 + 1)
        _grant(connect, company, company * 10 + 2)
    monkeypatch.setattr(store, "business_now", lambda: datetime(2026, 11, 1, 12, tzinfo=ET))
    own = _headers(app, oid, oid * 10 + 1)
    peer = _headers(app, oid, oid * 10 + 2)
    first = _collect(c, own, 5).get_json()["assignment"]["id"]
    second = _collect(c, peer, 6).get_json()["assignment"]["id"]
    assert _mapping(c, oid, 7, active=False).status_code == 200
    with connect() as db, db.cursor() as cur:
        cur.execute(f"UPDATE {store.TABLE} SET collected_at='2026-11-01 03:59:59' WHERE id=%s", (first,))
        cur.execute(f"UPDATE {store.TABLE} SET collected_at='2026-11-01 04:00:00' WHERE id=%s", (second,))
        db.commit()
    summary = _management(c, oid, f"{routes.MANAGEMENT_PATH}?summary_only=1").get_json()
    assert not summary["history"]
    assert "history_recording_usernames" not in summary
    assert summary["summary"] == {"active": 19, "available": 17, "in_use": 2, "overdue": 1, "inactive": 1}
    assert summary["phones"][4]["status"] == "overdue"
    assert summary["phones"][5]["status"] == "in_use"
    assert c.get(routes.EMPLOYEE_PATH, headers=own).get_json()["assignment"]["id"] == first
    for query, expected in (
        ("date=2026-10-31&status=overdue&phone_number=5", [first]),
        ("date=2026-11-01&status=in_use", [second]),
        ("from_date=2026-11-01&to_date=2026-11-01", [second]),
        ("from_date=2026-10-31&to_date=2026-11-01", [second, first]),
        ("to_date=2026-10-31", [first]),
        ("employee=Employee+2", [second]),
        ("date=2026-11-01&status=overdue", []),
    ):
        data = _management(c, oid, f"{routes.MANAGEMENT_PATH}?{query}").get_json()
        assert [row["id"] for row in data["history"]] == expected

    for profile in ("manager", "admin", "unrelated"):
        assert _exception(c, oid, first, "A reason", profile).status_code == 403
    assert _exception(c, other, first, "Cross-company").status_code == 404
    assert _exception(c, oid, first, "  ").status_code == 400
    reason = " Found on charge rack "
    with ThreadPoolExecutor(max_workers=2) as ex:
        attempts = [ex.submit(_exception, app.test_client(), oid, first, reason) for _ in range(2)]
        assert [attempt.result(timeout=15).status_code for attempt in attempts] == [200, 200]
    assert _exception(c, oid, first, "Different reason").status_code == 409
    assert _return(c, own, first).status_code == 200  # never overwrites manager audit
    rows = _management(c, oid, f"{routes.MANAGEMENT_PATH}?status=returned").get_json()["history"]
    assert len(rows) == 1
    returned = rows[0]
    assert (returned["id"], returned["employee_id"], returned["phone_number"]) == (first, oid * 10 + 1, 5)
    assert returned["collected_at"].startswith("2026-10-31T23:59:59")
    assert returned["returned_at"] and returned["returned_by_user_id"] == oid * 10 + 5
    assert returned["returned_by_name"].endswith(" returns") and returned["return_reason"] == reason.strip()
    assert _return(c, peer, second).status_code == 200
    assert _exception(c, oid, second, "Cannot overwrite self-return").status_code == 409


@pytest.mark.parametrize("oid", [1, 3])
def test_collection_and_deactivation_cannot_both_win(lab, monkeypatch, oid):
    app, connect = lab
    _enable(connect, oid)
    _grant(connect, oid, oid * 10 + 1)
    employee = _headers(app, oid, oid * 10 + 1)
    barrier = Barrier(2, timeout=10)
    lock = store._lock_phone

    def race(*args):
        barrier.wait()
        return lock(*args)

    monkeypatch.setattr(store, "_lock_phone", race)
    with ThreadPoolExecutor(max_workers=2) as ex:
        collect = ex.submit(_collect, app.test_client(), employee, 5)
        deactivate = ex.submit(_mapping, app.test_client(), oid, 5, active=False)
        assert sorted((collect.result(timeout=15).status_code, deactivate.result(timeout=15).status_code)) == [200, 409]
    phone = _management(app.test_client(), oid).get_json()["phones"][4]
    assert phone["active"] == (phone["assignment"] is not None)


def test_duration_uses_elapsed_instants_across_fall_back():
    row = dict.fromkeys(store.FIELDS.split(", "))
    row.update(
        id=1, employee_id=11, phone_number=1,
        collected_at=datetime(2026, 11, 1, 5, 50), returned_at=datetime(2026, 11, 1, 6, 10),
    )
    serialized = store._serialize(row, now=datetime(2026, 11, 1, 10, tzinfo=ET))
    assert serialized["collected_at"].endswith("-04:00")
    assert serialized["returned_at"].endswith("-05:00")
    assert serialized["duration_seconds"] == 1200
    assert store._return_receipt(row)["duration_seconds"] == 1200


@pytest.mark.parametrize("oid", [1, 3])
def test_fixed_assignment_directory_and_persistent_reservation(lab, oid):
    app, connect = lab
    c, other = app.test_client(), 4 - oid
    assigned_id, peer_id = oid * 10 + 1, oid * 10 + 2
    assigned, peer = _headers(app, oid, assigned_id), _headers(app, oid, peer_id)
    for company in (oid, other):
        _enable(connect, company)
    _grant(connect, oid, peer_id)
    directory = routes.MAINTENANCE_PATH + "/employees"
    audit = f"{routes.MANAGEMENT_PATH}/5/reservation-history"
    assert c.get(directory, headers=peer).status_code == 401
    assert c.get(directory, headers=_auth(oid, "manager")).status_code == 403
    assert c.get(audit, headers=_auth(oid, "admin")).status_code == 403
    people = c.get(f"{directory}?q=Payroll1&organization_id={other}", headers=_auth(oid, "admin")).get_json()
    assert people == {"employees": [{"id": assigned_id, "name": f"{oid} Employee 1", "active": True}]}
    all_people = c.get(directory, headers=_auth(oid, "admin")).get_json()["employees"]
    assert {row["id"] for row in all_people} == set(range(assigned_id, assigned_id + 5))

    def save(employee, fixed, **kwargs):
        return _mapping(c, oid, 5, assigned_employee_id=employee, fixed_assignment=fixed, **kwargs)

    for invalid in (None, other * 10 + 1, oid * 10 + 6, True):
        assert save(invalid, True).status_code == 400
    assert save(assigned_id, True).status_code == 200
    assert save(assigned_id, True).status_code == 200
    assert _collect(c, assigned, 5).get_json()["code"] == "access_denied"
    blocked = c.get(routes.EMPLOYEE_PATH, headers=peer).get_json()
    assert blocked["reserved_phone_numbers"] == [5] and not blocked["occupied_phone_numbers"]
    assert "Employee 1" not in str(blocked) and _collect(c, peer, 5).get_json()["code"] == "phone_reserved"

    _grant(connect, oid, assigned_id)
    state = c.get(routes.EMPLOYEE_PATH, headers=assigned).get_json()
    assert state["reserved_phone_numbers"] == [] and state["assignment"] is None
    assignment = _collect(c, assigned, 5).get_json()["assignment"]
    board = _management(c, oid).get_json()["phones"][4]
    assert board["fixed_assignment"] and board["assigned_employee_id"] == assigned_id
    assert board["assignment"]["employee_id"] == assigned_id
    assert save(peer_id, True).get_json()["code"] == "phone_in_use"
    assert save(assigned_id, False).get_json()["code"] == "phone_in_use"
    assert _return(c, assigned, assignment["id"]).status_code == 200
    assert _collect(c, peer, 5).get_json()["code"] == "phone_reserved"
    assert _mapping(c, oid, 5, username="Legacy edit").get_json()["phone"]["fixed_assignment"]
    with connect() as db, db.cursor() as cur:
        cur.execute("UPDATE payroll_profiles SET active=0 WHERE user_id=%s", (assigned_id,))
        db.commit()
    assert _collect(c, assigned, 5).get_json()["code"] == "phone_inactive"
    assert c.get(routes.EMPLOYEE_PATH, headers=assigned).get_json()["inactive_phone_numbers"] == [5]
    assert _collect(c, peer, 5).get_json()["code"] == "phone_reserved"
    assert "employees" in c.get(directory, headers=_auth(oid, "admin")).get_json()
    assert not c.get(f"{directory}?q=Payroll1", headers=_auth(oid, "admin")).get_json()["employees"]
    board = _management(c, oid).get_json()["phones"][4]
    assert board["status"] == "available" and not board["assigned_employee_active"]
    assert save(assigned_id, False, username="Legacy edit").status_code == 200
    assignment = _collect(c, peer, 5).get_json()["assignment"]
    assert _return(c, peer, assignment["id"]).status_code == 200
    assert save(None, False, username="Legacy edit").status_code == 200
    assert not _management(c, other).get_json()["phones"][4]["fixed_assignment"]
    assert c.get(audit, headers=_auth(other, "manager")).get_json()["history"] == []
    events = c.get(audit, headers=_auth(oid, "manager")).get_json()["history"]
    assert [(r["previous_employee_id"], r["previous_fixed_assignment"], r["assigned_employee_id"], r["fixed_assignment"])
            for r in events] == [
        (assigned_id, False, None, False),
        (assigned_id, True, assigned_id, False),
        (None, False, assigned_id, True),
    ]
    assert all(r["changed_by_user_id"] == oid * 10 + 4 and
               r["changed_at"].endswith(("-04:00", "-05:00")) for r in events)
    assert c.get(f"{audit}?before_id={events[0]['id']}", headers=_auth(oid, "manager")).get_json()["history"] == events[1:]
    assert c.get(f"{audit}?before_id=0", headers=_auth(oid, "manager")).status_code == 400
    assert len(_management(c, oid).get_json()["history"]) == 2  # audit is separate from the assignment ledger


@pytest.mark.parametrize("oid", [1, 3])
def test_terminated_assignee_is_excluded_but_can_return_existing_equipment(lab, oid):
    app, connect = lab
    c, employee_id = app.test_client(), oid * 10 + 1
    employee = _headers(app, oid, employee_id)
    _enable(connect, oid)
    _grant(connect, oid, employee_id)
    assert _mapping(c, oid, 5, assigned_employee_id=employee_id, fixed_assignment=True).status_code == 200
    assignment = _collect(c, employee, 5).get_json()["assignment"]

    with connect() as db, db.cursor() as cur:
        # Match production: both active flags remain set after termination.
        cur.execute("UPDATE payroll_profiles SET termination_date=%s WHERE user_id=%s", ("2026-05-19", employee_id))
        db.commit()
    directory = c.get(routes.MAINTENANCE_PATH + "/employees?q=Payroll1", headers=_auth(oid, "admin"))
    assert directory.status_code == 200 and directory.get_json() == {"employees": []}
    denied = _mapping(c, oid, 6, assigned_employee_id=employee_id, fixed_assignment=True)
    assert denied.status_code == 400
    assert _return(c, employee, assignment["id"]).status_code == 200
    assert _collect(c, employee, 5).get_json()["code"] == "phone_inactive"
    status = _management(c, oid).get_json()["phones"][4]
    assert status["fixed_assignment"] and not status["assigned_employee_active"]
    assert _mapping(c, oid, 5, assigned_employee_id=employee_id, fixed_assignment=False).status_code == 200


@pytest.mark.parametrize("oid", [1, 3])
def test_collection_and_reserving_for_someone_else_cannot_both_win(lab, monkeypatch, oid):
    app, connect = lab
    _enable(connect, oid)
    _grant(connect, oid, oid * 10 + 1)
    employee = _headers(app, oid, oid * 10 + 1)
    barrier = Barrier(2, timeout=10)
    lock = store._lock_phone

    def race(*args):
        barrier.wait()
        return lock(*args)

    monkeypatch.setattr(store, "_lock_phone", race)
    with ThreadPoolExecutor(max_workers=2) as ex:
        collect = ex.submit(_collect, app.test_client(), employee, 4)
        reserve = ex.submit(_mapping, app.test_client(), oid, 4,
                            assigned_employee_id=oid * 10 + 2, fixed_assignment=True)
        assert sorted((collect.result(timeout=15).status_code, reserve.result(timeout=15).status_code)) == [200, 409]
    phone = _management(app.test_client(), oid).get_json()["phones"][3]
    assert phone["fixed_assignment"] != (phone["assignment"] is not None)


def test_v3_migration_preserves_existing_register_and_open_collection(lab):
    app, connect = lab
    c = app.test_client()
    for oid in (1, 3):
        _enable(connect, oid)
        _grant(connect, oid, oid * 10 + 1)
        assert _mapping(c, oid, 9, username=f"rec{oid}", serial=f"serial{oid}").status_code == 200
        assert _collect(c, _headers(app, oid, oid * 10 + 1), 9).status_code == 200
    with connect() as db, db.cursor() as cur:
        cur.execute(f"DROP TABLE {store.RESERVATION_AUDIT}")
        cur.execute(f"ALTER TABLE {store.REGISTER} DROP COLUMN assigned_employee_id, DROP COLUMN fixed_assignment")
        for _ in range(2):
            cur.execute((Path(__file__).parents[1] / "sql" / "recording_equipment_v3.sql").read_text())
            for _result in cur.fetchsets():
                pass
        db.commit()
    invalidate_schema_cache()
    for oid in (1, 3):
        board = _management(c, oid).get_json()
        phone = board["phones"][8]
        assert not phone["fixed_assignment"] and phone["assigned_employee_id"] is None
        assert phone["recording_username"] == f"rec{oid}" and phone["serial_number"] == f"serial{oid}"
        assert phone["assignment"]["recording_username"] == f"rec{oid}"
        assert phone["assignment"]["returned_at"] is None
