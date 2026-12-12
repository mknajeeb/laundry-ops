"""Migration, employment release, and recurrence on the isolated planner database."""

from __future__ import annotations

from datetime import date, time

import pytest

pytest.importorskip("mysql.connector")

from backend.payroll_schedule import (
    apply_employment_end_to_schedule,
    release_future_assignments_for_user,
)
from backend.planner_allocated_minutes_migration import (
    allocated_minutes_ready,
    apply_allocated_minutes_migration,
    rollback_allocated_minutes_migration,
)
from backend.scripts.ops_planner_isolated_db import connect
from backend.task_catalog import list_task_definitions, upsert_task_definition
from backend.task_recurrence import (
    apply_task_removal,
    apply_task_timing,
    generate_week,
    materialize_schedule_weeks,
    missing_opened_week_assignees,
    occurrence_in_display_week,
    plan_task_removal,
    plan_task_timing,
)

ORG = 1
PROBE = "custom_planner_probe"
STORAGE = date(2028, 4, 2)
ENDING = date(2028, 4, 9)
DISPLAY = date(2028, 4, 3)


def _available():
    try:
        conn = connect(database=None)
        conn.close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _available(), reason="isolated MySQL on port 3307 is not running")


def _rule(**extra):
    base = {
        "mode": "recurring",
        "weekdays": [1],
        "assignee_user_ids": [7],
        "execution_mode": "individual",
        "allocated_minutes": 20,
        "effective_start": "2028-04-03",
    }
    base.update(extra)
    return base


def _counts(cursor):
    cursor.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM task_schedule_occurrences
            WHERE organization_id=%s AND task_code=%s) AS occurrences,
          (SELECT COUNT(*) FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s) AS tasks,
          (SELECT COUNT(*) FROM planned_weekly_schedule_responsibilities
            WHERE organization_id<>%s AND role=%s) AS other_company
        """,
        (ORG, PROBE, ORG, PROBE, ORG, PROBE),
    )
    return cursor.fetchone()


def test_minutes_migration_is_idempotent_and_rows_stay_null():
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT COUNT(*) AS n FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s",
            (ORG,),
        )
        existing = int(cursor.fetchone()["n"])
        again = apply_allocated_minutes_migration(cursor)
        assert again["already_present"] is True
        assert again["applied"] is False
        cursor.execute(
            "SELECT COUNT(*) AS n FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s",
            (ORG,),
        )
        assert int(cursor.fetchone()["n"]) == existing

        cursor.execute(
            """
            CREATE TABLE planner_migration_probe (
              id INT PRIMARY KEY,
              timing_mode VARCHAR(20) NOT NULL,
              start_time TIME NULL,
              end_time TIME NULL
            )
            """
        )
        cursor.execute(
            "INSERT INTO planner_migration_probe (id, timing_mode, start_time, end_time) VALUES (%s,%s,%s,%s)",
            (1, "specific_time", time(10, 0), time(10, 20)),
        )
        cursor.execute(
            "INSERT INTO planner_migration_probe (id, timing_mode, start_time, end_time) VALUES (%s,%s,%s,%s)",
            (2, "anytime", None, None),
        )
        first = apply_allocated_minutes_migration(cursor, table="planner_migration_probe")
        assert first["applied"] is True
        second = apply_allocated_minutes_migration(cursor, table="planner_migration_probe")
        assert second["already_present"] is True
        cursor.execute("SELECT id, timing_mode, estimated_minutes FROM planner_migration_probe ORDER BY id")
        rows = cursor.fetchall()
        assert rows[0]["timing_mode"] == "specific_time"
        assert rows[0]["estimated_minutes"] is None
        assert rows[1]["timing_mode"] == "anytime"
        assert rows[1]["estimated_minutes"] is None
        rolled = rollback_allocated_minutes_migration(cursor, table="planner_migration_probe")
        assert rolled["rolled_back"] is True
        assert allocated_minutes_ready(cursor, table="planner_migration_probe") is False
        cursor.execute("SELECT COUNT(*) AS n FROM planner_migration_probe")
        assert int(cursor.fetchone()["n"]) == 2
        restored = apply_allocated_minutes_migration(cursor, table="planner_migration_probe")
        assert restored["applied"] is True
    finally:
        cursor.execute("DROP TABLE IF EXISTS planner_migration_probe")
        conn.commit()
        cursor.close()
        conn.close()


def test_employment_end_keeps_future_work_until_that_employee_is_confirmed():
    conn = connect()
    week = date(2028, 8, 6)
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT active FROM payroll_worker_profiles WHERE organization_id=%s AND user_id=%s",
            (ORG, 7),
        )
        before = cursor.fetchone()
        cursor.execute(
            "DELETE FROM planned_weekly_schedule_entries WHERE organization_id=%s AND user_id=%s",
            (ORG, 7),
        )
        cursor.execute(
            "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND user_id=%s",
            (ORG, 7),
        )
        cursor.execute(
            """
            INSERT INTO planned_weekly_schedule_entries (
              organization_id, week_start, user_id, day_of_week, role, start_time, end_time, break_minutes
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (ORG, week, 7, 1, "fold", time(8, 0), time(16, 0), 0),
        )
        cursor.execute(
            """
            INSERT INTO planned_weekly_schedule_responsibilities (
              organization_id, week_start, user_id, day_of_week, role, timing_mode,
              assignment_group_id, execution_mode, estimated_minutes
            ) VALUES (%s,%s,%s,%s,%s,'anytime',%s,'shared',15),
                      (%s,%s,%s,%s,%s,'anytime',%s,'shared',15)
            """,
            (ORG, week, 7, 1, "floor_cleaning", "probe-share", ORG, week, 8, 1, "floor_cleaning", "probe-share"),
        )
        preview = apply_employment_end_to_schedule(
            conn,
            ORG,
            7,
            active=0,
            active_provided=True,
            termination_date="2028-08-06",
            termination_provided=True,
        )
        assert preview["released"] is False
        assert preview["deactivated"] is True
        assert preview["future_schedule"]["shift_count"] == 1
        assert preview["future_schedule"]["task_count"] == 1
        assert preview["future_schedule"]["tasks"][0]["kept_participants"]
        cursor.execute(
            """
            SELECT user_id FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND assignment_group_id='probe-share'
            ORDER BY user_id
            """,
            (ORG,),
        )
        assert [row["user_id"] for row in cursor.fetchall()] == [7, 8]
        released = release_future_assignments_for_user(conn, ORG, 7, as_of=date(2028, 8, 6))
        assert released["removed_task_count"] == 1
        cursor.execute(
            """
            SELECT user_id FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND assignment_group_id='probe-share'
            """,
            (ORG,),
        )
        assert [row["user_id"] for row in cursor.fetchall()] == [8]
        cursor.execute(
            "SELECT active FROM payroll_worker_profiles WHERE organization_id=%s AND user_id=%s",
            (ORG, 7),
        )
        assert int(cursor.fetchone()["active"]) == 0
        assert int(before["active"]) == 1
    finally:
        conn.rollback()
        cursor.close()
        conn.close()


def test_recurrence_generation_does_not_duplicate_or_rewrite_completed_work():
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    try:
        upsert_task_definition(cursor, ORG, PROBE, {
            "name": "Planner probe",
            "category_code": "intra_day",
            "recurrence": _rule(weekdays=[1, 3], execution_mode="individual", assignee_user_ids=[7]),
        })
        task = {"code": PROBE, "recurrence": _rule(weekdays=[1, 3])}
        first = generate_week(cursor, ORG, STORAGE, [task])
        second = generate_week(cursor, ORG, STORAGE, [task])
        assert len(first) == 2
        assert second == []
        counts = _counts(cursor)
        assert counts["occurrences"] == 2
        assert counts["tasks"] == 2
        assert counts["other_company"] == 0

        cursor.execute(
            """
            UPDATE planned_weekly_schedule_responsibilities
               SET estimated_minutes=25
             WHERE organization_id=%s AND role=%s AND day_of_week=3
            """,
            (ORG, PROBE),
        )
        cursor.execute(
            """
            UPDATE task_schedule_occurrences
               SET status='completed'
             WHERE organization_id=%s AND task_code=%s AND day_of_week=3
            """,
            (ORG, PROBE),
        )
        changed = {"code": PROBE, "recurrence": _rule(weekdays=[1], allocated_minutes=40)}
        generate_week(cursor, ORG, STORAGE, [changed])
        cursor.execute(
            """
            SELECT status FROM task_schedule_occurrences
            WHERE organization_id=%s AND task_code=%s AND day_of_week=3
            """,
            (ORG, PROBE),
        )
        assert cursor.fetchone()["status"] == "completed"
        cursor.execute(
            """
            SELECT estimated_minutes FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s AND day_of_week=3
            """,
            (ORG, PROBE),
        )
        assert int(cursor.fetchone()["estimated_minutes"]) == 25

        cursor.execute(
            """
            UPDATE task_schedule_occurrences
               SET status='scheduled', day_of_week=1
             WHERE organization_id=%s AND task_code=%s AND status='completed'
            """,
            (ORG, PROBE),
        )
        generate_week(cursor, ORG, STORAGE, [{"code": PROBE, "recurrence": _rule(weekdays=[1, 3])}])
        narrowed = generate_week(cursor, ORG, STORAGE, [{"code": PROBE, "recurrence": _rule(weekdays=[1])}])
        assert narrowed == []
        cursor.execute(
            """
            SELECT status, day_of_week FROM task_schedule_occurrences
            WHERE organization_id=%s AND task_code=%s
            ORDER BY slot_index
            """,
            (ORG, PROBE),
        )
        statuses = cursor.fetchall()
        assert statuses[0]["status"] == "scheduled"
        assert statuses[1]["status"] == "cancelled"
        cursor.execute(
            """
            SELECT COUNT(*) AS n FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s AND day_of_week=3
            """,
            (ORG, PROBE),
        )
        assert int(cursor.fetchone()["n"]) == 0

        cursor.execute(
            """
            UPDATE task_schedule_occurrences
               SET status='adjusted', day_of_week=2
             WHERE organization_id=%s AND task_code=%s AND slot_index=1
            """,
            (ORG, PROBE),
        )
        generate_week(cursor, ORG, STORAGE, [{"code": PROBE, "recurrence": _rule(weekdays=[1])}])
        cursor.execute(
            """
            SELECT day_of_week, status FROM task_schedule_occurrences
            WHERE organization_id=%s AND task_code=%s AND slot_index=1
            """,
            (ORG, PROBE),
        )
        adjusted = cursor.fetchone()
        assert adjusted["status"] == "adjusted"
        assert int(adjusted["day_of_week"]) == 2

        ended = {"code": PROBE, "recurrence": _rule(weekdays=[1, 3], effective_end="2028-04-01")}
        generate_week(cursor, ORG, STORAGE, [ended])
        cursor.execute(
            """
            UPDATE task_schedule_occurrences SET status='completed'
            WHERE organization_id=%s AND task_code=%s AND slot_index=1
            """,
            (ORG, PROBE),
        )
        generate_week(cursor, ORG, STORAGE, [ended])
        cursor.execute(
            "SELECT status FROM task_schedule_occurrences WHERE organization_id=%s AND task_code=%s AND slot_index=1",
            (ORG, PROBE),
        )
        assert cursor.fetchone()["status"] == "completed"

        daily = {
            "code": PROBE,
            "recurrence": _rule(weekdays=[0, 1, 2, 3, 4, 5, 6], assignee_user_ids=[7, 8], execution_mode="shared"),
        }
        cursor.execute("DELETE FROM task_schedule_occurrences WHERE organization_id=%s AND task_code=%s", (ORG, PROBE))
        cursor.execute(
            "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND role=%s",
            (ORG, PROBE),
        )
        generate_week(cursor, ORG, STORAGE, [daily])
        generate_week(cursor, ORG, ENDING, [daily])
        generate_week(cursor, ORG, STORAGE, [daily])
        cursor.execute(
            """
            SELECT week_start, day_of_week, user_id, assignment_group_id
            FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s
            ORDER BY week_start, day_of_week, user_id
            """,
            (ORG, PROBE),
        )
        placed = cursor.fetchall()
        visible = [row for row in placed if occurrence_in_display_week(row, DISPLAY)]
        days = sorted({int(row["day_of_week"]) for row in visible})
        assert days == [0, 1, 2, 3, 4, 5, 6]
        monday = [row for row in visible if int(row["day_of_week"]) == 1]
        assert {int(row["user_id"]) for row in monday} == {7, 8}
        assert monday[0]["assignment_group_id"]
        assert len(placed) == len({(str(row["week_start"]), row["day_of_week"], row["user_id"]) for row in placed})
    finally:
        cursor.execute("DELETE FROM task_schedule_occurrences WHERE organization_id=%s AND task_code=%s", (ORG, PROBE))
        cursor.execute(
            "DELETE FROM planned_weekly_schedule_responsibilities WHERE organization_id=%s AND role=%s",
            (ORG, PROBE),
        )
        cursor.execute("DELETE FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s", (ORG, PROBE))
        conn.commit()
        cursor.close()
        conn.close()


def _hhmm(value):
    if value is None:
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%H:%M")
    if hasattr(value, "total_seconds"):
        total = int(value.total_seconds())
        return f"{total // 3600:02d}:{(total % 3600) // 60:02d}"
    return str(value)[:5]


def _clocks(cursor, code):
    cursor.execute(
        """
        SELECT week_start, user_id, start_time
        FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND role=%s
        ORDER BY week_start, user_id
        """,
        (ORG, code),
    )
    return [(str(row["week_start"]), int(row["user_id"]), _hhmm(row["start_time"])) for row in cursor.fetchall()]


def _reload(cursor, code):
    cursor.execute(
        "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
        (ORG, code),
    )
    raw = cursor.fetchone()["recurrence_json"]
    import json
    stored = raw if isinstance(raw, dict) else json.loads(raw or "{}")
    return {"code": code, "recurrence": stored}


def test_one_employee_future_clock_survives_weeks_opened_later():
    """A personal future time must be what later generation writes. The other employee stays on the series clock."""
    code = "custom_gate_shared"
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    first = date(2028, 5, 7)
    second = date(2028, 5, 14)
    third = date(2028, 5, 21)
    try:
        upsert_task_definition(cursor, ORG, code, {
            "name": "Shared gate",
            "category_code": "intra_day",
            "recurrence": _rule(
                weekdays=[1],
                assignee_user_ids=[7, 8],
                execution_mode="shared",
                allocated_minutes=None,
                time_window={"start": "09:00", "end": "10:00"},
                effective_start="2028-05-02",
            ),
        })
        task = _reload(cursor, code)
        generate_week(cursor, ORG, first, [task])
        generate_week(cursor, ORG, second, [task])
        plan = plan_task_timing(cursor, ORG, {
            "scope": "future",
            "task_code": code,
            "user_ids": [7],
            "calendar_date": "2028-05-15",
            "placement": "timed",
            "start": "14:00",
            "end": "15:00",
        })
        assert plan["ok"] is True
        assert plan["personal_override"] is True
        assert plan["definition_changes"] is False
        apply_task_timing(cursor, ORG, plan, actor_id=1)
        saved = _reload(cursor, code)
        assert saved["recurrence"]["time_window"]["start"] == "09:00"
        assert saved["recurrence"]["assignee_overrides"][0]["user_id"] == 7
        assert _clocks(cursor, code) == [
            ("2028-05-07", 7, "09:00"),
            ("2028-05-07", 8, "09:00"),
            ("2028-05-14", 7, "14:00"),
            ("2028-05-14", 8, "09:00"),
        ]
        generate_week(cursor, ORG, third, [saved])
        assert ("2028-05-21", 7, "14:00") in _clocks(cursor, code)
        assert ("2028-05-21", 8, "09:00") in _clocks(cursor, code)

        series = plan_task_timing(cursor, ORG, {
            "scope": "series",
            "task_code": code,
            "user_ids": [7],
            "calendar_date": "2028-05-15",
            "placement": "timed",
            "start": "11:00",
            "end": "12:00",
        })
        apply_task_timing(cursor, ORG, series, actor_id=1)
        cleared = _reload(cursor, code)
        assert cleared["recurrence"]["time_window"]["start"] == "11:00"
        assert cleared["recurrence"]["assignee_overrides"] == []
        later = date(2028, 5, 28)
        generate_week(cursor, ORG, later, [cleared])
        clocks = _clocks(cursor, code)
        assert ("2028-05-28", 7, "11:00") in clocks
        assert ("2028-05-28", 8, "11:00") in clocks
    finally:
        conn.rollback()
        cursor.close()
        conn.close()


def test_removed_employee_and_deleted_series_do_not_return():
    """A future removal rewrites the series only after it matches an open assignment.

    The week of June 4 holds Monday June 5. A future removal anchored on June 8
    has no open row yet, so the series stays on both employees. Opening the
    week of June 11 creates that row. The same removal then drops employee 7
    from later weeks and keeps June 5. Ending the remaining series leaves the
    next week empty.
    """
    code = "custom_gate_remove"
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    first = date(2028, 6, 4)
    second = date(2028, 6, 11)
    third = date(2028, 6, 18)
    try:
        upsert_task_definition(cursor, ORG, code, {
            "name": "Removal gate",
            "category_code": "intra_day",
            "recurrence": _rule(
                weekdays=[1],
                assignee_user_ids=[7, 8],
                execution_mode="shared",
                time_window={"start": "09:00", "end": "10:00"},
                effective_start="2028-06-05",
            ),
        })
        task = _reload(cursor, code)
        generate_week(cursor, ORG, first, [task])
        unopened = plan_task_removal(cursor, ORG, {
            "scope": "future",
            "task_code": code,
            "user_ids": [7],
            "calendar_date": "2028-06-08",
        })
        assert unopened["ok"] is True
        assert unopened["remove_ids"] == []
        with pytest.raises(ValueError, match="left unchanged"):
            apply_task_removal(cursor, ORG, unopened, actor_id=1)
        held = _reload(cursor, code)
        assert held["recurrence"]["assignee_user_ids"] == [7, 8]
        assert held["recurrence"]["active"] is not False
        generate_week(cursor, ORG, second, [held])
        removal = plan_task_removal(cursor, ORG, {
            "scope": "future",
            "task_code": code,
            "user_ids": [7],
            "calendar_date": "2028-06-08",
        })
        assert removal["ok"] is True
        assert removal["remove_ids"]
        apply_task_removal(cursor, ORG, removal, actor_id=1)
        saved = _reload(cursor, code)
        assert saved["recurrence"]["assignee_user_ids"] == [8]
        assert saved["recurrence"]["assignee_overrides"] == []
        generate_week(cursor, ORG, second, [saved])
        people = {(week, user) for week, user, _start in _clocks(cursor, code)}
        assert ("2028-06-04", 7) in people
        assert ("2028-06-11", 7) not in people
        assert ("2028-06-11", 8) in people
        end = plan_task_removal(cursor, ORG, {
            "scope": "series",
            "task_code": code,
            "user_ids": [8],
            "calendar_date": "2028-06-08",
        })
        apply_task_removal(cursor, ORG, end, actor_id=1)
        stopped = _reload(cursor, code)
        assert stopped["recurrence"]["active"] is False
        before = len(_clocks(cursor, code))
        assert generate_week(cursor, ORG, third, [stopped]) == []
        assert len(_clocks(cursor, code)) == before
        generate_week(cursor, ORG, third, [stopped])
        assert len(_clocks(cursor, code)) == before
    finally:
        conn.rollback()
        cursor.close()
        conn.close()


def test_activity_group_recurrence_appears_on_the_opened_monday():
    """Washer and Floor Cleaning is an agroup_ role. Saving it must place both people."""
    code = "agroup_probe_washer_floor"
    monday = date(2028, 4, 3)
    conn = connect()
    cursor = conn.cursor(dictionary=True)
    try:
        upsert_task_definition(cursor, ORG, code, {
            "name": "Washer and Floor Cleaning",
            "category_code": "intra_day",
            "recurrence": _rule(
                weekdays=[1],
                assignee_user_ids=[7, 8],
                execution_mode="individual",
                time_window={"start": "09:30", "end": "10:00"},
                effective_start="2028-04-03",
                allocated_minutes=None,
            ),
        })
        listed = {item["code"] for item in list_task_definitions(cursor, ORG)}
        assert code not in listed
        materialize_schedule_weeks(cursor, ORG, monday)
        cursor.execute(
            """
            SELECT user_id, start_time, end_time
            FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s AND week_start=%s AND day_of_week=1
            ORDER BY user_id
            """,
            (ORG, code, date(2028, 4, 2)),
        )
        rows = cursor.fetchall()

        def _hhmm(value):
            if hasattr(value, "hour"):
                return f"{value.hour:02d}:{value.minute:02d}"
            total = int(getattr(value, "total_seconds", lambda: 0)())
            return f"{total // 3600:02d}:{(total % 3600) // 60:02d}"

        clocks = [
            (row["user_id"], _hhmm(row["start_time"]), _hhmm(row["end_time"]))
            for row in rows
        ]
        assert clocks == [
            (7, "09:30", "10:00"),
            (8, "09:30", "10:00"),
        ]
        assert missing_opened_week_assignees(cursor, ORG, code, monday, _rule(
            weekdays=[1],
            assignee_user_ids=[7, 8],
            time_window={"start": "09:30", "end": "10:00"},
            effective_start="2028-04-03",
        )) == []
        before = len(rows)
        materialize_schedule_weeks(cursor, ORG, monday)
        cursor.execute(
            """
            SELECT COUNT(*) AS n FROM planned_weekly_schedule_responsibilities
            WHERE organization_id=%s AND role=%s AND week_start=%s AND day_of_week=1
            """,
            (ORG, code, date(2028, 4, 2)),
        )
        assert int(cursor.fetchone()["n"]) == before
    finally:
        conn.rollback()
        cursor.close()
        conn.close()


def _responsibility_ids(cursor, org, code):
    cursor.execute(
        """
        SELECT id, week_start, user_id
        FROM planned_weekly_schedule_responsibilities
        WHERE organization_id=%s AND role=%s
        ORDER BY week_start, id
        """,
        (org, code),
    )
    return list(cursor.fetchall() or [])


def test_series_removal_stays_stopped_after_later_weeks_open():
    """Deleting a series is stored immediately. Opening a later week must not recreate it.

    A completed row and its audit record stay. The same rule is used for both companies.
    """
    conn = connect(database="ops_planner_browser")
    cursor = conn.cursor(dictionary=True)
    try:
        for org, assignee in ((1, 107), (3, 307)):
            code = f"custom_series_stop_{org}"
            first = date(2028, 7, 2)
            second = date(2028, 7, 9)
            third = date(2028, 7, 16)
            upsert_task_definition(cursor, org, code, {
                "name": "Series stop",
                "category_code": "intra_day",
                "recurrence": _rule(
                    weekdays=[1],
                    assignee_user_ids=[assignee],
                    effective_start="2028-07-03",
                    time_window={"start": "09:00", "end": "09:20"},
                    allocated_minutes=None,
                ),
            })
            cursor.execute(
                "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
                (org, code),
            )
            import json
            raw = cursor.fetchone()["recurrence_json"]
            task = {"code": code, "recurrence": raw if isinstance(raw, dict) else json.loads(raw or "{}")}
            generate_week(cursor, org, first, [task])
            generate_week(cursor, org, second, [task])
            rows = _responsibility_ids(cursor, org, code)
            assert len(rows) >= 2
            kept = rows[0]
            cursor.execute(
                """
                INSERT INTO cleaning_task_activities (
                  organization_id, responsibility_id, user_id, business_date, role,
                  status, started_at, ended_at
                ) VALUES (%s,%s,%s,%s,%s,'completed',%s,%s)
                """,
                (org, kept["id"], assignee, "2028-07-03", code, "2028-07-03 09:00:00", "2028-07-03 09:20:00"),
            )
            series = plan_task_removal(cursor, org, {
                "scope": "series",
                "task_code": code,
                "user_ids": [assignee],
                "calendar_date": "2028-07-03",
            })
            assert series["ok"] is True
            assert kept["id"] in series["protected_ids"]
            assert kept["id"] not in series["remove_ids"]
            apply_task_removal(cursor, org, series, actor_id=1)
            cursor.execute(
                """
                SELECT COUNT(*) AS n FROM ops_planner_audit
                WHERE organization_id=%s
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json, '$.action'))='series_removed'
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json, '$.task_code'))=%s
                """,
                (org, code),
            )
            audit_count = int(cursor.fetchone()["n"])
            assert audit_count >= 1
            materialize_schedule_weeks(cursor, org, third)
            cursor.execute(
                "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
                (org, code),
            )
            stopped_raw = cursor.fetchone()["recurrence_json"]
            stopped = stopped_raw if isinstance(stopped_raw, dict) else json.loads(stopped_raw or "{}")
            assert stopped["active"] is False
            remaining = _responsibility_ids(cursor, org, code)
            assert [row["id"] for row in remaining] == [kept["id"]]
            assert generate_week(cursor, org, third, [{"code": code, "recurrence": stopped}]) == []
            cursor.execute(
                """
                SELECT status, skip_reason FROM task_schedule_occurrences
                WHERE organization_id=%s AND task_code=%s
                """,
                (org, code),
            )
            occurrences = cursor.fetchall()
            assert occurrences
            assert all(row["status"] == "cancelled" for row in occurrences)
            assert all(row["skip_reason"] == "Removed from series" for row in occurrences)
            materialize_schedule_weeks(cursor, org, third)
            assert [row["id"] for row in _responsibility_ids(cursor, org, code)] == [kept["id"]]
            cursor.execute(
                """
                SELECT COUNT(*) AS n FROM ops_planner_audit
                WHERE organization_id=%s
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json, '$.action'))='series_removed'
                  AND JSON_UNQUOTE(JSON_EXTRACT(detail_json, '$.task_code'))=%s
                """,
                (org, code),
            )
            assert int(cursor.fetchone()["n"]) == audit_count

            once = f"custom_occurrence_stop_{org}"
            upsert_task_definition(cursor, org, once, {
                "name": "Occurrence stop",
                "category_code": "intra_day",
                "recurrence": _rule(weekdays=[1], assignee_user_ids=[assignee], effective_start="2028-07-03"),
            })
            cursor.execute(
                "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
                (org, once),
            )
            once_raw = cursor.fetchone()["recurrence_json"]
            once_task = {"code": once, "recurrence": once_raw if isinstance(once_raw, dict) else json.loads(once_raw or "{}")}
            generate_week(cursor, org, first, [once_task])
            generate_week(cursor, org, second, [once_task])
            cursor.execute(
                """
                SELECT remarks FROM planned_weekly_schedule_responsibilities
                WHERE organization_id=%s AND role=%s AND week_start=%s
                """,
                (org, once, first),
            )
            remarks = cursor.fetchone()["remarks"]
            key = str(remarks).split(":", 1)[1]
            one = plan_task_removal(cursor, org, {
                "scope": "this",
                "task_code": once,
                "user_ids": [assignee],
                "calendar_date": "2028-07-03",
                "recurrence_key": key,
            })
            apply_task_removal(cursor, org, one, actor_id=1)
            materialize_schedule_weeks(cursor, org, second)
            cursor.execute(
                """
                SELECT week_start FROM planned_weekly_schedule_responsibilities
                WHERE organization_id=%s AND role=%s
                ORDER BY week_start
                """,
                (org, once),
            )
            weeks = [str(row["week_start"]) for row in cursor.fetchall()]
            assert str(first) not in weeks
            assert str(second) in weeks

            later = f"custom_future_stop_{org}"
            upsert_task_definition(cursor, org, later, {
                "name": "Future stop",
                "category_code": "intra_day",
                "recurrence": _rule(weekdays=[1], assignee_user_ids=[assignee], effective_start="2028-07-03"),
            })
            cursor.execute(
                "SELECT recurrence_json FROM weekly_schedule_roles WHERE organization_id=%s AND code=%s",
                (org, later),
            )
            later_raw = cursor.fetchone()["recurrence_json"]
            later_task = {"code": later, "recurrence": later_raw if isinstance(later_raw, dict) else json.loads(later_raw or "{}")}
            generate_week(cursor, org, first, [later_task])
            generate_week(cursor, org, second, [later_task])
            generate_week(cursor, org, third, [later_task])
            future = plan_task_removal(cursor, org, {
                "scope": "future",
                "task_code": later,
                "user_ids": [assignee],
                "calendar_date": "2028-07-10",
            })
            apply_task_removal(cursor, org, future, actor_id=1)
            materialize_schedule_weeks(cursor, org, third)
            cursor.execute(
                """
                SELECT week_start FROM planned_weekly_schedule_responsibilities
                WHERE organization_id=%s AND role=%s
                ORDER BY week_start
                """,
                (org, later),
            )
            future_weeks = [str(row["week_start"]) for row in cursor.fetchall()]
            assert future_weeks == [str(first)]
    finally:
        conn.rollback()
        cursor.close()
        conn.close()
