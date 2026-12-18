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
