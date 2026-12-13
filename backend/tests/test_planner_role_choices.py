"""Both-company role picker checks with stored configuration and no external DB."""

import re
import sqlite3
from unittest.mock import Mock

import pytest
from flask import Flask, jsonify

from backend import operations_planner_v2_routes as routes
from backend import (
    planned_weekly_schedule,
    planned_weekly_schedule_responsibilities,
    planner_role_choices,
    shift_job_tracking,
    task_recurrence,
    weekly_schedule_roles,
)


class FixtureCursor:
    def __init__(self, db):
        self.cursor = db.cursor()

    def execute(self, sql, args=()):
        if "ON DUPLICATE KEY UPDATE" in sql:
            sql = re.sub(r"ON DUPLICATE KEY UPDATE\s*", "ON CONFLICT(organization_id, code) DO UPDATE SET ", sql)
            sql = re.sub(r"VALUES\((\w+)\)", r"excluded.\1", sql)
        self.cursor.execute(sql.replace("%s", "?"), args)

    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]

    def close(self):
        self.cursor.close()


@pytest.fixture
def configured_planner(monkeypatch):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE ta_task_categories (id, organization_id, code, name, sort_order,
                active, created_at, updated_at, picker_group, picker_logo_url);
            CREATE TABLE ta_task_roles (id, organization_id, code, name, active, picker_label);
            CREATE TABLE ta_task_category_roles (id, organization_id, category_id, role_id, sort_order, active);
            CREATE TABLE weekly_schedule_roles (organization_id, code, name, role_group, display_order,
                active, uses_time_slots, remarks_enabled, short_code, PRIMARY KEY (organization_id, code));
            CREATE TABLE ops_planner_scheduling_roles (organization_id, code, name, short_code,
                color, display_order, active, PRIMARY KEY (organization_id, code));

            INSERT INTO ta_task_categories VALUES
                (11, 1, 'RINSE_WF', 'Rinse Wash & Fold', 0, 1, NULL, NULL, NULL, NULL),
                (12, 1, 'WASHPRO', 'Washpro', 1, 1, NULL, NULL, NULL, NULL),
                (13, 1, 'RINSE_HD', 'Rinse Hang Dry', 2, 1, NULL, NULL, NULL, NULL),
                (31, 3, 'RINSE_WF', 'Rinse Wash & Fold', 0, 1, NULL, NULL, NULL, NULL);
            INSERT INTO ta_task_roles VALUES
                (100, 1, 'OPERATOR', 'Operator', 1, 'Wash-Dry (configured)'),
                (101, 1, 'FOLDER', 'Folder', 1, NULL),
                (102, 1, 'SORT', 'Sort', 1, NULL),
                (103, 1, 'HANG_DRY', 'Hang Dry', 1, NULL),
                (300, 3, 'SORT', 'Sort', 1, NULL);
            INSERT INTO ta_task_category_roles VALUES
                (1, 1, 11, 100, 0, 1), (2, 1, 11, 101, 1, 1), (3, 1, 11, 102, 2, 1),
                (4, 1, 12, 100, 0, 1), (5, 1, 12, 101, 1, 1), (6, 1, 13, 103, 0, 1),
                (7, 3, 31, 300, 0, 1);
            INSERT INTO weekly_schedule_roles VALUES
                (1, 'sort', 'Historical Sort', 'RINSE_WF', 20, 1, 1, 0, 'WPS'),
                (1, 'custom_packing', 'Packing', NULL, 200, 1, 1, 0, 'PAC'),
                (1, 'custom_retired', 'Retired', NULL, 210, 0, 1, 0, 'RET'),
                (3, 'non_rinse_folder', 'VeeWash Folder', 'DROP_OFF', 100, 1, 1, 0, 'VFD'),
                (3, 'custom_quality', 'Quality Control', NULL, 200, 1, 1, 0, 'QCT');
        """)
        db_conn = Mock(cursor=lambda **_: FixtureCursor(db), commit=db.commit, rollback=db.rollback)
        monkeypatch.setattr(routes, "get_db", lambda: db_conn)
        monkeypatch.setattr(routes, "allocated_minutes_ready", lambda _: True)
        monkeypatch.setattr(routes, "load_flags", lambda *_: {"manager_pilot": True})
        monkeypatch.setattr(routes, "load_state", lambda *_: {"weeks": {}})
        monkeypatch.setattr(routes, "schedule_fingerprint", lambda *_: "test")
        monkeypatch.setattr(routes, "load_role_settings", lambda *_: [])
        monkeypatch.setattr(routes, "load_staffing_requirements", lambda *_: [])
        monkeypatch.setattr(routes, "legacy_template_enabled", lambda *_: False)
        monkeypatch.setattr(routes, "acquire_lock", lambda *_: True)
        monkeypatch.setattr(routes, "release_lock", lambda *_: None)
        monkeypatch.setattr(routes, "begin_locked_read", lambda *_: None)
        monkeypatch.setattr(planner_role_choices, "table_exists", lambda c, table: bool(
            db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone()
        ))
        monkeypatch.setattr(shift_job_tracking, "table_exists", lambda *_: True)
        monkeypatch.setattr(shift_job_tracking, "table_has_column", lambda *_: True)
        monkeypatch.setattr(weekly_schedule_roles, "table_exists", lambda *_: True)
        monkeypatch.setattr(weekly_schedule_roles, "_has_short_code_column", lambda _: True)
        monkeypatch.setattr(planned_weekly_schedule_responsibilities, "attach_role_names", lambda *args: args[-1])
        monkeypatch.setattr(task_recurrence, "stopped_library_series", lambda *_: {})

        slugs = {1: "washpro", 3: "veewash"}
        history = {"role": "sort", "role_assignments": [{"role": "sort", "start_time": "08:00", "end_time": "12:00"}]}

        def build_week(_conn, cursor, org, **_):
            return {
                "entries": [history],
                "entity_scope": {"organization_slug": slugs[org]},
                "role_catalog": weekly_schedule_roles.list_role_catalog(cursor, org),
            }

        monkeypatch.setattr(planned_weekly_schedule, "build_week_payload", build_week)
        shift_job_tracking.invalidate_selection_tree_cache()
        try:
            yield db, history
        finally:
            shift_job_tracking.invalidate_selection_tree_cache()


def _client(org, role="OPS"):
    app = Flask(__name__)

    def user(_):
        if role is None:
            return None, jsonify({"error": "Unauthorized"}), 401
        return {"organization_id": org, "roles": [role], "user_id": 11}, None, None

    def manager(cursor):
        if role not in {None, "OPS", "ADMIN"}:
            return None, jsonify({"error": "Forbidden"}), 403
        return user(cursor)

    def admin(cursor):
        return user(cursor) if role == "ADMIN" else (None, jsonify({"error": "Forbidden"}), 403)

    routes.register_operations_planner_v2_routes(
        app, require_user=user, require_admin=admin,
        require_admin_or_ops=manager, user_org_id=lambda me: me["organization_id"],
    )
    return app.test_client()


def _week(org):
    response = _client(org).get("/operations-planner/v2/week?week_start=2026-11-30")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_planner_week_preserves_historical_codes_and_filters_new_choices(configured_planner):
    _, history = configured_planner
    washpro, veewash = _week(1), _week(3)
    assert washpro["entries"] == veewash["entries"] == [history]
    assert [(row["code"], row["name"]) for row in washpro["planner"]["role_choices"]] == [
        ("wash", "Wash-Dry"),
        ("fold", "Fold"),
        ("hd_operator", "Hang Dry"),
        ("custom_packing", "Packing"),
    ]
    washpro_catalog = {row["code"]: row for row in washpro["role_catalog"]}
    assert washpro_catalog["sort"]["short_code"] == "WPS"
    assert not washpro_catalog["sort"]["active"]

    veewash_catalog = {row["code"]: row for row in veewash["role_catalog"]}
    veewash_choices = {row["code"]: row["name"] for row in veewash["planner"]["role_choices"]}
    assert veewash_choices == {
        row["code"]: row["name"] for row in veewash_catalog.values() if row["active"] and row["uses_time_slots"]
    }
    assert {"sort", "pt_sorter", "weigher", "hd_folder", "attendant", "custom_quality"} <= veewash_choices.keys()
    assert "custom_packing" not in veewash_choices
    assert veewash_choices["non_rinse_folder"] == "VeeWash Folder"
    assert veewash_catalog["non_rinse_folder"]["short_code"] == "VFD"


def test_unlinking_attendance_roles_does_not_change_scheduling_choices(configured_planner, monkeypatch):
    db, _ = configured_planner
    before = {org: _week(org)["planner"]["role_choices"] for org in (1, 3)}
    db.execute("UPDATE ta_task_category_roles SET active=0 WHERE organization_id=1 AND role_id=101")
    db.execute("UPDATE ta_task_categories SET active=0 WHERE id=13")
    monkeypatch.setattr(shift_job_tracking, "list_active_selection_tree",
                        Mock(side_effect=AssertionError("Planner must not consult attendance")))
    assert {org: _week(org)["planner"]["role_choices"] for org in (1, 3)} == before


ENDPOINT = "/operations-planner/v2/scheduling-roles"


@pytest.mark.parametrize("org,other,role", [(1, 3, "OPS"), (3, 1, "ADMIN")])
def test_role_maintenance_round_trip_is_tenant_scoped_and_preserves_history(configured_planner, org, other, role):
    db, history = configured_planner
    app = _client(org, role)
    other_before = _client(other).get(ENDPOINT).get_json()
    initial = app.get(ENDPOINT).get_json()["roles"]
    before_attendance = db.execute("SELECT * FROM ta_task_category_roles ORDER BY id").fetchall()
    assert "lint_cleaning" not in {row["code"] for row in initial}
    new = app.post(ENDPOINT, json={"name": "Bag Check", "short_code": "bc1", "color": "#aB12Cd"})
    assert new.status_code == 201, new.get_json()
    created = new.get_json()["roles"][-1]
    assert created == {
        "code": "custom_bag_check", "name": "Bag Check", "short_code": "BC1",
        "color": "#ab12cd", "active": True, "display_order": created["display_order"],
    }
    key = f"{ENDPOINT}/{created['code']}"
    edited = app.patch(key, json={"name": "Bag Inspection", "short_code": "BIN", "color": None}).get_json()["roles"]
    assert edited[-1] == {**created, "name": "Bag Inspection", "short_code": "BIN", "color": None}
    order = [created["code"], *(row["code"] for row in edited[:-1])]
    reordered = app.put(f"{ENDPOINT}/reorder", json={"codes": order})
    assert reordered.status_code == 200
    assert [row["code"] for row in reordered.get_json()["roles"]] == order
    assert _week(org)["planner"]["role_choices"][0]["code"] == created["code"]

    # Deactivate a real, saved role (VeeWash) or an active default (Washpro).
    code = "sort" if org == 3 else "wash"
    assert app.patch(f"{ENDPOINT}/{code}", json={"active": False}).status_code == 200
    week = _week(org)
    assert code not in {row["code"] for row in week["planner"]["role_choices"]}
    index = {row["code"]: row for row in week["role_catalog"]}
    assert index[code]["active"] is False
    assert week["entries"] == [history]
    context = planner_role_choices.PlannerSchedulingRoleWriteContext(None, FixtureCursor(db), org)
    assert weekly_schedule_roles.role_assignment_error(code, context.catalog(), timed=True)
    assert weekly_schedule_roles.role_assignment_error(code, context.catalog(), timed=True, already_assigned=True) is None
    assert _client(other).get(ENDPOINT).get_json() == other_before
    assert db.execute("SELECT * FROM ta_task_category_roles ORDER BY id").fetchall() == before_attendance


def test_activation_is_explicit_and_never_uses_attendance(configured_planner):
    first = _client(1)
    assert "sort" not in {row["code"] for row in _week(1)["planner"]["role_choices"]}
    assert first.patch(f"{ENDPOINT}/sort", json={"name": "Sorting"}).status_code == 200
    assert "sort" not in {row["code"] for row in _week(1)["planner"]["role_choices"]}
    assert first.patch(f"{ENDPOINT}/sort", json={"active": True}).status_code == 200
    sort = next(row for row in _week(1)["planner"]["role_choices"] if row["code"] == "sort")
    assert sort["name"] == "Sorting" and sort["short_code"] == "WPS"
    assert next(row for row in _week(3)["planner"]["role_choices"] if row["code"] == "sort")["name"] == "Sort"


@pytest.mark.parametrize("org", [1, 3])
def test_roles_reject_unauthorized_managers_invalid_fields_and_cross_tenant_codes(configured_planner, org, monkeypatch):
    db, _ = configured_planner
    for role, status in ((None, 401), ("EMPLOYEE", 403)):
        client = _client(org, role)
        assert client.get(ENDPOINT).status_code == status
        assert client.post(ENDPOINT, json={"name": "No", "short_code": "NO1"}).status_code == status
        assert client.patch(f"{ENDPOINT}/wash", json={"active": False}).status_code == status
        assert client.put(f"{ENDPOINT}/reorder", json={"codes": ["wash"]}).status_code == status
    client = _client(org)
    assert client.patch(f"{ENDPOINT}/lint_cleaning", json={"active": False}).status_code == 404
    other_code = "custom_packing" if org == 3 else "custom_quality"
    assert client.patch(f"{ENDPOINT}/{other_code}", json={"active": False}).status_code == 404
    for patch in ({"active": 0}, {"color": "white"}, {"short_code": "LNT"}, {"short_code": "BAD!"},
                  {"name": []}, {"display_order": -2_147_483_649}, {"role_group": "DROP_OFF"}, {"organization_id": 3}):
        assert client.patch(f"{ENDPOINT}/wash", json=patch).status_code == 400
    assert client.put(f"{ENDPOINT}/reorder", json={"codes": ["wash", "wash"]}).status_code == 400
    assert not db.execute("SELECT * FROM ops_planner_scheduling_roles").fetchall()
    monkeypatch.setattr(routes, "load_flags", lambda *_: {"manager_pilot": False})
    assert client.get(ENDPOINT).status_code == 403
    assert client.post(ENDPOINT, json={"name": "No", "short_code": "NO1"}).status_code == 403


def test_missing_migration_does_not_break_existing_weeks(configured_planner):
    db, _ = configured_planner
    db.execute("DROP TABLE ops_planner_scheduling_roles")
    for org in (1, 3):
        response = _client(org).get(ENDPOINT)
        assert response.status_code == 503
        assert response.get_json()["migration"] == "planner_scheduling_roles_v1.sql"
        assert _week(org)["planner"]["role_choices"]


def test_new_role_registration_rolls_back_if_settings_write_fails(configured_planner):
    db, _ = configured_planner
    db.execute("""
        CREATE TRIGGER reject_role_metadata BEFORE INSERT ON ops_planner_scheduling_roles
        BEGIN SELECT RAISE(ABORT, 'metadata unavailable'); END;
    """)
    response = _client(1).post(ENDPOINT, json={"name": "Packing Review", "short_code": "PRV"})
    assert response.status_code == 500
    assert response.get_json()["rolled_back"] is True
    assert not db.execute("SELECT * FROM weekly_schedule_roles WHERE code='custom_packing_review'").fetchall()


def test_scheduling_role_migration_and_storage_against_local_mysql(monkeypatch):
    from pathlib import Path
    from uuid import uuid4

    pytest.importorskip("mysql.connector")
    from backend.scripts.ops_planner_isolated_db import apply_statements, connect
    from backend.ta_helpers import invalidate_schema_cache

    try:
        root = connect(database=None)
    except Exception as exc:
        pytest.skip(f"isolated MySQL on 127.0.0.1:3307 is not running: {exc}")
    schema = f"ops_planner_roles_{uuid4().hex}"
    with root, root.cursor() as setup:
        setup.execute(f"CREATE DATABASE {schema}")
        try:
            with connect(schema) as conn, conn.cursor() as cursor:
                sql = Path(__file__).resolve().parents[1] / "sql"
                for migration in ("operations_planner_v2.sql", "weekly_schedule_roles_v1.sql",
                                  "weekly_schedule_roles_short_code_v1.sql", planner_role_choices.MIGRATION,
                                  planner_role_choices.MIGRATION):
                    apply_statements(cursor, (sql / migration).read_text())
                conn.commit()
            invalidate_schema_cache()
            monkeypatch.setattr(routes, "get_db", lambda: connect(schema))
            for org, display_color in ((1, "#123456"), (3, "#abcdef")):
                client = _client(org)
                response = client.post(ENDPOINT, json={"name": "Runner", "short_code": "RUN", "color": display_color})
                assert response.status_code == 201, response.get_json()
                response = client.patch(f"{ENDPOINT}/custom_runner", json={"name": "Shift Runner", "active": False})
                assert response.status_code == 200, response.get_json()
            with connect(schema) as conn, conn.cursor() as cursor:
                cursor.execute("""
                    SELECT organization_id, code, name, short_code, color, active
                    FROM ops_planner_scheduling_roles ORDER BY organization_id
                """)
                assert cursor.fetchall() == [
                    (1, "custom_runner", "Shift Runner", "RUN", "#123456", 0),
                    (3, "custom_runner", "Shift Runner", "RUN", "#abcdef", 0),
                ]
                cursor.execute("SELECT organization_id, code, name, uses_time_slots FROM weekly_schedule_roles ORDER BY organization_id")
                assert cursor.fetchall() == [(1, "custom_runner", "Runner", 1), (3, "custom_runner", "Runner", 1)]
        finally:
            setup.execute(f"DROP DATABASE {schema}")
            invalidate_schema_cache()
