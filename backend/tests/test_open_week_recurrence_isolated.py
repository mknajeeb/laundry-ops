"""Committed planner saves and PIN task activity on loopback MySQL only."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest

pytest.importorskip("mysql.connector")

from backend import cleaning_task_activity as activity
from backend import cleaning_task_activity_routes as pin_routes
from backend import db as app_db
from backend import operations_planner_v2_routes as routes
from backend.scripts import ops_planner_isolated_db as local
from backend.task_catalog import upsert_task_definition
from backend.task_recurrence import ensure_recurrence_tables

MONDAY = date(2028, 4, 3)
SUNDAY = MONDAY + timedelta(days=6)
TODAY = MONDAY + timedelta(days=2)
RECURRENCE = "/operations-planner/v2/task-recurrence"
PIN_TASKS = "/api/public/attendance/pin-cleaning-tasks"


@pytest.fixture(scope="module")
def planner():
    try:
        root = local.connect(database=None)
    except Exception:
        pytest.skip("isolated MySQL on 127.0.0.1:3307 is not running")
    name = f"open_week_test_{uuid4().hex[:12]}"
    original_connect = local.connect
    with pytest.MonkeyPatch.context() as patch:
        connect = lambda database=name: original_connect(database=database)
        patch.setattr(local, "connect", connect)
        patch.setattr(local, "DATABASE", name)
        # The older planner suite uses a minimal activity table. Exercise the
        # real activity schema here without changing that shared fixture.
        seed, rest = local.SEED.split("CREATE TABLE IF NOT EXISTS cleaning_task_activities (", 1)
        patch.setattr(local, "SEED", seed + rest.split(";", 1)[1])
        patch.setattr(app_db, "get_db", app_db.get_db)
        patch.setattr(routes, "get_db", routes.get_db)
        patch.setattr("backend.business_time.business_today", lambda: TODAY)
        patch.setattr(activity, "business_today", lambda: TODAY)
        patch.setattr(activity, "business_now", lambda: datetime.combine(TODAY, datetime.min.time()))
        patch.setattr(pin_routes, "_gate_common", lambda *_args, **_kwargs: ({
            "org_id": 1, "user_id": 7, "session": {},
        }, None))
        patch.setattr(pin_routes, "assert_optional_pin_hub_module", lambda *_args: None)
        try:
            local.prepare()
            with connect() as conn, conn.cursor(dictionary=True) as cursor:
                from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table
                from backend.ta_helpers import invalidate_schema_cache

                invalidate_schema_cache()
                ensure_responsibilities_table(cursor)
                ensure_recurrence_tables(cursor)
                activity.ensure_cleaning_task_activity_tables(cursor)
                cursor.execute("INSERT INTO organizations (id,slug,name) VALUES (2,'second','Second')")
                cursor.execute("INSERT INTO users (id,organization_id,display_name) VALUES (27,2,'Second Employee')")
                cursor.execute("""
                    CREATE TABLE tenant_entitlements (
                        organization_id INT NOT NULL,
                        module_key VARCHAR(64) NOT NULL,
                        enabled TINYINT(1) NOT NULL,
                        PRIMARY KEY (organization_id, module_key)
                    )
                """)
                cursor.execute(
                    "INSERT INTO tenant_entitlements (organization_id, module_key, enabled) VALUES (1,'tasks',1),(2,'tasks',1)"
                )
                conn.commit()
            app = local.build_app()
            pin_routes.register_cleaning_task_activity_routes(
                app, require_user=lambda _: (None, None, None), user_org_id=lambda user: user["organization_id"],
                fetch_user_roles=lambda *_args: [], get_request_ip=lambda: "127.0.0.1",
            )
            yield app.test_client(), connect
        finally:
            with root.cursor() as cursor:
                cursor.execute(f"DROP DATABASE IF EXISTS {name}")
            root.close()
            from backend.ta_helpers import invalidate_schema_cache

            invalidate_schema_cache()


def _define(connect, code, oid=1, **fields):
    with connect() as conn, conn.cursor(dictionary=True) as cursor:
        upsert_task_definition(cursor, oid, code, {
            "name": code, "category_code": "intra_day", "timer_enabled": False,
            "verification_required": False, "verification_method": "none", **fields,
        })
        conn.commit()


def _sql(connect, sql, *params):
    with connect() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def _save(client, code, cadence, **extra):
    payload = {
        "task_code": code, "week_start": str(MONDAY),
        "recurrence": {
            "mode": "recurring", "cadence": cadence, "assignee_user_ids": [7],
            "effective_start": str(MONDAY), **extra,
        },
    }
    return client.post(RECURRENCE, json=payload)


def _week(client, week, code):
    response = client.get(f"/operations-planner/v2/week?week_start={week}")
    assert response.status_code == 200, response.get_json()
    return [r for r in response.json["daily_responsibilities"] if r["role"] == code]


def _pin(connect, code, day=TODAY, oid=1, user=7):
    with connect() as conn, conn.cursor(dictionary=True) as cursor:
        out = activity.list_employee_day_tasks(cursor, oid, user, business_date=day)
        conn.commit()
    return {bucket: [r for r in out[bucket] if r["role"] == code] for bucket in ("pending", "completed", "in_progress")}


def _complete(connect, rid, token, oid=1, user=7):
    with connect() as conn, conn.cursor(dictionary=True) as cursor:
        result = activity.complete_untimed_task(
            conn, cursor, organization_id=oid, user_id=user, responsibility_id=rid,
            shift_session_id=None, submission_id=token,
        )
        conn.commit()
        return result


def test_one_time_daily_and_selected_weekdays_reload(planner):
    client, connect = planner
    for cadence, days in [("daily", list(range(7))), ("weekdays", [0, 2, 4])]:
        code = f"custom_test_dated_{cadence}"
        _define(connect, code)
        response = _save(client, code, cadence, weekdays=days, weekly_frequency=len(days))
        assert response.status_code == 200, response.json
        rows = _week(client, MONDAY, code)
        assert sorted(row["day_of_week"] for row in rows) == days
        assert {row["id"] for row in _week(client, MONDAY, code)} == {row["id"] for row in rows}
        assert len(_pin(connect, code, SUNDAY)["pending"]) == 1
    code = "custom_test_one_time"
    _define(connect, code)
    response = client.post("/operations-planner/v2/task-assignments", json={
        "week_start": str(MONDAY), "tasks": [{"role": code, "user_id": 7, "day_of_week": 3}],
    })
    assert response.status_code == 200, response.json
    assert len(_week(client, MONDAY, code)) == 1
    assert not _week(client, MONDAY + timedelta(days=7), code)
    assert len(_pin(connect, code)["pending"]) == 1
    assert not _pin(connect, code, TODAY + timedelta(days=1))["pending"]


def test_weekly_quota_range_idempotency_and_tenant(planner):
    client, connect = planner
    code = "custom_test_open_quota"
    _define(connect, code)
    _define(connect, code, oid=2)
    response = _save(client, code, "times_per_week", weekly_frequency=2, effective_start=str(TODAY))
    assert response.status_code == 200, response.json
    assert not _week(client, MONDAY - timedelta(days=7), code)
    row, = _week(client, MONDAY, code)
    assert row["weekly_progress"] == {"completed": 0, "required": 2}
    assert row["estimated_minutes"] is None
    rid = row["id"]
    assert not _pin(connect, code, MONDAY)["pending"]
    assert _pin(connect, code, SUNDAY)["pending"][0]["responsibility_id"] == rid
    assert _pin(connect, code, SUNDAY + timedelta(days=1))["pending"][0]["responsibility_id"] != rid
    first = _complete(connect, rid, "first%_completion")
    assert _complete(connect, rid, "first%_completion")["id"] == first["id"]
    second = _complete(connect, rid, "firstXYcompletion")
    assert second["id"] != first["id"]
    with pytest.raises(activity.CleaningTaskError, match="requirement is already complete"):
        _complete(connect, rid, "third")
    pin = _pin(connect, code, SUNDAY)
    assert not pin["pending"]
    assert [r["activity"]["id"] for r in pin["completed"]] == [first["id"], second["id"]]
    assert _week(client, MONDAY, code)[0]["weekly_progress"] == {"completed": 2, "required": 2}
    pin_response = client.post(PIN_TASKS, json={"business_date": str(SUNDAY)})
    assert pin_response.status_code == 200, pin_response.json
    assert [row["activity"]["id"] for row in pin_response.json["completed"] if row["role"] == code] == [first["id"], second["id"]]
    pin_retry = client.post(PIN_TASKS + "/complete-untimed", json={"responsibility_id": rid, "submission_id": "first%_completion"})
    assert pin_retry.status_code == 200 and pin_retry.json["activity"]["id"] == first["id"]
    response = _save(client, code, "times_per_week", weekly_frequency=4, effective_start=str(TODAY))
    assert response.status_code == 200, response.json
    assert _week(client, MONDAY, code)[0]["weekly_progress"] == {"completed": 2, "required": 4}
    changes = _sql(connect, """
        SELECT detail_json FROM ops_planner_audit WHERE organization_id=1
        AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.task_code'))=%s
        AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.action'))='recurrence_modified'
        """, code)
    assert len(changes) == 1
    changed = json.loads(changes[0]["detail_json"])
    assert (changed["previous"]["weekly_frequency"], changed["new"]["weekly_frequency"]) == (2, 4)
    rejection = _save(client, code, "ongoing", assignee_user_ids=[27])
    assert rejection.status_code == 400
    assert not _pin(connect, code, TODAY, oid=2, user=27)["pending"]
    with pytest.raises(activity.CleaningTaskError, match="not assigned"):
        _complete(connect, rid, "first%_completion", oid=2, user=27)
    assert json.loads(_sql(connect, "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=2 AND code=%s", code)[0]["recurrence_json"])["mode"] == "manual"


def test_ongoing_retains_every_record_and_stops_without_rewriting_history(planner):
    client, connect = planner
    code = "custom_test_open_ongoing"
    _define(connect, code)
    response = _save(client, code, "ongoing")
    assert response.status_code == 200, response.json
    rid = _week(client, MONDAY, code)[0]["id"]
    finished_ids = [_complete(connect, rid, f"ongoing-{i}")["id"] for i in range(24)]
    pin = _pin(connect, code)
    assert pin["pending"][0]["weekly_progress"] == {"completed": 24, "required": None}
    assert [r["activity"]["id"] for r in pin["completed"]] == finished_ids
    review = client.get(f"/operations-planner/v2/task-review?week_start={MONDAY}")
    assert review.status_code == 200, review.json
    review_row = next(row for row in review.json["tasks"] if row["id"] == rid)
    assert review_row["cadence"] == "ongoing"
    assert [row["id"] for row in review_row["completion_history"]] == finished_ids
    far = MONDAY + timedelta(days=56)
    assert _week(client, far, code)
    removal = {"task_code": code, "week_start": str(MONDAY), "action": "remove_series", "user_ids": [7], "calendar_date": str(TODAY)}
    preview = client.post(RECURRENCE + "/occurrence", json={**removal, "preview": True})
    assert preview.status_code == 200 and rid in preview.json["protected_ids"]
    response = client.post(RECURRENCE + "/occurrence", json=removal)
    assert response.status_code == 200, response.json
    assert client.post(RECURRENCE + "/occurrence", json=removal).status_code == 200
    assert not _week(client, far, code)
    assert not _pin(connect, code)["pending"]
    assert [r["activity"]["id"] for r in _pin(connect, code)["completed"]] == finished_ids
    assert _complete(connect, rid, "ongoing-0")["id"] == finished_ids[0]
    with pytest.raises(activity.CleaningTaskError, match="not assigned"):
        _complete(connect, rid, "after-stop")
    events = [
        json.loads(row["detail_json"])
        for row in _sql(
            connect,
            "SELECT detail_json FROM ops_planner_audit WHERE organization_id=1 AND JSON_UNQUOTE(JSON_EXTRACT(detail_json,'$.task_code'))=%s ORDER BY id",
            code,
        )
    ]
    assert events[0]["new"]["cadence"] == "ongoing"
    assert [e["action"] for e in events].count("series_removed") == 1
    assert events[-1]["previous"]["protected_ids"] == [rid]


def test_end_date_reconciles_far_weeks_and_one_time_rows_keep_their_day(planner):
    client, connect = planner
    code = "custom_test_end_open"
    _define(connect, code)
    response = client.post("/operations-planner/v2/task-assignments", json={
        "week_start": str(MONDAY), "tasks": [{"role": code, "user_id": 7, "day_of_week": 2}],
    })
    assert response.status_code == 200, response.json
    assert _save(client, code, "ongoing").status_code == 200
    dated, standing = sorted(_week(client, MONDAY, code), key=lambda row: bool(row.get("cadence")))
    assert dated["day_of_week"] == 2 and not dated.get("cadence")
    assert standing["cadence"] == "ongoing"
    assert {row["responsibility_id"] for row in _pin(connect, code, MONDAY + timedelta(days=1))["pending"]} == {
        dated["id"], standing["id"],
    }
    assert [row["responsibility_id"] for row in _pin(connect, code)["pending"]] == [standing["id"]]
    later = MONDAY + timedelta(days=56)
    assert _week(client, later, code)
    response = client.post(RECURRENCE + "/occurrence", json={
        "task_code": code, "week_start": str(MONDAY), "action": "end",
        "effective_end": str(TODAY),
    })
    assert response.status_code == 200, response.json
    assert _pin(connect, code)["pending"]
    assert not _pin(connect, code, TODAY + timedelta(days=1))["pending"]
    assert not _sql(
        connect, "SELECT id FROM planned_weekly_schedule_responsibilities WHERE organization_id=1 AND role=%s AND week_start=%s",
        code, later - timedelta(days=1),
    )
    assert not _week(client, later, code)


def test_open_week_collision_is_atomic_and_removing_one_member_does_not_restore_them(planner):
    client, connect = planner
    code = "custom_test_open_collision"
    _define(connect, code)
    response = client.post("/operations-planner/v2/task-assignments", json={
        "week_start": str(MONDAY), "tasks": [{"role": code, "user_id": 7, "day_of_week": 1}],
    })
    assert response.status_code == 200, response.json
    response = _save(client, code, "times_per_week", weekly_frequency=2)
    assert response.status_code == 400, response.json
    assert len(_week(client, MONDAY, code)) == 1
    assert not _sql(connect, "SELECT id FROM task_schedule_occurrences WHERE organization_id=1 AND task_code=%s", code)
    assert json.loads(_sql(connect, "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=1 AND code=%s", code)[0]["recurrence_json"])["mode"] == "manual"

    code = "custom_test_open_partial"
    _define(connect, code)
    assert _save(client, code, "ongoing", assignee_user_ids=[7, 8], execution_mode="shared").status_code == 200
    rows = _week(client, MONDAY, code)
    assert {row["execution_mode"] for row in rows} == {"shared"}
    response = client.post(RECURRENCE + "/occurrence", json={
        "task_code": code, "week_start": str(MONDAY), "action": "remove_occurrence",
        "recurrence_key": rows[0]["recurrence_key"], "user_ids": [7], "calendar_date": str(TODAY),
    })
    assert response.status_code == 200, response.json
    assert [row["user_id"] for row in _week(client, MONDAY, code)] == [8]
    assert not _pin(connect, code)["pending"]
    assert _pin(connect, code, user=8)["pending"]
    assert {row["user_id"] for row in _week(client, MONDAY + timedelta(days=7), code)} == {7, 8}
    stop = {
        "task_code": code, "week_start": str(MONDAY), "action": "remove_future",
        "user_ids": [7, 8], "calendar_date": str(TODAY),
    }
    assert client.post(RECURRENCE + "/occurrence", json=stop).status_code == 200
    assert client.post(RECURRENCE + "/occurrence", json=stop).status_code == 200
    assert not _week(client, MONDAY + timedelta(days=7), code)


def test_previously_removed_week_does_not_report_a_successful_ongoing_save(planner):
    client, connect = planner
    code = "custom_test_removed_week"
    _define(connect, code)
    assert _save(client, code, "weekdays", weekdays=[0, 2], weekly_frequency=2).status_code == 200
    tuesday = next(row for row in _week(client, MONDAY, code) if row["day_of_week"] == 2)
    response = client.post(RECURRENCE + "/occurrence", json={
        "task_code": code, "week_start": str(MONDAY), "action": "remove_series",
        "recurrence_key": tuesday["recurrence_key"], "user_ids": [7],
        "calendar_date": str(MONDAY + timedelta(days=1)),
    })
    assert response.status_code == 200, response.json
    query = (
        "SELECT id, recurrence_key, status, skip_reason FROM task_schedule_occurrences "
        "WHERE organization_id=1 AND task_code=%s ORDER BY id"
    )
    cancelled = _sql(connect, query, code)
    assert any(row["skip_reason"] == "Removed from series" for row in cancelled)
    response = _save(client, code, "ongoing")
    assert response.status_code == 400
    assert "previously removed" in response.json["error"]
    assert _sql(connect, query, code) == cancelled
    assert not _pin(connect, code)["pending"]


def test_explicit_replacement_starts_on_date_without_reopening_removed_slots(planner):
    client, connect = planner
    old, replacement = "custom_test_retired_series", "custom_test_new_series"
    restart = MONDAY + timedelta(days=7)
    cutoff = restart - timedelta(days=1)
    for code in (old, replacement):
        _define(connect, code)
    assert _save(client, old, "weekdays", weekdays=[1, 3], weekly_frequency=2).status_code == 200
    row = _week(client, MONDAY, old)[0]
    removed = client.post(RECURRENCE + "/occurrence", json={
        "task_code": old, "week_start": str(MONDAY), "action": "remove_series",
        "recurrence_key": row["recurrence_key"], "user_ids": [7],
        "calendar_date": str(MONDAY),
    })
    assert removed.status_code == 200, removed.json
    query = """
        SELECT id, recurrence_key, status, skip_reason FROM task_schedule_occurrences
        WHERE organization_id=1 AND status='cancelled' AND skip_reason='Removed from series' ORDER BY id
    """
    cancelled = _sql(connect, query)
    assert any(item["recurrence_key"].startswith(old + ":") for item in cancelled)
    far_week = restart + timedelta(days=7)

    def save(code, week, **bounds):
        return client.post(RECURRENCE, json={
            "task_code": code, "week_start": str(week),
            "recurrence": {"mode": "recurring", "cadence": "ongoing",
                           "assignee_user_ids": [7], **bounds},
        })

    assert save(old, far_week, effective_start=str(MONDAY)).status_code == 200
    assert len(_week(client, far_week, old)) == 1
    blocked = save(old, restart, effective_start=str(restart))
    assert blocked.status_code == 400 and "previously removed" in blocked.json["error"]
    ended = client.post(RECURRENCE + "/occurrence", json={
        "task_code": old, "week_start": str(restart), "action": "end",
        "effective_end": str(cutoff),
    })
    assert ended.status_code == 200, ended.json
    for _ in range(2):
        created = save(replacement, restart, effective_start=str(restart))
        assert created.status_code == 200, created.json
    assert not _pin(connect, replacement, cutoff)["pending"]
    for day in (restart, restart + timedelta(days=6), far_week):
        assert not _pin(connect, old, day)["pending"]
        assert len(_pin(connect, replacement, day)["pending"]) == 1
    assert len(_week(client, restart, replacement)) == 1
    assert not _week(client, far_week, old)
    assert _sql(connect, query) == cancelled


def test_timed_repeats_keep_actual_durations_off_the_reserved_monday(planner, monkeypatch):
    client, connect = planner
    code = "custom_test_open_timed"
    _define(connect, code, timer_enabled=True)
    assert _save(client, code, "ongoing", allocated_minutes=45).status_code == 200
    rid = _week(client, MONDAY, code)[0]["id"]
    completed = []
    for offset, duration in [(9, 600), (11, 900)]:
        started = datetime.combine(TODAY, datetime.min.time()).replace(hour=offset)
        monkeypatch.setattr(activity, "eastern_now_naive", lambda: started)
        with connect() as conn, conn.cursor(dictionary=True) as cursor:
            row = activity.start_task(
                conn, cursor, organization_id=1, user_id=7, responsibility_id=rid, shift_session_id=None,
            )
            conn.commit()
        monkeypatch.setattr(activity, "eastern_now_naive", lambda: started + timedelta(seconds=duration))
        with connect() as conn, conn.cursor(dictionary=True) as cursor:
            record = activity.complete_task(conn, cursor, organization_id=1, user_id=7, activity_id=row["id"])
            conn.commit()
            retry = activity.complete_task(conn, cursor, organization_id=1, user_id=7, activity_id=row["id"])
            conn.commit()
        assert retry["id"] == record["id"]
        completed.append(record["id"])
    row, = _week(client, MONDAY, code)
    assert row["allocated_minutes"] == 45 and row["estimated_minutes"] is None
    assert row["actual_duration_seconds"] == 1500
    assert [record["id"] for record in row["completion_history"]] == completed
    audit = _sql(connect, "SELECT event_type FROM cleaning_task_activity_events WHERE organization_id=1 AND activity_id IN (%s,%s)", *completed)
    assert [event["event_type"] for event in audit].count("completed") == 2


def test_concurrent_retries_record_one_activity(planner):
    client, connect = planner
    code = "custom_test_concurrent_pins"
    _define(connect, code)
    assert _save(client, code, "ongoing").status_code == 200
    rid = _week(client, MONDAY, code)[0]["id"]
    _pin(connect, code)
    gate = Barrier(2, timeout=5)

    def submit():
        gate.wait()
        return _complete(connect, rid, "same-submission")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [future.result(timeout=10) for future in (pool.submit(submit), pool.submit(submit))]
    assert first["id"] == second["id"]
    assert len(_pin(connect, code)["completed"]) == 1
