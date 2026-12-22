"""Isolated-database checks for Direct Deposit document source data.

Uses only a local database named dd_form_isolated. Refuses production hosts
and the production schema name.
"""

from __future__ import annotations

import json
import os

import mysql.connector
import pytest

HOST = os.environ.get("DD_ISOLATED_HOST", "127.0.0.1")
PORT = int(os.environ.get("DD_ISOLATED_PORT", "3307"))
USER = os.environ.get("DD_ISOLATED_USER", "root")
PASSWORD = os.environ.get("DD_ISOLATED_PASSWORD", "")
DATABASE = "dd_form_isolated"

PRODUCTION_MARKERS = ("azure.com", "mysql.database", "laundryapp")


def _guard() -> None:
    host = HOST.strip().lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise RuntimeError(f"refusing non-local database host: {HOST}")
    if any(marker in host or marker in DATABASE for marker in PRODUCTION_MARKERS):
        raise RuntimeError("refusing production database target")
    if DATABASE == "laundryapp":
        raise RuntimeError("refusing production schema")


def _connect(database: str | None = None):
    _guard()
    return mysql.connector.connect(
        host=HOST,
        port=PORT,
        user=USER,
        password=PASSWORD,
        database=database,
    )


@pytest.fixture(scope="module")
def isolated_conn():
    _guard()
    admin = _connect()
    cur = admin.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {DATABASE}")
    cur.execute(f"CREATE DATABASE {DATABASE} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    admin.commit()
    cur.close()
    admin.close()

    conn = _connect(DATABASE)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE organizations (
          id INT PRIMARY KEY,
          slug VARCHAR(64) NOT NULL,
          display_name VARCHAR(128) NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE users (
          id INT PRIMARY KEY,
          organization_id INT NOT NULL,
          username VARCHAR(64) NULL,
          display_name VARCHAR(128) NULL,
          active TINYINT NOT NULL DEFAULT 1
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE payroll_profiles (
          user_id INT PRIMARY KEY,
          first_name VARCHAR(64) NULL,
          last_name VARCHAR(64) NULL,
          email VARCHAR(128) NULL,
          hire_date DATE NULL,
          organization_id INT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE hr_extended_profiles (
          user_id INT NOT NULL PRIMARY KEY,
          organization_id INT NOT NULL,
          preferred_name VARCHAR(128) NULL,
          date_of_birth DATE NULL,
          alternate_phone VARCHAR(32) NULL,
          emergency_contacts_json JSON NULL,
          work_json JSON NULL,
          compliance_ack_json JSON NULL,
          contractor_json JSON NULL,
          tax_snapshots_json JSON NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE roles (
          id INT PRIMARY KEY,
          code VARCHAR(64) NULL,
          name VARCHAR(128) NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE user_roles (
          user_id INT NOT NULL,
          role_id INT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE payroll_worker_profiles (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          user_id INT NOT NULL,
          active TINYINT NOT NULL DEFAULT 1,
          default_hourly_rate DECIMAL(10,2) NULL,
          worker_category VARCHAR(32) NULL
        )
        """
    )
    cur.execute("INSERT INTO organizations (id, slug, display_name) VALUES (1, 'washpro', 'Washpro'), (3, 'veewash', 'VeeWash')")
    fixtures = (
        (5, 1, "Washpro", "Worker", "single_or_mfs", "16.50"),
        (69, 3, "Samiya", "Fawad", "mfj_or_qss", "17.00"),
        (70, 3, "Head", "Household", "hoh", "18.25"),
    )
    for user_id, org_id, first, last, filing, rate in fixtures:
        work = {
            "w4": {"compliance": {"filing_status": filing, "pay_frequency": "biweekly"}},
            "payroll_tax": {"pay_frequency": "biweekly", "work_state": "NY"},
            "direct_deposit": {"account_type": "checking", "deposit_full": True},
        }
        cur.execute(
            "INSERT INTO users (id, organization_id, username, display_name, active) VALUES (%s,%s,%s,%s,1)",
            (user_id, org_id, f"user{user_id}", f"{first} {last}"),
        )
        cur.execute(
            "INSERT INTO payroll_profiles (user_id, first_name, last_name, hire_date, organization_id) VALUES (%s,%s,%s,'2026-11-23',%s)",
            (user_id, first, last, org_id),
        )
        cur.execute(
            "INSERT INTO hr_extended_profiles (user_id, organization_id, work_json) VALUES (%s,%s,%s)",
            (user_id, org_id, json.dumps(work)),
        )
        cur.execute(
            "INSERT INTO payroll_worker_profiles (organization_id, user_id, active, default_hourly_rate, worker_category) VALUES (%s,%s,1,%s,'w2')",
            (org_id, user_id, rate),
        )
    conn.commit()
    cur.close()
    yield conn
    conn.close()
    admin = _connect()
    cur = admin.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {DATABASE}")
    admin.commit()
    cur.close()
    admin.close()


def _profile(conn, user_id: int, org_id: int) -> dict:
    from backend.hr_compliance import get_merged_hr_profile

    return get_merged_hr_profile(
        conn,
        user_id,
        {
            "user_id": user_id,
            "first_name": "x",
            "last_name": "y",
            "organization_id": org_id,
            "hire_date": "2026-11-23",
        },
    )


def test_isolated_guard_rejects_production_targets(monkeypatch):
    monkeypatch.setattr(
        "backend.tests.test_direct_deposit_mapping_isolated.HOST",
        "mkncentralussrv1.mysql.database.azure.com",
        raising=False,
    )
    import backend.tests.test_direct_deposit_mapping_isolated as isolated

    monkeypatch.setattr(isolated, "HOST", "mkncentralussrv1.mysql.database.azure.com")
    with pytest.raises(RuntimeError):
        isolated._guard()


def test_veewash_married_joint_and_rate_are_returned(isolated_conn):
    merged = _profile(isolated_conn, 69, 3)
    work = merged["hr"]["work_json"]
    assert work["w4"]["compliance"]["filing_status"] == "mfj_or_qss"
    assert float(merged["payroll"]["hourly_rate"]) == 17.0
    assert int(merged["payroll"]["organization_id"]) == 3


def test_washpro_single_status_and_rate_stay_in_washpro(isolated_conn):
    merged = _profile(isolated_conn, 5, 1)
    work = merged["hr"]["work_json"]
    assert work["w4"]["compliance"]["filing_status"] == "single_or_mfs"
    assert float(merged["payroll"]["hourly_rate"]) == 16.5
    assert int(merged["payroll"]["organization_id"]) == 1


def test_head_of_household_is_not_rewritten(isolated_conn):
    merged = _profile(isolated_conn, 70, 3)
    assert merged["hr"]["work_json"]["w4"]["compliance"]["filing_status"] == "hoh"
    assert float(merged["payroll"]["hourly_rate"]) == 18.25


def test_rate_lookup_does_not_cross_organizations(isolated_conn):
    from backend.payroll_workflow import resolve_worker_hourly_rate

    veewash = resolve_worker_hourly_rate(isolated_conn, 69, 3)
    wrong_org = resolve_worker_hourly_rate(isolated_conn, 69, 1)
    assert float(veewash["hourly_rate"]) == 17.0
    assert wrong_org.get("hourly_rate") in (None, 0) or wrong_org.get("rate_missing")


def test_withholding_profile_keeps_saved_married_filing_status(isolated_conn):
    from backend.employee_withholding_profile import is_married_filing
    from backend.w2_payroll_tax_engine import fetch_employee_tax_profile

    profile = fetch_employee_tax_profile(isolated_conn, 69, 3, worker_name="Samiya Fawad")
    assert profile["filing_status"] == "mfj_or_qss"
    assert is_married_filing(profile)

    washpro = fetch_employee_tax_profile(isolated_conn, 5, 1, worker_name="Washpro Worker")
    assert washpro["filing_status"] == "single_or_mfs"
    assert not is_married_filing(washpro)


def test_pay_settings_merge_keeps_saved_frequency_and_rate(isolated_conn):
    from backend.hr_compliance import _deep_merge_work_json

    cur = isolated_conn.cursor(dictionary=True)
    cur.execute("SELECT work_json FROM hr_extended_profiles WHERE user_id=69 AND organization_id=3")
    raw = cur.fetchone()["work_json"]
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode()
    base = json.loads(raw) if isinstance(raw, str) else raw
    merged = _deep_merge_work_json(
        base,
        {
            "pay_type": "hourly",
            "w4": {"compliance": {"pay_frequency": "biweekly", "filing_status": "mfj_or_qss"}},
            "payroll_tax": {"pay_frequency": "biweekly"},
        },
    )
    assert merged["pay_type"] == "hourly"
    assert merged["w4"]["compliance"]["pay_frequency"] == "biweekly"
    assert merged["w4"]["compliance"]["filing_status"] == "mfj_or_qss"
    profile = _profile(isolated_conn, 69, 3)
    assert float(profile["payroll"]["hourly_rate"]) == 17.0

    washpro = _deep_merge_work_json(
        {"w4": {"compliance": {"pay_frequency": "biweekly", "filing_status": "single_or_mfs"}}},
        {"pay_type": "salary", "w4": {"compliance": {"pay_frequency": "weekly"}}},
    )
    assert washpro["pay_type"] == "salary"
    assert washpro["w4"]["compliance"]["pay_frequency"] == "weekly"
    assert washpro["w4"]["compliance"]["filing_status"] == "single_or_mfs"
    cur.close()


def test_compliance_update_is_visible_on_the_next_profile_read(isolated_conn):
    cur = isolated_conn.cursor()
    cur.execute("SELECT work_json FROM hr_extended_profiles WHERE user_id=69")
    original = cur.fetchone()[0]
    if isinstance(original, (bytes, bytearray)):
        original = original.decode()
    work = json.loads(original) if isinstance(original, str) else original
    work["w4"]["compliance"]["filing_status"] = "hoh"
    cur.execute(
        "UPDATE hr_extended_profiles SET work_json=%s WHERE user_id=69 AND organization_id=3",
        (json.dumps(work),),
    )
    isolated_conn.commit()
    try:
        merged = _profile(isolated_conn, 69, 3)
        assert merged["hr"]["work_json"]["w4"]["compliance"]["filing_status"] == "hoh"
    finally:
        work["w4"]["compliance"]["filing_status"] = "mfj_or_qss"
        cur.execute(
            "UPDATE hr_extended_profiles SET work_json=%s WHERE user_id=69 AND organization_id=3",
            (json.dumps(work),),
        )
        isolated_conn.commit()
        cur.close()
