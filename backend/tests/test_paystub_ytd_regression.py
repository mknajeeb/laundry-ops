"""Paystub YTD regression.

Isolated cases run on local MySQL (127.0.0.1:3307) and never touch production.
The production reconciliation is read-only and skips when that database is absent.
"""

from __future__ import annotations

import json
import re
from unittest.mock import patch

import mysql.connector
import pytest

from backend.payroll_payout_details import (
    _render_paystub_html,
    audit_w2_paystub_ytd,
    compute_line_totals,
    compute_paystub_ytd,
    parse_line_payout_details,
)

LOCAL_HOST = "127.0.0.1"
LOCAL_PORT = 3307
LOCAL_DB = "paystub_ytd_regression"
ORG = 9
OTHER_ORG = 8
USER = 501
OTHER_USER = 502

# Latest stub (batch 5 / line 6) after prior-year, finalized, supplemental,
# same-period manual lines, and the current unfinalized line.
LATEST_YTD = {
    "gross_pay": 205.00,
    "fit": 0.0,
    "ss": 12.71,
    "medicare": 1.45,
    "state": 2.00,
    "local": 0.0,
    "other1": 0.40,
    "other2": 0.50,
    "total_employee_deductions": 17.06,
    "net_pay": 187.94,
}

MICHELLE_LATEST_YTD = {
    "gross_pay": 404.94,
    "fit": 0.0,
    "ss": 25.11,
    "medicare": 5.87,
    "state": 3.48,
    "local": 0.0,
    "other1": 1.78,
    "other2": 1.63,
    "total_employee_deductions": 37.87,
    "net_pay": 367.07,
    "amount_paid": 367.07,
}


def _local_available() -> bool:
    try:
        conn = mysql.connector.connect(
            host=LOCAL_HOST,
            port=LOCAL_PORT,
            user="root",
            connection_timeout=3,
        )
    except Exception:
        return False
    conn.close()
    return True


def _details(gross: float, *, payment_date: str, payment_recorded: str = "paid", **ded) -> dict:
    keys = ("fit", "ss", "medicare", "state", "local", "other1", "other2")
    deductions = {key: float(ded.get(key, 0)) for key in keys}
    tax = round(sum(deductions.values()), 2)
    net = round(float(gross) - tax, 2)
    return {
        "employee_deductions": deductions,
        "settlement": {
            "amount_paid": net,
            "amount_withheld": tax,
            "payment_recorded": payment_recorded,
        },
        "tax_summary": {"current_period_taxes": tax, "actual_tax_withheld": tax},
        "payment": {"method": "direct_deposit", "date": payment_date},
    }


def _insert_batch(cur, **row) -> None:
    cur.execute(
        """
        INSERT INTO payout_batches (
          id, organization_id, batch_name, worker_category,
          pay_period_start, pay_period_end, status,
          supplemental_for_user_id, official_pay_date, payout_details_finalized_at
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            row["id"],
            row["organization_id"],
            row["batch_name"],
            row["worker_category"],
            row["pay_period_start"],
            row["pay_period_end"],
            row["status"],
            row.get("supplemental_for_user_id"),
            row.get("official_pay_date"),
            row.get("finalized_at"),
        ),
    )


def _insert_line(cur, **row) -> None:
    gross = row["gross"]
    cur.execute(
        """
        INSERT INTO payout_batch_lines (
          id, batch_id, organization_id, user_id, worker_name_snapshot,
          worker_category, approved_hours, rate, gross_amount, total_amount,
          source_type, line_type, payment_date, payout_details_json
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            row["id"],
            row["batch_id"],
            row["organization_id"],
            row["user_id"],
            row["name"],
            row["worker_category"],
            row.get("hours", 1),
            row.get("rate", 10),
            gross,
            gross,
            row.get("source_type", "clock_records"),
            row.get("line_type", "REGULAR"),
            row.get("payment_date"),
            json.dumps(row["details"]),
        ),
    )


def _prepare(conn) -> None:
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS {LOCAL_DB}")
    cur.execute(f"USE {LOCAL_DB}")
    cur.execute("DROP TABLE IF EXISTS payout_batch_lines")
    cur.execute("DROP TABLE IF EXISTS payout_batches")
    cur.execute(
        """
        CREATE TABLE payout_batches (
          id INT PRIMARY KEY,
          organization_id INT NOT NULL,
          batch_name VARCHAR(255) NOT NULL,
          worker_category VARCHAR(32) NOT NULL,
          pay_period_start DATE NOT NULL,
          pay_period_end DATE NOT NULL,
          status VARCHAR(32) NOT NULL,
          supplemental_for_user_id INT NULL,
          official_pay_date DATE NULL,
          payout_details_finalized_at DATETIME NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE payout_batch_lines (
          id INT PRIMARY KEY,
          batch_id INT NOT NULL,
          organization_id INT NOT NULL,
          user_id INT NULL,
          worker_name_snapshot VARCHAR(255) NOT NULL,
          worker_category VARCHAR(32) NOT NULL,
          approved_hours DECIMAL(10,2) NOT NULL DEFAULT 0,
          rate DECIMAL(10,2) NOT NULL DEFAULT 0,
          gross_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
          total_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
          source_type VARCHAR(32) NOT NULL DEFAULT 'manual',
          line_type VARCHAR(32) NULL,
          payment_date DATE NULL,
          payment_status VARCHAR(32) NULL,
          bonus_tip_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
          payout_details_json JSON NULL
        )
        """
    )
    _insert_batch(
        cur,
        id=1,
        organization_id=ORG,
        batch_name="W2-2025-final",
        worker_category="w2",
        pay_period_start="2025-12-22",
        pay_period_end="2025-12-28",
        status="paid",
        finalized_at="2026-01-02 12:00:00",
    )
    _insert_line(
        cur,
        id=1,
        batch_id=1,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=500,
        details=_details(500, ss=31, payment_date="2025-12-30"),
        payment_date="2025-12-30",
    )
    _insert_batch(
        cur,
        id=2,
        organization_id=ORG,
        batch_name="W2-2026-finalized",
        worker_category="w2",
        pay_period_start="2026-01-05",
        pay_period_end="2026-01-11",
        status="paid",
        finalized_at="2026-01-12 12:00:00",
    )
    _insert_line(
        cur,
        id=2,
        batch_id=2,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=100,
        details=_details(100, ss=6.20, medicare=1.45, state=2, other1=0.40, other2=0.50, payment_date="2026-01-12"),
        payment_date="2026-01-12",
    )
    _insert_batch(
        cur,
        id=3,
        organization_id=ORG,
        batch_name="W2-SUPP-2026-01-12",
        worker_category="w2",
        pay_period_start="2026-01-12",
        pay_period_end="2026-01-18",
        status="approved_for_payment",
        supplemental_for_user_id=USER,
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=3,
        batch_id=3,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=40,
        source_type="clock_records",
        details=_details(40, ss=2.48, payment_date="2026-01-18"),
    )
    _insert_batch(
        cur,
        id=4,
        organization_id=ORG,
        batch_name="W2-MANUAL-2026-01-12",
        worker_category="w2",
        pay_period_start="2026-01-12",
        pay_period_end="2026-01-18",
        status="draft",
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=4,
        batch_id=4,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=25,
        source_type="manual",
        details=_details(25, ss=1.55, payment_date="2026-01-18"),
    )
    _insert_line(
        cur,
        id=5,
        batch_id=4,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=10,
        source_type="manual",
        line_type="ADJUSTMENT",
        details=_details(10, ss=0.62, payment_date="2026-01-18"),
    )
    _insert_batch(
        cur,
        id=5,
        organization_id=ORG,
        batch_name="W2-2026-current",
        worker_category="w2",
        pay_period_start="2026-01-19",
        pay_period_end="2026-01-25",
        status="approved_for_payment",
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=6,
        batch_id=5,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=30,
        hours=2,
        rate=15,
        details=_details(30, ss=1.86, payment_date="2026-01-25"),
    )
    _insert_batch(
        cur,
        id=6,
        organization_id=ORG,
        batch_name="W2-void",
        worker_category="w2",
        pay_period_start="2026-01-01",
        pay_period_end="2026-01-04",
        status="cancelled",
        finalized_at="2026-01-05 12:00:00",
    )
    _insert_line(
        cur,
        id=7,
        batch_id=6,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=999,
        details=_details(999, ss=61.94, payment_date="2026-01-04"),
    )
    _insert_batch(
        cur,
        id=7,
        organization_id=ORG,
        batch_name="W2-2026-later",
        worker_category="w2",
        pay_period_start="2026-01-26",
        pay_period_end="2026-02-01",
        status="paid",
        finalized_at="2026-02-02 12:00:00",
    )
    _insert_line(
        cur,
        id=8,
        batch_id=7,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=80,
        details=_details(80, ss=4.96, payment_date="2026-02-01"),
    )
    _insert_batch(
        cur,
        id=8,
        organization_id=ORG,
        batch_name="W2-other-user",
        worker_category="w2",
        pay_period_start="2026-01-05",
        pay_period_end="2026-01-11",
        status="paid",
        finalized_at="2026-01-12 12:00:00",
    )
    _insert_line(
        cur,
        id=9,
        batch_id=8,
        organization_id=ORG,
        user_id=OTHER_USER,
        name="Other Worker",
        worker_category="w2",
        gross=70,
        details=_details(70, ss=4.34, payment_date="2026-01-12"),
    )
    _insert_batch(
        cur,
        id=9,
        organization_id=ORG,
        batch_name="TEMP-not-paystub",
        worker_category="temp",
        pay_period_start="2026-01-01",
        pay_period_end="2026-01-04",
        status="paid",
        finalized_at="2026-01-05 12:00:00",
    )
    _insert_line(
        cur,
        id=10,
        batch_id=9,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="temp",
        gross=60,
        details=_details(60, payment_date="2026-01-04"),
    )
    _insert_batch(
        cur,
        id=10,
        organization_id=OTHER_ORG,
        batch_name="W2-other-company",
        worker_category="w2",
        pay_period_start="2026-01-05",
        pay_period_end="2026-01-11",
        status="paid",
        finalized_at="2026-01-12 12:00:00",
    )
    _insert_line(
        cur,
        id=11,
        batch_id=10,
        organization_id=OTHER_ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=55,
        details=_details(55, ss=3.41, payment_date="2026-01-12"),
    )
    _insert_batch(
        cur,
        id=12,
        organization_id=ORG,
        batch_name="W2-unpaid-draft",
        worker_category="w2",
        pay_period_start="2026-01-05",
        pay_period_end="2026-01-11",
        status="draft",
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=12,
        batch_id=12,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=999,
        source_type="manual",
        details=_details(999, payment_date="2026-01-11", payment_recorded="unpaid"),
    )
    _insert_batch(
        cur,
        id=13,
        organization_id=ORG,
        batch_name="W2-abandoned",
        worker_category="w2",
        pay_period_start="2026-01-05",
        pay_period_end="2026-01-11",
        status="abandoned",
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=13,
        batch_id=13,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=777,
        details=_details(777, payment_date="2026-01-11"),
    )
    _insert_batch(
        cur,
        id=14,
        organization_id=ORG,
        batch_name="W2-december-paid-january",
        worker_category="w2",
        pay_period_start="2026-12-21",
        pay_period_end="2026-12-27",
        status="approved_for_payment",
        official_pay_date="2026-12-31",
        finalized_at=None,
    )
    _insert_line(
        cur,
        id=14,
        batch_id=14,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=40,
        details=_details(40, ss=2.48, payment_date="2027-01-03"),
    )
    _insert_batch(
        cur,
        id=15,
        organization_id=ORG,
        batch_name="W2-2027-january",
        worker_category="w2",
        pay_period_start="2027-01-04",
        pay_period_end="2027-01-10",
        status="paid",
        official_pay_date="2027-01-10",
        finalized_at="2027-01-11 12:00:00",
    )
    _insert_line(
        cur,
        id=15,
        batch_id=15,
        organization_id=ORG,
        user_id=USER,
        name="Casey Tester",
        worker_category="w2",
        gross=30,
        details=_details(30, ss=1.86, payment_date="2027-01-10"),
    )
    conn.commit()


def _connect_local():
    if LOCAL_HOST != "127.0.0.1":
        raise RuntimeError("paystub YTD fixture refused a non-local host")
    conn = mysql.connector.connect(
        host=LOCAL_HOST,
        port=LOCAL_PORT,
        user="root",
        database=LOCAL_DB,
        autocommit=False,
        connection_timeout=5,
    )
    return conn


@pytest.fixture(scope="module")
def db():
    if not _local_available():
        pytest.skip("isolated MySQL on 127.0.0.1:3307 is not running")
    conn = mysql.connector.connect(
        host=LOCAL_HOST,
        port=LOCAL_PORT,
        user="root",
        connection_timeout=5,
    )
    _prepare(conn)
    conn.close()
    conn = _connect_local()
    try:
        yield conn
    finally:
        conn.close()


def _ytd_for_line(conn, line_id: int) -> dict:
    cur = conn.cursor(dictionary=True)
    cur.execute(
        """
        SELECT pb.organization_id, pb.id AS batch_id, pb.status, pb.worker_category,
               pb.pay_period_start, pb.pay_period_end,
               pbl.id AS line_id, pbl.user_id, pbl.gross_amount, pbl.total_amount,
               pbl.bonus_tip_amount, pbl.payout_details_json, pbl.payment_date,
               pbl.payment_status, pbl.approved_hours, pbl.rate
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pbl.id = %s
        """,
        (int(line_id),),
    )
    row = cur.fetchone()
    cur.close()
    assert row is not None
    batch = {
        "id": int(row["batch_id"]),
        "pay_period_start": str(row["pay_period_start"]),
        "pay_period_end": str(row["pay_period_end"]),
        "worker_category": row["worker_category"],
        "organization_id": int(row["organization_id"]),
        "status": row["status"],
    }
    line = {
        "id": int(row["line_id"]),
        "user_id": int(row["user_id"]),
        "gross_amount": row["gross_amount"],
        "total_amount": row["total_amount"],
        "bonus_tip_amount": row.get("bonus_tip_amount") or 0,
        "payout_details_json": row["payout_details_json"],
        "payment_date": row["payment_date"],
        "payment_status": row.get("payment_status"),
        "approved_hours": row["approved_hours"],
        "rate": row["rate"],
        "worker_name_snapshot": "Casey Tester",
    }
    details = parse_line_payout_details(line)
    totals = compute_line_totals(line, details)
    return compute_paystub_ytd(conn, int(row["organization_id"]), batch, line, details, totals)


def _assert_fields(actual: dict, expected: dict) -> None:
    for key, value in expected.items():
        assert abs(float(actual[key]) - float(value)) < 0.02, (key, actual[key], value)


def test_latest_ytd_includes_finalized_unfinalized_supplemental_and_manual(db):
    ytd = _ytd_for_line(db, 6)
    _assert_fields(ytd, LATEST_YTD)
    assert abs(ytd["gross_pay"] - (2 * LATEST_YTD["gross_pay"])) > 1


def test_same_period_batches_count_once_and_exclude_later_batch(db):
    supplemental = _ytd_for_line(db, 3)
    assert supplemental["gross_pay"] == 140.00
    manual_first = _ytd_for_line(db, 4)
    assert manual_first["gross_pay"] == 165.00
    manual_adjustment = _ytd_for_line(db, 5)
    assert manual_adjustment["gross_pay"] == 175.00
    latest = _ytd_for_line(db, 6)
    assert latest["gross_pay"] == 205.00


def test_historical_paystub_excludes_subsequent_payments(db):
    historical = _ytd_for_line(db, 2)
    assert historical["gross_pay"] == 100.00
    assert historical["ss"] == 6.20
    later = _ytd_for_line(db, 8)
    assert later["gross_pay"] == 285.00


def test_ytd_resets_at_tax_year_boundary(db):
    prior_year = _ytd_for_line(db, 1)
    assert prior_year["gross_pay"] == 500.00
    first_of_new_year = _ytd_for_line(db, 2)
    assert first_of_new_year["gross_pay"] == 100.00


def test_december_wages_paid_in_january_use_the_payment_year(db):
    """Period end stays in December. The tax year is the January payment date."""
    december_paid_january = _ytd_for_line(db, 14)
    assert december_paid_january["gross_pay"] == 40.00
    january = _ytd_for_line(db, 15)
    assert january["gross_pay"] == 70.00
    assert january["ss"] == 4.34
    earlier_2026 = _ytd_for_line(db, 6)
    assert earlier_2026["gross_pay"] == 205.00
    finalized_2026 = _ytd_for_line(db, 2)
    assert finalized_2026["gross_pay"] == 100.00


def test_voided_other_company_other_worker_and_non_w2_are_excluded(db):
    latest = _ytd_for_line(db, 6)
    assert latest["gross_pay"] == 205.00
    assert latest["gross_pay"] < 300


def test_unpaid_draft_and_abandoned_batches_are_excluded(db):
    latest = _ytd_for_line(db, 6)
    assert latest["gross_pay"] == 205.00
    draft = _ytd_for_line(db, 12)
    assert draft["gross_pay"] == 999.00
    abandoned = _ytd_for_line(db, 13)
    assert abandoned["gross_pay"] == 777.00


def test_pending_preview_without_payment_date_includes_prior_paid_ytd(db):
    from backend.business_time import business_today
    from backend.payroll_payout_details import paystub_ytd_as_of_date

    cur = db.cursor()
    cur.execute("DELETE FROM payout_batch_lines WHERE id=16")
    cur.execute("DELETE FROM payout_batches WHERE id=16")
    cur.execute(
        """
        INSERT INTO payout_batches (
          id, organization_id, batch_name, worker_category,
          pay_period_start, pay_period_end, status,
          supplemental_for_user_id, official_pay_date, payout_details_finalized_at
        ) VALUES (16,%s,'W2-pending-no-pay-date','w2','2026-12-14','2026-12-20',
                  'sent_to_accountant',NULL,NULL,NULL)
        """,
        (ORG,),
    )
    details = {
        "employee_deductions": {key: 0 for key in ("fit", "ss", "medicare", "state", "local", "other1", "other2")},
        "settlement": {"amount_paid": 778.50, "amount_withheld": 0, "payment_recorded": "unpaid"},
        "payment": {},
        "other_earnings_included_amount": 35,
        "other_earnings_discretionary_confirmed": True,
    }
    cur.execute(
        """
        INSERT INTO payout_batch_lines (
          id, batch_id, organization_id, user_id, worker_name_snapshot, worker_category,
          approved_hours, rate, gross_amount, total_amount, bonus_tip_amount,
          payment_status, payment_date, payout_details_json
        ) VALUES (16,16,%s,%s,'Casey Tester','w2',40,17,778.50,778.50,35,
                  'approved_unpaid',NULL,%s)
        """,
        (ORG, USER, json.dumps(details)),
    )
    db.commit()
    cur.close()

    pending = _ytd_for_line(db, 16)
    prior_paid = _ytd_for_line(db, 8)
    assert pending["gross_pay"] == round(prior_paid["gross_pay"] + 778.50, 2)
    assert pending["other_earnings"] == 35.00
    assert pending["gross_pay"] > 778.50
    draft = _ytd_for_line(db, 12)
    assert draft["gross_pay"] == 999.00
    as_of = paystub_ytd_as_of_date(
        {"official_pay_date": None, "pay_period_end": "2026-12-20"},
        {"payment_date": None},
        {},
    )
    assert as_of == business_today().isoformat()

    batch = {
        "id": 16,
        "pay_period_start": "2026-12-14",
        "pay_period_end": "2026-12-20",
        "worker_category": "w2",
        "organization_id": ORG,
        "status": "sent_to_accountant",
        "send_to_accountant": 1,
        "payout_details_finalized_at": None,
    }
    line = {
        "id": 16,
        "user_id": USER,
        "worker_name_snapshot": "Casey Tester",
        "gross_amount": 778.50,
        "total_amount": 778.50,
        "bonus_tip_amount": 35,
        "approved_hours": 40,
        "ot_hours": 2.49,
        "rate": 17,
        "ot_rate": 25.50,
        "payment_status": "approved_unpaid",
        "payout_details_json": details,
    }
    parsed = parse_line_payout_details(line)
    totals = compute_line_totals(line, parsed)
    with patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={"company_name": "VeeWash", "logo_html": "", "address_line": "", "address_line2": "", "phone_display": "", "website": ""},
    ):
        preview = _render_paystub_html(
            batch, line, parsed, totals, preview=True, copy_mode="employee", conn=db, organization_id=ORG
        )
    assert "Projected YTD through" in preview
    assert "projected payment date" in preview
    assert "Other Earnings" in preview
    assert "$35.00" in preview
    assert f"${pending['gross_pay']:,.2f}" in preview

    cur = db.cursor()
    cur.execute("DELETE FROM payout_batch_lines WHERE id=16")
    cur.execute("DELETE FROM payout_batches WHERE id=16")
    db.commit()
    cur.close()


def test_fixture_audit_matches_sql_to_running_total(db):
    mismatches = audit_w2_paystub_ytd(db, organization_id=ORG)
    assert mismatches == []


def test_preview_final_and_employee_copy_share_ytd(db):
    cur = db.cursor(dictionary=True)
    cur.execute(
        """
        SELECT pb.id AS batch_id, pb.pay_period_start, pb.pay_period_end, pb.status,
               pbl.id AS line_id, pbl.user_id, pbl.gross_amount, pbl.total_amount,
               pbl.payout_details_json, pbl.approved_hours, pbl.rate
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pbl.id = 6
        """
    )
    row = cur.fetchone()
    cur.close()
    batch = {
        "id": int(row["batch_id"]),
        "pay_period_start": str(row["pay_period_start"]),
        "pay_period_end": str(row["pay_period_end"]),
        "worker_category": "w2",
        "organization_id": ORG,
        "status": row["status"],
        "payout_details_finalized_at": None,
    }
    line = {
        "id": int(row["line_id"]),
        "user_id": int(row["user_id"]),
        "worker_name_snapshot": "Casey Tester",
        "gross_amount": row["gross_amount"],
        "total_amount": row["total_amount"],
        "payout_details_json": row["payout_details_json"],
        "approved_hours": row["approved_hours"],
        "rate": row["rate"],
    }
    details = parse_line_payout_details(line)
    totals = compute_line_totals(line, details)
    printed_batch = dict(batch)
    printed_batch["payout_details_finalized_at"] = "2026-01-26 12:00:00"
    branding = {
        "company_name": "VeeWash",
        "logo_html": "",
        "address_line": "",
        "address_line2": "",
        "phone_display": "",
        "website": "",
    }
    with patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value=branding,
    ):
        preview = _render_paystub_html(
            batch, line, details, totals, preview=True, copy_mode="employee", conn=db, organization_id=ORG
        )
        final = _render_paystub_html(
            printed_batch,
            line,
            details,
            totals,
            preview=False,
            copy_mode="employee",
            conn=db,
            organization_id=ORG,
        )
    assert "PREVIEW" in preview
    assert "Projected YTD through" in preview
    assert "EMPLOYEE COPY" in preview
    assert "EMPLOYEE COPY" in final
    assert "Projected YTD through" not in final
    assert "$205.00" in preview
    assert "$205.00" in final
    preview_ytd = re.findall(r"col-ytd amount'>(\$[0-9,]+\.\d{2}|—)", preview)
    final_ytd = re.findall(r"col-ytd amount'>(\$[0-9,]+\.\d{2}|—)", final)
    assert preview_ytd == final_ytd
    assert "$205.00" in preview_ytd
    assert "$17.06" in preview_ytd
    assert "$187.94" in preview_ytd


def _production_conn():
    from dotenv import load_dotenv

    load_dotenv()
    from backend.db import _connection_kwargs

    try:
        conn = mysql.connector.connect(**_connection_kwargs())
    except Exception:
        pytest.skip("production MySQL credentials are not available")
    host = str(getattr(conn, "server_host", "") or "")
    if host in {"127.0.0.1", "localhost"}:
        conn.close()
        pytest.skip("refusing paystub YTD reconciliation against local MySQL")
    cur = conn.cursor()
    cur.execute("SET SESSION TRANSACTION READ ONLY")
    cur.close()
    return conn


def test_production_w2_paystub_ytd_reconciliation():
    """Release validation. Read-only. No wage, tax, or payment updates."""
    conn = _production_conn()
    try:
        mismatches = audit_w2_paystub_ytd(conn)
        assert mismatches == [], mismatches[:8]

        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT pb.organization_id, pb.id AS batch_id, pb.batch_name,
                   pb.pay_period_start, pb.pay_period_end, pb.status,
                   pb.payout_details_finalized_at,
                   pbl.id AS line_id, pbl.user_id, pbl.worker_name_snapshot,
                   pbl.gross_amount, pbl.total_amount, pbl.payout_details_json,
                   pbl.payment_date, pbl.approved_hours, pbl.rate
            FROM payout_batch_lines pbl
            JOIN payout_batches pb ON pb.id = pbl.batch_id
            JOIN payroll_profiles pp ON pp.user_id = pbl.user_id
            WHERE pp.first_name = 'Michelle' AND pp.last_name = 'Xyminis'
              AND pb.worker_category = 'w2'
              AND pb.pay_period_end BETWEEN '2026-11-01' AND '2026-12-31'
            ORDER BY pb.pay_period_end, pb.id, pbl.id
            """
        )
        rows = list(cur.fetchall() or [])
        cur.close()
        if not rows:
            pytest.skip("Michelle Xyminis has no Nov–Dec 2026 W-2 lines in this database")
        by_end = {str(row["pay_period_end"]): row for row in rows}
        assert "2026-11-22" in by_end
        assert "2026-11-29" in by_end
        assert "2026-12-06" in by_end
        assert float(by_end["2026-11-22"]["gross_amount"]) == 85.00
        assert float(by_end["2026-11-29"]["gross_amount"]) == 187.00
        assert float(by_end["2026-12-06"]["gross_amount"]) == 132.94
        assert by_end["2026-11-22"]["status"] == "approved_for_payment"
        assert by_end["2026-11-29"]["status"] == "approved_for_payment"
        assert by_end["2026-12-06"]["status"] == "approved_for_payment"
        assert by_end["2026-11-22"]["payout_details_finalized_at"] is not None
        assert by_end["2026-11-29"]["payout_details_finalized_at"] is None
        assert by_end["2026-12-06"]["payout_details_finalized_at"] is None

        def ytd_of(row):
            batch = {
                "id": int(row["batch_id"]),
                "pay_period_start": str(row["pay_period_start"]),
                "pay_period_end": str(row["pay_period_end"]),
                "worker_category": "w2",
                "organization_id": int(row["organization_id"]),
                "status": row["status"],
            }
            line = {
                "id": int(row["line_id"]),
                "user_id": int(row["user_id"]),
                "worker_name_snapshot": row["worker_name_snapshot"],
                "gross_amount": row["gross_amount"],
                "total_amount": row["total_amount"],
                "payout_details_json": row["payout_details_json"],
                "payment_date": row["payment_date"],
                "approved_hours": row["approved_hours"],
                "rate": row["rate"],
            }
            details = parse_line_payout_details(line)
            totals = compute_line_totals(line, details)
            return batch, line, details, totals, compute_paystub_ytd(
                conn, int(row["organization_id"]), batch, line, details, totals
            )

        _batch, _line, _details_row, _totals, prior = ytd_of(by_end["2026-11-22"])
        assert prior["gross_pay"] == 85.00
        _batch, _line, _details_row, _totals, middle = ytd_of(by_end["2026-11-29"])
        assert middle["gross_pay"] == 272.00
        batch, line, details, totals, latest = ytd_of(by_end["2026-12-06"])
        _assert_fields(latest, MICHELLE_LATEST_YTD)
        assert latest["gross_pay"] > middle["gross_pay"] > prior["gross_pay"]

        branding = {
            "company_name": "VeeWash",
            "logo_html": "",
            "address_line": "",
            "address_line2": "",
            "phone_display": "",
            "website": "",
        }
        printed_batch = dict(batch)
        printed_batch["payout_details_finalized_at"] = "2026-12-08 12:00:00"
        with patch(
            "backend.payroll_payout_details._organization_print_branding",
            return_value=branding,
        ):
            preview = _render_paystub_html(
                batch,
                line,
                details,
                totals,
                preview=True,
                copy_mode="employee",
                conn=conn,
                organization_id=int(batch["organization_id"]),
            )
            printed = _render_paystub_html(
                printed_batch,
                line,
                details,
                totals,
                preview=False,
                copy_mode="employee",
                conn=conn,
                organization_id=int(batch["organization_id"]),
            )
        assert "217.94" not in preview
        assert "217.94" not in printed
        for amount in ("$404.94", "$25.11", "$5.87", "$3.48", "$1.63", "$1.78", "$37.87", "$367.07"):
            assert amount in preview
            assert amount in printed
        preview_ytd = re.findall(r"col-ytd amount'>(\$[0-9,]+\.\d{2}|—)", preview)
        printed_ytd = re.findall(r"col-ytd amount'>(\$[0-9,]+\.\d{2}|—)", printed)
        assert preview_ytd == printed_ytd
    finally:
        conn.close()
