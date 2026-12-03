"""Read-only checks against organization 1 and 3, plus one cleaned-up provisioning fixture."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_env():
    candidates = [ROOT / ".env", Path("/Users/kamisb./laundry_app/.env")]
    for env_path in candidates:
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
    )


@pytest.fixture
def db():
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


def _count(cur, sql, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return int(list(row.values())[0])


def test_live_companies_stay_on_their_own_rows(db):
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT id FROM users WHERE organization_id=3 ORDER BY id LIMIT 1")
    veewash = cur.fetchone()
    cur.execute("SELECT id FROM users WHERE organization_id=1 ORDER BY id LIMIT 1")
    washpro = cur.fetchone()
    assert veewash and washpro and veewash["id"] != washpro["id"]
    assert _count(
        cur,
        "SELECT COUNT(*) AS n FROM shift_sessions WHERE organization_id=1 AND user_id=%s",
        (veewash["id"],),
    ) == 0
    assert _count(
        cur,
        """
        SELECT COUNT(*) AS n
        FROM payroll_payments p
        JOIN users u ON u.id = p.user_id
        JOIN payroll_cycles c ON c.id = p.payroll_cycle_id
        WHERE u.organization_id <> c.organization_id
        """,
    ) == 0
    assert _count(
        cur,
        "SELECT COUNT(*) AS n FROM rinse_scrape_runs WHERE organization_id<>3",
    ) == 0
    cur.execute(
        """
        SELECT module_key, enabled FROM tenant_entitlements
        WHERE organization_id=3 AND module_key IN ('production','scoreboard','upload','finance','issues','notifications')
        """
    )
    veewash_modules = {row["module_key"]: int(row["enabled"]) for row in cur.fetchall()}
    assert veewash_modules == {
        "production": 1,
        "scoreboard": 1,
        "upload": 1,
        "finance": 1,
        "issues": 1,
        "notifications": 1,
    }


def test_provision_new_organization_copies_no_company_data(db):
    from backend.app import TENANT_MODULE_KEYS
    from backend.org_provisioning import provision_organization

    slug = "zz-mc-provision"
    cur = db.cursor(dictionary=True)
    cur.execute("SELECT id FROM organizations WHERE slug=%s", (slug,))
    existing = cur.fetchone()
    if existing:
        _delete_fixture(cur, db, int(existing["id"]))
    cur.execute(
        "INSERT INTO organizations (slug, display_name, active) VALUES (%s, %s, 1)",
        (slug, "ZZ Provision Test"),
    )
    db.commit()
    org_id = int(cur.lastrowid)
    try:
        first = provision_organization(cur, db, org_id, slug, "ZZ Provision Test", TENANT_MODULE_KEYS)
        second = provision_organization(cur, db, org_id, slug, "ZZ Provision Test", TENANT_MODULE_KEYS)
        assert first["ok"] is True
        assert second["ok"] is True
        assert _count(cur, "SELECT COUNT(*) AS n FROM users WHERE organization_id=%s", (org_id,)) == 0
        assert _count(cur, "SELECT COUNT(*) AS n FROM shift_sessions WHERE organization_id=%s", (org_id,)) == 0
        assert _count(cur, "SELECT COUNT(*) AS n FROM orders_staging WHERE organization_id=%s", (org_id,)) == 0
        assert _count(
            cur,
            "SELECT COUNT(*) AS n FROM tenant_entitlements WHERE organization_id=%s AND module_key='production' AND enabled=1",
            (org_id,),
        ) == 0
        assert _count(
            cur, "SELECT COUNT(*) AS n FROM tenant_entitlements WHERE organization_id=%s", (org_id,)
        ) == len(TENANT_MODULE_KEYS)
    finally:
        _delete_fixture(cur, db, org_id)


def _delete_fixture(cur, conn, org_id: int) -> None:
    for sql in (
        "DELETE FROM tenant_entitlements WHERE organization_id=%s",
        "DELETE FROM system_settings WHERE organization_id=%s",
        "DELETE FROM payroll_period_settings WHERE organization_id=%s",
        "DELETE FROM employee_mobile_pin_access_backfill WHERE organization_id=%s",
        "DELETE FROM organizations WHERE id=%s",
    ):
        cur.execute(sql, (org_id,))
    conn.commit()
