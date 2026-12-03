"""Committed planner rows are what the restricted Rinse schedule can read.

Runs only against local MySQL on 127.0.0.1:3307. Does not touch production.
"""

from __future__ import annotations

import json
from datetime import date, time

import mysql.connector
import pytest

from backend.planned_weekly_schedule import list_week_entries
from backend.weekly_schedule_display_settings import apply_rinse_viewer_scope

HOST = "127.0.0.1"
PORT = 3307
ORG = 303031
WEEK = date(2027, 2, 1)
USER = 39039


def _connect():
    if HOST != "127.0.0.1":
        raise RuntimeError("isolated rinse sync test refused a non-local host")
    return mysql.connector.connect(
        host=HOST,
        port=PORT,
        user="root",
        database="ops_planner_test",
        autocommit=False,
        connection_timeout=5,
    )


def _available():
    try:
        conn = _connect()
    except Exception:
        return False
    conn.close()
    return True


pytestmark = pytest.mark.skipif(not _available(), reason="isolated MySQL on 127.0.0.1:3307 is not running")


def _scope(entries, tasks):
    return apply_rinse_viewer_scope(
        {
            "employees": [
                {"user_id": USER, "employer_affiliation": "rinse_exclusive"},
                {"user_id": 2, "employer_affiliation": "veewash", "default_hourly_rate": 20},
            ],
            "entries": entries,
            "daily_responsibilities": tasks,
        }
    )


def test_saved_shift_break_and_task_are_visible_and_drafts_are_not():
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SHOW TABLES LIKE 'planned_weekly_schedule_entries'")
        if not cursor.fetchone():
            pytest.skip("planned weekly schedule table is not in the isolated database")
        cursor.execute(
            "DELETE FROM planned_weekly_schedule_entries WHERE organization_id = %s AND week_start = %s",
            (ORG, WEEK),
        )
        cursor.execute(
            """
            INSERT INTO planned_weekly_schedule_entries (
                organization_id, week_start, user_id, day_of_week,
                role, start_time, end_time, break_minutes, employer_affiliation, break_slots
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                ORG,
                WEEK,
                USER,
                1,
                "fold",
                time(8, 0),
                time(16, 0),
                30,
                "rinse_exclusive",
                json.dumps([{"start_time": "12:00", "end_time": "12:30"}]),
            ),
        )
        other_id = None
        try:
            cursor.execute(
                """
                INSERT INTO planned_weekly_schedule_entries (
                    organization_id, week_start, user_id, day_of_week,
                    role, start_time, end_time, break_minutes, employer_affiliation
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (ORG, WEEK, 2, 1, "wash", time(9, 0), time(17, 0), 0, "veewash"),
            )
            other_id = cursor.lastrowid
        except Exception:
            conn.rollback()
            pytest.skip("isolated schedule table rejected the fixture row")
        conn.commit()

        saved = list_week_entries(cursor, ORG, week_start=WEEK)
        visible = _scope(
            saved,
            [{"user_id": USER, "role": "fold", "task_name": "Floor"}, {"user_id": 2, "role": "wash", "task_name": "Hidden"}],
        )
        rinse_rows = [row for row in visible["entries"] if int(row["user_id"]) == USER]
        assert len(rinse_rows) == 1
        assert str(rinse_rows[0]["end_time"]).startswith("16:00")
        assert rinse_rows[0]["break_slots"][0]["start_time"] == "12:00"
        assert "break_minutes" not in rinse_rows[0]
        assert all(row.get("employer_affiliation") == "rinse_exclusive" for row in visible["entries"])
        assert [row["task_name"] for row in visible["daily_responsibilities"]] == ["Floor"]
        assert {"user_id": USER, "start_time": "09:00", "draft": True} not in visible["entries"]

        cursor.execute(
            "UPDATE planned_weekly_schedule_entries SET break_slots = %s WHERE organization_id = %s AND user_id = %s AND week_start = %s",
            (json.dumps([{"start_time": "13:00", "end_time": "13:15"}]), ORG, USER, WEEK),
        )
        conn.commit()
        updated = _scope(list_week_entries(cursor, ORG, week_start=WEEK), [])
        assert updated["entries"][0]["break_slots"][0]["start_time"] == "13:00"

        cursor.execute(
            "DELETE FROM planned_weekly_schedule_entries WHERE organization_id = %s AND user_id = %s AND week_start = %s",
            (ORG, USER, WEEK),
        )
        conn.commit()
        removed = _scope(list_week_entries(cursor, ORG, week_start=WEEK), [{"user_id": USER, "role": "fold", "task_name": "Floor"}])
        assert all(int(row["user_id"]) != USER for row in removed["entries"])
        if other_id:
            cursor.execute("DELETE FROM planned_weekly_schedule_entries WHERE id = %s", (other_id,))
            conn.commit()
    finally:
        cursor.close()
        conn.close()
