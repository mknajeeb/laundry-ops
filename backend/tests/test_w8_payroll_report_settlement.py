import csv
import io
import sqlite3
from datetime import date, timedelta

import pytest

from backend.payroll_report import (
    build_payroll_report_csv,
    build_payroll_report_html,
    list_report_periods,
    query_payroll_report,
)


class ReportDatabase:
    """Execute the actual report SELECT on synthetic tenant-scoped records."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.create_function("MONTH", 1, lambda value: int(value[5:7]) if value else None)
        self.db.create_function("YEAR", 1, lambda value: int(value[:4]) if value else None)
        self.db.executescript("""
            CREATE TABLE payout_batches (
                id INTEGER, organization_id INTEGER, batch_name TEXT, worker_category TEXT,
                pay_period_start TEXT, pay_period_end TEXT, status TEXT, send_to_accountant INTEGER,
                payout_details_finalized_at TEXT, official_pay_date TEXT, supplemental_for_user_id INTEGER,
                accountant_payment_confirmed_at TEXT, accountant_payment_confirmed_by INTEGER,
                correction_reopened_at TEXT, payout_details_audit_json TEXT
            );
            CREATE TABLE payout_batch_lines (
                id INTEGER, batch_id INTEGER, organization_id INTEGER, user_id INTEGER,
                worker_name_snapshot TEXT, approved_hours REAL, ot_hours REAL, rate REAL,
                ot_rate REAL, gross_amount REAL, total_amount REAL, gross_wages REAL,
                sick_pay_amount REAL, bonus_tip_amount REAL, reimbursement_amount REAL, adjustments REAL,
                payment_status TEXT, line_status TEXT, payment_date TEXT, net_pay REAL, payout_details_json TEXT
            );
        """)

    def cursor(self, **kwargs):
        return ReportCursor(self.db.cursor())

    def batch(self, bid, *, oid=3, category="temp", date="2026-11-25",
              status="approved_for_payment", send=0):
        self.db.execute(
            "INSERT INTO payout_batches VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL)",
            (bid, oid, f"Batch {bid}", category, "2026-11-16", "2026-11-22",
             status, send, "2026-11-24 23:30:00", date),
        )

    def line(self, lid, bid, *, oid=3, state="approved_unpaid", settlement=None,
             day="2026-11-26", gross=100, void=False):
        import json

        payload = json.dumps({"settlement": settlement or {}, "payment": {"date": day}})
        self.db.execute(
            "INSERT INTO payout_batch_lines VALUES (?, ?, ?, ?, ?, 1, 0, ?, 0, ?, ?, ?, "
            "0, 0, 0, 0, ?, ?, ?, ?, ?)",
            (lid, bid, oid, lid, f"Worker {lid}", gross, gross, gross, gross, state,
             "voided" if void else "active", day, gross, payload),
        )


class ReportCursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, sql, params):
        self.cursor.execute(sql.replace("%s", "?"), params)

    def fetchall(self):
        rows = [dict(row) for row in self.cursor.fetchall()]
        for row in rows:
            if row.get("payment_date"):
                row["payment_date"] = date.fromisoformat(row["payment_date"])
        return rows


@pytest.fixture
def db(monkeypatch):
    database = ReportDatabase()
    monkeypatch.setattr("backend.payroll_operations.ensure_payout_batches_tables", lambda _: None)
    monkeypatch.setattr("backend.payroll_report.table_has_column", lambda *_: True)
    monkeypatch.setattr("backend.payroll_report.business_today", lambda: date(2026, 12, 17))
    yield database
    database.db.close()


def report(db, oid=3, **kwargs):
    return query_payroll_report(db, oid, include_analytics=False, estimate_open_burden=False, **kwargs)


def test_111_recorded_rows_split_by_et_cutoff_across_filters_and_exports(db):
    sizes = [4, 4, 8, 5, 3, 3, 4, 11, 12, 9, 12, 9, 9, 9, 9]
    missing_official = {2, 9, 12}
    lid = 0
    past = 0
    for i, count in enumerate(sizes):
        bid = 188 if i == 7 else i
        db.batch(bid, category=("w2" if i < 7 else "contractor_1099" if i < 11 else "temp"),
                 date=None if i in missing_official else "2026-11-25")
        for j in range(count):
            lid += 1
            if bid == 188:
                day = "2026-12-19"
                amount = 655.62 if j < 5 else 655.61
            else:
                day = (date(2026, 11, 25) + timedelta(days=past % 11)).isoformat()
                amount = 502.21 if past < 60 else 502.20
                past += 1
            db.line(lid, bid, state="approved_unpaid" if i in missing_official else "paid",
                    day=day, gross=amount, settlement={"payment_recorded": "paid", "amount_paid": amount})
    assert lid == 111
    # Matching IDs on the other organization must not change the result.
    db.batch(0, oid=1)
    db.line(1, 0, oid=1)

    filters = {"payroll_status": "paid", "payment_status": "paid"}
    history = report(db, report_type="all_history", **filters)
    week = report(db, period_starts=["2026-11-16"], period_ends=["2026-11-22"], **filters)
    actual = report(db, date_basis="actual_paid_date", date_from="2026-11-25", date_to="2026-12-19", **filters)
    assert {row["line_id"] for row in history["rows"]} == set(range(1, 112))
    assert {row["line_id"] for row in history["rows"]} == {row["line_id"] for row in week["rows"]} == {
        row["line_id"] for row in actual["rows"]
    }
    assert history["totals"]["recorded_paid"] == history["totals"]["amount_paid"] == 57432.36
    assert week["totals"]["effective_paid"] == actual["totals"]["effective_paid"] == 50220.60
    assert actual["totals"]["amount_paid"] == 50220.60
    assert actual["totals"]["recorded_in_range"] == 57432.36
    assert history["totals"]["future_recorded"] == actual["totals"]["future_recorded"] == 7211.76
    assert history["totals"]["remaining_to_record"] == history["totals"]["outstanding_balance"] == 0
    assert actual["totals"]["remaining_to_record"] is None
    assert actual["totals"]["gross_pay"] is None
    assert actual["summary"]["actual_payment_date_count"] == 11
    assert actual["summary"]["future_payment_date_count"] == 1
    assert actual["summary"]["recorded_payment_date_count"] == 12
    assert actual["summary"]["effective_payment_entry_count"] == 100
    assert actual["summary"]["future_payment_entry_count"] == 11
    future = [row for row in actual["rows"] if row["batch_id"] == 188]
    assert len(future) == 11
    assert all(r["effective_paid"] == 0 and not r["individual_payment_dates"] and
               r["future_payment_dates"] == ["2026-12-19"] and r["payment_status_key"] == "paid" for r in future)
    assert report(db, date_basis="actual_paid_date", date_from="2026-11-25", date_to="2026-12-17")["count"] == 100
    same_day = report(db, date_basis="actual_paid_date", date_from="2026-12-19", date_to="2026-12-19",
                      cutoff=date(2026, 12, 19))
    assert same_day["totals"]["effective_paid"] == 7211.76
    assert same_day["totals"]["future_recorded"] == 0
    monthly = report(db, report_type="monthly_paid", month=11, year=2026, **filters)
    assert monthly["excluded_missing_pay_date_count"] == 26
    assert monthly["count"] == 85
    assert report(db, 1, **filters)["count"] == 0
    assert report(db, 1, payment_status="unpaid")["count"] == 1
    rows = list(csv.DictReader(io.StringIO(build_payroll_report_csv(history).decode("utf-8-sig"))))
    assert len(rows) == 111
    assert sum(r["Payment status"] == "Paid" for r in rows) == 100
    assert sum(r["Effective status through cutoff"] == "Recorded for a Future Date" for r in rows) == 11
    assert sum(r["Future Recorded Dates (ET)"] == "2026-12-19" and not r["Actual Payment Dates (ET)"]
               for r in rows) == 11
    assert build_payroll_report_html(history).count("class='data-row'") == 111
    cash_csv = build_payroll_report_csv(actual).decode("utf-8-sig")
    assert "Effective paid in range" in cash_csv and "Gross pay" not in cash_csv
    html = build_payroll_report_html(actual)
    assert "Effective paid in range: $50,220.60" in html
    assert "Future recorded in range: $7,211.76" in html
    assert "Payment cutoff: 2026-12-17 ET" in html


def test_report_period_picker_is_not_gated_by_trend_publication(db):
    db.batch(1, oid=3)
    db.batch(2, oid=1, status="draft")
    db.db.execute(
        "UPDATE payout_batches SET pay_period_start=?, pay_period_end=? WHERE id=2",
        ("2026-11-09", "2026-11-15"),
    )
    assert [r["pay_period_start"] for r in list_report_periods(db, 3)] == ["2026-11-16"]
    assert [r["pay_period_start"] for r in list_report_periods(db, 1)] == ["2026-11-09"]


@pytest.mark.parametrize("oid", [1, 3])
def test_ready_to_pay_filter_uses_persisted_accountant_approval(db, oid):
    db.batch(1, oid=oid, category="w2", send=1)
    db.line(1, 1, oid=oid)
    assert report(db, oid, payroll_status="ready_to_pay")["count"] == 0
    db.db.execute(
        "UPDATE payout_batches SET accountant_payment_confirmed_at=?, accountant_payment_confirmed_by=? WHERE id=1",
        ("2026-11-24 23:00:00", 42),
    )
    ready = report(db, oid, payroll_status="ready_to_pay", payment_status="unpaid")
    assert ready["count"] == 1
    assert "accountant_payment_confirmed_by" not in ready["rows"][0]
    assert ready["rows"][0]["remaining_to_record"] == 100


@pytest.mark.parametrize("oid", [1, 3])
def test_signed_reversal_is_at_its_own_payment_date_without_changing_cutoff_membership(db, oid):
    db.batch(1, oid=oid, date="2026-12-15")
    db.line(1, 1, oid=oid, state="approved_unpaid", settlement={
        "payment_ledger_version": 1,
        "payment_history": [
            {"event_id": "original", "kind": "payment", "amount": 100, "payment_date": "2026-12-15"},
            {"event_id": "reversal", "kind": "reversal", "amount": -100, "payment_date": "2026-12-19",
             "reverses_event_id": "original"},
        ],
    })
    db.line(2, 1, oid=oid, state="paid", day=None, settlement={
        "payment_recorded": "paid", "amount_paid": 100,
    })
    before = report(db, oid, payment_status="unpaid")["rows"][0]
    assert before["line_id"] == 1
    assert before["effective_paid"] == before["remaining_to_record"] == 100
    assert before["recorded_paid"] == 0
    assert before["future_recorded"] == -100
    posted = report(db, oid, payment_status="unpaid", cutoff=date(2026, 12, 19))["rows"][0]
    assert posted["effective_paid"] == posted["future_recorded"] == 0
    assert posted["remaining_to_record"] == before["remaining_to_record"]
    assert report(db, oid, report_type="monthly_paid", month=12, year=2026)["count"] == 2
    actual = query_payroll_report(
        db, oid, date_basis="actual_paid_date", date_from="2026-12-15", date_to="2026-12-19",
        estimate_open_burden=False,
    )
    assert actual["count"] == 1  # No official/header fallback for the undated line.
    metrics = actual["analytics"]["summary"]
    assert metrics["effective_paid"] == 100
    assert metrics["future_recorded"] == -100
    assert metrics["recorded_in_range"] == 0
    assert metrics["effective_worker_count"] == metrics["future_worker_count"] == 1
    assert metrics["actual_payment_date_count"] == metrics["future_payment_date_count"] == 1
    assert "gross_pay" not in metrics and "remaining_to_record" not in metrics
    undated = report(db, oid, payment_status="paid")["rows"][0]
    assert undated["recorded_paid"] == undated["unknown_date_recorded"] == 100
    assert undated["effective_paid"] == undated["remaining_to_record"] == 0


def test_filters_use_whole_batch_balances_and_actual_date_uses_only_matching_events(db):
    db.batch(1, status="sent_to_accountant", send=1)
    db.line(1, 1, settlement={
        "correction_accounting": True, "corrected_net": 100, "cumulative_amount_paid": 60,
        "payment_history": [
            {"amount": 20, "payment_date": "2026-11-26", "method": "cash"},
            {"amount": 40, "payment_date": "2026-11-27", "method": "check"},
        ],
    })
    db.line(2, 1, state="paid", day="2026-11-27")
    db.line(3, 1, settlement={"payment_recorded": "unpaid", "amount_paid": 100})
    db.line(4, 1, gross=0)
    db.line(5, 1, state="paid", void=True)
    db.batch(2, status="cancelled")
    db.line(6, 2, state="paid")

    rows = {r["line_id"]: r for r in report(db)["rows"]}
    assert [rows[i]["payment_status_key"] for i in range(1, 7)] == [
        "partially_paid", "paid", "unpaid", "not_payable", "excluded", "excluded"
    ]
    assert rows[1]["batch_status"] == "sent_to_accountant"
    assert rows[1]["payroll_status_key"] == "partially_paid"
    assert rows[1]["outstanding_balance"] == 40
    filtered = report(db, user_id=2, payroll_status="partially_paid", payment_status="paid", limit=1)
    assert [r["line_id"] for r in filtered["rows"]] == [2]
    assert report(db, payroll_status="paid")["count"] == 0
    assert [r["line_id"] for r in report(db, payment_status="partial")["rows"]] == [1]
    assert [r["line_id"] for r in report(db, payment_status="approved_unpaid")["rows"]] == [3]
    monthly = report(db, report_type="monthly_paid", month=11, year=2026)
    assert {r["line_id"] for r in monthly["rows"]} == {1, 2}
    actual = report(db, date_basis="actual_paid_date", date_from="2026-11-26", date_to="2026-11-26")
    assert actual["count"] == 1
    row = actual["rows"][0]
    assert row["individual_payment_dates"] == ["2026-11-26"]
    assert row["pay_date"] == "2026-11-25"
    assert row["amount_paid"] == 20
    assert row["outstanding_balance"] is None
    assert row["payment_status_key"] == "partially_paid"
    assert actual["summary"]["actual_payment_date_count"] == 1
    two_days = report(db, date_basis="actual_paid_date", date_from="2026-11-26", date_to="2026-11-27")
    assert two_days["summary"]["official_pay_date_count"] == 1
    assert two_days["summary"]["actual_payment_date_count"] == 2  # 3 events across two ET days
    assert "Actual payment dates (ET): 2" in build_payroll_report_html(two_days)
    assert report(db, payment_status="paid", limit=1)["rows"][0]["line_id"] == 2
