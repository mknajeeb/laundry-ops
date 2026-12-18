from datetime import date
from decimal import Decimal

import pytest

from backend import payroll_payment_facts as facts


pytestmark = pytest.mark.parametrize("oid", [1, 3], ids=["Washpro", "VeeWash"])


def _batch(oid, **overrides):
    return {"id": oid * 100, "organization_id": oid, "worker_category": "temp",
            "status": "hours_reviewed", "payout_details_finalized_at": "2026-12-16", **overrides}


def _line(batch, **overrides):
    return {"id": batch["id"] * 10, "batch_id": batch["id"], "organization_id": batch["organization_id"],
            "total_amount": 100, "line_status": "approved", "payment_status": "unpaid", **overrides}


def test_effective_cutoff_defaults_to_et_and_keeps_all_time_paid(oid, monkeypatch):
    monkeypatch.setattr(facts, "business_today", lambda: date(2026, 12, 17))
    batch = _batch(oid)
    line = _line(batch, payout_details_json={"settlement": {
        "payment_ledger_version": 1,
        "payment_history": [
            {"event_id": "first", "amount": 35, "payment_date": "2026-12-17"},
            {"event_id": "second", "amount": 65, "payment_date": "2026-12-18"},
        ],
    }})
    fact, = facts.attach_payment_summary(batch, [line])
    assert (fact["paid"], fact["effective_paid"], fact["future_recorded"]) == (100, 35, 65)
    assert fact["status"] == batch["payment_status"] == "paid"
    assert fact["effective_payment_status"] == batch["effective_payment_status"] == "recorded_future"
    assert not fact["eligible"]
    for view in (facts.public_settlement(fact), batch["payment_summary"]):
        assert (view["actual_paid"], view["effective_paid"], view["future_recorded"]) == (100, 35, 65)
        assert view["remaining_to_record"] == view["outstanding"] == 0
    next_day = facts.payment_facts(line, batch, cutoff="2026-12-18")
    assert next_day["effective_paid"] == 100
    assert next_day["effective_payment_status"] == "paid"


def test_legacy_event_identity_across_projections_and_unknown_dates(oid):
    batch = _batch(oid)
    line = _line(batch, payment_status="paid", payment_method="cash", payment_date="not-an-ET-date",
                 payout_details_json={"settlement": {"amount_paid": 100}})
    first = facts.payment_facts(line, batch, cutoff=date(2027, 1, 1))
    # PIN query exposes batch ID as id and the worker's primary key as line_id.
    pin_row = {**line, "id": batch["id"], "line_id": line["id"]}
    pin_row.pop("batch_id")
    pin_batch = {key: value for key, value in batch.items() if key != "organization_id"}
    second = facts.payment_facts(pin_row, pin_batch, cutoff=date(2027, 1, 1))
    assert first["events"] == second["events"]
    assert first["paid"] == first["unknown_date_recorded"] == 100
    assert first["effective_paid"] == first["future_recorded"] == 0
    assert first["effective_payment_status"] == "recorded_date_unknown"
    assert facts.projected_payment_events(first)[0]["payment_date"] is None


def test_signed_reversal_preserves_history_and_respects_effective_day(oid):
    batch = _batch(oid)
    history = [
        {"event_id": "original", "kind": "original", "amount": 100, "payment_date": "2026-12-14",
         "method": "check", "reference": "redacted in the projection"},
        {"event_id": "reversal", "kind": "reversal", "amount": -100, "payment_date": "2026-12-17",
         "reverses_event_id": "original", "reason": "internal accounting reason"},
    ]
    line = _line(batch, payout_details_json={"settlement": {
        "payment_ledger_version": 1, "payment_recorded": "unpaid", "payment_history": history,
    }})
    earlier = facts.payment_facts(line, batch, cutoff="2026-12-16")
    assert (earlier["paid"], earlier["effective_paid"], earlier["future_recorded"]) == (0, 100, -100)
    on_day = facts.payment_facts(line, batch, cutoff="2026-12-17")
    assert on_day["eligible"] and on_day["outstanding"] == 100
    assert on_day["paid"] == on_day["effective_paid"] == 0
    assert on_day["events"] == history
    projected = facts.projected_payment_events(on_day)
    assert [event["amount"] for event in projected] == [100, -100]
    assert projected[1]["reverses_event_id"] == projected[0]["event_id"]
    assert "reference" not in projected[0] and "reason" not in projected[1]
    assert facts.latest_payment_day(projected) is None


def test_legacy_ledger_gap_is_preserved_without_inventing_a_date(oid):
    batch = _batch(oid)
    stored = {"kind": "original", "amount": 35.25, "payment_date": "2026-12-14"}
    line = _line(batch, payment_status="paid", payment_date="2026-12-14", payout_details_json={"settlement": {
        "amount_paid": "55.25", "preserve_amount_paid": True, "payment_history": [stored],
    }})
    fact = facts.payment_facts(line, batch, cutoff="2026-12-17")
    assert (fact["paid"], fact["effective_paid"], fact["unknown_date_recorded"]) == (
        Decimal("55.25"), Decimal("35.25"), Decimal("20.00"),
    )
    assert fact["ledger_history"][0] == stored
    assert fact["ledger_history"][1]["payment_date"] is None
