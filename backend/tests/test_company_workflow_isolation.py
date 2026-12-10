"""Company workflows stay on that company's records.

Writable rows use throwaway organizations and are rolled back.
Live checks only read organization 1 and organization 3.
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


def test_manual_upload_is_separate_from_rinse_admin():
    from backend.tenant_entitlements import (
        automatic_ingestion_allowed,
        merge_company_modules,
        module_key_for_path,
        new_company_module_map,
    )

    assert module_key_for_path("/upload_orders") == "upload"
    assert module_key_for_path("/upload_orders_rinse_dual_csv") == "upload"
    assert module_key_for_path("/upload_batches/12/confirm") == "upload"
    assert module_key_for_path("/upload_conflicts") == "upload"
    assert module_key_for_path("/admin/rinse/import-upload-batch") == "scoreboard"
    assert module_key_for_path("/rinse/scheduled-sync") == "scoreboard"
    assert module_key_for_path("/checkout") == "checkout"
    assert module_key_for_path("/checkout_bulk") == "checkout"
    assert module_key_for_path("/checkout/lane-access") == "checkout"

    modules = new_company_module_map(["upload", "checkout", "orders", "scoreboard", "production"])
    assert modules["checkout"] is True
    assert modules["orders"] is True
    assert modules["upload"] is False
    assert modules["scoreboard"] is False
    assert modules["production"] is False

    chosen = merge_company_modules(
        ["upload", "checkout", "scoreboard"],
        {"upload": True, "scoreboard": False},
    )
    assert chosen["upload"] is True
    assert chosen["scoreboard"] is False
    with pytest.raises(ValueError):
        merge_company_modules(["upload"], {"rinse_clone": True})

    assert automatic_ingestion_allowed(False, 1, {1, 3}) is False
    assert automatic_ingestion_allowed(True, 1, {1, 3}) is True
    assert automatic_ingestion_allowed(True, 3, {3}) is True
    assert automatic_ingestion_allowed(True, 9, {1, 3}) is False


def test_navigation_keeps_upload_and_rinse_on_different_modules():
    nav = (ROOT / "frontend/src/constants/tenantNav.js").read_text()
    assert 'to: "/upload"' in nav and 'moduleKey: "upload"' in nav
    assert 'to: "/checkout"' in nav and 'moduleKey: "checkout"' in nav
    assert 'to: "/rinse/scheduled-sync"' in nav and 'moduleKey: "scoreboard"' in nav


def test_notifications_cannot_cross_organizations():
    from backend.onesignal_client import scoped_external_ids, send_push_broadcast_subscribed

    kept, err = scoped_external_ids(["lo-1-4"], 1)
    assert kept == ["lo-1-4"] and err is None
    kept, err = scoped_external_ids(["lo-3-12"], 1)
    assert kept == [] and err
    ok, message = send_push_broadcast_subscribed("Hello", "Everyone")
    assert ok is False and message


def test_scheduled_scrape_skips_a_company_without_the_plant_module():
    from backend.rinse_scheduled_scrape import _scheduled_org_may_ingest

    class Cursor:
        def __init__(self, enabled):
            self.enabled = enabled
            self.calls = 0

        def execute(self, sql, params=None):
            self.calls += 1
            self.sql = sql

        def fetchone(self):
            return ("tenant_entitlements",)

        def fetchall(self):
            return [{"module_key": "scoreboard", "enabled": 1 if self.enabled else 0}]

        def close(self):
            pass

    class Conn:
        def __init__(self, enabled):
            self.cursor_obj = Cursor(enabled)

        def cursor(self, dictionary=True):
            return self.cursor_obj

    authorized = {1, 3}
    from unittest.mock import patch

    with patch(
        "backend.rinse_vendor_config.authorized_rinse_organization_ids",
        return_value=authorized,
    ):
        assert _scheduled_org_may_ingest(Conn(False), 1) is False
        assert _scheduled_org_may_ingest(Conn(True), 3) is True
        assert _scheduled_org_may_ingest(Conn(True), 9) is False


def _cleanup_iso(conn):
    cur = conn.cursor()
    cur.execute("SELECT id FROM organizations WHERE slug LIKE 'zz-iso-%'")
    org_ids = [row[0] for row in cur.fetchall()]
    if org_ids:
        marks = ",".join(["%s"] * len(org_ids))
        cur.execute(f"DELETE FROM orders_staging WHERE organization_id IN ({marks})", org_ids)
        cur.execute(f"DELETE FROM upload_batches WHERE organization_id IN ({marks})", org_ids)
        cur.execute(
            f"DELETE FROM tenant_entitlements WHERE organization_id IN ({marks})",
            org_ids,
        )
        cur.execute(f"DELETE FROM organizations WHERE id IN ({marks})", org_ids)
    conn.commit()
    cur.close()


def test_fixture_upload_rush_and_checkout_stay_inside_one_company():
    from backend.app import order_belongs_to_user_org, upload_batch_belongs_to_user_org

    conn = _connect()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT COUNT(*) AS n FROM orders_staging")
        orders_before = int(cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM upload_batches")
        batches_before = int(cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM rinse_scrape_runs")
        scrapes_before = int(cur.fetchone()["n"])
        cur.execute("SELECT COUNT(*) AS n FROM checkout_log")
        checkout_before = int(cur.fetchone()["n"])
        cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM payroll_payments p
            JOIN users u ON u.id = p.user_id
            JOIN payroll_cycles c ON c.id = p.payroll_cycle_id
            WHERE u.organization_id <> c.organization_id
            """
        )
        assert int(cur.fetchone()["n"]) == 0

        cur.execute(
            "INSERT INTO organizations (slug, display_name, active) VALUES ('zz-iso-a', 'Iso A', 1)"
        )
        org_a = int(cur.lastrowid)
        cur.execute(
            "INSERT INTO organizations (slug, display_name, active) VALUES ('zz-iso-b', 'Iso B', 1)"
        )
        org_b = int(cur.lastrowid)
        cur.execute(
            """
            INSERT INTO orders_staging
                (organization_id, name_clean, service_type, rush_type, ticket_id, status)
            VALUES (%s, 'zz-iso-a', 'WF', 'RUSH', 'zz-iso-a-rush', 'PENDING')
            """,
            (org_a,),
        )
        order_a = int(cur.lastrowid)
        cur.execute(
            """
            INSERT INTO orders_staging
                (organization_id, name_clean, service_type, rush_type, ticket_id, status)
            VALUES (%s, 'zz-iso-b', 'WF', 'NON-RUSH', 'zz-iso-b-order', 'PENDING')
            """,
            (org_b,),
        )
        order_b = int(cur.lastrowid)
        cur.execute(
            """
            INSERT INTO upload_batches (file_name, orders_loaded, batch_date, organization_id, state)
            VALUES ('zz-iso-a.csv', 1, '2026-12-03', %s, 'DRAFT')
            """,
            (org_a,),
        )
        batch_a = int(cur.lastrowid)

        assert order_belongs_to_user_org(cur, order_a, org_a) is True
        assert order_belongs_to_user_org(cur, order_b, org_a) is False
        assert order_belongs_to_user_org(cur, order_a, org_b) is False
        assert upload_batch_belongs_to_user_org(cur, batch_a, org_a) is True
        assert upload_batch_belongs_to_user_org(cur, batch_a, org_b) is False

        cur.execute(
            """
            SELECT id, rush_type FROM orders_staging
            WHERE id = %s AND organization_id = %s
            """,
            (order_b, org_a),
        )
        assert cur.fetchone() is None
        cur.execute(
            "SELECT rush_type FROM orders_staging WHERE id = %s AND organization_id = %s",
            (order_a, org_a),
        )
        assert cur.fetchone()["rush_type"] == "RUSH"

        conn.rollback()
        cur.execute("SELECT COUNT(*) AS n FROM orders_staging")
        assert int(cur.fetchone()["n"]) == orders_before
        cur.execute("SELECT COUNT(*) AS n FROM upload_batches")
        assert int(cur.fetchone()["n"]) == batches_before
        cur.execute("SELECT COUNT(*) AS n FROM rinse_scrape_runs")
        assert int(cur.fetchone()["n"]) == scrapes_before
        cur.execute("SELECT COUNT(*) AS n FROM checkout_log")
        assert int(cur.fetchone()["n"]) == checkout_before
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        _cleanup_iso(conn)
        cur.close()
        conn.close()


def test_live_companies_keep_their_orders_and_scrapes():
    conn = _connect()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT COUNT(*) AS n FROM rinse_scrape_runs WHERE organization_id <> 3")
        assert int(cur.fetchone()["n"]) == 0
        cur.execute("SELECT COUNT(*) AS n FROM rinse_scrape_runs WHERE organization_id = 3")
        assert int(cur.fetchone()["n"]) > 0
        cur.execute(
            """
            SELECT module_key, enabled FROM tenant_entitlements
            WHERE organization_id = 1
              AND module_key IN ('checkout','orders','upload','scoreboard','production','finance','issues')
            """
        )
        washpro = {row["module_key"]: int(row["enabled"]) for row in cur.fetchall()}
        assert washpro["checkout"] == 1
        assert washpro["orders"] == 1
        assert washpro["scoreboard"] == 0
        assert washpro["production"] == 0
        assert washpro["finance"] == 0
        assert washpro["issues"] == 1
        cur.execute(
            """
            SELECT module_key, enabled FROM tenant_entitlements
            WHERE organization_id = 3
              AND module_key IN ('scoreboard','production','upload','checkout')
            """
        )
        veewash = {row["module_key"]: int(row["enabled"]) for row in cur.fetchall()}
        assert veewash == {"scoreboard": 1, "production": 1, "upload": 1, "checkout": 1}
        cur.execute(
            """
            SELECT COUNT(*) AS n
            FROM checkout_log c
            JOIN orders_staging o ON o.id = c.order_id
            WHERE o.organization_id = 3
            """
        )
        assert int(cur.fetchone()["n"]) == 0
        cur.execute("SELECT COUNT(*) AS n FROM orders_staging WHERE organization_id = 1")
        assert int(cur.fetchone()["n"]) == 48
        conn.rollback()
    finally:
        cur.close()
        conn.close()
