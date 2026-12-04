"""Checkout and attendance organization ownership.

Backfill runs against temporary tables joined to real orders and users.
It never updates checkout_log or attendance_events.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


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


def _connect():
    _load_env()
    if not os.getenv("MYSQL_HOST") or not os.getenv("MYSQL_USER"):
        pytest.skip("MYSQL credentials are not available")
    import mysql.connector

    return mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
        port=int(os.getenv("MYSQL_PORT") or 3306),
        autocommit=False,
    )


def test_cross_organization_ids_are_rejected():
    from backend.record_ownership import require_same_organization

    assert require_same_organization(1, 1) == 1
    assert require_same_organization(1, 3) is None
    assert require_same_organization(None, 1) is None
    assert require_same_organization(0, 0) is None


def test_backfill_leaves_unproven_rows_unassigned():
    from backend.record_ownership import (
        backfill_attendance_organization,
        backfill_checkout_organization,
    )

    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT COUNT(*) AS n FROM checkout_log")
        checkout_before = int(cursor.fetchone()["n"])
        cursor.execute("SELECT COUNT(*) AS n FROM attendance_events")
        attendance_before = int(cursor.fetchone()["n"])

        cursor.execute(
            """
            SELECT c.order_id
            FROM checkout_log c
            LEFT JOIN orders_staging o ON o.id = c.order_id
            LEFT JOIN orders_final f ON f.id = c.order_id
            WHERE o.id IS NULL AND f.id IS NULL
            LIMIT 1
            """
        )
        orphan_order = int(cursor.fetchone()["order_id"])
        cursor.execute(
            """
            SELECT organization_id, MIN(id) AS id
            FROM orders_staging
            WHERE organization_id IN (1, 3)
            GROUP BY organization_id
            """
        )
        orders = {int(row["organization_id"]): int(row["id"]) for row in cursor.fetchall()}
        assert set(orders) == {1, 3}

        cursor.execute(
            """
            CREATE TEMPORARY TABLE ownership_checkout_test (
              id INT PRIMARY KEY AUTO_INCREMENT,
              order_id INT,
              organization_id INT NULL
            )
            """
        )
        cursor.execute(
            """
            INSERT INTO ownership_checkout_test (order_id, organization_id)
            VALUES (%s, NULL), (%s, NULL), (%s, NULL)
            """,
            (orphan_order, orders[1], orders[3]),
        )
        backfill_checkout_organization(cursor, "ownership_checkout_test")
        cursor.execute(
            "SELECT order_id, organization_id FROM ownership_checkout_test ORDER BY id"
        )
        assigned = {
            int(row["order_id"]): row["organization_id"] for row in cursor.fetchall()
        }
        assert assigned[orphan_order] is None
        assert int(assigned[orders[1]]) == 1
        assert int(assigned[orders[3]]) == 3

        cursor.execute(
            """
            SELECT organization_id, MIN(id) AS id
            FROM users
            WHERE organization_id IN (1, 3)
            GROUP BY organization_id
            """
        )
        users = {int(row["organization_id"]): int(row["id"]) for row in cursor.fetchall()}
        cursor.execute("SELECT id FROM users WHERE id = 3")
        assert cursor.fetchone() is None

        cursor.execute(
            """
            CREATE TEMPORARY TABLE ownership_attendance_test (
              id INT PRIMARY KEY AUTO_INCREMENT,
              employee_id INT,
              organization_id INT NULL
            )
            """
        )
        cursor.execute(
            """
            INSERT INTO ownership_attendance_test (employee_id, organization_id)
            VALUES (3, NULL), (%s, NULL), (%s, NULL)
            """,
            (users[1], users[3]),
        )
        backfill_attendance_organization(cursor, "ownership_attendance_test")
        cursor.execute(
            """
            SELECT employee_id, organization_id
            FROM ownership_attendance_test
            ORDER BY id
            """
        )
        attendance = {
            int(row["employee_id"]): row["organization_id"] for row in cursor.fetchall()
        }
        assert attendance[3] is None
        assert int(attendance[users[1]]) == 1
        assert int(attendance[users[3]]) == 3

        cursor.execute("SELECT COUNT(*) AS n FROM checkout_log")
        assert int(cursor.fetchone()["n"]) == checkout_before
        cursor.execute("SELECT COUNT(*) AS n FROM attendance_events")
        assert int(cursor.fetchone()["n"]) == attendance_before
    finally:
        conn.rollback()
        cursor.close()
        conn.close()


def test_upload_requires_a_user_before_checking_the_file():
    _load_env()
    from backend.app import app

    client = app.test_client()
    for path in (
        "/upload_orders",
        "/upload_orders_portal_csv",
        "/upload_orders_rinse_dual_csv",
    ):
        response = client.post(path)
        assert response.status_code == 401, path


def test_washpro_fixture_blocks_veewash_workflows():
    _load_env()
    from backend.app import app

    enabled = {
        "home": True,
        "dashboard": True,
        "orders": True,
        "checkout": True,
        "upload": True,
        "discrepancies": True,
        "inventory": True,
        "clock": True,
        "maintenance": True,
        "people": True,
        "payroll": True,
        "organization": True,
        "permissions": True,
        "notifications": True,
        "finance": False,
        "issues": False,
        "production": False,
        "scoreboard": False,
    }

    def user(_cursor):
        return {
            "user_id": 1,
            "organization_id": 1,
            "organization_slug": "washpro",
            "roles": ["ADMIN", "OPS"],
        }

    app_module = __import__("backend.app", fromlist=["current_user_from_token"])
    original_user = app_module.current_user_from_token
    original_modules = app_module.load_tenant_modules_map
    app_module.current_user_from_token = user
    app_module.load_tenant_modules_map = lambda _cursor, _org: enabled
    client = app.test_client()
    try:
        blocked = {
            "/api/daily-operations": 403,
            "/admin/rinse/bag-export/config": 403,
            "/issues": 403,
            "/finance/daily-revenue-cost": 403,
        }
        for path, status in blocked.items():
            response = client.get(path)
            assert response.status_code == status, path
        upload = client.post("/upload_orders")
        assert upload.status_code == 400
        assert b"No file uploaded" in upload.data
        readable = (
            "/orders",
            "/checkout_log",
            "/inventory/meta",
            "/employees",
            "/maintenance/tasks",
            "/auth/notifications/events",
            "/auth/me/notification-preferences",
        )
        for path in readable:
            response = client.get(path)
            assert response.status_code < 500, path
            assert b"Module is not enabled" not in response.data, path
        discrepancies = client.get("/orders/discrepancies")
        assert b"Module is not enabled" not in discrepancies.data
        import backend.ta_routes as ta_routes

        ta_routes.resolve_user_from_token = lambda: {
            "id": 1,
            "organization_id": 1,
            "roles": ["ADMIN"],
        }
        payroll = client.get("/api/ta/payroll/time-records")
        assert payroll.status_code in (200, 403)
        assert b"Module is not enabled" not in payroll.data
        conn = _connect()
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT MIN(id) FROM users WHERE organization_id = 1"
            )
            own_employee = int(cur.fetchone()[0])
            cur.execute(
                "SELECT MIN(id) FROM users WHERE organization_id = 3"
            )
            other_employee = int(cur.fetchone()[0])
        finally:
            cur.close()
            conn.close()
        own_events = client.get(f"/attendance/events_today?employee_id={own_employee}")
        other_events = client.get(f"/attendance/events_today?employee_id={other_employee}")
        assert own_events.status_code == 200
        assert other_events.status_code == 404
    finally:
        app_module.current_user_from_token = original_user
        app_module.load_tenant_modules_map = original_modules
