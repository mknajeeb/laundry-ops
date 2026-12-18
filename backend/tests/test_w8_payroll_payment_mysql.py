"""Persisted W8 regressions. Run only with the W1 attested ``--isolated-db`` guard."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from importlib.util import find_spec
from threading import Barrier, Event
from time import monotonic

import pytest

from backend.business_time import business_today
from backend.payroll_payment_facts import attach_payment_summary
from backend.payroll_payment_recording import PaymentConflict, PaymentNotFound, record_batch_payments

if find_spec("backend.tests.db_safety") is None:
    pytest.skip("Requires the W1 attested MySQL pytest guard", allow_module_level=True)

pytestmark = pytest.mark.isolated_db

ORG_IDS = (1, 3)  # Washpro and VeeWash
ACTORS = {1: 11, 3: 33}
WORKER_CATEGORIES = ("w2", "contractor_1099", "temp", "tryout")
ORIGINAL_DAY, PAID_DAY, SECOND_DAY = "2024-03-09", "2024-03-10", "2024-03-11"
PERIOD_START, PERIOD_END, OFFICIAL_DAY = "2024-02-25", "2024-03-09", "2024-03-15"
FINALIZED = "2024-03-09 16:00:00"
URL = "/api/ta/payroll/mobile/batches"

# Minimal production-shaped tables, with real InnoDB locking, DECIMAL, DATE,
# and JSON types. Deliberately use plain CREATE: do not overwrite existing data.
TABLES = {
    "payout_batches": """
        id INT PRIMARY KEY, organization_id INT NOT NULL,
        batch_name VARCHAR(255) NOT NULL, worker_category VARCHAR(32) NOT NULL,
        pay_period_start DATE NOT NULL, pay_period_end DATE NOT NULL,
        status VARCHAR(32) NOT NULL, send_to_accountant TINYINT(1),
        payout_details_finalized_at DATETIME, payout_details_finalized_by INT, paid_at DATETIME,
        correction_reopened_at DATETIME, official_pay_date DATE,
        accountant_payment_confirmed_at DATETIME, accountant_payment_confirmed_by INT,
        total_approved_hours DECIMAL(12,2) DEFAULT 0,
        total_gross_amount DECIMAL(12,2) DEFAULT 0,
        total_payout_amount DECIMAL(12,2) DEFAULT 0,
        total_adjustments DECIMAL(12,2) DEFAULT 0,
        payout_details_audit_json JSON, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        INDEX (organization_id, pay_period_start)
    """,
    "payout_batch_lines": """
        id INT PRIMARY KEY, organization_id INT NOT NULL, batch_id INT NOT NULL,
        user_id INT, worker_name_snapshot VARCHAR(255) NOT NULL,
        worker_category VARCHAR(32) NOT NULL, gross_amount DECIMAL(10,2) NOT NULL,
        total_amount DECIMAL(10,2) NOT NULL, line_status VARCHAR(32) NOT NULL,
        payment_status VARCHAR(32), payment_method VARCHAR(64), payment_date DATE,
        approved_hours DECIMAL(10,2) DEFAULT 8,
        payment_reference VARCHAR(255), payout_details_json JSON,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        INDEX (organization_id, batch_id, id),
        FOREIGN KEY (batch_id) REFERENCES payout_batches(id)
    """,
    "organizations": "id INT PRIMARY KEY, slug VARCHAR(80), display_name VARCHAR(80)",
    "users": """
        id INT PRIMARY KEY, organization_id INT, username VARCHAR(80),
        display_name VARCHAR(80), active TINYINT(1)
    """,
    "auth_sessions": """
        id INT PRIMARY KEY, user_id INT, token VARCHAR(80) UNIQUE,
        expires_at DATETIME, revoked TINYINT(1), pin_hub_module VARCHAR(50)
    """,
    "tenant_entitlements": """
        organization_id INT, module_key VARCHAR(64), enabled TINYINT(1),
        PRIMARY KEY (organization_id, module_key)
    """,
    "employee_mobile_pin_access": """
        organization_id INT, user_id INT, allow_clock TINYINT(1) DEFAULT 0,
        allow_switch_role TINYINT(1) DEFAULT 0, allow_take_break TINYINT(1) DEFAULT 0,
        allow_checklist TINYINT(1) DEFAULT 0, allow_inventory TINYINT(1) DEFAULT 0,
        allow_revenue_cost TINYINT(1) DEFAULT 0, allow_team_status TINYINT(1) DEFAULT 0,
        allow_cleaning_tasks TINYINT(1) DEFAULT 0, allow_cleaning_task_review TINYINT(1) DEFAULT 0,
        allow_checkout TINYINT(1) DEFAULT 0, allow_rush_checkout TINYINT(1) DEFAULT 0,
        allow_scan_chronology TINYINT(1) DEFAULT 0, allow_machines TINYINT(1) DEFAULT 0,
        allow_report_issue TINYINT(1) DEFAULT 0, allow_ops_dashboard TINYINT(1) DEFAULT 0,
        allow_payroll TINYINT(1) DEFAULT 0, allow_payroll_details TINYINT(1) DEFAULT 0,
        allow_payroll_payment TINYINT(1) DEFAULT 0, clock_in_required_json JSON,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_by_user_id INT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (organization_id, user_id)
    """,
}


@pytest.fixture(scope="module")
def connect():
    from backend.tests.db_safety import connect_test_db

    created = []
    try:
        with closing(connect_test_db(autocommit=True)) as conn, closing(conn.cursor()) as cur:
            for name, columns in TABLES.items():
                cur.execute(f"CREATE TABLE {name} ({columns}) ENGINE=InnoDB")
                created.append(name)
        yield connect_test_db
    finally:
        if created:
            with closing(connect_test_db(autocommit=True)) as conn, closing(conn.cursor()) as cur:
                for name in reversed(created):
                    cur.execute(f"DROP TABLE {name}")


@contextmanager
def writer(connect):
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        yield cur
        conn.commit()


@pytest.fixture
def db(connect):
    yield connect
    with writer(connect) as cur:
        for name in reversed(TABLES):
            cur.execute(f"DELETE FROM {name}")


def seed_batch(cur, oid, category="temp", *, status=None, finalized=FINALIZED, routed=None,
               paid_at=None, reopened_at=None, approval_evidence=True):
    bid = oid * 100
    status = status or ("accountant_reviewed" if category == "w2" else "hours_reviewed")
    events = [{"event": "fixture_baseline"}]
    if approval_evidence and category == "w2" and status in {"accountant_reviewed", "approved_for_payment"}:
        events.append({"event": "accountant_approved", "actor_id": oid * 100 + 2, "at": FINALIZED})
    cur.execute(
        """INSERT INTO payout_batches
           (id, organization_id, batch_name, worker_category, pay_period_start, pay_period_end,
            status, send_to_accountant, payout_details_finalized_at, official_pay_date,
            paid_at, correction_reopened_at, payout_details_audit_json)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (bid, oid, f"Fixture batch {oid}", category, PERIOD_START, PERIOD_END, status, routed,
         finalized, OFFICIAL_DAY, paid_at, reopened_at,
         json.dumps({"events": events})),
    )
    return bid


def test_mobile_grant_migration_does_not_grant_summary_users_detail_or_payment(db):
    from pathlib import Path

    migration = (Path(__file__).resolve().parents[1] / "sql" / "mobile_pin_payroll_payments_v1.sql").read_text()
    with closing(db(autocommit=True)) as conn, closing(conn.cursor(dictionary=True)) as cur:
        cur.execute(
            "ALTER TABLE employee_mobile_pin_access DROP COLUMN allow_payroll_details, DROP COLUMN allow_payroll_payment"
        )
        cur.execute("INSERT INTO employee_mobile_pin_access (organization_id, user_id, allow_payroll) VALUES (1, 11, 1), (3, 33, 1)")
        try:
            for _ in range(2):
                for sql in migration.split(";"):
                    if sql.strip():
                        cur.execute(sql)
                        if cur.with_rows:
                            cur.fetchall()
            cur.execute("SELECT allow_payroll, allow_payroll_details, allow_payroll_payment FROM employee_mobile_pin_access")
            assert cur.fetchall() == [{"allow_payroll": 1, "allow_payroll_details": 0, "allow_payroll_payment": 0}] * 2
        finally:
            # DDL commits implicitly. Restore the fixture shape even if the script fails.
            for name in ("allow_payroll_details", "allow_payroll_payment"):
                cur.execute(f"SHOW COLUMNS FROM employee_mobile_pin_access LIKE '{name}'")
                if not cur.fetchall():
                    cur.execute(f"ALTER TABLE employee_mobile_pin_access ADD COLUMN {name} TINYINT(1) NOT NULL DEFAULT 0")


def seed_line(cur, oid, bid, offset=0, *, category="temp", amount="100.00", total=None,
              status="unpaid", line_status="approved", raw=None, day=None, method=None,
              reference=None):
    lid = bid * 10 + offset
    cur.execute(
        """INSERT INTO payout_batch_lines
           (id, organization_id, batch_id, user_id, worker_name_snapshot, worker_category,
            gross_amount, total_amount, line_status, payment_status, payment_method,
            payment_date, payment_reference, payout_details_json)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (lid, oid, bid, lid, f"Fixture worker {lid}", category, amount,
         total if total is not None else amount, line_status, status, method, day, reference,
         json.dumps(raw or {})),
    )
    return lid


def item(lid, *, balance="100.00", method="cash", day=PAID_DAY, **details):
    return dict(line_id=lid, expected_outstanding=balance, payment_method=method,
                payment_date=day, **details)


def record(connect, oid, bid, *payments):
    with closing(connect()) as conn:
        try:
            return record_batch_payments(conn, bid, oid, actor_user_id=ACTORS[oid],
                                         payments=list(payments))
        finally:
            assert not conn.in_transaction, "the core must close its payment transaction"


def snapshot(connect, oid, bid):
    with closing(connect()) as conn, closing(conn.cursor(dictionary=True)) as cur:
        cur.execute("SELECT * FROM payout_batches WHERE organization_id=%s AND id=%s", (oid, bid))
        batch = cur.fetchone()
        cur.execute(
            "SELECT * FROM payout_batch_lines WHERE organization_id=%s AND batch_id=%s ORDER BY id",
            (oid, bid),
        )
        return batch, cur.fetchall()


def ledger(line):
    return json.loads(line["payout_details_json"])["settlement"]["payment_history"]


def audit(batch):
    return json.loads(batch["payout_details_audit_json"])["events"]


@pytest.mark.parametrize("oid", ORG_IDS)
@pytest.mark.parametrize("category", ("w2", "contractor_1099", "temp"))
def test_saving_and_finalizing_details_never_records_payment(db, monkeypatch, oid, category):
    from backend import payroll_payout_details as details
    from backend import payroll_supplemental

    w2 = category == "w2"
    with writer(db) as cur:
        bid = seed_batch(cur, oid, category, finalized=None)
        lid = seed_line(cur, oid, bid, category=category, raw={
            "vendor": {"name": "VeeWash"} if not w2 else None,
        })

    def batch_with_lines(conn, org, batch_id):
        with closing(conn.cursor(dictionary=True)) as cur:
            cur.execute("SELECT * FROM payout_batches WHERE organization_id=%s AND id=%s", (org, batch_id))
            batch = cur.fetchone()
            cur.execute("SELECT * FROM payout_batch_lines WHERE organization_id=%s AND batch_id=%s", (org, batch_id))
            batch["lines"] = cur.fetchall()
            return batch

    # This fixture has no schedule/profile data. Save, validation, finalization,
    # and subsequent settlement all execute their normal database writes.
    monkeypatch.setattr(details, "ensure_payout_details_columns", lambda *_: None)
    monkeypatch.setattr(details, "lock_payout_batch", batch_with_lines)
    monkeypatch.setattr(details, "get_payout_batch_details", batch_with_lines)
    monkeypatch.setattr(details, "enrich_batch_payout_details", lambda _conn, _oid, batch: batch)
    monkeypatch.setattr(payroll_supplemental, "validate_batch_sessions_for_finalize", lambda *_: None)
    with closing(db()) as conn:
        details.update_payout_batch_details(conn, oid, bid, {"lines": [{
            "line_id": lid, "payout_details": {
                "payment": {"method": "cash", "date": PAID_DAY},
                "employee_deductions": {"fit": 10} if w2 else {},
                # Legacy or direct clients must not turn save into a payment.
                "settlement": {"payment_recorded": "paid", "amount_paid": 100},
            },
        }]}, actor_id=ACTORS[oid])
        before, lines = snapshot(db, oid, bid)
        attach_payment_summary(before, lines)
        assert before["payment_summary"]["actual_paid"] == 0
        assert not before["payout_details_finalized_at"]
        details.finalize_payout_details(conn, oid, bid, actor_id=ACTORS[oid],
                                        official_pay_date=OFFICIAL_DAY, confirm_pay_date=True)
    final, lines = snapshot(db, oid, bid)
    attach_payment_summary(final, lines)
    assert final["payout_details_finalized_at"]
    assert final["payment_summary"]["actual_paid"] == 0
    due = 90 if w2 else 100
    assert final["payment_summary"]["outstanding"] == due
    assert final["payment_summary"]["eligible_workers"] == 1
    assert record(db, oid, bid, item(lid, balance=due, method="cash"))["count"] == 1


@pytest.mark.parametrize("oid", ORG_IDS)
@pytest.mark.parametrize("category", WORKER_CATEGORIES)
def test_finalized_unpaid_mixed_methods_and_dates(db, oid, category):
    w2 = category == "w2"
    withheld = 12.35 if w2 else 0
    net = 88.02 if w2 else 100.37
    with writer(db) as cur:
        bid = seed_batch(cur, oid, category)
        lids = [
            seed_line(cur, oid, bid, n, category=category, amount="100.37", raw={
                "employee_deductions": {"fit": withheld},
                "settlement": {"amount_paid": net, "payment_recorded": "unpaid"},
                "payment": {"method": "check", "date": OFFICIAL_DAY, "check_number": "prepared"},
            }, day=OFFICIAL_DAY, method="check")
            for n in range(3)
        ]
    batch, lines = snapshot(db, oid, bid)
    starting_status = batch["status"]
    facts = attach_payment_summary(batch, lines)
    assert [f["status"] for f in facts] == ["unpaid"] * 3
    assert batch["payment_summary"]["actual_paid"] == 0
    assert batch["payment_summary"]["outstanding"] == round(3 * net, 2)

    payments = [
        item(lids[0], balance=str(net), method="cash"),
        item(lids[1], balance=str(net), method="check", day=SECOND_DAY, check_number=" 24 "),
        item(lids[2], balance=str(net), method="direct_deposit", day=SECOND_DAY, reference=" bank-6 "),
    ]
    assert record(db, oid, bid, payments[0]) == {"batch_id": bid, "count": 1}
    partial, lines = snapshot(db, oid, bid)
    assert partial["status"] == starting_status
    assert partial["paid_at"] is None
    facts = attach_payment_summary(partial, lines)
    assert [f["status"] for f in facts] == ["paid", "unpaid", "unpaid"]
    assert partial["payment_status"] == "partially_paid"

    # Replaying the first worker alongside two fresh workers is safe.
    assert record(db, oid, bid, *payments)["count"] == 2
    batch, lines = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert batch["paid_at"] is not None
    assert batch["official_pay_date"] == date.fromisoformat(OFFICIAL_DAY)
    recorded_audit = [event for event in audit(batch) if event["event"] == "external_payments_recorded"]
    assert [event["detail"] for event in recorded_audit] == ["1 worker(s)", "2 worker(s)"]
    assert {event["actor_id"] for event in recorded_audit} == {ACTORS[oid]}
    for line, payment, check, ref in zip(lines, payments, ["", "24", ""], ["", "", "bank-6"]):
        stored = json.loads(line["payout_details_json"])
        assert line["payment_status"] == stored["settlement"]["payment_recorded"] == "paid"
        assert line["payment_date"] == date.fromisoformat(payment["payment_date"])
        assert line["payment_method"] == payment["payment_method"]
        assert line["payment_reference"] == (ref or None)
        assert stored["payment"]["cash_amount"] == (net if payment["payment_method"] == "cash" else None)
        event, = ledger(line)
        stamp = datetime.fromisoformat(event.pop("recorded_at_utc"))
        assert stamp.utcoffset() == timedelta(0)
        assert event == {
            "actor_user_id": ACTORS[oid], "kind": "original", "amount": net,
            "payment_date": payment["payment_date"], "method": payment["payment_method"],
            "check_number": check, "reference": ref,
        }
        if w2:
            from backend.payroll_payout_details import (
                paystub_actual_payment_date, paystub_line_counts_toward_ytd,
                paystub_ytd_line_is_preceding,
            )
            # W1's rules read the individual's effective date, not the batch date,
            # the period, or the UTC time at which the recording request ran.
            ytd_row = {**line, "status": batch["status"], "pay_period_end": batch["pay_period_end"],
                       "official_pay_date": batch["official_pay_date"], "line_id": line["id"]}
            assert paystub_actual_payment_date(batch, line, stored["payment"]) == payment["payment_date"]
            assert paystub_line_counts_toward_ytd(ytd_row, stored)
            assert paystub_ytd_line_is_preceding(
                ytd_row, year=2024, payment_date="2024-03-12", period_end=PERIOD_END,
                batch_id=bid, line_id=line["id"],
            )
            assert not paystub_ytd_line_is_preceding(
                ytd_row, year=2024, payment_date=ORIGINAL_DAY, period_end=PERIOD_END,
                batch_id=bid, line_id=line["id"],
            )
    assert record(db, oid, bid, *payments)["count"] == 0
    assert snapshot(db, oid, bid) == (batch, lines)


@pytest.mark.parametrize("oid", ORG_IDS)
def test_accountant_gate_and_nonpayable_lines(db, oid):
    with writer(db) as cur:
        bid = seed_batch(cur, oid, "w2", status="sent_to_accountant")
        payable = seed_line(cur, oid, bid, category="w2")
        excluded = seed_line(cur, oid, bid, 1, category="w2", line_status="void")
        zero = seed_line(cur, oid, bid, 2, category="system", amount="0.00")
    with pytest.raises(PaymentConflict, match="required approvals"):
        record(db, oid, bid, item(payable))
    with writer(db) as cur:
        cur.execute("UPDATE payout_batches SET status='accountant_reviewed', payout_details_finalized_at=NULL")
    with pytest.raises(PaymentConflict, match="must be finalized"):
        record(db, oid, bid, item(payable))
    with writer(db) as cur:
        cur.execute("UPDATE payout_batches SET payout_details_finalized_at=%s", (FINALIZED,))
    # A legacy accountant-reviewed header is not approval evidence, even when finalized.
    with pytest.raises(PaymentConflict, match="required approvals"):
        record(db, oid, bid, item(payable))
    with writer(db) as cur:
        cur.execute("UPDATE payout_batches SET payout_details_audit_json=%s WHERE id=%s AND organization_id=%s",
                    (json.dumps({"events": [{"event": "accountant_approved", "actor_id": oid * 100 + 2,
                                             "at": FINALIZED}]}), bid, oid))
    baseline = snapshot(db, oid, bid)
    for lid in (excluded, zero):
        with pytest.raises(PaymentConflict, match="no longer has a payable balance"):
            record(db, oid, bid, item(lid))
    assert snapshot(db, oid, bid) == baseline
    assert record(db, oid, bid, item(payable))["count"] == 1
    batch, lines = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert lines[1:] == baseline[1][1:]


@pytest.mark.parametrize("oid", ORG_IDS)
def test_scope_and_invalid_multirow_requests_leave_no_changes(db, oid):
    other = 4 - oid
    with writer(db) as cur:
        bid = seed_batch(cur, oid)
        first, second = [seed_line(cur, oid, bid, n) for n in range(2)]
        foreign_bid = seed_batch(cur, other)
        foreign = seed_line(cur, other, foreign_bid)
        wrong_scope = seed_line(cur, other, bid, 9)
    baseline, foreign_baseline = snapshot(db, oid, bid), snapshot(db, other, foreign_bid)
    wrong_scope_baseline = snapshot(db, other, bid)
    invalid_cases = [
        (PaymentConflict, "balance changed", item(second, balance="99.99")),
        (ValueError, "Check number is required", item(second, method="check")),
        (ValueError, "valid payment method", item(second, method="invalid")),
        (ValueError, "completed payment date",
         item(second, day=(business_today() + timedelta(days=1)).isoformat())),
        (PaymentNotFound, "Worker line not found", item(foreign)),
        (PaymentNotFound, "Worker line not found", item(wrong_scope)),
        (ValueError, "only once", item(first)),
    ]
    for error, message, invalid in invalid_cases:
        with pytest.raises(error, match=message):
            record(db, oid, bid, item(first), invalid)
        assert snapshot(db, oid, bid) == baseline
    with pytest.raises(PaymentNotFound, match="Batch not found"):
        record(db, oid, foreign_bid, item(foreign))
    assert snapshot(db, other, foreign_bid) == foreign_baseline
    assert snapshot(db, other, bid) == wrong_scope_baseline


@pytest.mark.parametrize("oid", ORG_IDS)
def test_database_error_rolls_back_written_lines_and_allows_retry(db, oid):
    from mysql.connector import DatabaseError

    with writer(db) as cur:
        bid = seed_batch(cur, oid)
        items = [item(seed_line(cur, oid, bid, n)) for n in range(2)]
    baseline = snapshot(db, oid, bid)
    # Force a real DB error on the batch UPDATE, after both line UPDATEs.
    # A fixture CHECK needs no server-wide trigger/binlog privileges.
    with writer(db) as cur:
        cur.execute("""ALTER TABLE payout_batches ADD CONSTRAINT w8_reject_payment_header
                       CHECK (status <> 'paid')""")
    try:
        with pytest.raises(DatabaseError, match="w8_reject_payment_header"):
            record(db, oid, bid, *items)
        assert snapshot(db, oid, bid) == baseline
    finally:
        with writer(db) as cur:
            cur.execute("ALTER TABLE payout_batches DROP CHECK w8_reject_payment_header")
    assert record(db, oid, bid, *items)["count"] == 2
    batch, lines = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert [len(ledger(line)) for line in lines] == [1, 1]


@pytest.mark.parametrize("oid", ORG_IDS)
@pytest.mark.parametrize("same_worker", [True, False], ids=["retry-same-line", "different-lines"])
def test_concurrent_recorders_wait_on_mysql_and_do_not_lose_updates(db, oid, same_worker):
    with writer(db) as cur:
        bid = seed_batch(cur, oid)
        lids = [seed_line(cur, oid, bid, n) for n in range(1 if same_worker else 2)]
    barrier = Barrier(3, timeout=8)
    sessions = {}

    def submit(index, lid):
        with closing(db()) as conn:
            sessions[index] = conn.connection_id
            barrier.wait()
            return record_batch_payments(conn, bid, oid, actor_user_id=ACTORS[oid],
                                         payments=[item(lid)])

    with ThreadPoolExecutor(max_workers=2) as pool, closing(db()) as blocker:
        with closing(blocker.cursor(buffered=True)) as cur:
            cur.execute("SELECT id FROM payout_batches WHERE id=%s FOR UPDATE", (bid,))
            assert cur.fetchone() == (bid,)
        jobs = [pool.submit(submit, n, lids[0] if same_worker else lids[n]) for n in range(2)]
        try:
            barrier.wait()
            # A common start alone could run sequentially. Observe both SQL
            # statements awaiting the held InnoDB lock before releasing it.
            with closing(db(autocommit=True)) as observer, closing(observer.cursor(dictionary=True)) as cur:
                deadline = monotonic() + 5
                while True:
                    cur.execute("SHOW FULL PROCESSLIST")
                    waiting = {row["Id"] for row in cur.fetchall()
                               if "SELECT * FROM payout_batches" in (row["Info"] or "")
                               and "FOR UPDATE" in row["Info"]}
                    if set(sessions.values()) <= waiting:
                        break
                    assert monotonic() < deadline, "both clients must contend on the batch lock"
                    Event().wait(0.01)
        finally:
            blocker.rollback()
        assert sorted(job.result(timeout=8)["count"] for job in jobs) == ([0, 1] if same_worker else [1, 1])
    batch, lines = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert len(audit(batch)) == 1 + len(lids)
    assert [len(ledger(line)) for line in lines] == [1] * len(lids)


def partial_details(accounted):
    legacy = {"payment_recorded": "paid", "preserve_amount_paid": True,
              "amount_paid": 35.25, "outstanding_balance": 64.75}
    if accounted:
        legacy.update(correction_accounting=True, corrected_net=100, cumulative_amount_paid=35.25,
                      remaining_due=64.75, payment_history=[{
                          "kind": "original", "payment_date": ORIGINAL_DAY, "method": "check",
                          "amount": 35.25, "reference": "first", "check_number": "17",
                      }])
    return {"payment": {"method": "check", "date": ORIGINAL_DAY, "reference": "first", "check_number": "17"},
            "settlement": legacy}


@pytest.mark.parametrize("oid", ORG_IDS)
@pytest.mark.parametrize("accounted", [True, False], ids=["correction-ledger", "preserved-legacy"])
def test_partial_balance_preserves_original_date_and_appends_event(db, oid, accounted):
    with writer(db) as cur:
        bid = seed_batch(cur, oid, paid_at=FINALIZED, reopened_at="2024-03-10 15:00:00")
        prior = partial_details(accounted)
        lid = seed_line(cur, oid, bid, status="paid", raw=prior, method="check",
                        day=ORIGINAL_DAY, reference="first")
    batch, lines = snapshot(db, oid, bid)
    fact, = attach_payment_summary(batch, lines)
    assert fact["status"] == "partially_paid"
    assert batch["payment_summary"]["outstanding"] == 64.75
    payment = item(lid, balance="64.75", method="zelle", day=SECOND_DAY, reference="second")
    assert record(db, oid, bid, payment)["count"] == 1
    batch, (line,) = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert batch["paid_at"] == datetime.fromisoformat(FINALIZED)
    assert batch["correction_reopened_at"] is None
    assert line["payment_date"] == date.fromisoformat(ORIGINAL_DAY)
    assert (line["payment_method"], line["payment_reference"]) == ("check", "first")
    assert json.loads(line["payout_details_json"])["payment"] == prior["payment"]
    old, new = ledger(line)
    assert (old["payment_date"], old["method"], old["amount"]) == (ORIGINAL_DAY, "check", 35.25)
    assert (new["payment_date"], new["method"], new["amount"]) == (SECOND_DAY, "zelle", 64.75)
    assert (old["kind"], new["kind"]) == ("original", "correction")
    if accounted:
        assert old == prior["settlement"]["payment_history"][0]
    fact, = attach_payment_summary(batch, [line])
    assert fact["status"] == "paid"
    assert batch["payment_summary"]["actual_paid"] == 100
    assert record(db, oid, bid, payment)["count"] == 0


def seed_pin_session(cur, oid):
    uid = ACTORS[oid]
    name = "Washpro" if oid == 1 else "VeeWash"
    token = f"synthetic-payroll-pin-{oid}"
    cur.execute("INSERT INTO organizations VALUES (%s, %s, %s)", (oid, name.lower(), name))
    cur.execute("INSERT INTO users VALUES (%s, %s, %s, %s, 1)", (uid, oid, token, name))
    cur.execute("INSERT INTO auth_sessions VALUES (%s, %s, %s, NULL, 0, 'payroll')", (uid, uid, token))
    cur.execute("INSERT INTO tenant_entitlements VALUES (%s, 'payroll', 1)", (oid,))
    cur.execute(
        """INSERT INTO employee_mobile_pin_access
           (organization_id, user_id, allow_payroll, allow_payroll_details, allow_payroll_payment)
           VALUES (%s, %s, 1, 1, 1)""",
        (oid, uid),
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("oid", ORG_IDS)
@pytest.mark.parametrize("scenario", ["fresh", "adjusted", "correction-ledger", "preserved-legacy"])
def test_mobile_pin_real_authorization_write_and_paid_date_readback(db, oid, scenario):
    from flask import Flask

    from backend.ta_helpers import invalidate_schema_cache
    from backend.ta_routes import register_ta_routes

    with writer(db) as cur:
        # A legacy header marked paid is not proof of actual cash on a line.
        bid = seed_batch(cur, oid, "tryout", status="paid" if scenario == "fresh" else None)
        if scenario in ("correction-ledger", "preserved-legacy"):
            lid = seed_line(cur, oid, bid, category="tryout", status="paid",
                            raw=partial_details(scenario == "correction-ledger"), method="check",
                            day=ORIGINAL_DAY, reference="first")
            due = "64.75"
        elif scenario == "adjusted":
            lid = seed_line(cur, oid, bid, category="tryout", total="95.00", raw={
                "settlement": {"amount_paid": 95, "payment_recorded": "unpaid"},
            })
            due = "95.00"
        else:
            lid = seed_line(cur, oid, bid, category="tryout", method="check", day=OFFICIAL_DAY)
            due = "100.00"
        foreign = seed_batch(cur, 4 - oid)
        foreign_lid = seed_line(cur, 4 - oid, foreign)
        headers = seed_pin_session(cur, oid)
    invalidate_schema_cache()
    app = Flask(__name__)
    register_ta_routes(app)
    client = app.test_client()
    detail_url = f"{URL}/{bid}"
    payment_url = f"{detail_url}/payments"
    payload = {"payments": [item(lid, balance=due, method="other", day=SECOND_DAY, reference="private")]}
    foreign_base = snapshot(db, 4 - oid, foreign)
    assert client.post(payment_url, json=payload).status_code == 401
    assert client.post(f"{URL}/{foreign}/payments", headers=headers,
                       json={"payments": [item(foreign_lid)]}).status_code == 404
    with writer(db) as cur:
        cur.execute("UPDATE employee_mobile_pin_access SET allow_payroll_payment=0")
    assert client.post(payment_url, headers=headers, json=payload).status_code == 403
    with writer(db) as cur:
        cur.execute("UPDATE employee_mobile_pin_access SET allow_payroll_payment=1")
    if scenario == "adjusted":
        stale = client.post(payment_url, headers=headers,
                            json={"payments": [dict(payload["payments"][0], expected_outstanding="100.00")]})
        assert stale.status_code == 409, stale.json
        assert "balance changed" in stale.json["error"]
    resp = client.get(detail_url, headers=headers)
    assert resp.status_code == 200
    assert resp.json["lines"][0]["outstanding_amount"] == float(due)
    if scenario == "fresh":
        assert resp.json["lines"][0]["payment_status"] == "unpaid"
        assert resp.json["lines"][0]["payments"] == []
    resp = client.post(payment_url, headers=headers, json=payload)
    assert resp.status_code == 200, resp.json
    assert resp.json == {"ok": True, "batch_id": bid, "count": 1}
    assert client.post(payment_url, headers=headers, json=payload).json["count"] == 0
    assert snapshot(db, 4 - oid, foreign) == foreign_base
    batch, (line,) = snapshot(db, oid, bid)
    assert batch["status"] == "paid"
    assert ledger(line)[-1]["amount"] == float(due)
    assert ledger(line)[-1]["payment_date"] == SECOND_DAY
    assert ledger(line)[-1]["actor_user_id"] == ACTORS[oid]

    paid = client.get(URL, headers=headers,
                      query_string={"basis": "paid", "from_date": SECOND_DAY, "to_date": SECOND_DAY})
    assert paid.status_code == 200
    assert [batch["id"] for batch in paid.json["items"]] == [bid]
    assert paid.json["summary"]["paid_amount"] == float(due)
    detail = client.get(detail_url, headers=headers)
    public_line = detail.json["lines"][0]
    assert public_line["payment_date"] == SECOND_DAY
    assert public_line["payment_method"] == "other"
    assert [(p["payment_date"], p["amount"]) for p in public_line["payments"]] == (
        [(ORIGINAL_DAY, 35.25), (SECOND_DAY, float(due))]
        if scenario in ("correction-ledger", "preserved-legacy") else [(SECOND_DAY, float(due))]
    )
    assert "private" not in detail.get_data(as_text=True)
