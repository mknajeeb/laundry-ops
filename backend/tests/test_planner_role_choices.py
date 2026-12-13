"""Both-company role picker checks with stored configuration and no external DB."""

import sqlite3
from unittest.mock import Mock

import pytest
from flask import Flask

from backend import operations_planner_v2_routes as routes
from backend import (
    planned_weekly_schedule,
    planned_weekly_schedule_responsibilities,
    shift_job_tracking,
    task_recurrence,
    weekly_schedule_roles,
)


class FixtureCursor:
    def __init__(self, db):
        self.cursor = db.cursor()

    def execute(self, sql, args=()):
        self.cursor.execute(sql.replace("%s", "?"), args)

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
                active, uses_time_slots, remarks_enabled, short_code);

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
        db_conn = Mock(cursor=lambda **_: FixtureCursor(db))
        monkeypatch.setattr(routes, "get_db", lambda: db_conn)
        monkeypatch.setattr(routes, "allocated_minutes_ready", lambda _: True)
        monkeypatch.setattr(routes, "load_flags", lambda *_: {"manager_pilot": True})
        monkeypatch.setattr(routes, "load_state", lambda *_: {"weeks": {}})
        monkeypatch.setattr(routes, "schedule_fingerprint", lambda *_: "test")
        monkeypatch.setattr(routes, "load_role_settings", lambda *_: [])
        monkeypatch.setattr(routes, "load_staffing_requirements", lambda *_: [])
        monkeypatch.setattr(routes, "legacy_template_enabled", lambda *_: False)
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


def _week(org):
    app = Flask(__name__)
    def manager(_):
        return {"organization_id": org, "roles": ["admin"]}, None, None

    routes.register_operations_planner_v2_routes(
        app, require_user=manager, require_admin=manager,
        require_admin_or_ops=manager, user_org_id=lambda me: me["organization_id"],
    )
    response = app.test_client().get("/operations-planner/v2/week?week_start=2026-11-30")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_planner_week_preserves_historical_codes_and_filters_new_choices(configured_planner):
    _, history = configured_planner
    washpro, veewash = _week(1), _week(3)
    assert washpro["entries"] == veewash["entries"] == [history]
    assert washpro["planner"]["role_choices"] == [
        {"code": "wash", "label": "Wash-Dry (configured)"},
        {"code": "fold", "label": "Fold"},
        {"code": "hd_operator", "label": "Hang Dry"},
        {"code": "custom_packing", "name": "Packing"},
    ]
    washpro_catalog = {row["code"]: row for row in washpro["role_catalog"]}
    assert washpro_catalog["sort"]["short_code"] == "WPS"

    veewash_catalog = {row["code"]: row for row in veewash["role_catalog"]}
    veewash_choices = {row["code"]: row["name"] for row in veewash["planner"]["role_choices"]}
    assert veewash_choices == {
        row["code"]: row["name"] for row in veewash_catalog.values() if row["active"] and row["uses_time_slots"]
    }
    assert {"sort", "pt_sorter", "weigher", "hd_folder", "attendant", "custom_quality"} <= veewash_choices.keys()
    assert "custom_packing" not in veewash_choices
    assert veewash_choices["non_rinse_folder"] == "VeeWash Folder"
    assert veewash_catalog["non_rinse_folder"]["short_code"] == "VFD"


def test_unlinking_maintenance_roles_does_not_restore_default_choices(configured_planner):
    db, _ = configured_planner
    assert "fold" in {row["code"] for row in _week(1)["planner"]["role_choices"]}
    db.execute("UPDATE ta_task_category_roles SET active=0 WHERE organization_id=1 AND role_id=101")
    db.execute("UPDATE ta_task_categories SET active=0 WHERE id=13")
    shift_job_tracking.invalidate_selection_tree_cache(1)
    assert [row["code"] for row in _week(1)["planner"]["role_choices"]] == ["wash", "custom_packing"]
    assert "fold" in {row["code"] for row in _week(3)["planner"]["role_choices"]}
