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
from backend.task_catalog import upsert_task_definition
from backend.task_recurrence import generate_week, occurrence_in_display_week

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
