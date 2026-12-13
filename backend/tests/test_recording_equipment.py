"""Recording Equipment release gate.

Set RECORDING_EQUIPMENT_TEST_MYSQL_SOCKET to a local MySQL Unix socket to
exercise the real migration, transaction constraints and Flask endpoints.
The fixture creates and drops only a randomly named disposable schema.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import mysql.connector
import pytest
from flask import Flask, jsonify, request

from backend import employee_pin_hub as hub
from backend import recording_equipment as store
from backend import recording_equipment_routes as routes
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
def lab(monkeypatch):
    socket = os.environ.get("RECORDING_EQUIPMENT_TEST_MYSQL_SOCKET")
    if not socket:
        pytest.skip("local MySQL socket not supplied")
    settings = {"unix_socket": socket, "user": "root"}
    schema = f"recording_eq_test_{uuid4().hex}"
    with mysql.connector.connect(**settings, autocommit=True) as db, db.cursor() as cur:
        cur.execute(f"CREATE DATABASE `{schema}`")

    def connect():
        return mysql.connector.connect(**settings, database=schema)

    try:
        with connect() as db, db.cursor(dictionary=True) as cur:
            cur.execute(
                """CREATE TABLE users (
                   id INT PRIMARY KEY, organization_id INT NOT NULL,
                   username VARCHAR(80), display_name VARCHAR(80), active TINYINT NOT NULL)"""
            )
            cur.execute("CREATE TABLE roles (id INT PRIMARY KEY, code VARCHAR(64), name VARCHAR(64))")
            cur.execute("CREATE TABLE user_roles (user_id INT, role_id INT)")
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
                for n in (1, 2, 3):
                    cur.execute(
                        "INSERT INTO users VALUES (%s, %s, %s, %s, 1)",
                        (oid * 10 + n, oid, f"user{n}", f"{oid} Employee {n}"),
                    )
            ensure_employee_mobile_pin_access_tables(cur)
            migration = (Path(__file__).parents[1] / "sql" / "recording_equipment_v1.sql").read_text()
            for _ in range(2):
                cur.execute(migration)
                for _result in cur.fetchsets():
                    pass
            db.commit()
        invalidate_schema_cache()

        app = Flask(__name__)
        app.config.update(SECRET_KEY="recording-equipment-local-test", TESTING=True)

        # Isolate the route's actual role gate from the unrelated login system.
        def require_user(_cursor):
            token = request.headers.get("Authorization")
            users = {
                "washpro-manager": {"organization_id": 1, "roles": ["MANAGER"]},
                "veewash-manager": {"organization_id": 3, "roles": ["OPS"]},
                "employee": {"organization_id": 1, "roles": ["FOLDER"]},
            }
            if token not in users:
                return None, jsonify({"error": "Unauthorized"}), 401
            return users[token], None, None

        monkeypatch.setattr(routes, "get_db", connect)
        routes.register_recording_equipment_routes(app, require_user=require_user)
        yield app, connect
    finally:
        invalidate_schema_cache()
        with mysql.connector.connect(**settings, autocommit=True) as db, db.cursor() as cur:
            cur.execute(f"DROP DATABASE `{schema}`")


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


def _management(client, oid, url=None):
    auth = "washpro-manager" if oid == 1 else "veewash-manager"
    return client.get(url or routes.MANAGEMENT_PATH, headers={"Authorization": auth})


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
    assert _return(client, employee, assignment["id"]).get_json() == {
        "assignment": None, "can_check_in": False, "occupied_phone_numbers": [],
    }
    assert _return(client, employee, assignment["id"]).status_code == 200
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
    assert _management(client, oid, f"{routes.MANAGEMENT_PATH}?organization_id={other}").get_json() == (
        _management(client, oid).get_json()
    )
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
