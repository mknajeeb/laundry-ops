"""Board persistence on the isolated planner database. Organization 1 only."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("mysql.connector")

from backend.scripts.ops_planner_isolated_db import build_app, connect, prepare

WEEK = "2027-08-02"
ORG = 1


def _available():
    try:
        conn = connect(database=None)
        conn.close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _available(), reason="isolated MySQL on port 3307 is not running")


def _clock(value) -> str:
    return str(value or "")[:5]


def _week(client):
    response = client.get(f"/operations-planner/v2/week?week_start={WEEK}")
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _apply(client, body, ok=True):
    response = client.post("/operations-planner/v2/apply", json=body)
    if ok:
        assert response.status_code == 200, response.get_json()
    return response.status_code, response.get_json()


def _tasks(client, body, ok=True):
    response = client.post("/operations-planner/v2/task-assignments", json={"week_start": WEEK, **body})
    if ok:
        assert response.status_code == 200, response.get_json()
    return response.status_code, response.get_json()


def _shift(user_id, day, start="08:00", end="16:00", breaks=None):
    return {
        "op": "create",
        "user_id": user_id,
        "day_of_week": day,
        "shift": {
            "user_id": user_id,
            "day_of_week": day,
            "start_time": start,
            "end_time": end,
            "role": "fold",
            "role_assignments": [{"role": "fold", "start_time": start, "end_time": end}],
            "break_slots": breaks or [],
            "break_minutes": 30 if breaks else 0,
        },
    }


def _rows(sql, params):
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


def test_same_day_employee_move_reloads_on_the_new_employee():
    """A task moved to another employee on the same day is stored and comes back on reload."""
    prepare()
    from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table

    conn = connect()
    cursor = conn.cursor()
    ensure_responsibilities_table(cursor)
    conn.commit()
    cursor.execute(
        "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND role=%s",
        (ORG, "same-day-move"),
    )
    conn.commit()
    cursor.close()
    conn.close()

    client = build_app().test_client()
    status, added = _tasks(client, {"tasks": [{
        "user_id": 8,
        "day_of_week": 1,
        "role": "same-day-move",
        "name": "Same day move",
        "timing_mode": "anytime",
        "execution_mode": "individual",
    }]})
    assert status == 200, added
    created = _week(client)
    row = next(item for item in created["daily_responsibilities"] if item["role"] == "same-day-move")
    assert int(row["user_id"]) == 8 and int(row["day_of_week"]) == 1

    status, moved = _tasks(client, {"updates": [{
        "id": row["id"],
        "user_id": 9,
        "day_of_week": 1,
        "role": "same-day-move",
        "timing_mode": "anytime",
    }]})
    assert status == 200, moved

    reloaded = _week(client)
    stored = next(item for item in reloaded["daily_responsibilities"] if int(item["id"]) == int(row["id"]))
    assert int(stored["user_id"]) == 9
    assert int(stored["day_of_week"]) == 1
    sql_row = _rows(
        "SELECT user_id, day_of_week FROM planned_weekly_schedule_responsibilities WHERE id=%s",
        (row["id"],),
    )[0]
    assert int(sql_row["user_id"]) == 9 and int(sql_row["day_of_week"]) == 1


def test_boards_survive_save_reload_and_refuse_protected_rows():
    prepare()
    from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table

    conn = connect()
    cursor = conn.cursor()
    ensure_responsibilities_table(cursor)
    conn.commit()
    for statement in (
        "DELETE FROM cleaning_task_activities WHERE organization_id=%s",
        "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND week_start IN ('2027-08-01','2027-08-08')",
        "DELETE FROM planned_weekly_schedule_entries WHERE organization_id=%s AND week_start IN ('2027-08-01','2027-08-08')",
    ):
        try:
            cursor.execute(statement, (ORG,))
        except Exception:
            conn.rollback()
    conn.commit()
    cursor.close()
    conn.close()

    app = build_app()
    client = app.test_client()
    loaded = _week(client)
    status, created = _apply(client, {
        "action": "apply_shift_set",
        "scope": "this_week",
        "week_start": WEEK,
        "expected_schedule_token": loaded["planner"]["schedule_token"],
        "operations": [
            _shift(7, 1, breaks=[{"start_time": "12:00", "end_time": "12:30"}]),
            _shift(8, 1),
            _shift(9, 2),
        ],
    })
    assert status == 200 and created["created_ids"]

    status, added = _tasks(client, {"tasks": [
        {"user_id": 9, "day_of_week": 2, "role": "drop-off-customer", "name": "Drop Off Customer", "timing_mode": "specific_time", "start_time": "09:00", "end_time": "09:15", "execution_mode": "individual"},
        {"user_id": 7, "day_of_week": 1, "role": "floor-cleaning", "name": "Floor Cleaning", "timing_mode": "anytime", "execution_mode": "shared", "shared": True, "assignment_group_id": "group-floor"},
        {"user_id": 8, "day_of_week": 1, "role": "floor-cleaning", "name": "Floor Cleaning", "timing_mode": "anytime", "execution_mode": "shared", "shared": True, "assignment_group_id": "group-floor"},
        {"user_id": 7, "day_of_week": 2, "role": "dryer-lint", "name": "Dryer Lint", "timing_mode": "anytime", "execution_mode": "individual"},
    ]})
    assert added["inserted"] == 4

    reloaded = _week(client)
    drop = next(row for row in reloaded["daily_responsibilities"] if row["role"] == "drop-off-customer")
    status, moved = _tasks(client, {"updates": [{
        "id": drop["id"], "user_id": 7, "day_of_week": 3, "role": "drop-off-customer",
        "timing_mode": "specific_time", "start_time": "09:00", "end_time": "09:15",
    }]})
    assert status == 200
    after_move = _week(client)
    stored = next(row for row in after_move["daily_responsibilities"] if int(row["id"]) == int(drop["id"]))
    assert int(stored["user_id"]) == 7 and int(stored["day_of_week"]) == 3
    sql_move = _rows(
        "SELECT user_id, day_of_week, start_time, end_time FROM planned_weekly_schedule_responsibilities WHERE id=%s",
        (drop["id"],),
    )[0]
    assert int(sql_move["user_id"]) == 7 and int(sql_move["day_of_week"]) == 3
    assert str(sql_move["start_time"]).startswith("9:00") or _clock(sql_move["start_time"]) == "09:00"

    before_copy = len(after_move["daily_responsibilities"])
    status, copied = _tasks(client, {"tasks": [{
        "user_id": 8, "day_of_week": 4, "role": "drop-off-customer", "timing_mode": "specific_time",
        "start_time": "09:00", "end_time": "09:15", "execution_mode": "individual",
    }]})
    assert copied["inserted"] == 1
    after_copy = _week(client)
    assert len(after_copy["daily_responsibilities"]) == before_copy + 1
    assert any(int(row["user_id"]) == 8 and int(row["day_of_week"]) == 4 and row["role"] == "drop-off-customer" for row in after_copy["daily_responsibilities"])

    lint = next(row for row in after_copy["daily_responsibilities"] if row["role"] == "dryer-lint")
    status, removed = _tasks(client, {"removals": [lint["id"]]})
    assert status == 200
    assert not _rows("SELECT id FROM planned_weekly_schedule_responsibilities WHERE id=%s", (lint["id"],))

    current = _week(client)
    amina = next(row for row in current["entries"] if int(row["user_id"]) == 7 and int(row["day_of_week"]) == 1)
    stale = current["planner"]["schedule_token"]
    status, resized = _apply(client, {
        "action": "apply_shift_set",
        "scope": "this_week",
        "week_start": WEEK,
        "expected_schedule_token": stale,
        "operations": [{
            "op": "update",
            "id": amina["id"],
            "user_id": 7,
            "day_of_week": 1,
            "shift": {
                "user_id": 7,
                "day_of_week": 1,
                "start_time": "08:00",
                "end_time": "16:00",
                "role": "fold",
                "role_assignments": [{"role": "fold", "start_time": "08:00", "end_time": "16:00"}],
                "break_slots": [{"start_time": "12:15", "end_time": "12:45"}],
                "break_minutes": 30,
            },
        }],
    })
    assert status == 200
    saved = _week(client)
    amina = next(row for row in saved["entries"] if int(row["id"]) == int(amina["id"]))
    slot = amina["break_slots"][0]
    assert _clock(slot["start_time"]) == "12:15" and _clock(slot["end_time"]) == "12:45"
    sql_break = _rows("SELECT break_slots FROM planned_weekly_schedule_entries WHERE id=%s", (amina["id"],))[0]["break_slots"]
    assert "12:15" in str(sql_break) and "12:45" in str(sql_break)

    status, rejected = _apply(client, {
        "action": "apply_shift_set",
        "scope": "this_week",
        "week_start": WEEK,
        "expected_schedule_token": stale,
        "operations": [{
            "op": "update",
            "id": amina["id"],
            "user_id": 7,
            "day_of_week": 1,
            "shift": {
                "start_time": "08:00",
                "end_time": "16:00",
                "role": "fold",
                "role_assignments": [{"role": "fold", "start_time": "08:00", "end_time": "16:00"}],
                "break_slots": [{"start_time": "13:00", "end_time": "13:30"}],
                "break_minutes": 30,
            },
        }],
    }, ok=False)
    assert status == 409
    assert rejected.get("code") == "schedule_changed"
    kept = _week(client)
    kept_slot = next(row for row in kept["entries"] if int(row["id"]) == int(amina["id"]))["break_slots"][0]
    assert _clock(kept_slot["start_time"]) == "12:15"

    status, outside = _apply(client, {
        "action": "apply_shift_set",
        "scope": "this_week",
        "week_start": WEEK,
        "expected_schedule_token": kept["planner"]["schedule_token"],
        "operations": [{
            "op": "update",
            "id": amina["id"],
            "user_id": 7,
            "day_of_week": 1,
            "shift": {
                "start_time": "08:00",
                "end_time": "16:00",
                "role": "fold",
                "role_assignments": [{"role": "fold", "start_time": "08:00", "end_time": "16:00"}],
                "break_slots": [{"start_time": "18:00", "end_time": "18:30"}],
                "break_minutes": 30,
            },
        }],
    }, ok=False)
    assert status >= 400
    still = _week(client)
    still_slot = next(row for row in still["entries"] if int(row["id"]) == int(amina["id"]))["break_slots"][0]
    assert _clock(still_slot["start_time"]) == "12:15"

    shared = next(row for row in still["daily_responsibilities"] if row.get("assignment_group_id") == "group-floor" and int(row["user_id"]) == 7)
    mark = connect()
    mark_cursor = mark.cursor()
    mark_cursor.execute(
        "INSERT INTO cleaning_task_activities (organization_id, responsibility_id, status) VALUES (%s,%s,%s)",
        (ORG, shared["id"], "completed"),
    )
    mark.commit()
    mark_cursor.close()
    mark.close()

    status, blocked_move = _tasks(client, {"updates": [{
        "id": shared["id"], "user_id": 9, "day_of_week": 5, "role": "floor-cleaning", "timing_mode": "anytime",
    }]}, ok=False)
    assert status >= 400
    status, blocked_delete = _tasks(client, {"removals": [shared["id"]]}, ok=False)
    assert status >= 400
    status, blocked_copy = _tasks(client, {"tasks": [{
        "user_id": 9, "day_of_week": 5, "role": "floor-cleaning", "timing_mode": "anytime",
        "execution_mode": "shared", "shared": True, "assignment_group_id": "group-floor",
    }]})
    assert blocked_copy["refused_groups"] >= 1
    assert blocked_copy["inserted"] == 0
    protected = _rows(
        "SELECT user_id, day_of_week FROM planned_weekly_schedule_responsibilities WHERE id=%s",
        (shared["id"],),
    )[0]
    assert int(protected["user_id"]) == 7 and int(protected["day_of_week"]) == 1
    assert not _rows(
        "SELECT id FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND assignment_group_id=%s AND user_id=9",
        (ORG, "group-floor"),
    )


def test_task_assignment_stays_inside_the_company():
    prepare()
    foreign_week = "2027-09-06"
    conn = connect()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO organizations (id, slug, name) VALUES (3, 'veewash', 'VeeWash') "
        "ON DUPLICATE KEY UPDATE slug=VALUES(slug)"
    )
    cursor.execute(
        """
        INSERT INTO users (id, organization_id, display_name, username, email, active)
        VALUES (39, 3, 'Rinse Viewer', 'rinse39', 'rinse39@example.test', 1)
        ON DUPLICATE KEY UPDATE organization_id=3, display_name=VALUES(display_name)
        """
    )
    cursor.execute(
        """
        DELETE FROM planned_weekly_schedule_responsibilities
        WHERE user_id=39
           OR assignment_group_id='cross-company'
           OR (organization_id=1 AND user_id=7 AND week_start='2027-09-05' AND role='floor-cleaning')
        """
    )
    conn.commit()
    cursor.close()
    conn.close()

    app = build_app()
    client = app.test_client()
    status, rejected = _tasks(client, {
        "week_start": foreign_week,
        "tasks": [{
            "user_id": 39, "day_of_week": 1, "role": "floor-cleaning",
            "timing_mode": "anytime", "execution_mode": "individual",
        }],
    }, ok=False)
    assert status == 400
    assert "this company" in rejected["error"]
    assert not _rows(
        "SELECT id FROM planned_weekly_schedule_responsibilities WHERE user_id=39",
        (),
    )

    status, mixed = _tasks(client, {
        "week_start": foreign_week,
        "tasks": [
            {
                "user_id": 7, "day_of_week": 1, "role": "floor-cleaning", "timing_mode": "anytime",
                "execution_mode": "shared", "shared": True, "assignment_group_id": "cross-company",
            },
            {
                "user_id": 39, "day_of_week": 1, "role": "floor-cleaning", "timing_mode": "anytime",
                "execution_mode": "shared", "shared": True, "assignment_group_id": "cross-company",
            },
        ],
    }, ok=False)
    assert status == 400
    assert not _rows(
        "SELECT id FROM planned_weekly_schedule_responsibilities WHERE assignment_group_id=%s",
        ("cross-company",),
    )

    status, added = _tasks(client, {
        "week_start": foreign_week,
        "tasks": [{
            "user_id": 7, "day_of_week": 1, "role": "floor-cleaning",
            "timing_mode": "anytime", "execution_mode": "individual",
        }],
    })
    assert status == 200 and added["inserted"] == 1
    stored = _rows(
        """
        SELECT id, organization_id, user_id FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND week_start=%s AND user_id=7 AND role='floor-cleaning'
        ORDER BY id DESC LIMIT 1
        """,
        (ORG, "2027-09-05"),
    )[0]
    assert int(stored["organization_id"]) == ORG
    status, moved = _tasks(client, {
        "week_start": foreign_week,
        "updates": [{
            "id": stored["id"], "user_id": 39, "day_of_week": 2,
            "role": "floor-cleaning", "timing_mode": "anytime",
        }],
    }, ok=False)
    assert status == 400
    kept = _rows(
        "SELECT organization_id, user_id, day_of_week FROM planned_weekly_schedule_responsibilities WHERE id=%s",
        (stored["id"],),
    )[0]
    assert int(kept["organization_id"]) == ORG
    assert int(kept["user_id"]) == 7
    assert int(kept["day_of_week"]) == 1

    hidden = connect()
    hidden_cursor = hidden.cursor()
    hidden_cursor.execute(
        """
        INSERT INTO planned_weekly_schedule_responsibilities
          (organization_id, week_start, user_id, day_of_week, role, timing_mode, execution_mode)
        VALUES (3, %s, 39, 1, 'floor-cleaning', 'anytime', 'individual')
        """,
        ("2027-09-05",),
    )
    hidden.commit()
    hidden_cursor.close()
    hidden.close()
    visible = client.get(f"/operations-planner/v2/week?week_start={foreign_week}")
    assert visible.status_code == 200
    assert all(int(row.get("organization_id") or 1) != 3 for row in visible.get_json()["daily_responsibilities"])
    assert all(int(row["user_id"]) != 39 for row in visible.get_json()["daily_responsibilities"])


def test_task_review_stays_inside_the_company_and_keeps_history():
    prepare()
    conn = connect()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO organizations (id, slug, name) VALUES (3, 'veewash', 'VeeWash') "
        "ON DUPLICATE KEY UPDATE slug=VALUES(slug)"
    )
    cursor.execute(
        """
        INSERT INTO users (id, organization_id, display_name, username, email, active)
        VALUES (39, 3, 'Rinse Viewer', 'rinse39', 'rinse39@example.test', 1)
        ON DUPLICATE KEY UPDATE organization_id=3
        """
    )
    cursor.execute(
        "DELETE FROM planned_weekly_schedule_responsibilities WHERE role IN ('review-overdue','review-done','review-foreign')"
    )
    cursor.execute(
        """
        INSERT INTO planned_weekly_schedule_responsibilities
          (organization_id, week_start, user_id, day_of_week, role, timing_mode, execution_mode)
        VALUES
          (1, '2026-10-04', 7, 1, 'review-overdue', 'anytime', 'individual'),
          (1, '2026-11-29', 8, 4, 'review-done', 'specific_time', 'individual'),
          (3, '2026-10-04', 39, 1, 'review-foreign', 'anytime', 'individual')
        """
    )
    conn.commit()
    done_id = _rows(
        "SELECT id FROM planned_weekly_schedule_responsibilities WHERE organization_id=1 AND role='review-done'",
        (),
    )[0]["id"]
    cursor.execute(
        "INSERT INTO cleaning_task_activities (organization_id, responsibility_id, status, activity_kind) VALUES (1, %s, 'completed', 'standalone')",
        (done_id,),
    )
    conn.commit()
    cursor.close()
    conn.close()

    client = build_app().test_client()
    response = client.get("/operations-planner/v2/task-review?week_start=2026-11-30&weeks=8")
    assert response.status_code == 200, response.get_json()
    tasks = response.get_json()["tasks"]
    assert all(int(row.get("organization_id") or 1) == 1 for row in tasks)
    assert all(int(row["user_id"]) != 39 for row in tasks)
    overdue = next(row for row in tasks if row["role"] == "review-overdue")
    done = next(row for row in tasks if row["role"] == "review-done")
    assert overdue["calendar_date"] == "2026-10-05"
    assert overdue["employee_name"] == "Amina Cole"
    assert done["activity_status"] == "completed"
    assert done["calendar_date"] == "2026-12-03"


def test_task_review_includes_assignments_older_than_eight_weeks():
    prepare()
    from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table

    conn = connect()
    cursor = conn.cursor()
    ensure_responsibilities_table(cursor)
    cursor.execute("DELETE FROM planned_weekly_schedule_responsibilities WHERE role='review-old'")
    cursor.execute(
        """
        INSERT INTO planned_weekly_schedule_responsibilities
          (organization_id, week_start, user_id, day_of_week, role, timing_mode, execution_mode)
        VALUES (1, '2026-01-04', 7, 1, 'review-old', 'anytime', 'individual')
        """
    )
    conn.commit()
    cursor.close()
    conn.close()
    client = build_app().test_client()
    response = client.get("/operations-planner/v2/task-review?week_start=2026-11-30")
    assert response.status_code == 200, response.get_json()
    old = next(row for row in response.get_json()["tasks"] if row["role"] == "review-old")
    assert old["calendar_date"] == "2026-01-05"
    assert old["employee_name"] == "Amina Cole"


def test_shared_completion_does_not_complete_the_other_person():
    prepare()
    from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table

    conn = connect()
    cursor = conn.cursor()
    ensure_responsibilities_table(cursor)
    cursor.execute("DELETE FROM planned_weekly_schedule_responsibilities WHERE role='status-own'")
    cursor.execute(
        """
        INSERT INTO planned_weekly_schedule_responsibilities
          (organization_id, week_start, user_id, day_of_week, role, timing_mode, execution_mode, assignment_group_id)
        VALUES
          (1, '2026-11-29', 7, 1, 'status-own', 'anytime', 'shared', 'own-status'),
          (1, '2026-11-29', 8, 1, 'status-own', 'anytime', 'shared', 'own-status')
        """
    )
    conn.commit()
    done_id = _rows(
        "SELECT id FROM planned_weekly_schedule_responsibilities WHERE organization_id=1 AND role='status-own' AND user_id=7",
        (),
    )[0]["id"]
    cursor.execute(
        "INSERT INTO cleaning_task_activities (organization_id, responsibility_id, status, activity_kind) VALUES (1, %s, 'completed', 'group')",
        (done_id,),
    )
    conn.commit()
    cursor.close()
    conn.close()
    client = build_app().test_client()
    response = client.get("/operations-planner/v2/week?week_start=2026-11-30")
    assert response.status_code == 200, response.get_json()
    rows = [row for row in response.get_json()["daily_responsibilities"] if row["role"] == "status-own"]
    by_user = {int(row["user_id"]): row for row in rows}
    assert by_user[7]["activity_status"] == "completed"
    assert not by_user[8].get("activity_status")


def test_allocated_minutes_survive_reload_and_ineligible_people_are_refused():
    prepare()
    week = "2027-09-07"
    conn = connect()
    cursor = conn.cursor()
    from backend.planned_weekly_schedule_responsibilities import ensure_responsibilities_table

    ensure_responsibilities_table(cursor)
    cursor.execute(
        "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND week_start IN ('2027-09-06','2027-09-13')",
        (ORG,),
    )
    conn.commit()
    cursor.close()
    conn.close()
    client = build_app().test_client()
    status, added = _tasks(client, {"week_start": week, "tasks": [
        {"user_id": 7, "day_of_week": 1, "role": "floor_cleaning", "timing_mode": "anytime", "estimated_minutes": 25, "execution_mode": "individual"},
        {"user_id": 8, "day_of_week": 1, "role": "floor_cleaning", "timing_mode": "anytime", "execution_mode": "individual"},
        {"user_id": 9, "day_of_week": 2, "role": "floor_cleaning", "timing_mode": "specific_time", "start_time": "10:00", "end_time": "10:20", "estimated_minutes": 20, "execution_mode": "individual"},
        {"user_id": 7, "day_of_week": 3, "role": "lint_cleaning", "timing_mode": "anytime", "estimated_minutes": 15, "execution_mode": "shared", "assignment_group_id": "shared-minutes"},
        {"user_id": 8, "day_of_week": 3, "role": "lint_cleaning", "timing_mode": "anytime", "estimated_minutes": 15, "execution_mode": "shared", "assignment_group_id": "shared-minutes"},
    ]})
    assert status == 200, added
    loaded = client.get(f"/operations-planner/v2/week?week_start={week}")
    assert loaded.status_code == 200
    rows = loaded.get_json()["daily_responsibilities"]
    duration = next(row for row in rows if row["user_id"] == 7 and row["role"] == "floor_cleaning")
    anytime = next(row for row in rows if row["user_id"] == 8 and row["role"] == "floor_cleaning")
    timed = next(row for row in rows if row["user_id"] == 9)
    shared = [row for row in rows if row["role"] == "lint_cleaning"]
    assert duration["estimated_minutes"] == 25
    assert anytime["estimated_minutes"] is None
    assert timed["estimated_minutes"] is None
    assert timed["start_time"].startswith("10:00") and timed["end_time"].startswith("10:20")
    assert {row["estimated_minutes"] for row in shared} == {15}
    refused = client.post("/operations-planner/v2/task-assignments", json={
        "week_start": week,
        "tasks": [{"user_id": 99999, "day_of_week": 1, "role": "floor_cleaning", "timing_mode": "anytime"}],
    })
    assert refused.status_code == 400
