from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from backend.operations_planner_v2 import normalize_shift


START_ONLY = {
    "start_time": "06:15",
    "end_time": "",
    "flexible_end": True,
    "role": "sort",
    "break_minutes": 30,
    "break_slots": [{"start_time": "08:00", "end_time": "08:15"}, {"minutes": 15}],
    "role_assignments": [],
}
ROLE_CHANGES = [
    {"role": "sort", "start_time": "06:15", "end_time": "09:00"},
    {"role": "fold", "start_time": "09:00", "end_time": "11:00"},
    {"role": "sort", "start_time": "11:00", "end_time": None},
]


def test_flexible_shift_accepts_final_open_role_but_fixed_and_overlapping_roles_do_not():
    assert normalize_shift(START_ONLY)[0]["role"] == "sort"
    shift, error = normalize_shift({**START_ONLY, "role": "sort,fold", "role_assignments": ROLE_CHANGES})
    assert error is None
    assert shift["end_time"] is None
    assert shift["role_assignments"] == ROLE_CHANGES

    fixed = {**START_ONLY, "flexible_end": False, "end_time": "14:00", "role_assignments": ROLE_CHANGES}
    assert normalize_shift(fixed)[1] == "each role segment needs a role, start, and end"
    assert normalize_shift({**fixed, "role_assignments": ROLE_CHANGES[:-1]})[1] is None

    intermediate = [{**ROLE_CHANGES[0], "end_time": None}, *ROLE_CHANGES[1:]]
    assert normalize_shift({**START_ONLY, "role_assignments": intermediate})[1] == "only the final role segment can have no end"
    out_of_order = [*ROLE_CHANGES[:-1], {**ROLE_CHANGES[-1], "start_time": "10:00"}]
    assert normalize_shift({**START_ONLY, "role_assignments": out_of_order})[1] == "the final role segment must start after earlier role segments end"


def test_flexible_shift_and_open_role_round_trip_in_local_mysql():
    pytest.importorskip("mysql.connector")
    from backend.scripts.ops_planner_isolated_db import build_app, connect, prepare

    try:
        probe = connect(database=None)
        probe.close()
    except Exception as exc:
        pytest.skip(f"isolated MySQL on 127.0.0.1:3307 is not running: {exc}")

    prepare()
    from backend import db, operations_planner_v2_routes as routes

    original_connections = db.get_db, routes.get_db
    anchor = date(2028, 8, 7)
    last = anchor + timedelta(weeks=15)
    next_week = anchor + timedelta(weeks=1)
    user, day, org = 7, 1, 1
    with connect() as checked, checked.cursor(dictionary=True) as cursor:
        client = build_app().test_client()

        def week(monday=anchor):
            res = client.get(f"/operations-planner/v2/week?week_start={monday}")
            assert res.status_code == 200, res.get_json()
            return res.get_json()

        def matching_entry(monday=anchor):
            return next(row for row in week(monday)["entries"] if row["user_id"] == user and row["day_of_week"] == day)

        def apply(**body):
            base = week()
            res = client.post("/operations-planner/v2/apply", json={
                "week_start": anchor.isoformat(),
                "expected_schedule_token": base["planner"]["schedule_token"],
                **body,
            })
            assert res.status_code == 200, res.get_json()
            assert res.get_json()["ok"] is True
            return res.get_json()

        def assert_flexible(row, expected):
            assert row["start_time"] == "06:15"
            assert row["end_time"] is None
            assert row["flexible_end"] is True
            assert row["hours"] is None
            assert row["gross_hours"] is None
            assert row["break_minutes"] == 30
            assert row["break_slots"] == START_ONLY["break_slots"]
            actual = [{key: value for key, value in assignment.items() if key in {"role", "start_time", "end_time"}} for assignment in row["assignments"]]
            assert actual == expected

        try:
            assert not any(row["user_id"] == user and row["day_of_week"] == day for row in week()["entries"])
            apply(action="apply_shift_set", scope="this_week", operations=[
                {"op": "create", "user_id": user, "day_of_week": day, "shift": START_ONLY},
            ])
            initial = matching_entry()
            assert initial["role"] == "sort"
            assert initial["assignments"][0]["full_shift"] is True
            assert_flexible(initial, [{"role": "sort", "start_time": "06:15", "end_time": None}])

            assigned = client.post("/operations-planner/v2/task-assignments", json={
                "week_start": anchor.isoformat(),
                "tasks": [{"user_id": user, "day_of_week": day, "role": "floor_cleaning", "timing_mode": "anytime"}],
            })
            assert assigned.status_code == 200, assigned.get_json()
            saved_task = next(row for row in week()["daily_responsibilities"] if row["role"] == "floor_cleaning" and row["user_id"] == user and row["day_of_week"] == day)

            for _ in range(2):
                result = apply(action="apply_cell_scopes", scope="this_and_future", anchor=anchor.isoformat(), cells=[
                    {"user_id": user, "day_of_week": day, "shifts": [{**START_ONLY, "role": "sort,fold", "role_assignments": ROLE_CHANGES}]},
                ])
                assert len(result["preview"]["dates"]) == 16
            assert matching_entry()["id"] == initial["id"]
            assert_flexible(matching_entry(), ROLE_CHANGES)
            assert_flexible(matching_entry(next_week), ROLE_CHANGES)
            assert any(row["id"] == saved_task["id"] for row in week()["daily_responsibilities"])
            assert not any(row["role"] == "floor_cleaning" and row["user_id"] == user and row["day_of_week"] == day for row in week(next_week)["daily_responsibilities"])

            cursor.execute(
                """SELECT start_time, end_time, break_slots, role_assignments
                   FROM planned_weekly_schedule_entries
                   WHERE organization_id=%s AND user_id=%s AND day_of_week=%s
                     AND start_time='06:15' AND DATE_ADD(week_start, INTERVAL 1 DAY) BETWEEN %s AND %s""",
                (org, user, day, anchor, last),
            )
            stored = cursor.fetchall()
            assert len(stored) == 16
            for row in stored:
                assert row["start_time"] == row["end_time"]
                assert {"flexible_end": True} in json.loads(row["break_slots"])
                assert {"role": "sort", "start_time": "11:00", "end_time": None} in json.loads(row["role_assignments"])
        finally:
            checked.rollback()
            cursor.execute(
                """DELETE FROM planned_weekly_schedule_entries
                   WHERE organization_id=%s AND user_id=%s AND day_of_week=%s
                     AND start_time='06:15' AND DATE_ADD(week_start, INTERVAL 1 DAY) BETWEEN %s AND %s""",
                (org, user, day, anchor, last),
            )
            cursor.execute(
                "DELETE FROM ops_planner_patterns WHERE organization_id=%s AND user_id=%s AND day_of_week=%s AND effective_from=%s",
                (org, user, day, anchor),
            )
            cursor.execute(
                """DELETE FROM planned_weekly_schedule_responsibilities
                   WHERE organization_id=%s AND user_id=%s AND day_of_week=%s
                     AND role='floor_cleaning' AND week_start=DATE_SUB(%s, INTERVAL 1 DAY)""",
                (org, user, day, anchor),
            )
            checked.commit()
            db.get_db, routes.get_db = original_connections
