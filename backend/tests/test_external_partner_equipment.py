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


@pytest.fixture
def api(monkeypatch):
    db = sqlite3.connect(":memory:", detect_types=sqlite3.PARSE_DECLTYPES)
    db.row_factory = sqlite3.Row
    db.create_collation("utf8mb4_bin", lambda a, b: (a > b) - (a < b))
    db.create_function("LOCATE", 2, lambda needle, name: name.lower().find(needle.lower()) + 1)
    db.create_function("CONCAT_WS", 3, lambda sep, *parts: sep.join(part for part in parts if part is not None))
    db.executescript(f"""
        CREATE TABLE {routes.equipment.REGISTER} (
          organization_id INTEGER, phone_number INTEGER, active INTEGER,
          recording_username TEXT, serial_number TEXT, assigned_employee_id INTEGER, fixed_assignment INTEGER
        );
        CREATE TABLE users (id INTEGER, organization_id INTEGER, display_name TEXT);
        CREATE TABLE payroll_profiles (user_id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT);
        CREATE TABLE {routes.equipment.TABLE} (
          id INTEGER PRIMARY KEY, organization_id INTEGER, phone_number INTEGER,
          employee_id INTEGER, employee_name TEXT, recording_username TEXT,
          serial_number TEXT, return_reason TEXT, returned_by_user_id INTEGER,
          collected_at TIMESTAMP, returned_at TIMESTAMP,
          active_phone INTEGER GENERATED ALWAYS AS (CASE WHEN returned_at IS NULL THEN phone_number END)
        );
        INSERT INTO users VALUES (1, 3, 'Permanent VeeWash'), (9, 1, 'Other tenant');
        INSERT INTO payroll_profiles VALUES (1, 'Directory', 'Employee'), (9, 'Other', 'Tenant');
    """)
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
            (100, 3, 1, "Shared Holder", "2026-11-02 04:59:59", None),
            (99, 3, 2, "Held Before Sharing", "2026-10-31 06:00:00", None),
            (98, 3, 3, "Unknown Cutoff Holder", "2026-11-02 06:00:00", None),
            (97, 3, 7, "Removed Slot", "2026-11-02 06:00:00", None),
            (96, 1, 1, "Washpro Holder", "2026-11-02 06:00:00", None),
            (95, 3, 1, "Shared Before DST", "2026-11-01 05:50:00", "2026-11-01 06:10:00"),
            (94, 3, 1, "Returned Before Sharing", "2026-11-01 05:45:00", "2026-11-01 06:45:00"),
            (93, 3, 2, "Shared Returned", "2026-11-01 04:00:00", "2026-11-01 05:00:00"),
        ],
    )
    cursor = SqliteCursor(db)
    monkeypatch.setattr(routes, "get_db", lambda: Mock(cursor=lambda **_: cursor))
    cursor.close = lambda: None
    # Patch only integration gates; exercise the real route/SQL/serialization.
    config = {
        "phone_numbers": [1, 2, 3, 4, 5],
        "shared_since": {1: datetime(2026, 11, 1, 5, 50), 2: datetime(2026, 11, 1, 4), 3: None},
    }
    monkeypatch.setattr(routes.partner_access, "partner_for_user", lambda me: me.get("test_partner"))
    monkeypatch.setattr(routes.partner_access, "equipment_scope", lambda _c, me: (
        {**config, "viewer_user_id": me["user_id"]} if me["test_scope"] else None
    ))
    monkeypatch.setattr(routes, "organization_module_enabled", lambda *_a, **_kw: True)
    monkeypatch.setattr(routes, "table_exists", lambda *_: True)
    monkeypatch.setattr(routes, "table_has_column", lambda *_: True)
    monkeypatch.setattr(partner, "table_exists", lambda *_: True)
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
            "user_id": 89 if profile == "rinse-other-viewer" else 88,
            "organization_id": 1 if profile == "rinse-washpro" else 3,
            "test_partner": "retail" if profile == "retail" else (None if profile == "staff" else "rinse"),
            "test_scope": profile != "no-scope", "roles": ["ADMIN"],
        }, None, None

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="sqlite-partner-equipment-test")
    routes.register_recording_equipment_routes(app, require_user=require_user)
    try:
        yield app.test_client(), db, cursor, config
    finally:
        db.close()


def test_summary_shows_physical_status_but_redacts_pre_share_and_unknown_cutoffs(api):
    client, db, cursor, _ = api
    url = f"{routes.MANAGEMENT_PATH}?organization_id=1"
    first = client.get(url)
    board = first.get_json()
    assert first.status_code == 200 and first.cache_control.no_store
    assert [row["phone_number"] for row in board["phones"]] == [1, 2, 3, 4, 5]
    assert [row["status"] for row in board["phones"]] == [
        "overdue", "in_use", "in_use", "inactive", "available",
    ]
    assert [row["assigned_employee_name"] for row in board["phones"]] == [
        "Permanent VeeWash", None, None, None, None,
    ]
    assert board["summary"] == {
        "active": 4, "available": 1, "in_use": 3, "overdue": 1, "inactive": 1,
    }
    assert board["history_available"] is False and board["history_scope"] is None
    assert board["history"] == [] and board["next_before_id"] is None
    assert len(board["current"]) == 1
    assert set(board["phones"][0]) == {
        "phone_number", "active", "recording_username", "assigned_employee_name", "status", "assignment",
    }
    assert set(board["current"][0]) == {
        "id", "phone_number", "employee_name", "recording_username", "collected_at", "returned_at",
        "duration_seconds", "status",
    }
    assert board["current"][0]["employee_name"] == "Shared Holder"
    assert board["current"][0]["collected_at"].startswith("2026-11-01T23:59:59")
    assert board["phones"][0]["recording_username"] == "Recorder-One"
    assert board["phones"][1]["assignment"] is board["phones"][2]["assignment"] is None
    for private in ("Held Before Sharing", "Unknown Cutoff Holder", "SERIAL-PRIVATE", "NOTE-PRIVATE", "123456", "345678"):
        assert private not in first.get_data(as_text=True)
    assert not any("ORDER BY" in query for query in cursor.queries)
    db.execute("UPDATE users SET display_name='' WHERE id=1")
    assert client.get(url).get_json()["phones"][0]["assigned_employee_name"] == "Directory Employee"
    db.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=0 WHERE organization_id=3 AND phone_number=1")
    assert client.get(url).get_json()["phones"][0]["assigned_employee_name"] is None
    db.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=1 WHERE organization_id=3 AND phone_number=1")
    db.execute(f"UPDATE {routes.equipment.TABLE} SET returned_at=collected_at WHERE id IN (98,99)")
    new_board = client.get(url).get_json()
    assert new_board["current"] == board["current"]
    assert new_board["summary"]["available"] == 3 and new_board["summary"]["in_use"] == 1


def test_detail_search_history_and_opaque_pagination_are_scoped(api, monkeypatch):
    client, _, cursor, config = api
    config["include_history"] = True
    monkeypatch.setattr(routes.equipment, "HISTORY_PAGE_SIZE", 2)

    def fetch(query="", profile="rinse"):
        response = client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&{query}", headers={"Authorization": profile})
        assert response.status_code == 200
        return response.get_json()

    summary = client.get(routes.MANAGEMENT_PATH).json
    assert summary["history_available"] is True and summary["history"] == []
    assert not any("ORDER BY" in query for query in cursor.queries)

    first = fetch()
    tail = first["next_before_id"]
    assert summary["history_scope"] and first["history_scope"] == summary["history_scope"]
    assert [row["employee_name"] for row in first["history"]] == ["Shared Holder", "Shared Before DST"]
    assert first["history"][0]["id"] == first["current"][0]["id"] == summary["current"][0]["id"]
    assert first["history"][0]["id"] != fetch(profile="rinse-other-viewer")["history"][0]["id"]
    assert isinstance(tail, str) and tail != first["history"][-1]["id"]
    second = fetch(f"before_id={tail}")
    assert [row["employee_name"] for row in second["history"]] == ["Shared Returned"]
    assert second["next_before_id"] is None
    for candidate in ("95", first["history"][-1]["id"], ("X" if tail[0] != "X" else "Y") + tail[1:]):
        assert client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&before_id={candidate}").status_code == 400
    assert client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&before_id={tail}",
                      headers={"Authorization": "rinse-other-viewer"}).status_code == 400
    for query in ("employee=Before+Sharing", "employee=123456", "phone_number=3", "phone_number=7"):
        assert fetch(query)["history"] == []
    [returned] = fetch("date=2026-11-01&status=returned&phone_number=1&employee=Before+DST")["history"]
    assert returned["collected_at"].endswith("-04:00") and returned["returned_at"].endswith("-05:00")
    assert returned["duration_seconds"] == 1200
    assert returned["recording_username"] == "Recorder-At-Collection"
    assert fetch("date=2026-11-02")["history"] == []
    assert fetch("status=overdue")["history"] == [first["history"][0]]
    assert client.get(routes.MANAGEMENT_PATH, headers={"Authorization": "rinse-washpro"}).status_code == 403
    # Removing a phone or starting a newer grant doesn't allow an old cursor to advance.
    config["phone_numbers"] = [2, 3]
    assert client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&before_id={tail}").status_code == 400
    config["phone_numbers"] = [1, 2, 3, 4, 5]
    config["shared_since"][1] = datetime(2026, 11, 1, 5, 51)
    assert client.get(routes.MANAGEMENT_PATH).json["history_scope"] != first["history_scope"]
    assert client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&before_id={tail}").status_code == 400
    config["include_history"] = False
    cursor.queries.clear()
    assert fetch()["history"] == []
    assert client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0&before_id={tail}").status_code == 400
    assert not any("ORDER BY" in query for query in cursor.queries)


def test_range_and_username_options_use_the_same_partner_visibility(api):
    client, db, _, config = api
    for row_id, username in {
        94: "Before sharing", 97: "Unshared phone", 96: "Other tenant",
        98: "No cutoff", 99: "Held before sharing", 93: "Older page username",
    }.items():
        db.execute(f"UPDATE {routes.equipment.TABLE} SET recording_username=? WHERE id=?", (username, row_id))
    url = f"{routes.MANAGEMENT_PATH}?summary_only=0"
    assert "history_recording_usernames" not in client.get(url).json
    config["include_history"] = True
    assert "history_recording_usernames" not in client.get(routes.MANAGEMENT_PATH).json
    response = client.get(url + "&from_date=2026-11-01&to_date=2026-11-01&recording_username=Recorder-At-Collection").json
    assert [row["employee_name"] for row in response["history"]] == ["Shared Holder", "Shared Before DST"]
    assert response["history_recording_usernames"] == [
        "Older page username", "Recorder-At-Collection", "Recorder-Four", "Recorder-One", "Recorder-Three", "Recorder-Two",
    ]
    for name in ("Recorder-One", "Before sharing", "Unshared phone", "Other tenant", "No cutoff", "Held before sharing"):
        assert client.get(routes.MANAGEMENT_PATH, query_string={"summary_only": "0", "recording_username": name}).json["history"] == []
    assert client.get(url + "&from_date=2026-11-02").json["history"] == []
    assert client.get(url + "&to_date=2026-10-31").json["history"] == []
    for query in ("from_date=2026-11-02&to_date=2026-11-01", "to_date=2026-02-29", "recording_username="):
        assert client.get(url + "&" + query).status_code == 400
    config["shared_since"][1] = datetime(2026, 11, 2, 5)
    revoked = client.get(url).json
    assert "Recorder-At-Collection" not in revoked["history_recording_usernames"]


def test_pre_w5_projection_and_deny_without_falling_back(api, monkeypatch):
    client, _, cursor, _ = api
    monkeypatch.setattr(partner, "table_has_column", lambda *_: False)
    assert all(
        phone["assigned_employee_name"] is None
        for phone in client.get(f"{routes.MANAGEMENT_PATH}?summary_only=1").get_json()["phones"]
    )
    assert all("assigned_employee_id" not in query for query in cursor.queries)
    for profile in ("retail", "no-scope"):
        assert client.get(routes.MANAGEMENT_PATH, headers={"Authorization": profile}).status_code == 403
    monkeypatch.setattr(routes, "table_exists", lambda _, name: name != routes.equipment.REGISTER)
    assert client.get(routes.MANAGEMENT_PATH).status_code == 503
    for verb, path in (
        ("POST", routes.MANAGEMENT_PATH + "/exceptional-return"),
        ("GET", routes.MANAGEMENT_PATH + "/1/reservation-history"),
        ("GET", routes.MAINTENANCE_PATH),
        ("GET", routes.MAINTENANCE_PATH + "/employees"),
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


def test_mysql_dashboard_reads_ordinary_checkouts_without_affecting_pin_workflows(lab, monkeypatch):
    # Reuse the staff suite's explicitly provisioned disposable MySQL test lab.
    staff_app, connect = lab
    staff = staff_app.test_client()
    oid, employee, external = 3, 31, 32
    access = routes.partner_access
    _enable(connect, oid)
    _grant(connect, oid, employee)
    _grant(connect, oid, external)
    _grant(connect, oid, 33)
    _enable(connect, 1)
    _grant(connect, 1, 11)
    washpro_pin = _headers(staff_app, 1, 11)
    washpro = _collect(staff, washpro_pin, 1).get_json()["assignment"]
    staff_pin = _headers(staff_app, oid, employee)
    external_pin = _headers(staff_app, oid, external)
    old_request = str(uuid4())
    old = _collect(staff, staff_pin, 1, old_request).get_json()["assignment"]
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="mysql-partner-equipment-test")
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
            for _ in range(2):
                for script in ("external_partner_access_v1.sql", "external_partner_equipment_dashboard_v2.sql"):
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
            config["equipment"].update(phone_numbers=[1, 2], account_ids=[external], include_history=True)
            config["modules"]["recording_equipment"] = True
            cur.execute(f"INSERT INTO {access.CONFIG_TABLE} VALUES (3,'rinse',%s,1)", (json.dumps(config),))
            cur.execute(
                f"INSERT INTO {access.DASHBOARD_WINDOWS} VALUES (3,'rinse',32,1,UTC_TIMESTAMP(6)),"
                " (3,'rinse',32,2,UTC_TIMESTAMP(6))"
            )
            cur.execute(f"SELECT * FROM {access.DASHBOARD_WINDOWS} ORDER BY phone_number")
            windows = cur.fetchall()
            db.commit()
        invalidate_schema_cache()

        assert _collect(staff, external_pin, 2).status_code == 403  # Even with a real PIN grant.
        mixed_headers = {**_headers(app, oid, employee), "Authorization": "Bearer partner"}
        assert _collect(client, mixed_headers, 2).status_code == 403
        assert _collect(staff, staff_pin, 1, old_request).status_code == 200
        board = client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0").get_json()
        assert board["current"] == board["history"] == []
        assert [phone["status"] for phone in board["phones"]] == ["in_use", "available"]
        assert all(phone["assigned_employee_name"] is None for phone in board["phones"])

        # A fixed assignee needs no Rinse/customer classification. A non-fixed
        # register assignment is not the fixed assignee shown to the partner.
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
        phones = client.get(routes.MANAGEMENT_PATH).json["phones"]
        assert [phone["assigned_employee_name"] for phone in phones] == ["3 Employee 3", None]
        with connect() as db, db.cursor() as cur:
            cur.execute(f"UPDATE {routes.equipment.REGISTER} SET fixed_assignment=1 WHERE organization_id=3 AND phone_number=2")
            db.commit()
        assert client.get(routes.MANAGEMENT_PATH).json["phones"][1]["assigned_employee_name"] == "3 Employee 1"

        assert staff.post(routes.EMPLOYEE_PATH + "/check-out", headers=staff_pin,
                          json={"assignment_id": old["id"]}).status_code == 200
        assert staff.post(routes.EMPLOYEE_PATH + "/check-out", headers=washpro_pin,
                          json={"assignment_id": washpro["id"]}).status_code == 200
        assert _collect(staff, staff_pin, 1).json["code"] == "phone_reserved"
        other_pin = _headers(staff_app, oid, 33)
        other = _collect(staff, other_pin, 1).json["assignment"]
        assert staff.post(routes.EMPLOYEE_PATH + "/check-out", headers=other_pin,
                          json={"assignment_id": other["id"]}).status_code == 200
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
        board = client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0").get_json()
        [assignment] = board["current"]
        assert board["history"][0] == assignment
        assert [a["employee_name"] for a in board["history"]] == ["3 Employee 1", "3 Employee 3"]
        assert board["history"][1]["status"] == "returned"
        assert assignment["phone_number"] == 2 and assignment["id"] != fresh["id"]
        assert assignment["employee_name"] == "3 Employee 1"
        with connect() as db, db.cursor() as cur:
            cur.execute(f"SELECT * FROM {access.DASHBOARD_WINDOWS} ORDER BY phone_number")
            assert cur.fetchall() == windows
            cur.execute("SHOW TABLES LIKE 'external_partner_equipment_collections'")
            assert cur.fetchall() == []
            cur.execute("SELECT COUNT(*) FROM shift_sessions")
            assert cur.fetchone() == (0,)
            cur.execute("SELECT cents FROM payroll_sentinel")
            assert cur.fetchone() == (14250,)
            config["equipment"]["include_history"] = False
            cur.execute(f"UPDATE {access.CONFIG_TABLE} SET config_json=%s", (json.dumps(config),))
            db.commit()
        board = client.get(f"{routes.MANAGEMENT_PATH}?summary_only=0").get_json()
        assert [a["id"] for a in board["current"]] == [assignment["id"]]
        assert board["history"] == []
        with connect() as db, db.cursor() as cur:
            config["equipment"]["phone_numbers"] = [1]
            cur.execute(f"UPDATE {access.CONFIG_TABLE} SET config_json=%s", (json.dumps(config),))
            cur.execute("INSERT INTO user_roles VALUES (32,34)")  # Real staff register-manage grant.
            db.commit()
        assert client.get(routes.MANAGEMENT_PATH).get_json()["current"] == []
        principal["roles"].append("ADMIN")
        for verb, path in (("GET", routes.MANAGEMENT_PATH), ("GET", routes.MAINTENANCE_PATH),
                           ("POST", routes.MANAGEMENT_PATH + "/exceptional-return")):
            assert client.open(path, method=verb).status_code == 403
        assert _collect(staff, external_pin, 1).status_code == 403
    finally:
        with connect() as db, db.cursor() as cur:
            for name in (
                access.DASHBOARD_WINDOWS, access.AUDIT_TABLE, access.CONFIG_TABLE, "organizations",
            ):
                cur.execute(f"DROP TABLE IF EXISTS {name}")
        invalidate_schema_cache()


@pytest.mark.parametrize("scenario", [
    "new", "existing", "racing_duplicate",
])
@pytest.mark.parametrize("organization_id", [1, 3])
def test_check_in_does_not_consult_partner_config(monkeypatch, scenario, organization_id):
    events = []
    conn = Mock(commit=lambda: events.append("commit"), rollback=lambda: events.append("rollback"))
    cursor = Mock()
    request_id = str(uuid4())
    queries = iter((1 if scenario == "existing" else None, 1))
    monkeypatch.setattr(routes.equipment, "request_phone", lambda *_: next(queries))

    def collect(*_):
        events.append("collect")
        if scenario == "racing_duplicate":
            raise IntegrityError(errno=errorcode.ER_DUP_ENTRY)

    monkeypatch.setattr(routes.equipment, "collect", collect)
    monkeypatch.setattr(routes.partner_access, "equipment_scope", lambda *_: pytest.fail("Partner scope consulted"))
    data = {"phone_number": 1, "request_id": request_id}
    assert routes._check_in(conn, cursor, organization_id, 10, "Staff", data, True) is None
    assert cursor.mock_calls == []
    assert events == {
        "new": ["collect", "commit"],
        "existing": [],
        "racing_duplicate": ["collect", "rollback"],
    }[scenario]
