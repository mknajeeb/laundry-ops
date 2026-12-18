"""Use the same W1-attested InnoDB fixture as the original W8 payment suite."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from threading import Barrier

import pytest

from backend.business_time import business_today
from backend.payroll_payment_facts import payment_facts
from backend.payroll_payment_recording import PaymentConflict, PaymentNotFound, record_batch_payments, reverse_batch_payment
from backend.tests.test_w8_payroll_payment_mysql import (
    ACTORS, ORG_IDS, ORIGINAL_DAY, PAID_DAY, SECOND_DAY, audit, connect, db, item, ledger,
    seed_batch, seed_line, snapshot, writer,
)

pytestmark = [pytest.mark.isolated_db, pytest.mark.parametrize("oid", ORG_IDS)]


def _record(db, oid, bid, payments, key, *, bulk=False):
    with closing(db()) as conn:
        return record_batch_payments(conn, bid, oid, actor_user_id=ACTORS[oid], payments=payments,
                                     request_id=key, bulk=bulk)


def _reverse(db, oid, bid, lid, event_id, key, *, day=SECOND_DAY):
    with closing(db()) as conn:
        return reverse_batch_payment(conn, bid, oid, actor_user_id=ACTORS[oid], line_id=lid,
                                     event_id=event_id, request_id=key, effective_date=day,
                                     reason="External payment was entered in error.")


def test_concurrent_partial_retry_posts_once_and_binds_the_payload(db, oid):
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid)
        lid = seed_line(cursor, oid, bid)
    barrier = Barrier(2, timeout=8)
    first = item(lid, method="check", check_number="413", amount="25.25")

    def submit():
        barrier.wait()
        return _record(db, oid, bid, [first], "partial")

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(submit) for _ in range(2)]
        assert [job.result(timeout=12) for job in jobs] == [{"batch_id": bid, "count": 1}] * 2
    before = snapshot(db, oid, bid)
    header, (line,) = before
    assert payment_facts(line, header)["status"] == "partially_paid"
    assert payment_facts(line, header)["outstanding"] == 74.75
    assert header["paid_at"] is None
    event, = ledger(line)
    assert event["amount"] == 25.25 and event["event_id"]
    assert len(audit(header)) == 2
    with pytest.raises(PaymentConflict, match="already used"):
        _record(db, oid, bid, [{**first, "amount": "30"}], "partial")
    with pytest.raises(PaymentConflict, match="balance changed"):
        _record(db, oid, bid, [first], "separate-stale-operation")
    assert snapshot(db, oid, bid) == before


def test_full_only_bulk_validation_is_atomic(db, oid):
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid)
        first, second = [seed_line(cursor, oid, bid, n) for n in range(2)]
    before = snapshot(db, oid, bid)
    with pytest.raises(ValueError, match="full remaining balance"):
        _record(db, oid, bid, [item(first), item(second, amount="10.00")], "bulk", bulk=True)
    for bad_amount in ("NaN", "Infinity", "0.001", "-1", 0, True, None):
        with pytest.raises(ValueError, match="positive amount"):
            _record(db, oid, bid, [item(second, amount=bad_amount)], "bad-amount")
    with pytest.raises(PaymentConflict, match="exceeds"):
        _record(db, oid, bid, [item(second, amount="100.01")], "too-large")
    with pytest.raises(ValueError, match="completed payment date"):
        _record(db, oid, bid, [item(second, day=(business_today() + timedelta(days=1)).isoformat())],
                "future-payment")
    assert snapshot(db, oid, bid) == before
    assert _record(db, oid, bid, [item(first), item(second)], "bulk", bulk=True)["count"] == 2
    assert _record(db, oid, bid, [item(second), item(first)], "bulk", bulk=True)["count"] == 2


def test_reversal_of_legacy_event_preserves_evidence_and_blocks_duplicate(db, oid):
    foreign = 4 - oid
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid, status="paid", paid_at=f"{PAID_DAY} 08:15:00")
        seed_batch(cursor, foreign)
        lid = seed_line(cursor, oid, bid, status="paid", day=ORIGINAL_DAY, method="check", reference="prior",
                        raw={"payment": {"method": "check", "date": ORIGINAL_DAY, "check_number": "17"}})
    batch, (line,) = snapshot(db, oid, bid)
    original, = payment_facts(line, batch)["events"]
    assert original["check_number"] == "17"
    with pytest.raises(PaymentNotFound):
        _reverse(db, foreign, bid, lid, original["event_id"], "other-tenant")
    with pytest.raises(ValueError, match="cannot be before"):
        _reverse(db, oid, bid, lid, original["event_id"], "before", day="2024-03-08")
    first = _reverse(db, oid, bid, lid, original["event_id"], "reverse")
    assert _reverse(db, oid, bid, lid, original["event_id"], "reverse") == first
    with pytest.raises(PaymentConflict, match="not an unreversed payment"):
        _reverse(db, oid, bid, lid, original["event_id"], "second-reversal")
    after, (stored,) = snapshot(db, oid, bid)
    assert (after["paid_at"], after["official_pay_date"], after["payout_details_finalized_at"]) == (
        batch["paid_at"], batch["official_pay_date"], batch["payout_details_finalized_at"],
    )
    assert after["status"] == "approved_for_payment" and stored["payment_status"] == "unpaid"
    assert stored["payment_date"] == line["payment_date"]
    prior, reversal = ledger(stored)
    assert prior["event_id"] == original["event_id"] and prior["check_number"] == "17"
    assert reversal["amount"] == -100 and reversal["reverses_event_id"] == prior["event_id"]
    assert reversal["event_id"] == first["event_id"] and reversal["actor_user_id"] == ACTORS[oid]
    assert audit(after)[-1]["event"] == "payment_reversed_for_correction"
    assert payment_facts(stored, after)["outstanding"] == 100
    assert _record(db, oid, bid, [item(lid)], "repay")["count"] == 1
    final, (stored,) = snapshot(db, oid, bid)
    assert final["status"] == "paid"
    assert ledger(stored)[:2] == [prior, reversal]
    assert stored["payment_date"].isoformat() == PAID_DAY


def test_replaying_original_operation_after_reversal_does_not_repay(db, oid):
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid)
        lid = seed_line(cursor, oid, bid)
    payment = item(lid)
    _record(db, oid, bid, [payment], "original")
    assert _record(db, oid, bid, [payment], "already-settled")["count"] == 0
    _, (line,) = snapshot(db, oid, bid)
    _reverse(db, oid, bid, lid, ledger(line)[0]["event_id"], "reverse")
    after = snapshot(db, oid, bid)
    assert _record(db, oid, bid, [payment], "original")["count"] == 1
    assert _record(db, oid, bid, [payment], "already-settled")["count"] == 0
    assert snapshot(db, oid, bid) == after


def test_routed_reversal_requires_fresh_persisted_accountant_approval(db, oid):
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid, category="w2", status="approved_for_payment", routed=1,
                         approval_evidence=False)
        lid = seed_line(cursor, oid, bid, category="w2")
    with pytest.raises(PaymentConflict, match="required approvals"):
        _record(db, oid, bid, [item(lid)], "original")

    def approve():
        batch, _ = snapshot(db, oid, bid)
        events = [*audit(batch), {"event": "accountant_approved", "actor_id": ACTORS[oid],
                                  "at": "2024-03-11T09:30:00+00:00"}]
        with writer(db) as cursor:
            cursor.execute("UPDATE payout_batches SET status='approved_for_payment', payout_details_audit_json=%s "
                           "WHERE organization_id=%s AND id=%s", (json.dumps({"events": events}), oid, bid))

    approve()
    _record(db, oid, bid, [item(lid)], "original")
    _, (line,) = snapshot(db, oid, bid)
    _reverse(db, oid, bid, lid, ledger(line)[0]["event_id"], "reverse")
    batch, (line,) = snapshot(db, oid, bid)
    assert batch["status"] == "sent_to_accountant"
    assert not payment_facts(line, batch)["eligible"]
    with pytest.raises(PaymentConflict, match="required approvals"):
        _record(db, oid, bid, [item(lid)], "repay")
    approve()
    assert _record(db, oid, bid, [item(lid)], "repay")["count"] == 1


def test_future_dated_reversal_of_past_payment_is_rejected_and_cannot_double_count(db, oid):
    today = business_today()
    past = (today - timedelta(days=5)).isoformat()
    future = (today + timedelta(days=5)).isoformat()
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid)
        lid = seed_line(cursor, oid, bid, amount="100.00")
    assert _record(db, oid, bid, [item(lid, amount="100.00", day=past)], "orig-pay")["count"] == 1
    before = snapshot(db, oid, bid)
    _, (line,) = before
    ev_id = ledger(line)[0]["event_id"]

    # Past payment CANNOT be reversed with a future effective_date.
    with pytest.raises(ValueError, match="cannot be after today"):
        _reverse(db, oid, bid, lid, ev_id, "future-rev", day=future)
    assert snapshot(db, oid, bid) == before

    # Reversing on today (ET) + recording replacement today keeps effective_paid exact ($100, never $200).
    assert _reverse(db, oid, bid, lid, ev_id, "today-rev", day=today.isoformat())["count"] == 1
    assert _record(db, oid, bid, [item(lid, amount="100.00", day=today.isoformat())], "replace-pay")["count"] == 1
    header, (line_after,) = snapshot(db, oid, bid)
    fact = payment_facts(line_after, header, cutoff=today)
    assert (float(fact["paid"]), float(fact["effective_paid"]), float(fact["future_recorded"]), float(fact["outstanding"])) == (
        100.0, 100.0, 0.0, 0.0,
    )
    assert len(ledger(line_after)) == 3  # Original + reversal + replacement preserved.


def test_future_dated_payment_cancellation_and_concurrent_reversal_guard(db, oid):
    from backend.payroll_payment_facts import payment_event_dates, projected_payment_events

    today = business_today()
    future = (today + timedelta(days=2)).isoformat()
    later = (today + timedelta(days=5)).isoformat()
    future_ledger = [
        {"event_id": f"fut-a-{oid}", "kind": "original", "amount": 40.0, "payment_date": future, "method": "zelle"},
        {"event_id": f"fut-b-{oid}", "kind": "original", "amount": 60.0, "payment_date": future, "method": "check"},
    ]
    with writer(db) as cursor:
        bid = seed_batch(cursor, oid, status="paid", paid_at=f"{today.isoformat()} 10:00:00")
        lid = seed_line(
            cursor, oid, bid, amount="100.00", status="paid", day=future, method="zelle",
            raw={"settlement": {"payment_ledger_version": 1, "payment_recorded": "paid",
                                "amount_paid": 100.0, "payment_history": future_ledger}},
        )

    # Cannot reverse a future-dated payment on a date AFTER its own date or BEFORE its own date.
    with pytest.raises(ValueError, match="cannot be after the future-dated payment date"):
        _reverse(db, oid, bid, lid, f"fut-a-{oid}", "too-late", day=later)
    with pytest.raises(ValueError, match="cannot be before"):
        _reverse(db, oid, bid, lid, f"fut-a-{oid}", "too-early", day=today.isoformat())

    # Partial cancellation on the original future date leaves $60 active future + $0 effective cash today.
    assert _reverse(db, oid, bid, lid, f"fut-a-{oid}", "cancel-a", day=future)["count"] == 1
    header, (line,) = snapshot(db, oid, bid)
    partial_fact = payment_facts(line, header, cutoff=today)
    assert (float(partial_fact["effective_paid"]), float(partial_fact["future_recorded"]), float(partial_fact["outstanding"])) == (
        0.0, 60.0, 40.0,
    )
    assert payment_event_dates(projected_payment_events(partial_fact), cutoff=today)["last_future_recorded_date"].isoformat() == future

    # Concurrent duplicate reversals of the remaining $60 event: exactly one succeeds, one raises PaymentConflict.
    barrier = Barrier(2, timeout=8)

    def race(key):
        barrier.wait()
        try:
            _reverse(db, oid, bid, lid, f"fut-b-{oid}", key, day=future)
            return "ok"
        except PaymentConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(f.result(timeout=12) for f in [pool.submit(race, "race-1"), pool.submit(race, "race-2")])
    assert outcomes == ["conflict", "ok"]

    header, (line_cancelled,) = snapshot(db, oid, bid)
    cancelled_fact = payment_facts(line_cancelled, header, cutoff=today)
    assert (float(cancelled_fact["paid"]), float(cancelled_fact["effective_paid"]),
            float(cancelled_fact["future_recorded"]), float(cancelled_fact["outstanding"])) == (0.0, 0.0, 0.0, 100.0)
    assert payment_event_dates(projected_payment_events(cancelled_fact), cutoff=today)["last_future_recorded_date"] is None

    # Recording replacement $100 today produces exact $100 effective paid and $0 future recorded.
    assert _record(db, oid, bid, [item(lid, amount="100.00", day=today.isoformat())], "replace-future")["count"] == 1
    header, (line_final,) = snapshot(db, oid, bid)
    final_fact = payment_facts(line_final, header, cutoff=today)
    assert (float(final_fact["paid"]), float(final_fact["effective_paid"]),
            float(final_fact["future_recorded"]), float(final_fact["outstanding"])) == (100.0, 100.0, 0.0, 0.0)
    assert payment_event_dates(projected_payment_events(final_fact), cutoff=today)["last_future_recorded_date"] is None


def test_reopened_routed_wage_and_line_edits_invalidate_accountant_approval_atomically(db, oid):
    from backend.payroll_operations import add_payout_batch_line, update_payout_batch_line
    from backend.payroll_payment_protection import has_required_accountant_approval
    from backend.payroll_payout_details import (
        finalize_payout_details, reopen_paid_status_for_correction, update_payout_batch_details,
    )
    from backend.payroll_workflow import apply_batch_workflow_action

    fin_actor = ACTORS[oid]
    acct_actor = ACTORS[oid] + 1
    extra_tables = (
        "payroll_tax_settings", "user_w2_tax_profiles", "user_roles", "roles",
        "user_employment_categories", "employment_categories", "payroll_worker_profiles",
        "payroll_accrual_ledger", "payout_batch_line_audit",
    )
    try:
        with writer(db) as cur:
            for col_sql in (
                "approved_hours DECIMAL(10,2) DEFAULT 0", "rate DECIMAL(10,2) DEFAULT 20",
                "adjustments DECIMAL(10,2) DEFAULT 0", "notes TEXT NULL",
                "document_status VARCHAR(64) NULL", "source_type VARCHAR(64) NULL",
                "source_shift_session_ids JSON NULL", "ot_hours DECIMAL(10,2) DEFAULT 0",
                "ot_rate DECIMAL(10,2) DEFAULT 0", "sick_hours_accrued DECIMAL(10,2) DEFAULT 0",
                "sick_hours_used DECIMAL(10,2) DEFAULT 0", "sick_pay_amount DECIMAL(10,2) DEFAULT 0",
                "health_credit_amount DECIMAL(10,2) DEFAULT 0", "bonus_tip_amount DECIMAL(10,2) DEFAULT 0",
                "reimbursement_amount DECIMAL(10,2) DEFAULT 0", "gross_wages DECIMAL(12,2) NULL",
                "tax_calc_status VARCHAR(32) NULL",
            ):
                col_name = col_sql.split()[0]
                cur.execute("SHOW COLUMNS FROM payout_batch_lines LIKE %s", (col_name,))
                if not cur.fetchone():
                    cur.execute(f"ALTER TABLE payout_batch_lines ADD COLUMN {col_sql}")
            cur.execute("ALTER TABLE payout_batch_lines MODIFY id INT NOT NULL AUTO_INCREMENT")
            for col_sql in ("total_approved_hours DECIMAL(10,2) DEFAULT 0", "worker_count INT DEFAULT 0"):
                col_name = col_sql.split()[0]
                cur.execute("SHOW COLUMNS FROM payout_batches LIKE %s", (col_name,))
                if not cur.fetchone():
                    cur.execute(f"ALTER TABLE payout_batches ADD COLUMN {col_sql}")
            cur.execute("CREATE TABLE IF NOT EXISTS payroll_tax_settings (organization_id INT PRIMARY KEY, enabled TINYINT DEFAULT 0) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS user_w2_tax_profiles (organization_id INT, user_id INT, PRIMARY KEY (organization_id, user_id)) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS roles (id INT PRIMARY KEY, code VARCHAR(80), name VARCHAR(80)) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS user_roles (user_id INT, role_id INT, PRIMARY KEY (user_id, role_id)) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS employment_categories (id INT PRIMARY KEY, code VARCHAR(80), name VARCHAR(100)) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS user_employment_categories (id INT PRIMARY KEY, user_id INT, employment_category_id INT, effective_from DATE, effective_to DATE) ENGINE=InnoDB")
            cur.execute("CREATE TABLE IF NOT EXISTS payroll_worker_profiles (organization_id INT, user_id INT, default_hourly_rate DECIMAL(10,2), active TINYINT, PRIMARY KEY (organization_id, user_id)) ENGINE=InnoDB")
            cur.execute("INSERT IGNORE INTO roles VALUES (99, 'ACCOUNTANT', 'Accountant')")
            cur.execute("INSERT IGNORE INTO users VALUES (%s, %s, %s, %s, 1)", (acct_actor, oid, f"acct-{oid}", f"Acct {oid}"))
            cur.execute("INSERT IGNORE INTO user_roles VALUES (%s, 99)", (acct_actor,))
            cur.execute("INSERT IGNORE INTO employment_categories VALUES (1, 'w2', 'W-2')")

            bid = seed_batch(cur, oid, category="w2", status="approved_for_payment", routed=1, approval_evidence=True)
            lid = seed_line(cur, oid, bid, 1, category="w2", amount="400.00")
            extra_uid = lid + 1
            for uid in (lid, extra_uid):
                cur.execute("INSERT IGNORE INTO users VALUES (%s, %s, %s, %s, 1)", (uid, oid, f"w2-{uid}", f"W2 {uid}"))
                cur.execute("INSERT IGNORE INTO user_employment_categories VALUES (%s, %s, 1, '2020-01-01', NULL)", (uid, uid))
                cur.execute("INSERT IGNORE INTO payroll_worker_profiles VALUES (%s, %s, 20.00, 1)", (oid, uid))

        # Original $400 paid, then reopened and approved by accountant at $400.
        assert _record(db, oid, bid, [item(lid, amount="400.00", balance="400.00", day=ORIGINAL_DAY)], "orig-400")["count"] == 1
        with closing(db()) as conn:
            reopen_paid_status_for_correction(conn, oid, bid, actor_id=fin_actor, reason="Correct hours")
            apply_batch_workflow_action(conn, oid, bid, "process_batch", actor_id=acct_actor)
        header, _ = snapshot(db, oid, bid)
        assert has_required_accountant_approval(header)

        # Actor ID=0 or None MUST be rejected on reopened routed wage/line edits.
        with closing(db()) as conn:
            for bad_actor in (None, 0):
                with pytest.raises(ValueError, match="authenticated user"):
                    update_payout_batch_line(conn, oid, bid, lid, {"approved_hours": 45, "rate": 20, "adjustments": 0}, actor_id=bad_actor)
                with pytest.raises(ValueError, match="authenticated user"):
                    add_payout_batch_line(conn, oid, bid, {"user_id": extra_uid, "worker_name": "Extra W2", "approved_hours": 25, "rate": 20, "adjustments": 0}, actor_id=bad_actor)

        # Finance edits line $400 -> $900: approval MUST be invalidated atomically with real actor_id!
        with closing(db()) as conn:
            updated = update_payout_batch_line(conn, oid, bid, lid, {"approved_hours": 45, "rate": 20, "adjustments": 0}, actor_id=fin_actor)
            assert float(updated["total_amount"]) == 900.0
        header, _ = snapshot(db, oid, bid)
        assert not has_required_accountant_approval(header)
        events = audit(header)
        assert all(ev.get("actor_id") not in (None, 0) for ev in events)
        assert events[-2]["event"] == "correction_wages_updated" and events[-2]["actor_id"] == fin_actor
        assert events[-1]["event"] == "accountant_approval_invalidated" and events[-1]["actor_id"] == fin_actor

        # Finalize and payment recording MUST reject until accountant re-approves.
        with closing(db()) as conn:
            with pytest.raises(ValueError, match="Accountant approval is required"):
                finalize_payout_details(conn, oid, bid, actor_id=fin_actor, official_pay_date=OFFICIAL_DAY, confirm_pay_date=True)
        with pytest.raises(PaymentConflict, match="finalized|approvals"):
            _record(db, oid, bid, [item(lid, amount="500.00", balance="500.00", day=SECOND_DAY)], "blocked-pay-1")

        # Accountant approves $900, then Finance adds a $500 worker line (total $1,400): MUST invalidate again!
        with closing(db()) as conn:
            apply_batch_workflow_action(conn, oid, bid, "process_batch", actor_id=acct_actor)
            added = add_payout_batch_line(
                conn, oid, bid,
                {"user_id": extra_uid, "worker_name": "Extra W2", "approved_hours": 25, "rate": 20, "adjustments": 0},
                actor_id=fin_actor,
            )
            added_lid = int(added["id"])
            assert float(added["total_amount"]) == 500.0
        header, _ = snapshot(db, oid, bid)
        assert not has_required_accountant_approval(header)
        events = audit(header)
        assert events[-2]["event"] == "correction_line_added" and events[-2]["actor_id"] == fin_actor
        assert events[-1]["event"] == "accountant_approval_invalidated" and events[-1]["actor_id"] == fin_actor
        with closing(db()) as conn:
            with pytest.raises(ValueError, match="Accountant approval is required"):
                finalize_payout_details(conn, oid, bid, actor_id=fin_actor, official_pay_date=OFFICIAL_DAY, confirm_pay_date=True)

        # Accountant approves $1,400, then Finance changes deductions: MUST invalidate again!
        with closing(db()) as conn:
            apply_batch_workflow_action(conn, oid, bid, "process_batch", actor_id=acct_actor)
            update_payout_batch_details(
                conn, oid, bid,
                {"lines": [{"line_id": lid, "employee_deductions": {"fit": 50}}]},
                actor_id=fin_actor,
            )
        header, _ = snapshot(db, oid, bid)
        assert not has_required_accountant_approval(header)
        with closing(db()) as conn:
            with pytest.raises(ValueError, match="Accountant approval is required"):
                finalize_payout_details(conn, oid, bid, actor_id=fin_actor, official_pay_date=OFFICIAL_DAY, confirm_pay_date=True)

        # Fresh accountant approval on the corrected amounts unblocks finalization and remaining payment recording ($450 + $500).
        with closing(db()) as conn:
            apply_batch_workflow_action(conn, oid, bid, "process_batch", actor_id=acct_actor)
            finalize_payout_details(conn, oid, bid, actor_id=fin_actor, official_pay_date=OFFICIAL_DAY, confirm_pay_date=True)
        assert _record(db, oid, bid, [
            item(lid, amount="450.00", balance="450.00", day=SECOND_DAY),
            item(added_lid, amount="500.00", balance="500.00", day=SECOND_DAY),
        ], "final-after-reapproval")["count"] == 2
        final_header, final_lines = snapshot(db, oid, bid)
        assert all(ev.get("actor_id") not in (None, 0) for ev in audit(final_header))
        assert sum(float(payment_facts(ln, final_header)["paid"]) for ln in final_lines) == 1350.0
    finally:
        with writer(db) as cur:
            for tbl in extra_tables:
                cur.execute(f"DROP TABLE IF EXISTS `{tbl}`")
