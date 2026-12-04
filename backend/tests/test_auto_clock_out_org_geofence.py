"""End-of-day clock-out uses each employee's organization geofence.

The scripted cursor never writes. The live check only reads organization 1 and 3.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]


class ScriptCursor:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(str(sql).split()), params))

    def fetchall(self):
        return self.responses.pop(0)

    def fetchone(self):
        return self.responses.pop(0)


def _clock_out(cursor):
    from backend.app import auto_clock_out_stale_users

    with patch("backend.app.table_exists", return_value=True), patch(
        "backend.app.table_has_column", return_value=True
    ), patch("backend.app.ensure_attendance_monitor_tables"):
        return auto_clock_out_stale_users(cursor)


def _responses(wash_fence, vee_fence):
    clock_in = datetime(2026, 12, 2, 8, 0, 0)
    stale = [
        {"employee_id": 101, "clock_in_time": clock_in},
        {"employee_id": 303, "clock_in_time": clock_in},
    ]
    return [
        stale,
        {"organization_id": 1},
        wash_fence,
        {"week_starts_on": 0},
        {},
        {},
        None,
        {"organization_id": 3},
        vee_fence,
        {"week_starts_on": 6},
        {},
        {},
        None,
    ]


def test_clock_out_uses_each_organization_fence_and_week_policy():
    wash = {
        "id": 11,
        "organization_id": 1,
        "label": "Washpro",
        "latitude": 40.1,
        "longitude": -73.1,
        "radius_m": 50,
    }
    vee = {
        "id": 33,
        "organization_id": 3,
        "label": "VeeWash",
        "latitude": 40.9,
        "longitude": -74.9,
        "radius_m": 80,
    }
    cursor = ScriptCursor(_responses(wash, vee))
    assert _clock_out(cursor) == 2
    inserts = [params for sql, params in cursor.calls if sql.startswith("INSERT INTO attendance_events")]
    assert len(inserts) == 2
    assert inserts[0][7] == 11
    assert inserts[0][-1] == 1
    assert float(inserts[0][3]) == 40.1
    assert inserts[1][7] == 33
    assert inserts[1][-1] == 3
    assert float(inserts[1][3]) == 40.9
    discrepancies = [params for sql, params in cursor.calls if "INSERT INTO attendance_discrepancies" in sql]
    assert discrepancies[0][5] != discrepancies[1][5]
    joined = "\n".join(sql for sql, _params in cursor.calls)
    assert "geofence_settings" not in joined


def test_employee_without_an_organization_fence_is_skipped():
    clock_in = datetime(2026, 12, 2, 8, 0, 0)
    cursor = ScriptCursor(
        [
            [{"employee_id": 101, "clock_in_time": clock_in}],
            {"organization_id": 1},
            None,
            None,
            {"week_starts_on": 0},
        ]
    )
    assert _clock_out(cursor) == 0
    assert not any(sql.startswith("INSERT INTO attendance_events") for sql, _params in cursor.calls)
    notes = [
        params
        for sql, params in cursor.calls
        if sql.startswith("INSERT INTO attendance_discrepancies")
        and "AUTO_CLOCK_OUT_UNRESOLVED" in sql
    ]
    assert len(notes) == 1
    assert notes[0][-1] == "no_active_geofence"


def test_monday_policy_matches_the_previous_week_start():
    from backend.app import payroll_cycle_for

    wednesday = datetime(2026, 12, 2).date()
    monday = payroll_cycle_for(wednesday, 0)
    sunday = payroll_cycle_for(wednesday, 6)
    assert monday["week_start"].isoformat() == "2026-11-30"
    assert sunday["week_start"].isoformat() == "2026-11-29"


def _load_env():
    for env_path in (ROOT / ".env", Path("/Users/kamisb./laundry_app/.env")):
        if not env_path.exists():
            continue
        for line in env_path.read_text().splitlines():
            if not line or line.strip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return


def test_database_clock_out_uses_each_company_and_rolls_back():
    """Write fixture rows for Washpro, VeeWash, and two throwaway companies, then roll back."""
    _load_env()
    if not os.getenv("MYSQL_HOST") or not os.getenv("MYSQL_USER"):
        pytest.skip("MYSQL credentials are not available")
    import mysql.connector

    from backend.app import auto_clock_out_stale_users, fetch_org_geofence

    conn = mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
        port=int(os.getenv("MYSQL_PORT") or 3306),
        autocommit=False,
    )
    _delete_clock_fixtures()
    org_ids = []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT COUNT(*) AS n FROM payroll_payments")
        payments_before = int(cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM shift_sessions")
        shifts_before = int(cur.fetchone()["n"])
        cur.execute("SELECT COALESCE(MAX(id), 0) AS n FROM attendance_events")
        events_before = int(cur.fetchone()["n"])
        cur.execute(
            "SELECT COUNT(*) AS n FROM attendance_events WHERE id <= %s",
            (events_before,),
        )
        historical_events = int(cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM attendance_discrepancies")
        discrepancies_before = int(cur.fetchone()["n"])

        def add_org(slug, week_starts):
            cur.execute(
                "INSERT INTO organizations (slug, display_name, active) VALUES (%s, %s, 1)",
                (slug, slug),
            )
            oid = int(cur.lastrowid)
            org_ids.append(oid)
            cur.execute(
                """
                INSERT INTO payroll_period_settings (organization_id, week_starts_on, ref_prefix)
                VALUES (%s, %s, 'ZZ')
                """,
                (oid, week_starts),
            )
            return oid

        def add_user(org_id, username):
            cur.execute(
                """
                INSERT INTO users (username, password_hash, display_name, organization_id, active)
                VALUES (%s, 'not-a-login', %s, %s, 1)
                """,
                (username, username, org_id),
            )
            return int(cur.lastrowid)

        wash_user = add_user(1, "zz-clk-wash")
        vee_user = add_user(3, "zz-clk-vee")
        closed_user = add_user(1, "zz-clk-closed")
        off_org = add_org("zz-clk-off", 0)
        sun_org = add_org("zz-clk-sun", 6)
        off_user = add_user(off_org, "zz-clk-off")
        sun_user = add_user(sun_org, "zz-clk-sun")
        cur.execute(
            """
            INSERT INTO geofences (name, latitude, longitude, radius_meters, active, organization_id)
            VALUES ('inactive', 1, 1, 10, 0, %s)
            """,
            (off_org,),
        )
        cur.execute(
            """
            INSERT INTO geofences (name, latitude, longitude, radius_meters, active, organization_id)
            VALUES ('sunday', 41.0, -74.0, 25, 1, %s)
            """,
            (sun_org,),
        )
        no_org_employee = 2147483001
        cur.execute("SELECT DATE_SUB(CURDATE(), INTERVAL 2 DAY) AS d")
        day = cur.fetchone()["d"]
        clock_in = datetime.combine(day, datetime.min.time()).replace(hour=8)
        clock_out = clock_in.replace(hour=17)

        def punch(employee_id, event_type, when):
            cur.execute(
                """
                INSERT INTO attendance_events (
                    employee_id, event_type, event_time, latitude, longitude,
                    within_geofence, distance_m, notes
                ) VALUES (%s, %s, %s, 0, 0, 1, 0, 'zz-clk-fixture')
                """,
                (employee_id, event_type, when),
            )

        for employee_id in (wash_user, vee_user, off_user, sun_user, no_org_employee, closed_user):
            punch(employee_id, "CLOCK_IN", clock_in)
        punch(closed_user, "CLOCK_OUT", clock_out)
        fixture_ids = [wash_user, vee_user, off_user, sun_user, no_org_employee, closed_user]

        with patch("backend.app.ensure_attendance_monitor_tables"):
            first = auto_clock_out_stale_users(cur, only_employee_ids=fixture_ids)
            second = auto_clock_out_stale_users(cur, only_employee_ids=fixture_ids)
        assert first == 3
        assert second == 0

        wash_fence = fetch_org_geofence(cur, 1)
        vee_fence = fetch_org_geofence(cur, 3)
        assert int(wash_fence["organization_id"]) == 1
        assert int(vee_fence["organization_id"]) == 3
        assert int(wash_fence["id"]) != int(vee_fence["id"])

        def auto_row(employee_id):
            cur.execute(
                """
                SELECT geofence_id, latitude, longitude
                FROM attendance_events
                WHERE employee_id=%s AND notes='AUTO_CLOCK_OUT'
                """,
                (employee_id,),
            )
            return cur.fetchall()

        wash_rows = auto_row(wash_user)
        vee_rows = auto_row(vee_user)
        assert len(wash_rows) == 1 and len(vee_rows) == 1
        assert int(wash_rows[0]["geofence_id"]) == int(wash_fence["id"])
        assert int(vee_rows[0]["geofence_id"]) == int(vee_fence["id"])
        assert float(wash_rows[0]["latitude"]) == float(wash_fence["latitude"])
        assert float(vee_rows[0]["latitude"]) == float(vee_fence["latitude"])
        assert auto_row(off_user) == []
        assert auto_row(no_org_employee) == []
        assert auto_row(closed_user) == []

        def unresolved(employee_id):
            cur.execute(
                """
                SELECT COUNT(*) AS n FROM attendance_discrepancies
                WHERE employee_id=%s AND discrepancy_type='AUTO_CLOCK_OUT_UNRESOLVED' AND status='OPEN'
                """,
                (employee_id,),
            )
            return int(cur.fetchone()["n"])

        assert unresolved(off_user) == 1
        assert unresolved(no_org_employee) == 1

        cur.execute(
            """
            SELECT payroll_week_start FROM attendance_discrepancies
            WHERE employee_id=%s AND discrepancy_type='FORGOT_CLOCK_OUT'
            """,
            (sun_user,),
        )
        assert cur.fetchone()["payroll_week_start"].weekday() == 6
        cur.execute(
            """
            SELECT payroll_week_start FROM attendance_discrepancies
            WHERE employee_id=%s AND discrepancy_type='FORGOT_CLOCK_OUT'
            """,
            (wash_user,),
        )
        assert cur.fetchone()["payroll_week_start"].weekday() == 0

        cur.execute("SELECT COUNT(*) AS n FROM payroll_payments")
        assert int(cur.fetchone()["n"]) == payments_before
        cur.execute("SELECT COUNT(*) AS n FROM shift_sessions")
        assert int(cur.fetchone()["n"]) == shifts_before
        cur.execute(
            "SELECT COUNT(*) AS n FROM attendance_events WHERE id <= %s",
            (events_before,),
        )
        assert int(cur.fetchone()["n"]) == historical_events
        cur.execute(
            """
            SELECT COUNT(*) AS n FROM attendance_discrepancies
            WHERE employee_id NOT IN (%s, %s, %s, %s, %s, %s)
            """,
            tuple(fixture_ids),
        )
        assert int(cur.fetchone()["n"]) == discrepancies_before
    finally:
        conn.rollback()
        conn.close()
        _delete_clock_fixtures()


def _delete_clock_fixtures():
    _load_env()
    if not os.getenv("MYSQL_HOST"):
        return
    import mysql.connector

    conn = mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
        port=int(os.getenv("MYSQL_PORT") or 3306),
        autocommit=True,
    )
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE username LIKE 'zz-clk-%'")
        user_ids = [row[0] for row in cur.fetchall()]
        extra = [2147483001]
        ids = user_ids + extra
        if ids:
            marks = ",".join(["%s"] * len(ids))
            cur.execute(f"DELETE FROM attendance_events WHERE employee_id IN ({marks})", ids)
            cur.execute(
                f"DELETE FROM attendance_discrepancies WHERE employee_id IN ({marks})", ids
            )
            if user_ids:
                user_marks = ",".join(["%s"] * len(user_ids))
                cur.execute(f"DELETE FROM users WHERE id IN ({user_marks})", user_ids)
        cur.execute("SELECT id FROM organizations WHERE slug LIKE 'zz-clk-%'")
        org_ids = [row[0] for row in cur.fetchall()]
        for oid in org_ids:
            cur.execute("DELETE FROM geofences WHERE organization_id=%s", (oid,))
            cur.execute("DELETE FROM payroll_period_settings WHERE organization_id=%s", (oid,))
            cur.execute("DELETE FROM organizations WHERE id=%s", (oid,))
        conn.commit()
    finally:
        conn.close()


def test_live_organization_fences_stay_separate():
    _load_env()
    if not os.getenv("MYSQL_HOST") or not os.getenv("MYSQL_USER"):
        pytest.skip("MYSQL credentials are not available")
    import mysql.connector

    from backend.app import fetch_org_geofence, organization_id_for_employee

    conn = mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
        port=int(os.getenv("MYSQL_PORT") or 3306),
    )
    try:
        cur = conn.cursor(dictionary=True)
        wash = fetch_org_geofence(cur, 1)
        vee = fetch_org_geofence(cur, 3)
        assert wash and vee
        assert int(wash["organization_id"]) == 1
        assert int(vee["organization_id"]) == 3
        assert int(wash["id"]) != int(vee["id"])
        cur.execute("SELECT id FROM users WHERE organization_id=1 ORDER BY id LIMIT 1")
        wash_user = cur.fetchone()
        cur.execute("SELECT id FROM users WHERE organization_id=3 ORDER BY id LIMIT 1")
        vee_user = cur.fetchone()
        assert organization_id_for_employee(cur, wash_user["id"]) == 1
        assert organization_id_for_employee(cur, vee_user["id"]) == 3
        cursor = ScriptCursor(_responses(wash, vee))
        assert _clock_out(cursor) == 2
        inserts = [params for sql, params in cursor.calls if sql.startswith("INSERT INTO attendance_events")]
        assert inserts[0][7] == wash["id"]
        assert inserts[1][7] == vee["id"]
        assert float(inserts[0][3]) != float(inserts[1][3]) or float(inserts[0][4]) != float(inserts[1][4])
    finally:
        conn.rollback()
        conn.close()
