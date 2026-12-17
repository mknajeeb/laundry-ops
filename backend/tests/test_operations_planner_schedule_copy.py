from copy import deepcopy
from datetime import date, timedelta
import json

from flask import Flask
import pytest

from backend import operations_planner_schedule_copy as copy
from backend import operations_planner_v2_routes as routes
from backend.operations_planner_v2 import cell_shifts, empty_state
from backend.weekly_schedule_week import storage_week_for_dow


SOURCE = date(2026, 12, 14)
NEXT = SOURCE + timedelta(days=7)
LATER = NEXT + timedelta(weeks=40)


def shift(user=7, day=0, **changes):
    return {
        "id": 41, "week_start": storage_week_for_dow(SOURCE, day), "user_id": user, "day_of_week": day,
        "start_time": "08:00", "end_time": "08:00", "role": "folder",
        "role_assignments": json.dumps([{"role": "folder", "start_time": "09:00", "end_time": None}]),
        "break_minutes": 40,
        "break_slots": json.dumps([{"start_time": "10:00", "end_time": "10:15"}, {"minutes": 25}, {"flexible_end": True}]),
        "employer_affiliation": "rinse", **changes,
    }


def task(user=7, day=0, **changes):
    return {
        "id": user, "week_start": storage_week_for_dow(SOURCE, day), "user_id": user, "day_of_week": day,
        "role": "machine_clean", "remarks": "Use checklist", "assignment_group_id": "original-group",
        "timing_mode": "specific_time", "start_time": "09:00", "end_time": "09:20",
        "estimated_minutes": 20, "execution_mode": "shared", "display_order": 5,
        "activity_status": "completed", **changes,
    }


def body(destination, **kwargs):
    return {"source_week": SOURCE.isoformat(), "destination": destination, **kwargs}


def test_destinations_use_business_mondays_and_never_advance_into_history():
    assert copy.copy_dates(body("next_week"), SOURCE) == (SOURCE, [NEXT], False)
    assert copy.copy_dates(body("all_future"), SOURCE) == (SOURCE, [NEXT], True)
    assert copy.copy_dates(body("all_future"), NEXT + timedelta(days=6)) == (SOURCE, [NEXT + timedelta(weeks=1)], True)
    selected = [LATER.isoformat(), NEXT.isoformat(), NEXT.isoformat()]
    assert copy.copy_dates(body("selected_weeks", selected_weeks=selected), SOURCE) == (SOURCE, [NEXT, LATER], False)
    with pytest.raises(ValueError, match="Monday"):
        copy.copy_dates(body("selected_weeks", selected_weeks=["2026-12-22"]), SOURCE)
    with pytest.raises(ValueError, match="past"):
        copy.copy_dates(body("next_week"), NEXT + timedelta(weeks=1))
    with pytest.raises(ValueError, match="52"):
        copy.copy_dates(body("selected_weeks", selected_weeks=[NEXT.isoformat()] * 53), SOURCE)


@pytest.mark.parametrize("organization_id", [1, 3])
def test_copy_preserves_stored_modes_and_builds_new_task_groups(organization_id):
    source_shift = shift()
    fixed_shift = shift(id=42, start_time="17:00", end_time="22:00", role_assignments=None, break_slots=None)
    payload = copy.source_payload([source_shift, fixed_shift], [task(), task(user=9), task(user=12)], open_week_task_ids=[12])
    assert payload["shifts"][0]["flexible_end"] is True
    assert payload["shifts"][0]["end_time"] is None
    assert payload["shifts"][0]["role_assignments"][0]["end_time"] is None
    assert payload["shifts"][0]["stored"]["break_slots"] == source_shift["break_slots"]
    assert payload["shifts"][1]["end_time"] == "22:00"
    assert payload["open_week_tasks"] == 1
    assert not any("activity_status" in item or "id" in item for item in payload["tasks"])
    assert payload["tasks"][0]["estimated_minutes"] == 20
    assert payload["tasks"][0]["end_time"] == "09:20"

    class Cursor:
        batches = []

        def executemany(self, sql, rows):
            self.batches.append((sql, rows))

    cursor = Cursor()
    copy._insert_copy(cursor, organization_id, NEXT, payload)
    copy._insert_copy(cursor, organization_id, LATER, payload)
    shifts, tasks, _, later_tasks = cursor.batches
    assert len(shifts[1]) == 2  # Split shifts are not collapsed to one employee/day.
    assert all(value[0] == organization_id and value[1] == NEXT + timedelta(days=6) for value in shifts[1])
    assert shifts[1][0][-1] == source_shift["break_slots"]
    group_index = 4 + copy.TASK_FIELDS.index("assignment_group_id")
    group = tasks[1][0][group_index]
    assert group == tasks[1][1][group_index]
    assert group not in ("original-group", later_tasks[1][0][group_index])
    assert "IGNORE" not in tasks[0] and "UPDATE" not in tasks[0]


def test_conflicts_find_distant_rows_patterns_publication_and_monday_legacy_tasks():
    payload = copy.source_payload([shift()], [task()])
    state = empty_state()
    state["weeks"][LATER.isoformat()] = {"status": "published"}
    state["patterns"] = [{"user_id": 7, "day_of_week": 0, "effective_from": LATER, "effective_until": None, "shift": {}}]
    state["exceptions"] = [{"user_id": 7, "day_of_week": 0, "week_monday": NEXT, "kind": "deleted"}]
    rows = [shift(week_start=storage_week_for_dow(LATER, 0)), shift(user=11)]
    tasks = [task(week_start=NEXT), task(week_start=NEXT, role="different_task")]
    assert [item["kind"] for item in copy.copy_conflicts(state, payload, [NEXT], True, rows, tasks)] == [
        "exception", "task", "pattern", "published", "shift",
    ]
    assert [item["kind"] for item in copy.copy_conflicts(state, payload, [NEXT], False, rows, tasks)] == ["exception", "task"]


def test_future_copy_stores_patterns_and_seeds_only_the_requested_week(monkeypatch):
    state = empty_state()
    payload = copy.source_payload([shift()], [task(), task(user=9)])
    seeded = []
    monkeypatch.setattr(copy, "_insert_copy", lambda cursor, org, monday, payload, **kw: seeded.append((monday, kw)))
    monkeypatch.setattr(copy, "save_state", lambda *args: None)
    monkeypatch.setattr(copy, "write_planner_audit", lambda *args: None)
    copy.apply_copy(None, 3, state, SOURCE, [NEXT], True, payload, 100)
    assert seeded == [(NEXT, {"remember": True})]
    assert len(state["patterns"]) == 2
    assert cell_shifts(state, 7, 0, SOURCE) == []
    assert cell_shifts(state, 7, 0, LATER)[0]["flexible_end"] is True
    assert len(copy.pending_copy_week(state, LATER, set())["tasks"]) == 2
    assert copy.pending_copy_week(state, LATER, {(7, 0), (9, 0)}) == {"shifts": [], "tasks": []}
    state["exceptions"] = [{"user_id": 7, "day_of_week": 0, "week_monday": LATER, "kind": "deleted"}]
    assert copy.pending_copy_week(state, LATER, set()) == {"shifts": [], "tasks": []}


@pytest.mark.parametrize("organization_id", [1, 3])
def test_lazy_week_materialization_writes_once_and_leaves_late_conflicts_alone(monkeypatch, organization_id):
    from backend import payroll_schedule

    class Cursor:
        consumed = []

        def execute(self, sql, args):
            assert args == (organization_id, LATER)

        def fetchall(self):
            return self.consumed

    cursor = Cursor()
    state = empty_state()
    payload = copy.source_payload([shift()], [task()])
    copy.add_copy_patterns(state, NEXT, payload)
    existing_rows = [shift(week_start=storage_week_for_dow(LATER, 0))]
    seeded = []

    def write(cursor, org, week, contents, *, remember):
        assert org == organization_id and week == LATER and remember
        seeded.append(contents)
        cursor.consumed = [{"user_id": 7, "day_of_week": 0}]

    monkeypatch.setattr(copy, "require_schema", lambda cursor: None)
    monkeypatch.setattr(copy, "copy_tasks_enabled", lambda cursor, org: org == 1)
    monkeypatch.setattr(copy, "planned_task_conflicts", lambda *args: [])
    monkeypatch.setattr(copy, "load_destination_rows", lambda cursor, org, *args, **kw: (existing_rows, []))
    monkeypatch.setattr(copy, "_insert_copy", write)
    monkeypatch.setattr(copy, "write_planner_audit", lambda *args: None)
    monkeypatch.setattr(payroll_schedule, "worker_exists_in_schedule_grid", lambda conn, org, user: org == organization_id)
    blocked = copy.materialize_copy_week(None, cursor, organization_id, state, LATER, 100)
    assert [issue["kind"] for issue in blocked] == ["shift"]
    assert not seeded
    existing_rows.clear()
    assert copy.materialize_copy_week(None, cursor, organization_id, state, LATER, 100) == []
    assert len(seeded[0]["tasks"]) == (1 if organization_id == 1 else 0)
    assert copy.materialize_copy_week(None, cursor, organization_id, state, LATER, 100) == []
    assert len(seeded) == 1


@pytest.mark.parametrize("organization_id", [1, 3])
def test_scoped_recurrence_accepts_its_own_rows_and_seeds_other_cells_independently(monkeypatch, organization_id):
    from backend import payroll_schedule

    state = empty_state()
    existing = [shift(day=1, role="wash", start_time="05:00", end_time="05:00", break_minutes=0,
                      break_slots='[{"flexible_end":true}]', role_assignments=None, employer_affiliation="washpro",
                      week_start=storage_week_for_dow(SOURCE, 1))]
    conflicting = {**existing[0], "user_id": 8, "role": "fold"}
    safe = {**existing[0], "user_id": 9}
    payload = copy.source_payload([existing[0], {**existing[0], "user_id": 8}, safe], [])
    copy.add_copy_patterns(state, SOURCE, payload)
    for row in state["patterns"]:
        row["shift"]["scoped_shift_save"] = True
    remembered, inserted = [], []
    monkeypatch.setattr(copy, "load_pending_copy_week",
                        lambda _c, org, _s, _m, *, scoped: payload if scoped and org == organization_id else {"shifts": [], "tasks": []})
    monkeypatch.setattr(copy, "_read_rows", lambda *_args, **_kwargs: [*existing, conflicting])
    monkeypatch.setattr(copy, "remember_shift_cells", lambda _, org, cells: remembered.extend(cells))
    monkeypatch.setattr(copy, "_insert_copy", lambda _, org, week, rows, **kw: inserted.extend(rows["shifts"]))
    monkeypatch.setattr(copy, "write_planner_audit", lambda *_args: None)
    monkeypatch.setattr(payroll_schedule, "worker_exists_in_schedule_grid", lambda *_args: True)
    [issue] = copy.materialize_copy_week(None, None, organization_id, state, SOURCE, 100)
    assert issue["user_id"] == 8 and issue["scoped_shift_save"]
    assert remembered == [(SOURCE, 7, 1)]
    assert [row["user_id"] for row in inserted] == [9]


@pytest.mark.parametrize("organization_id", [1, 3])
def test_route_preview_is_read_only_and_rechecks_conflicts_in_signed_in_company(monkeypatch, organization_id):
    from backend import payroll_schedule

    class LocalConnection:
        commits = 0

        def cursor(self, **kwargs):
            return self

        def close(self):
            pass

        def commit(self):
            self.commits += 1

        def rollback(self):
            pass

    conn = LocalConnection()
    payload = copy.source_payload([shift()], [])
    existing = {1: [], 3: []}
    other_org = 3 if organization_id == 1 else 1
    existing[other_org] = [shift(week_start=storage_week_for_dow(NEXT, 0))]
    written = []
    monkeypatch.setattr(routes, "get_db", lambda: conn)
    monkeypatch.setattr(routes, "business_today", lambda: SOURCE)
    monkeypatch.setattr(routes, "load_flags", lambda cursor, org: {"manager_pilot": org == organization_id})
    monkeypatch.setattr(routes, "allocated_minutes_ready", lambda cursor: True)
    monkeypatch.setattr(routes, "acquire_lock", lambda cursor, org: True)
    monkeypatch.setattr(routes, "release_lock", lambda cursor, org: None)
    monkeypatch.setattr(routes, "load_state", lambda cursor, org, **kwargs: empty_state())
    monkeypatch.setattr(payroll_schedule, "worker_exists_in_schedule_grid", lambda conn, org, user: org == organization_id and user == 7)
    monkeypatch.setattr(copy, "copy_tasks_enabled", lambda cursor, org: org == 3)
    monkeypatch.setattr(copy, "load_copy_source", lambda cursor, org, monday, **kw: deepcopy(payload) if org == organization_id else None)
    monkeypatch.setattr(copy, "load_destination_rows", lambda cursor, org, *args, **kwargs: (existing[org], []))
    monkeypatch.setattr(copy, "planned_task_conflicts", lambda *args: [])
    monkeypatch.setattr(copy, "apply_copy", lambda cursor, org, *args: written.append(org))

    app = Flask(__name__)
    manager = lambda cursor: ({"id": 100, "organization_id": organization_id}, None, None)
    admin_allowed = True
    require_admin = lambda cursor: manager(cursor) if admin_allowed else (None, {"error": "Forbidden"}, 403)
    routes.register_operations_planner_v2_routes(app, require_user=manager, require_admin=require_admin,
                                                require_admin_or_ops=manager, user_org_id=lambda user: user["organization_id"])
    with app.test_client() as client:
        url = "/operations-planner/v2/copy-schedule"
        request = body("next_week", organization_id=other_org)
        preview = client.post(url, json=request)
        assert preview.status_code == 200 and not preview.json["preview"]["conflicts"]
        assert preview.json["preview"]["tasks_enabled"] is (organization_id == 3)
        assert not written and not conn.commits
        token = preview.json["preview"]["token"]
        existing[organization_id] = [shift(week_start=storage_week_for_dow(NEXT, 0))]
        conflict = client.post(url, json={**request, "preview": False, "preview_token": token})
        assert conflict.status_code == 409 and conflict.json["code"] == "copy_conflict"
        assert not written and not conn.commits
        existing[organization_id] = []
        stale = client.post(url, json={**request, "preview": False, "preview_token": "changed"})
        assert stale.status_code == 409 and stale.json["code"] == "copy_preview_changed"
        untouched = client.post(url, json={**request, "preview": False, "preview_token": token})
        assert untouched.status_code == 200 and written == [organization_id] and conn.commits == 1
        if organization_id == 3:
            payload["tasks"] = copy.source_payload([], [task()])["tasks"]
            admin_allowed = False
            denied = client.post(url, json=request)
            assert denied.status_code == 403
            assert "administrator" in denied.json["error"]
            assert written == [organization_id] and conn.commits == 1


@pytest.mark.parametrize("organization_id", [1, 3])
def test_task_module_and_future_rules_are_company_scoped(monkeypatch, organization_id):
    from backend import ta_helpers

    class Cursor:
        def execute(self, sql, args):
            assert args[0] == organization_id
            self.sql = sql

        def fetchall(self):
            if "tenant_entitlements" in self.sql:
                return [{"module_key": "tasks", "enabled": organization_id == 1}]
            if organization_id == 3:
                return []
            return [{
                "code": "machine_clean",
                "recurrence_json": json.dumps({"mode": "recurring", "weekdays": [0], "assignee_user_ids": [7],
                                                "effective_start": LATER.isoformat()}),
            }]

    monkeypatch.setattr(ta_helpers, "table_exists", lambda *args: True)
    monkeypatch.setattr(ta_helpers, "table_has_column", lambda *args: True)
    cursor = Cursor()
    payload = copy.source_payload([], [task()])
    assert copy.copy_tasks_enabled(cursor, organization_id) is (organization_id == 1)
    assert not copy.planned_task_conflicts(cursor, organization_id, payload, [NEXT], False)
    assert copy.planned_task_conflicts(cursor, organization_id, payload, [NEXT], True) == (
        [{"week": LATER.isoformat(), "kind": "task_recurrence", "user_id": 7, "day_of_week": 0}]
        if organization_id == 1 else []
    )
