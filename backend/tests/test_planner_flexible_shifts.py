from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from backend.operations_planner_v2 import normalize_shift, unpublished_schedule_changes
from backend.planned_weekly_schedule import (
    _entry_copy_payload,
    _validate_entry_payload,
    employee_day_timeline,
    serialize_entry,
    timeline_role_hours,
)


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
    {"role": "sort", "start_time": "06:15", "end_time": None, "flexible_end": True},
    {"role": "fold", "start_time": "09:00", "end_time": "11:00"},
    {"role": "sort", "start_time": "11:00", "end_time": None, "flexible_end": True},
]


@pytest.mark.parametrize("open_shift", [True, False])
def test_flexible_roles_can_be_mixed_with_fixed_roles_on_any_shift(open_shift):
    assert normalize_shift(START_ONLY)[0]["role"] == "sort"
    raw = {
        **START_ONLY,
        "end_time": None if open_shift else "14:00",
        "flexible_end": open_shift,
        "role": "sort,fold",
        "role_assignments": ROLE_CHANGES,
    }
    shift, error = normalize_shift(raw)
    assert error is None
    assert shift["role_assignments"] == ROLE_CHANGES

    stored, error = _validate_entry_payload({**shift, "user_id": 7, "day_of_week": 1})
    assert error is None
    assert json.loads(stored["role_assignments"]) == ROLE_CHANGES
    reloaded = serialize_entry(stored)
    assert reloaded["role_assignments"] == [
        {**ROLE_CHANGES[0], "effective_end_time": "09:00"},
        ROLE_CHANGES[1],
        {**ROLE_CHANGES[2], "effective_end_time": None if open_shift else "14:00"},
    ]
    assert [a["end_time"] for a in reloaded["assignments"]] == [None, "11:00", None]
    assert reloaded["break_slots"] == START_ONLY["break_slots"]
    assert reloaded["timed_break_minutes"] == 15
    assert reloaded["unscheduled_break_minutes"] == 15
    assert reloaded["hours"] == (None if open_shift else 7.25)
    assert reloaded["hours_confirmed"] is not open_shift
    assert not unpublished_schedule_changes({"entries": [reloaded]}, {"entries": [reloaded]})
    old_api = {key: value for key, value in reloaded.items() if key != "role_assignments"}
    assert not unpublished_schedule_changes({"entries": [old_api]}, {"entries": [reloaded]})
    assert unpublished_schedule_changes(
        {"entries": [reloaded]},
        {"entries": [{**reloaded, "role_assignments": [{**a, "start_time": "09:15"} for a in reloaded["role_assignments"]]}]},
    )
    assert unpublished_schedule_changes(
        {"entries": [reloaded]},
        {"entries": [{**reloaded, "break_slots": [START_ONLY["break_slots"][0], {"minutes": 10}]}]},
    )

    overlapping = [*ROLE_CHANGES[:-1], {**ROLE_CHANGES[-1], "start_time": "10:00"}]
    assert "overlap" in normalize_shift({**raw, "role_assignments": overlapping})[1]
    tied = [ROLE_CHANGES[0], {**ROLE_CHANGES[1], "start_time": "06:15"}]
    assert "overlap" in normalize_shift({**raw, "role_assignments": tied})[1]


@pytest.mark.parametrize("open_shift", [True, False])
def test_overnight_roles_and_breaks_share_the_shift_timeline(open_shift):
    shift = {
        "user_id": 7,
        "day_of_week": 1,
        "start_time": "22:00",
        "end_time": None if open_shift else "06:00",
        "flexible_end": open_shift,
        "role": "sort,fold",
        "role_assignments": [
            {"role": "fold", "start_time": "01:00", "flexible_end": True},
            {"role": "sort", "start_time": "22:00", "flexible_end": True},
        ],
        "break_slots": [{"start_time": "23:55", "end_time": "00:05"}, {"start_time": "01:30", "end_time": "02:00", "timed": False}, {"minutes": 5}],
    }
    draft, error = normalize_shift(shift)
    assert error is None
    stored, error = _validate_entry_payload({**shift, **draft})
    assert error is None
    loaded = serialize_entry(stored)
    assert [a["start_time"] for a in loaded["role_assignments"]] == ["22:00", "01:00"]
    assert [a["effective_end_time"] for a in loaded["role_assignments"]] == ["01:00", None if open_shift else "06:00"]
    assert loaded["break_slots"] == shift["break_slots"]
    assert loaded["break_minutes"] == 45
    assert loaded["timed_break_minutes"] == 10
    assert loaded["unscheduled_break_minutes"] == 35
    hours = timeline_role_hours(employee_day_timeline([loaded]))
    if open_shift:
        assert loaded["hours"] is None
        assert hours == {}
    else:
        assert hours == pytest.approx({"sort": 17 / 6, "fold": 5})
    bad = [{"role": "sort", "start_time": "22:00", "end_time": "01:15"}, shift["role_assignments"][0]]
    assert "overlap" in normalize_shift({**shift, "role_assignments": bad})[1]


def test_historical_fixed_ranges_and_start_only_role_decode_without_rewriting():
    base = {"start_time": "06:00", "end_time": "14:00", "role": "sort,fold"}
    fixed = serialize_entry({
        **base,
        "role_assignments": '[{"role":"sort","start_time":"06:00","end_time":"10:00"},{"role":"fold","start_time":"09:00","end_time":"14:00"}]',
    })
    assert [(a["role"], a["end_time"]) for a in fixed["role_assignments"]] == [("sort", "10:00"), ("fold", "14:00")]
    assert fixed["hours"] == 8
    legacy = serialize_entry({
        **base,
        "role_assignments": '[{"role":"fold","start_time":"06:00","end_time":null}]',
        "break_slots": '[{"flexible_end":true}]',
    })
    assert legacy["role_assignments"] == [
        {"role": "fold", "start_time": "06:00", "end_time": None, "flexible_end": True, "effective_end_time": None}
    ]
    assert legacy["hours"] is None
    copied = _entry_copy_payload(legacy, day_of_week=2)
    assert copied["flexible_end"] is True
    assert copied["end_time"] is None
    assert json.loads(copied["role_assignments"]) == [
        {"role": "fold", "start_time": "06:00", "end_time": None, "flexible_end": True}
    ]


@pytest.mark.parametrize(("org", "user"), [(1, 7), (3, 20307)], ids=["washpro", "veewash"])
def test_flexible_shift_and_open_role_round_trip_in_local_mysql(monkeypatch, org, user):
    pytest.importorskip("mysql.connector")
    from flask import Flask
    from backend.scripts.ops_planner_isolated_db import connect, prepare

    try:
        probe = connect(database=None)
        probe.close()
    except Exception as exc:
        pytest.skip(f"isolated MySQL on 127.0.0.1:3307 is not running: {exc}")

    prepare()
    from backend import db, operations_planner_v2_routes as routes

    monkeypatch.setattr(db, "get_db", connect)
    monkeypatch.setattr(routes, "get_db", connect)
    app = Flask(__name__)

    def manager(_cursor):
        return {"id": 1, "user_id": 1, "organization_id": org, "roles": ["ADMIN", "OPS"]}, None, None

    routes.register_operations_planner_v2_routes(
        app, require_user=manager, require_admin=manager, require_admin_or_ops=manager,
        user_org_id=lambda actor: actor["organization_id"],
    )
    anchor = date(2028, 8, 7)
    last = anchor + timedelta(weeks=15)
    next_week = anchor + timedelta(weeks=1)
    copy_week = anchor + timedelta(weeks=17)
    day = 1
    first_role = "wash" if org == 1 else "sort"
    start_only = {**START_ONLY, "role": first_role}
    role_changes = [{**row, "role": first_role if row["role"] == "sort" else row["role"]} for row in ROLE_CHANGES]
    with connect() as checked, checked.cursor(dictionary=True) as cursor:
        if org == 3:
            cursor.execute("INSERT IGNORE INTO organizations (id, slug, name) VALUES (3, 'veewash', 'VeeWash Test')")
            cursor.execute(
                """INSERT IGNORE INTO users (id, organization_id, display_name, username, email, active)
                   VALUES (%s, 3, 'Timing Test', 'timing-test', 'timing-test@example.test', 1)""", (user,),
            )
            cursor.execute(
                """INSERT IGNORE INTO payroll_worker_profiles
                   (organization_id, user_id, active, can_work_rinse, can_work_drop_off) VALUES (3, %s, 1, 0, 1)""", (user,),
            )
            cursor.execute("INSERT IGNORE INTO ops_planner_org_flags (organization_id, manager_pilot) VALUES (3, 1)")
            checked.commit()
        client = app.test_client()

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
            actual = [
                {key: value for key, value in assignment.items() if key != "effective_end_time"}
                for assignment in row["role_assignments"]
            ]
            assert actual == expected

        try:
            assert not any(row["user_id"] == user and row["day_of_week"] == day for row in week()["entries"])
            apply(action="apply_shift_set", scope="this_week", operations=[
                {"op": "create", "user_id": user, "day_of_week": day, "shift": start_only},
            ])
            initial = matching_entry()
            assert initial["role"] == first_role
            assert initial["assignments"][0]["full_shift"] is True
            assert_flexible(initial, [])

            mixed = {**start_only, "role": f"{first_role},fold", "role_assignments": role_changes}
            apply(action="apply_shift_set", scope="this_week", operations=[
                {"op": "update", "id": initial["id"], "user_id": user, "day_of_week": day, "shift": mixed},
            ])
            copy_data = {
                "source_week": anchor.isoformat(), "destination": "selected_weeks", "selected_weeks": [copy_week.isoformat()],
            }
            preview = client.post("/operations-planner/v2/copy-schedule", json=copy_data)
            assert preview.status_code == 200, preview.get_json()
            copied = client.post("/operations-planner/v2/copy-schedule", json={
                **copy_data, "preview": False, "preview_token": preview.get_json()["preview"]["token"],
            })
            assert copied.status_code == 200, copied.get_json()
            assert_flexible(matching_entry(copy_week), role_changes)

            assigned = client.post("/operations-planner/v2/task-assignments", json={
                "week_start": anchor.isoformat(),
                "tasks": [{"user_id": user, "day_of_week": day, "role": "floor_cleaning", "timing_mode": "anytime"}],
            })
            assert assigned.status_code == 200, assigned.get_json()
            saved_task = next(row for row in week()["daily_responsibilities"] if row["role"] == "floor_cleaning" and row["user_id"] == user and row["day_of_week"] == day)

            for _ in range(2):
                result = apply(action="apply_cell_scopes", scope="this_and_future", anchor=anchor.isoformat(), cells=[
                    {"user_id": user, "day_of_week": day, "shifts": [mixed]},
                ])
                assert len(result["preview"]["dates"]) == 16
            assert matching_entry()["id"] == initial["id"]
            assert_flexible(matching_entry(), role_changes)
            assert_flexible(matching_entry(next_week), role_changes)
            assert any(row["id"] == saved_task["id"] for row in week()["daily_responsibilities"])
            assert not any(row["role"] == "floor_cleaning" and row["user_id"] == user and row["day_of_week"] == day for row in week(next_week)["daily_responsibilities"])

            for action in ("approve", "publish"):
                result = client.post(f"/operations-planner/v2/weeks/{action}", json={"weeks": [anchor.isoformat()]})
                assert result.status_code == 200, result.get_json()
            cursor.execute("SELECT published_snapshot FROM ops_planner_weeks WHERE organization_id=%s AND week_monday=%s", (org, anchor))
            snapshot = json.loads(cursor.fetchone()["published_snapshot"])
            published = next(row for row in snapshot["entries"] if row["user_id"] == user and row["day_of_week"] == day)
            assert_flexible(published, role_changes)
            assert published["role_assignments"][0]["effective_end_time"] == "09:00"
            assert published["role_assignments"][-1]["effective_end_time"] is None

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
                assert json.loads(row["role_assignments"]) == role_changes
        finally:
            checked.rollback()
            cursor.execute(
                """DELETE FROM planned_weekly_schedule_entries
                   WHERE organization_id=%s AND user_id=%s AND day_of_week=%s
                     AND start_time='06:15' AND DATE_ADD(week_start, INTERVAL 1 DAY) BETWEEN %s AND %s""",
                (org, user, day, anchor, copy_week),
            )
            cursor.execute(
                "DELETE FROM ops_planner_patterns WHERE organization_id=%s AND user_id=%s AND day_of_week=%s AND effective_from=%s",
                (org, user, day, anchor),
            )
            cursor.execute("DELETE FROM ops_planner_weeks WHERE organization_id=%s AND week_monday=%s", (org, anchor))
            cursor.execute(
                """DELETE FROM planned_weekly_schedule_responsibilities
                   WHERE organization_id=%s AND user_id=%s AND day_of_week=%s
                     AND role='floor_cleaning' AND week_start=DATE_SUB(%s, INTERVAL 1 DAY)""",
                (org, user, day, anchor),
            )
            checked.commit()
