"""Restricted route tests; no application database or credentials are used."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from flask import Flask, request
from mysql.connector import IntegrityError, errorcode

from backend import external_partner_equipment as partner
from backend import external_partner_gate
from backend import recording_equipment_routes as routes
from backend.business_entity import ENTITY_RINSE_EXCLUSIVE
from backend.business_time import ET
from backend.ta_helpers import invalidate_schema_cache
from backend.tests.test_recording_equipment import _collect, _enable, _grant, _headers, lab


class SqliteCursor:
    """Run the actual scoped SELECTs against a disposable in-memory ledger."""

    def __init__(self, db):
        self.cursor = db.cursor()
        self.queries = []

    def execute(self, query, params):
        self.queries.append(query)
        self.cursor.execute(query.replace("%s", "?"), params)

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]


def public_id(number):
    return f"{number:032x}"


@pytest.fixture
def api(monkeypatch):
    db = sqlite3.connect(":memory:", detect_types=sqlite3.PARSE_DECLTYPES)
    db.row_factory = sqlite3.Row
    db.create_function("LOCATE", 2, lambda needle, name: name.lower().find(needle.lower()) + 1)
    db.executescript(f"""
        CREATE TABLE {routes.equipment.REGISTER} (
          organization_id INTEGER, phone_number INTEGER, active INTEGER,
          recording_username TEXT, serial_number TEXT, assigned_employee_id INTEGER, fixed_assignment INTEGER
        );
        CREATE TABLE users (id INTEGER, organization_id INTEGER, display_name TEXT);
        CREATE TABLE payroll_worker_profiles (user_id INTEGER, organization_id INTEGER, business_entity TEXT);
        CREATE TABLE {routes.equipment.TABLE} (
          id INTEGER PRIMARY KEY, organization_id INTEGER, phone_number INTEGER,
          employee_id INTEGER, employee_name TEXT, recording_username TEXT,
          serial_number TEXT, return_reason TEXT, returned_by_user_id INTEGER,
          collected_at TIMESTAMP, returned_at TIMESTAMP,
          active_phone INTEGER GENERATED ALWAYS AS (CASE WHEN returned_at IS NULL THEN phone_number END)
        );
        CREATE TABLE {partner.COLLECTION_SCOPE} (
          assignment_id INTEGER PRIMARY KEY, organization_id INTEGER, customer_key TEXT, public_id TEXT UNIQUE
        );
        INSERT INTO users VALUES (1, 3, 'Permanent VeeWash'), (9, 1, 'Other tenant');
    """)
    db.execute("INSERT INTO payroll_worker_profiles VALUES (1, 3, ?), (9, 1, ?)",
               (ENTITY_RINSE_EXCLUSIVE, ENTITY_RINSE_EXCLUSIVE))
    db.executemany(f"INSERT INTO {routes.equipment.REGISTER} VALUES (?, ?, ?, ?, 'SERIAL-PRIVATE', ?, 1)", [
        (3, 1, 1, "Recorder-One", 1), (3, 2, 1, "Recorder-Two", 9),
        (3, 3, 1, "Recorder-Three", None), (3, 4, 0, "Recorder-Four", None),
        (3, 7, 1, "Unlisted-VeeWash", None), (1, 1, 1, "Washpro-Recorder", 9),
    ])
    db.executemany(
        f"""INSERT INTO {routes.equipment.TABLE}
            VALUES (?, ?, ?, 123456, ?, 'Recorder-At-Collection',
                    'SERIAL-PRIVATE', 'NOTE-PRIVATE', 345678, ?, ?)""",
        [
            (100, 3, 1, "Rinse Holder", "2026-11-02 04:59:59", None),
            (99, 3, 2, "Unattributed Holder", "2026-11-02 06:00:00", None),
            (98, 3, 3, "Other Customer", "2026-11-02 06:00:00", None),
            (97, 3, 7, "Removed Slot", "2026-11-02 06:00:00", None),
            (96, 1, 1, "Washpro Holder", "2026-11-02 06:00:00", None),
            (95, 3, 1, "Rinse Before DST", "2026-11-01 05:50:00", "2026-11-01 06:10:00"),
            (94, 3, 1, "Unattributed History", "2026-11-01 05:45:00", "2026-11-01 06:45:00"),
            (93, 3, 2, "Rinse Returned", "2026-11-01 04:00:00", "2026-11-01 05:00:00"),
        ],
    )
    db.executemany(f"INSERT INTO {partner.COLLECTION_SCOPE} VALUES (?, ?, ?, ?)", [
        (number, 1 if number == 96 else 3, key, public_id(number))
        for number, key in ((100, "rinse"), (98, "other"), (97, "rinse"), (96, "rinse"), (95, "rinse"), (93, "rinse"))
    ])
    cursor = SqliteCursor(db)
    monkeypatch.setattr(routes, "get_db", lambda: Mock(cursor=lambda **_: cursor))
    cursor.close = lambda: None
    # Patch only integration gates; exercise the real route/SQL/serialization.
    monkeypatch.setattr(routes.partner_access, "partner_for_user", lambda me: me.get("test_partner"))
    monkeypatch.setattr(routes.partner_access, "equipment_scope", lambda _c, me: {
        "customer_key": "rinse", "phone_numbers": [1, 2, 3, 4, 5],
    } if me["test_scope"] else None)
    monkeypatch.setattr(routes, "organization_module_enabled", lambda *_a, **_kw: True)
    monkeypatch.setattr(routes, "table_exists", lambda *_: True)
    monkeypatch.setattr(routes, "table_has_column", lambda *_: True)
    monkeypatch.setattr(partner, "table_has_column", lambda *_: True)
    monkeypatch.setattr(partner, "business_now", lambda: datetime(2026, 11, 2, 12, tzinfo=ET))

    def no_staff_permission_lookup(_, organization_id, _uid):
        if organization_id == 1:
            return set()  # Unrelated tenant retains the W5 staff authorization path.
        pytest.fail("Partner request fell through into staff equipment")

    monkeypatch.setattr(routes.permissions, "explicit_permission_keys", no_staff_permission_lookup)

    def require_user(_):
        profile = request.headers.get("Authorization", "rinse")
        return {
            "user_id": 88, "organization_id": 1 if profile == "rinse-washpro" else 3,
            "test_partner": "retail" if profile == "retail" else (None if profile == "staff" else "rinse"),
            "test_scope": profile != "no-scope", "roles": ["ADMIN"],
        }, None, None

    app = Flask(__name__)
    app.config["TESTING"] = True
    routes.register_recording_equipment_routes(app, require_user=require_user)
    try:
        yield app.test_client(), db, cursor
    finally:
        db.close()


def test_summary_redacts_nonpartner_current_without_revealing_occupancy(api):
    client, db, cursor = api
    url = f"{routes.MANAGEMENT_PATH}?summary_only=1&organization_id=1"
    first = client.get(url)
    board = first.get_json()
    assert first.status_code == 200 and first.cache_control.no_store
    assert [row["phone_number"] for row in board["phones"]] == [1, 2, 3, 4, 5]
    assert [row["status"] for row in board["phones"]] == [
        "overdue", "unavailable", "unavailable", "inactive", "unavailable",
    ]
    assert [row["assigned_employee_name"] for row in board["phones"]] == [
        "Permanent VeeWash", None, None, None, None,
    ]
    assert board["summary"] == {
        "active": 4, "available": 0, "in_use": 1, "overdue": 1, "inactive": 1, "unavailable": 3,
    }
    assert board["history"] == [] and board["next_before_id"] is None
    assert len(board["current"]) == 1
    assert set(board["phones"][0]) == {
        "phone_number", "active", "recording_username", "assigned_employee_name", "status", "assignment",
    }
    assert set(board["current"][0]) == {
        "id", "phone_number", "employee_name", "recording_username", "collected_at", "returned_at",
        "duration_seconds", "status",
    }
    assert board["current"][0]["id"] == public_id(100)
    assert board["current"][0]["employee_name"] == "Rinse Holder"
    assert board["current"][0]["collected_at"].startswith("2026-11-01T23:59:59")
    assert not any("ORDER BY s.assignment_id DESC" in query for query in cursor.queries)
    db.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=0 WHERE organization_id=3 AND phone_number=1")
    assert client.get(url).get_json()["phones"][0]["assigned_employee_name"] is None
    db.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=1 WHERE organization_id=3 AND phone_number=1")
    db.execute(f"UPDATE {routes.equipment.TABLE} SET returned_at=collected_at WHERE id IN (98,99)")
    assert client.get(url).get_json() == board


def test_detail_search_history_and_opaque_pagination_are_scoped(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setattr(routes.equipment, "HISTORY_PAGE_SIZE", 2)

    def fetch(query="", profile="rinse"):
        response = client.get(f"{routes.MANAGEMENT_PATH}?{query}", headers={"Authorization": profile})
        assert response.status_code == 200
        return response.get_json()

    first = fetch()
    tail = first["next_before_id"]
    assert [row["id"] for row in first["history"]] == [public_id(100), public_id(95)]
    assert tail == public_id(95)
    second = fetch(f"before_id={tail}")
    assert [row["id"] for row in second["history"]] == [public_id(93)]
    assert second["next_before_id"] is None
    for candidate in ("95", public_id(96), public_id(97), public_id(98), public_id(99)):
        assert client.get(f"{routes.MANAGEMENT_PATH}?before_id={candidate}").status_code == 400
    for query in ("employee=Unattributed", "employee=123456", "phone_number=3", "phone_number=7"):
        assert fetch(query)["history"] == []
    [returned] = fetch("date=2026-11-01&status=returned&phone_number=1&employee=Before+DST")["history"]
    assert returned["collected_at"].endswith("-04:00") and returned["returned_at"].endswith("-05:00")
    assert returned["duration_seconds"] == 1200
    assert returned["recording_username"] == "Recorder-At-Collection"
    assert fetch("date=2026-11-02")["history"] == []
    assert [row["id"] for row in fetch("status=overdue")["history"]] == [public_id(100)]
    assert client.get(routes.MANAGEMENT_PATH, headers={"Authorization": "rinse-washpro"}).status_code == 403


def test_pre_w5_projection_and_deny_without_falling_back(api, monkeypatch):
    client, _, cursor = api
    monkeypatch.setattr(partner, "table_has_column", lambda *_: False)
    assert all(
        phone["assigned_employee_name"] is None
        for phone in client.get(f"{routes.MANAGEMENT_PATH}?summary_only=1").get_json()["phones"]
    )
    assert all("assigned_employee_id" not in query for query in cursor.queries)
    for profile in ("retail", "no-scope"):
        assert client.get(routes.MANAGEMENT_PATH, headers={"Authorization": profile}).status_code == 403
    monkeypatch.setattr(routes, "table_exists", lambda _, name: name != partner.COLLECTION_SCOPE)
    assert client.get(routes.MANAGEMENT_PATH).status_code == 503
    for verb, path in (
        ("POST", routes.MANAGEMENT_PATH + "/exceptional-return"),
        ("GET", routes.MAINTENANCE_PATH),
        ("PUT", routes.MAINTENANCE_PATH + "/1"),
    ):
        for profile in ("rinse", "retail"):
            assert client.open(path, method=verb, headers={"Authorization": profile}).status_code == 403


def test_perimeter_blocks_w5_and_future_staff_routes_before_handlers():
    app = Flask(__name__)
    external_partner_gate.register_external_partner_gate(
        app,
        get_db=Mock,
        require_user=lambda _: (
            {"organization_id": 3, "roles": ["RINSE", routes.partner_access.EQUIPMENT_ROLE, "ADMIN"]},
            None, None,
        ),
    )
    paths = (
        ("GET", f"{routes.MANAGEMENT_PATH}/1/reservation-history"),
        ("GET", f"{routes.MAINTENANCE_PATH}/employees"),
        ("POST", f"{routes.MANAGEMENT_PATH}/review-note"),
    )
    reached = Mock()

    def handler():
        reached()
        return {"staff": True}

    for i, (method, path) in enumerate(paths):
        app.add_url_rule(path, f"staff_route_{i}", handler, methods=[method])
    client = app.test_client()
    for method, path in paths:
        assert client.open(path, method=method, headers={"Authorization": "Bearer test"}).status_code == 403
    reached.assert_not_called()


def test_mysql_attribution_uses_dedication_at_checkout_without_backfill(lab, monkeypatch):
    # Reuse the staff suite's explicitly provisioned disposable MySQL test lab.
    staff_app, connect = lab
    staff = staff_app.test_client()
    oid, employee, external = 3, 31, 32
    access = routes.partner_access
    _enable(connect, oid)
    _grant(connect, oid, employee)
    _grant(connect, oid, external)
    _grant(connect, oid, 33)
    staff_pin = _headers(staff_app, oid, employee)
    external_pin = _headers(staff_app, oid, external)
    old_request = str(uuid4())
    old = _collect(staff, staff_pin, 1, old_request).get_json()["assignment"]
    app = Flask(__name__)
    app.config["TESTING"] = True
    principal = {"user_id": external, "organization_id": oid, "roles": ["RINSE", access.EQUIPMENT_ROLE]}
    routes.register_recording_equipment_routes(app, require_user=lambda _: (
        principal, None, None,
    ))
    client = app.test_client()
    sql_dir = Path(__file__).parents[1] / "sql"

    try:
        with connect() as db, db.cursor() as cur:
            cur.execute(
                "CREATE TABLE organizations (id INT PRIMARY KEY, slug VARCHAR(64), "
                "display_name VARCHAR(64), active TINYINT)"
            )
            cur.execute("INSERT INTO organizations VALUES (3,'veewash','VeeWash',1)")
            cur.execute(
                "CREATE TABLE payroll_worker_profiles (user_id INT, organization_id INT, business_entity VARCHAR(64))"
            )
            cur.execute("INSERT INTO payroll_worker_profiles VALUES (31,3,%s)", (ENTITY_RINSE_EXCLUSIVE,))
            for _ in range(2):
                for script in ("external_partner_access_v1.sql", "external_partner_equipment_v1.sql"):
                    cur.execute((sql_dir / script).read_text())
                    for _result in cur.fetchsets():
                        pass
            cur.execute("INSERT INTO roles VALUES (32,3,'RINSE','Partner')")
            cur.execute("INSERT INTO roles VALUES (39,3,%s,'Shared Equipment')", (access.EQUIPMENT_ROLE,))
            cur.execute("INSERT INTO user_roles VALUES (32,32), (32,39)")
            cur.execute(
                "INSERT INTO role_permissions SELECT 39,id FROM permissions WHERE perm_key=%s",
                (access.EQUIPMENT_PARTNER_PERMISSION,),
            )
            config = access.default_config()
            config["equipment"].update(customer_key="rinse", phone_numbers=[1, 2], account_ids=[external])
            config["modules"]["recording_equipment"] = True
            cur.execute(f"INSERT INTO {access.CONFIG_TABLE} VALUES (3,'rinse',%s,1)", (json.dumps(config),))
            db.commit()
        invalidate_schema_cache()

        assert _collect(staff, external_pin, 2).status_code == 403  # Even with a real PIN grant.
        assert _collect(staff, staff_pin, 1, old_request).status_code == 200
        board = client.get(routes.MANAGEMENT_PATH).get_json()
        assert board["current"] == board["history"] == []
        assert [phone["status"] for phone in board["phones"]] == ["unavailable", "unavailable"]
        assert all(phone["assigned_employee_name"] is None for phone in board["phones"])

        # The W5 fixture already applied v3. A non-Rinse fixed reservation and
        # a non-fixed Rinse assignment must both remain private.
        with connect() as db, db.cursor() as cur:
            cur.execute(
                f"""INSERT INTO {routes.equipment.REGISTER}
                       (organization_id, phone_number, active, assigned_employee_id, fixed_assignment)
                    VALUES (3,1,1,33,1), (3,2,1,31,0)
                    ON DUPLICATE KEY UPDATE assigned_employee_id=VALUES(assigned_employee_id),
                      fixed_assignment=VALUES(fixed_assignment)"""
            )
            db.commit()
        invalidate_schema_cache()
        assert all(phone["assigned_employee_name"] is None for phone in client.get(routes.MANAGEMENT_PATH).json["phones"])
        with connect() as db, db.cursor() as cur:
            cur.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=1 WHERE organization_id=3 AND phone_number=2")
            db.commit()
        assert client.get(routes.MANAGEMENT_PATH).json["phones"][1]["assigned_employee_name"] == "3 Employee 1"

        assert staff.post(routes.EMPLOYEE_PATH + "/check-out", headers=staff_pin,
                          json={"assignment_id": old["id"]}).status_code == 200
        assert _collect(staff, _headers(staff_app, oid, 33), 1).status_code == 200
        request_id = str(uuid4())
        original_collect = routes.equipment.collect
        barrier = Barrier(2, timeout=5)

        def simultaneous_collect(*args):
            barrier.wait()
            return original_collect(*args)

        monkeypatch.setattr(routes.equipment, "collect", simultaneous_collect)
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(_collect, staff_app.test_client(), staff_pin, 2, request_id) for _ in range(2)]
            collected = [future.result(timeout=10) for future in requests]
        assert [response.status_code for response in collected] == [200, 200]
        fresh = collected[0].get_json()["assignment"]
        assert collected[1].get_json()["assignment"] == fresh
        board = client.get(routes.MANAGEMENT_PATH).get_json()
        [assignment] = board["current"]
        assert board["history"] == [assignment]
        assert assignment["phone_number"] == 2 and assignment["id"] != fresh["id"]
        assert assignment["employee_name"] == "3 Employee 1"
        with connect() as db, db.cursor() as cur:
            cur.execute(f"SELECT assignment_id, customer_key, public_id FROM {partner.COLLECTION_SCOPE}")
            assert cur.fetchall() == [(fresh["id"], "rinse", assignment["id"])]
            config["equipment"]["phone_numbers"] = [1]
            cur.execute(f"UPDATE {access.CONFIG_TABLE} SET config_json=%s", (json.dumps(config),))
            cur.execute("INSERT INTO user_roles VALUES (32,34)")  # Real staff register-manage grant.
            db.commit()
        assert client.get(routes.MANAGEMENT_PATH).get_json()["history"] == []
        principal["roles"].append("ADMIN")
        for verb, path in (("GET", routes.MANAGEMENT_PATH), ("GET", routes.MAINTENANCE_PATH),
                           ("POST", routes.MANAGEMENT_PATH + "/exceptional-return")):
            assert client.open(path, method=verb).status_code == 403
        assert _collect(staff, external_pin, 1).status_code == 403
    finally:
        with connect() as db, db.cursor() as cur:
            for name in (
                partner.COLLECTION_SCOPE, access.AUDIT_TABLE, access.CONFIG_TABLE,
                "payroll_worker_profiles", "organizations",
            ):
                cur.execute(f"DROP TABLE IF EXISTS {name}")
        invalidate_schema_cache()


@pytest.mark.parametrize("scenario", [
    "new", "outside_pool", "wrong_customer", "existing", "racing_select", "racing_duplicate", "failure", "missing_schema",
])
def test_checkout_attributes_only_new_rows_before_commit(monkeypatch, scenario):
    events = []
    conn = Mock(commit=lambda: events.append("commit"), rollback=lambda: events.append("rollback"))
    cursor = Mock(rowcount=1, lastrowid=92)
    request_id = str(uuid4())
    queries = iter((1 if scenario == "existing" else None, 1))
    monkeypatch.setattr(routes.equipment, "request_phone", lambda *_: next(queries))
    monkeypatch.setattr(routes, "table_exists", lambda *_: scenario != "missing_schema")

    def collect(*_):
        events.append("collect")
        if scenario == "racing_select":
            cursor.lastrowid = None
        if scenario == "racing_duplicate":
            raise IntegrityError(errno=errorcode.ER_DUP_ENTRY)

    def capture(_, organization_id, number):
        assert (organization_id, number) == (1, 1)
        events.append("lookup")
        return None if scenario == "outside_pool" else "rinse"

    def tag(_, organization_id, assignment_id, customer_key):
        assert (organization_id, assignment_id, customer_key) == (1, 92, "rinse")
        events.append("tag")
        if scenario == "failure":
            raise IntegrityError(errno=errorcode.ER_DUP_ENTRY)

    monkeypatch.setattr(routes.equipment, "collect", collect)
    monkeypatch.setattr(routes.partner_access, "equipment_capture_customer", capture)
    monkeypatch.setattr(partner, "is_customer_employee", lambda *_: scenario != "wrong_customer")
    monkeypatch.setattr(partner, "record_collection", tag)

    def check_in():
        return routes._check_in(conn, cursor, 1, 10, "Staff", {"phone_number": 1, "request_id": request_id}, True)

    with Flask(__name__).app_context():
        if scenario == "failure":
            with pytest.raises(IntegrityError):
                check_in()
        elif scenario == "missing_schema":
            assert check_in()[1] == 503
        else:
            assert check_in() is None
    assert events == {
        "new": ["collect", "lookup", "tag", "commit"],
        "outside_pool": ["collect", "lookup", "commit"],
        "wrong_customer": ["collect", "lookup", "commit"],
        "existing": [],
        "racing_select": ["collect", "commit"],
        "racing_duplicate": ["collect", "rollback"],
        "failure": ["collect", "lookup", "tag", "rollback"],
        "missing_schema": ["collect", "lookup", "rollback"],
    }[scenario]
