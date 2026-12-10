"""Isolated-database proof for Washpro administrator PIN setup.

Uses the local validation schema only. Synthetic rows are removed before exit.
Does not print the PIN or its hash.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta

import mysql.connector
import pytest
from flask import Flask

from backend.attendance_pin_break import perform_pin_break_resume, perform_pin_break_start
from backend.attendance_pin_punch import resolve_user_by_attendance_pin
from backend.payroll_identity import user_has_perm_washpro
from backend.ta_helpers import hash_password, verify_password

SOCKET = "/tmp/washpro-auth-mysql.sock"
SLUG = "iso-pin-admin"


class _OpenConnection:
    def __init__(self, conn):
        self._conn = conn

    def close(self):
        return None

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _connect():
    return mysql.connector.connect(
        unix_socket=SOCKET,
        user="isolated",
        password="isolated-local",
        database="washpro_auth_validation",
        connection_timeout=8,
        autocommit=False,
    )


def _counts(cur):
    cur.execute(
        """
        SELECT u.organization_id, COUNT(*)
        FROM payroll_profiles pp
        JOIN users u ON u.id = pp.user_id
        WHERE u.organization_id IN (1, 3)
        GROUP BY u.organization_id
        """
    )
    profiles = {int(org): int(n) for org, n in cur.fetchall()}
    cur.execute(
        """
        SELECT organization_id, COUNT(*)
        FROM shift_sessions
        WHERE organization_id IN (1, 3)
        GROUP BY organization_id
        """
    )
    shifts = {int(org): int(n) for org, n in cur.fetchall()}
    return profiles, shifts


def _fetch_roles(cursor, user_id):
    cursor.execute(
        """
        SELECT r.code FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id = %s
        """,
        (int(user_id),),
    )
    return [row["code"] if isinstance(row, dict) else row[0] for row in cursor.fetchall()]


@pytest.fixture()
def isolated():
    try:
        conn = _connect()
    except Exception as exc:
        pytest.skip(f"isolated database unavailable: {exc}")
    created = {
        "org_id": None,
        "user_ids": [],
        "role_ids": [],
        "session_ids": [],
        "cycle_ids": [],
        "geofence_ids": [],
    }
    try:
        yield conn, created
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        cur = conn.cursor()
        org_id = created["org_id"]
        user_ids = created["user_ids"]
        try:
            if created["session_ids"]:
                cur.execute(
                    "DELETE FROM shift_breaks WHERE shift_session_id IN ("
                    + ",".join(["%s"] * len(created["session_ids"]))
                    + ")",
                    tuple(created["session_ids"]),
                )
                cur.execute(
                    "DELETE FROM shift_sessions WHERE id IN ("
                    + ",".join(["%s"] * len(created["session_ids"]))
                    + ")",
                    tuple(created["session_ids"]),
                )
            if user_ids:
                marks = ",".join(["%s"] * len(user_ids))
                for sql in (
                    f"DELETE FROM auth_pin_attempts WHERE user_id IN ({marks})",
                    f"DELETE FROM employee_mobile_pin_access WHERE user_id IN ({marks})",
                    f"DELETE FROM audit_log WHERE actor_user_id IN ({marks}) OR entity_id IN ({marks})",
                    f"DELETE FROM auth_sessions WHERE user_id IN ({marks})",
                    f"DELETE FROM payroll_profiles WHERE user_id IN ({marks})",
                    f"DELETE FROM user_roles WHERE user_id IN ({marks})",
                    f"DELETE FROM users WHERE id IN ({marks})",
                ):
                    try:
                        cur.execute(sql, tuple(user_ids) if sql.count("%s") == len(user_ids) else tuple(user_ids) * 2)
                    except mysql.connector.Error:
                        conn.rollback()
            if created["geofence_ids"]:
                cur.execute(
                    "DELETE FROM geofences WHERE id IN ("
                    + ",".join(["%s"] * len(created["geofence_ids"]))
                    + ")",
                    tuple(created["geofence_ids"]),
                )
            if created["cycle_ids"]:
                cur.execute(
                    "DELETE FROM payroll_cycles WHERE id IN ("
                    + ",".join(["%s"] * len(created["cycle_ids"]))
                    + ")",
                    tuple(created["cycle_ids"]),
                )
            if org_id:
                cur.execute("DELETE FROM system_settings WHERE organization_id=%s", (org_id,))
                cur.execute("DELETE FROM auth_pin_attempts WHERE organization_id=%s", (org_id,))
            if created["role_ids"]:
                cur.execute(
                    "DELETE FROM roles WHERE id IN (" + ",".join(["%s"] * len(created["role_ids"])) + ")",
                    tuple(created["role_ids"]),
                )
            if org_id:
                cur.execute("DELETE FROM organizations WHERE id=%s AND slug=%s", (org_id, SLUG))
            conn.commit()
        finally:
            conn.close()


def test_platform_admin_saves_attendance_pin_and_role_free_break(isolated, monkeypatch):
    conn, created = isolated
    cur = conn.cursor()
    before_profiles, before_shifts = _counts(cur)
    pin = f"{secrets.randbelow(9000) + 1000}"

    cur.execute(
        "INSERT INTO organizations (slug, display_name, active) VALUES (%s, %s, 1)",
        (SLUG, "Isolated PIN Admin"),
    )
    org_id = int(cur.lastrowid)
    created["org_id"] = org_id
    cur.execute(
        """
        INSERT INTO system_settings (organization_id, skey, svalue)
        VALUES (%s, 'clock_payroll_ui_json', %s)
        """,
        (org_id, json.dumps({"clock": {"shared_device_attendance": True}})),
    )

    def add_role(code):
        cur.execute(
            "INSERT INTO roles (code, name, organization_id, is_system) VALUES (%s, %s, %s, 1)",
            (code, code, org_id),
        )
        role_id = int(cur.lastrowid)
        created["role_ids"].append(role_id)
        return role_id

    def add_user(username, role_id, *, payroll=True):
        cur.execute(
            """
            INSERT INTO users (username, password_hash, display_name, active, organization_id)
            VALUES (%s, %s, %s, 1, %s)
            """,
            (username, hash_password("unused-isolated"), username, org_id),
        )
        user_id = int(cur.lastrowid)
        created["user_ids"].append(user_id)
        cur.execute(
            "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
            (user_id, role_id),
        )
        if payroll:
            cur.execute(
                """
                INSERT INTO payroll_profiles (
                  user_id, employee_id, first_name, last_name, email, active, password_hash
                ) VALUES (%s, %s, %s, %s, %s, 1, %s)
                """,
                (
                    user_id,
                    f"ISO{user_id}",
                    "Floor",
                    "Employee",
                    f"{username}@example.invalid",
                    hash_password("unused-payroll"),
                ),
            )
        return user_id

    platform_role = add_role("PLATFORM_ADMIN")
    admin_role = add_role("ADMIN")
    super_role = add_role("SUPER_ADMIN")
    checkout_role = add_role("CHECKOUT")
    floor_role = add_role("CLOCK")
    admin_id = add_user("iso-platform-admin", platform_role)
    tenant_admin_id = add_user("iso-tenant-admin", admin_role)
    super_id = add_user("iso-super-admin", super_role)
    checkout_id = add_user("iso-checkout", checkout_role, payroll=False)
    employee_id = add_user("iso-floor", floor_role)
    conn.commit()

    assert user_has_perm_washpro(conn, admin_id, "users.view") is True
    assert user_has_perm_washpro(conn, admin_id, "users.edit") is True
    assert user_has_perm_washpro(conn, tenant_admin_id, "users.edit") is True
    assert user_has_perm_washpro(conn, super_id, "users.edit") is True
    assert user_has_perm_washpro(conn, checkout_id, "users.view") is False
    assert user_has_perm_washpro(conn, employee_id, "users.edit") is False

    token = secrets.token_hex(16)
    expires = datetime.utcnow() + timedelta(hours=1)
    cur.execute(
        """
        INSERT INTO auth_sessions (user_id, token, revoked, expires_at)
        VALUES (%s, %s, 0, %s)
        """,
        (admin_id, token, expires),
    )
    denied_token = secrets.token_hex(16)
    cur.execute(
        """
        INSERT INTO auth_sessions (user_id, token, revoked, expires_at)
        VALUES (%s, %s, 0, %s)
        """,
        (checkout_id, denied_token, expires),
    )
    conn.commit()

    holder = {"conn": conn}

    def fake_db():
        return _OpenConnection(holder["conn"])

    monkeypatch.setattr("backend.ta_routes.get_db", fake_db)
    monkeypatch.setattr("backend.db.get_db", fake_db)
    from backend.ta_routes import users_update

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "isolated-pin-test"
    with app.test_request_context(
        f"/api/ta/users/{employee_id}",
        method="PUT",
        json={"attendance_pin": pin},
        headers={"Authorization": f"Bearer {token}"},
    ):
        saved = users_update(employee_id)
    status = saved.status_code if hasattr(saved, "status_code") else saved[1]
    assert status == 200

    with app.test_request_context(
        f"/api/ta/users/{employee_id}",
        method="PUT",
        json={"attendance_pin": pin},
        headers={"Authorization": f"Bearer {denied_token}"},
    ):
        denied = users_update(employee_id)
    denied_status = denied.status_code if hasattr(denied, "status_code") else denied[1]
    assert denied_status == 403

    cur.execute(
        """
        SELECT attendance_pin_hash, attendance_pin_last4
        FROM payroll_profiles WHERE user_id=%s
        """,
        (employee_id,),
    )
    stored_hash, last4 = cur.fetchone()
    assert stored_hash
    assert stored_hash != pin
    assert pin not in str(stored_hash)
    assert verify_password(str(stored_hash), pin)
    assert last4 == pin[-4:]
    cur.execute(
        """
        SELECT new_value FROM audit_log
        WHERE actor_user_id=%s AND entity_id=%s
        ORDER BY id DESC LIMIT 1
        """,
        (admin_id, employee_id),
    )
    audit_row = cur.fetchone()
    assert audit_row is not None
    assert pin not in str(audit_row[0])

    matched = resolve_user_by_attendance_pin(conn, org_id, pin, _fetch_roles)
    assert matched is not None
    assert int(matched["id"]) == employee_id
    cur.execute(
        """
        SELECT COUNT(*) FROM shift_sessions
        WHERE user_id=%s
        """,
        (employee_id,),
    )
    assert cur.fetchone()[0] == 0

    cur.execute(
        """
        INSERT INTO payroll_cycles (
          cycle_ref, week_start_date, week_end_date, organization_id, review_state
        ) VALUES (%s, CURDATE(), DATE_ADD(CURDATE(), INTERVAL 6 DAY), %s, 'open')
        """,
        (f"ISO{org_id}", org_id),
    )
    cycle_id = int(cur.lastrowid)
    created["cycle_ids"].append(cycle_id)
    cur.execute(
        """
        INSERT INTO geofences (name, latitude, longitude, radius_meters, organization_id)
        VALUES ('Isolated', 0, 0, 150, %s)
        """,
        (org_id,),
    )
    geofence_id = int(cur.lastrowid)
    created["geofence_ids"].append(geofence_id)
    cur.execute(
        """
        INSERT INTO shift_sessions (
          user_id, payroll_cycle_id, geofence_id, clock_in_at, status, organization_id
        ) VALUES (%s, %s, %s, UTC_TIMESTAMP(), 'active', %s)
        """,
        (employee_id, cycle_id, geofence_id, org_id),
    )
    session_id = int(cur.lastrowid)
    created["session_ids"].append(session_id)
    conn.commit()

    started, start_status = perform_pin_break_start(
        conn, SLUG, pin, _fetch_roles, "10.255.0.8"
    )
    assert start_status == 200
    assert started["ok"] is True
    assert started["on_break"] is True
    resumed, resume_status = perform_pin_break_resume(
        conn, SLUG, pin, _fetch_roles, "10.255.0.8"
    )
    assert resume_status == 200
    assert resumed["ok"] is True
    assert resumed["on_break"] is False
    assert resumed["needs_selection"] is False
    cur.execute(
        "SELECT status, current_role_id FROM shift_sessions WHERE id=%s",
        (session_id,),
    )
    shift_status, role_id = cur.fetchone()
    assert shift_status == "active"
    assert role_id is None

    cur.execute(
        """
        SELECT pp.user_id
        FROM payroll_profiles pp
        JOIN users u ON u.id = pp.user_id
        WHERE u.organization_id = %s
        """,
        (org_id,),
    )
    visible = {int(row[0]) for row in cur.fetchall()}
    assert employee_id in visible
    assert visible <= set(created["user_ids"])
    cur.execute("SELECT id FROM users WHERE organization_id IN (1, 3)")
    other_org_users = {int(row[0]) for row in cur.fetchall()}
    assert visible.isdisjoint(other_org_users)

    after_profiles, after_shifts = _counts(cur)
    assert after_profiles == before_profiles
    assert after_shifts == before_shifts
