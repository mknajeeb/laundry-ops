"""Isolated-database proof for one-step Washpro kiosk punches.

Synthetic employees are removed before exit. The PIN is never printed.
"""

from __future__ import annotations

import json
import secrets
import statistics
import time
from datetime import timedelta

import mysql.connector
import pytest

from backend.attendance_pin_break import perform_pin_break_resume, perform_pin_break_start
from backend.attendance_pin_punch import OPEN_BREAK_MESSAGE, perform_pin_punch
from backend.company_origins import WASHPRO_ORG_ID
from backend.hr_compliance import ensure_document_compliance_tables
from backend.payroll_identity import eastern_now_naive
from backend.ta_helpers import hash_password, verify_password

SOCKET = "/tmp/washpro-auth-mysql.sock"


def _connect():
    return mysql.connector.connect(
        unix_socket=SOCKET,
        user="isolated",
        password="isolated-local",
        database="washpro_auth_validation",
        connection_timeout=8,
        autocommit=False,
    )


def _roles(cursor, user_id):
    cursor.execute(
        """
        SELECT r.code FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id=%s
        """,
        (int(user_id),),
    )
    roles = []
    for row in cursor.fetchall():
        roles.append(row["code"] if isinstance(row, dict) else row[0])
    return roles


def _median(samples):
    return statistics.median(samples) if samples else None


@pytest.fixture()
def isolated():
    try:
        conn = _connect()
    except Exception as exc:
        pytest.skip(f"isolated database unavailable: {exc}")
    created = {"user_ids": [], "role_id": None, "setting": None}
    try:
        yield conn, created
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        cur = conn.cursor()
        user_ids = created["user_ids"]
        try:
            if user_ids:
                marks = ",".join(["%s"] * len(user_ids))
                cur.execute(
                    f"SELECT id FROM shift_sessions WHERE user_id IN ({marks})",
                    tuple(user_ids),
                )
                session_ids = [row[0] for row in cur.fetchall()]
                if session_ids:
                    smarks = ",".join(["%s"] * len(session_ids))
                    for table, column in (
                        ("shift_breaks", "shift_session_id"),
                        ("shift_job_segments", "shift_session_id"),
                        ("shift_sessions", "id"),
                    ):
                        try:
                            cur.execute(
                                f"DELETE FROM {table} WHERE {column} IN ({smarks})",
                                tuple(session_ids),
                            )
                        except mysql.connector.Error:
                            conn.rollback()
                for sql in (
                    f"DELETE FROM auth_pin_attempts WHERE user_id IN ({marks})",
                    f"DELETE FROM audit_log WHERE actor_user_id IN ({marks})",
                    f"DELETE FROM payroll_profiles WHERE user_id IN ({marks})",
                    f"DELETE FROM user_roles WHERE user_id IN ({marks})",
                    f"DELETE FROM users WHERE id IN ({marks})",
                ):
                    try:
                        cur.execute(sql, tuple(user_ids))
                    except mysql.connector.Error:
                        conn.rollback()
            if created["role_id"]:
                cur.execute("DELETE FROM roles WHERE id=%s", (created["role_id"],))
            if created["setting"] is not None:
                org_id, previous = created["setting"]
                if previous is None:
                    cur.execute(
                        """
                        DELETE FROM system_settings
                        WHERE organization_id=%s AND skey='clock_payroll_ui_json'
                        """,
                        (org_id,),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE system_settings SET svalue=%s
                        WHERE organization_id=%s AND skey='clock_payroll_ui_json'
                        """,
                        (previous, org_id),
                    )
            conn.commit()
        finally:
            conn.close()


def _add_employee(cur, created, org_id, role_id, pin):
    username = f"iso-kiosk-{secrets.token_hex(4)}"
    cur.execute(
        """
        INSERT INTO users (username, password_hash, display_name, active, organization_id)
        VALUES (%s, %s, %s, 1, %s)
        """,
        (username, hash_password("unused-isolated"), "Isolated Kiosk", org_id),
    )
    user_id = int(cur.lastrowid)
    created["user_ids"].append(user_id)
    cur.execute(
        "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
        (user_id, role_id),
    )
    cur.execute(
        """
        INSERT INTO payroll_profiles (
          user_id, employee_id, first_name, last_name, email, active,
          password_hash, attendance_pin_hash, attendance_pin_last4
        ) VALUES (%s, %s, %s, %s, %s, 1, %s, %s, %s)
        """,
        (
            user_id,
            f"ISO{user_id}",
            "Kiosk",
            username[-4:],
            f"{username}@example.invalid",
            hash_password("unused-payroll"),
            hash_password(pin),
            pin[-4:],
        ),
    )
    return user_id


def test_washpro_one_step_punch_timing_and_repeat_guard(isolated):
    conn, created = isolated
    cur = conn.cursor()
    org_id = int(WASHPRO_ORG_ID)
    cur.execute(
        "SELECT id FROM users WHERE organization_id=%s AND username LIKE 'iso-kiosk-%%'",
        (org_id,),
    )
    leftover = [int(row[0]) for row in cur.fetchall()]
    if leftover:
        created["user_ids"].extend(leftover)
        marks = ",".join(["%s"] * len(leftover))
        cur.execute(f"SELECT id FROM shift_sessions WHERE user_id IN ({marks})", tuple(leftover))
        old_sessions = [row[0] for row in cur.fetchall()]
        if old_sessions:
            smarks = ",".join(["%s"] * len(old_sessions))
            cur.execute(f"DELETE FROM shift_breaks WHERE shift_session_id IN ({smarks})", tuple(old_sessions))
            cur.execute(f"DELETE FROM shift_sessions WHERE id IN ({smarks})", tuple(old_sessions))
        cur.execute(f"DELETE FROM auth_pin_attempts WHERE user_id IN ({marks})", tuple(leftover))
        cur.execute(f"DELETE FROM payroll_profiles WHERE user_id IN ({marks})", tuple(leftover))
        cur.execute(f"DELETE FROM user_roles WHERE user_id IN ({marks})", tuple(leftover))
        cur.execute(f"DELETE FROM users WHERE id IN ({marks})", tuple(leftover))
        created["user_ids"] = []
        conn.commit()
    cur.execute("SELECT COUNT(*) FROM shift_sessions WHERE organization_id=%s", (org_id,))
    shifts_before = int(cur.fetchone()[0])
    cur.execute(
        """
        SELECT svalue FROM system_settings
        WHERE organization_id=%s AND skey='clock_payroll_ui_json'
        """,
        (org_id,),
    )
    row = cur.fetchone()
    created["setting"] = (org_id, row[0] if row else None)
    clock = {"shared_device_attendance": True}
    if row and row[0]:
        try:
            parsed = json.loads(row[0])
            if isinstance(parsed, dict):
                clock = parsed.get("clock") if isinstance(parsed.get("clock"), dict) else {}
                clock["shared_device_attendance"] = True
                parsed["clock"] = clock
                stored = json.dumps(parsed)
            else:
                stored = json.dumps({"clock": clock})
        except json.JSONDecodeError:
            stored = json.dumps({"clock": clock})
    else:
        stored = json.dumps({"clock": clock})
    if row:
        cur.execute(
            """
            UPDATE system_settings SET svalue=%s
            WHERE organization_id=%s AND skey='clock_payroll_ui_json'
            """,
            (stored, org_id),
        )
    else:
        cur.execute(
            """
            INSERT INTO system_settings (organization_id, skey, svalue)
            VALUES (%s, 'clock_payroll_ui_json', %s)
            """,
            (org_id, stored),
        )

    cur.execute(
        """
        SELECT id FROM roles
        WHERE organization_id=%s AND code NOT IN ('ADMIN', 'SUPER_ADMIN', 'PLATFORM_ADMIN')
        ORDER BY id LIMIT 1
        """,
        (org_id,),
    )
    role_row = cur.fetchone()
    if role_row:
        role_id = int(role_row[0])
    else:
        cur.execute(
            """
            INSERT INTO roles (code, name, organization_id, is_system)
            VALUES ('CLOCK', 'Clock', %s, 1)
            """,
            (org_id,),
        )
        role_id = int(cur.lastrowid)
        created["role_id"] = role_id

    pin_a = f"{secrets.randbelow(9000) + 1000}"
    pin_b = f"{secrets.randbelow(9000) + 1000}"
    while pin_b == pin_a:
        pin_b = f"{secrets.randbelow(9000) + 1000}"
    user_a = _add_employee(cur, created, org_id, role_id, pin_a)
    user_b = _add_employee(cur, created, org_id, role_id, pin_b)
    conn.commit()

    clock_in_ms = []
    clock_out_ms = []
    for _ in range(5):
        started = time.perf_counter()
        body, status = perform_pin_punch(conn, "washpro", pin_a, _roles, "127.0.0.1")
        clock_in_ms.append((time.perf_counter() - started) * 1000)
        assert status == 200 and body["ok"] and body["action"] == "CLOCK_IN"
        assert "needs_clock_out_confirmation" not in body

        started = time.perf_counter()
        replay, replay_status = perform_pin_punch(conn, "washpro", pin_a, _roles, "127.0.0.1")
        replay_ms = (time.perf_counter() - started) * 1000
        assert replay_status == 200 and replay["action"] == "CLOCK_IN"
        cur.execute(
            "SELECT COUNT(*) FROM shift_sessions WHERE user_id=%s AND status='active'",
            (user_a,),
        )
        assert int(cur.fetchone()[0]) == 1

        time.sleep(2.5)
        started = time.perf_counter()
        out, out_status = perform_pin_punch(conn, "washpro", pin_a, _roles, "127.0.0.1")
        clock_out_ms.append((time.perf_counter() - started) * 1000)
        assert out_status == 200 and out["ok"] and out["action"] == "CLOCK_OUT"
        assert out["employee_name"]
        cur.execute(
            "SELECT COUNT(*) FROM shift_sessions WHERE user_id=%s AND status='active'",
            (user_a,),
        )
        assert int(cur.fetchone()[0]) == 0
        assert replay_ms >= 0
        time.sleep(2.5)

    bad, bad_status = perform_pin_punch(conn, "washpro", "0000", _roles, "127.0.0.1")
    assert bad_status == 401 and bad["ok"] is False and "employee_name" not in bad

    body, status = perform_pin_punch(conn, "washpro", pin_b, _roles, "127.0.0.1")
    assert status == 200 and body["action"] == "CLOCK_IN"
    started, start_status = perform_pin_break_start(
        conn, "washpro", pin_b, _roles, "127.0.0.1"
    )
    assert start_status == 200 and started["ok"] is True
    time.sleep(2.5)
    blocked, blocked_status = perform_pin_punch(conn, "washpro", pin_b, _roles, "127.0.0.1")
    assert blocked_status == 403 and blocked["ok"] is False
    assert blocked["error"] == OPEN_BREAK_MESSAGE
    cur.execute(
        "SELECT status FROM shift_sessions WHERE user_id=%s AND status='active'",
        (user_b,),
    )
    assert cur.fetchone()[0] == "active"
    cur.execute(
        """
        SELECT COUNT(*) FROM shift_breaks sb
        JOIN shift_sessions ss ON ss.id = sb.shift_session_id
        WHERE ss.user_id=%s AND sb.break_end_at IS NULL
        """,
        (user_b,),
    )
    assert int(cur.fetchone()[0]) == 1
    resumed, resume_status = perform_pin_break_resume(
        conn, "washpro", pin_b, _roles, "127.0.0.1"
    )
    assert resume_status == 200 and resumed["ok"] is True and resumed["on_break"] is False
    time.sleep(2.5)
    out, out_status = perform_pin_punch(conn, "washpro", pin_b, _roles, "127.0.0.1")
    assert out_status == 200 and out["action"] == "CLOCK_OUT"
    cur.execute(
        """
        SELECT status FROM shift_sessions
        WHERE user_id=%s ORDER BY id DESC LIMIT 1
        """,
        (user_b,),
    )
    assert cur.fetchone()[0] == "completed"
    cur.execute(
        """
        SELECT COUNT(*) FROM shift_sessions
        WHERE user_id=%s AND status='active'
        """,
        (user_a,),
    )
    assert int(cur.fetchone()[0]) == 0

    pin_hash = hash_password(pin_a)
    hash_samples = []
    for _ in range(5):
        started = time.perf_counter()
        assert verify_password(pin_hash, pin_a)
        hash_samples.append((time.perf_counter() - started) * 1000)

    probe = conn.cursor()
    started = time.perf_counter()
    ensure_document_compliance_tables(probe)
    first_ddl_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    ensure_document_compliance_tables(probe)
    cached_ddl_ms = (time.perf_counter() - started) * 1000

    print(
        "WASHPRO_KIOSK_TIMING "
        f"clock_in_ms={','.join(f'{n:.1f}' for n in clock_in_ms)} "
        f"median_in={_median(clock_in_ms):.1f} slow_in={max(clock_in_ms):.1f} "
        f"clock_out_ms={','.join(f'{n:.1f}' for n in clock_out_ms)} "
        f"median_out={_median(clock_out_ms):.1f} slow_out={max(clock_out_ms):.1f} "
        f"hash_median={_median(hash_samples):.1f} hash_slow={max(hash_samples):.1f} "
        f"ddl_first={first_ddl_ms:.1f} ddl_cached={cached_ddl_ms:.1f}"
    )

    cur.execute("SELECT COUNT(*) FROM shift_sessions WHERE organization_id=%s", (org_id,))
    # Synthetic shifts still exist until fixture cleanup. They belong to the test users.
    assert int(cur.fetchone()[0]) >= shifts_before
    cur.execute(
        """
        SELECT COUNT(*) FROM shift_sessions
        WHERE organization_id=%s AND user_id NOT IN (%s, %s)
          AND clock_in_at >= %s
        """,
        (org_id, user_a, user_b, eastern_now_naive() - timedelta(minutes=10)),
    )
    assert int(cur.fetchone()[0]) == 0
