"""Atomic recording of externally completed payments; never moves money."""

import json
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from uuid import uuid4

from backend.business_time import business_today
from backend.payroll_payment_facts import (
    ZERO, active_payment_events, attach_payment_summary, payment_event_day,
    payment_facts, payment_workflow_ready,
)
from backend.payroll_payment_protection import lock_payout_batch
from backend.payroll_payout_details import PAYMENT_METHODS, _audit_append, _parse_json_blob
from backend.payroll_worker_categories import batch_send_to_accountant_enabled
from backend.ta_helpers import json_safe


class PaymentConflict(ValueError):
    status = 409


class PaymentNotFound(ValueError):
    status = 404


def _text(value, label, limit):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise ValueError(f"{label} must be text no longer than {limit} characters.")
    return value.strip()


def _required_text(value, label, limit):
    text = _text(value, label, limit)
    if not text:
        raise ValueError(f"{label} is required.")
    return text


def _normalized_details(item, fact):
    prior = fact["payment"]
    method = _text(item.get("payment_method") or prior.get("method"), "Payment method", 64).lower()
    if method not in PAYMENT_METHODS:
        raise ValueError("Select a valid payment method for each worker.")
    raw_date = item.get("payment_date") or prior.get("date")
    effective = payment_event_day(raw_date)
    if effective is None or effective > business_today():
        raise ValueError("Enter a completed payment date in YYYY-MM-DD (ET).")
    same_method = method == prior.get("method") and not fact["events"]
    check = _text(item.get("check_number", prior.get("check_number") if same_method else None), "Check number", 64)
    if method == "check" and not check:
        raise ValueError("Check number is required for check payments.")
    reference = _text(item.get("reference", prior.get("reference") if same_method else None), "Reference", 255)
    return dict(method=method, date=effective.isoformat(), check_number=check if method == "check" else "",
                reference=reference)


def _line_id(value):
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("Each payment must specify a valid line_id.")
    return value


def _amount(value, label, *, allow_zero=False):
    try:
        if not isinstance(value, (str, int, float, Decimal)) or isinstance(value, bool):
            raise InvalidOperation
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or (not amount and not allow_zero):
            raise InvalidOperation
        cents = amount.quantize(Decimal("0.01"))
        if cents != amount:
            raise InvalidOperation
        return cents if cents else ZERO
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} must be a {'non-negative' if allow_zero else 'positive'} amount in cents.") from None


def _fingerprint(action, actor, payload):
    serialized = json.dumps([action, int(actor), payload], sort_keys=True, separators=(",", ":"), default=str)
    return sha256(serialized.encode()).hexdigest()


def _replayed_result(batch, request_id, fingerprint):
    if request_id is None:
        return None
    audit = _parse_json_blob(batch.get("payout_details_audit_json"))
    for event in audit.get("events") or []:
        if not isinstance(event, dict) or event.get("request_id") != request_id:
            continue
        if event.get("request_fingerprint") != fingerprint:
            raise PaymentConflict("This request_id was already used for a different payment operation.")
        return event["request_result"]
    return None


def _locked_batch(conn, oid, bid):
    batch = lock_payout_batch(conn, oid, bid)
    if not batch:
        raise PaymentNotFound("Batch not found.")
    return batch


def _updated_audit(batch, name, actor, request_id, fingerprint, result, **kwargs):
    source = _parse_json_blob(batch.get("payout_details_audit_json"))
    # _audit_append appends in-place for a parsed dictionary. Use a copy so
    # the locked snapshot remains unchanged until the audit UPDATE succeeds.
    audit = {**source, "events": list(source["events"]) if isinstance(source.get("events"), list) else []}
    events = _audit_append({**batch, "payout_details_audit_json": audit}, name, actor, **kwargs)
    if request_id is not None:
        events[-1].update(request_id=request_id, request_fingerprint=fingerprint, request_result=result)
    return json.dumps(json_safe({**audit, "events": events}))


def _write_line(cursor, oid, bid, line, fact, history, paid, *, compatibility_payment=None):
    raw = _parse_json_blob(line.get("payout_details_json")).copy()
    settlement = dict(raw["settlement"]) if isinstance(raw.get("settlement"), dict) else {}
    outstanding = max(ZERO, fact["net"] - paid)
    # Keep the existing binary signal for W1 paystub membership (any remaining
    # recorded pay). Shared facts expose Partially Paid and effective status.
    status = "paid" if paid > 0 else "unpaid"
    settlement.update(payment_recorded=status, amount_paid=float(paid), outstanding_balance=float(outstanding),
                      payment_ledger_version=1, preserve_amount_paid=True, payment_history=history,
                      amount_withheld=float(fact["deductions"]))
    if fact["legacy_net_floor"]:
        settlement["payment_ledger_net_floor"] = float(fact["legacy_net_floor"])
    if settlement.get("correction_accounting"):
        settlement.update(corrected_net=float(fact["net"]), remaining_due=float(outstanding),
                          cumulative_amount_paid=float(paid), overpayment=float(max(ZERO, paid - fact["net"])))
    raw["settlement"] = settlement
    if compatibility_payment is not None:
        prior = raw.get("payment") if isinstance(raw.get("payment"), dict) else {}
        raw["payment"] = {**prior, **compatibility_payment}
        persisted = raw["payment"]
    else:
        persisted = fact["payment"]
    cursor.execute(
        """UPDATE payout_batch_lines SET payout_details_json=%s, payment_status=%s,
                  payment_method=%s, payment_date=%s, payment_reference=%s,
                  updated_at=CURRENT_TIMESTAMP
            WHERE organization_id=%s AND batch_id=%s AND id=%s""",
        (json.dumps(json_safe(raw)), status, persisted.get("method"),
         payment_event_day(persisted.get("date")), persisted.get("reference") or None, oid, bid, line["id"]),
    )
    line.update(payout_details_json=raw, payment_status=status, payment_method=persisted.get("method"),
                payment_date=payment_event_day(persisted.get("date")), payment_reference=persisted.get("reference"))


def _compatibility_payment(event):
    day = payment_event_day(event.get("payment_date"))
    return dict(method=event.get("method"), date=day.isoformat() if day else None,
                reference=event.get("reference"), check_number=event.get("check_number"),
                cash_amount=event.get("amount") if event.get("method") == "cash" else None)


def record_batch_payments(conn, batch_id, organization_id, *, actor_user_id, payments, request_id=None, bulk=False):
    """Record external payments under a tenant/batch header and line lock.

    An omitted amount means the full reviewed balance; bulk may only record
    full balances. Partial amounts require a client operation ID. A keyed
    replay returns the original response, even after the balance changes.
    """
    if not actor_user_id:
        raise ValueError("An authorized payment recorder is required.")
    if not isinstance(payments, list) or not payments or any(not isinstance(item, dict) for item in payments):
        raise ValueError("Provide at least one payment to record.")
    if not isinstance(bulk, bool):
        raise ValueError("Bulk must be true or false.")
    request_id = _required_text(request_id, "request_id", 128) if request_id is not None else None
    requested = {_line_id(item.get("line_id")): dict(item) for item in payments}
    if len(requested) != len(payments):
        raise ValueError("Include each worker only once.")
    for item in requested.values():
        if "amount" in item:
            if bulk:
                raise ValueError("Bulk payments must record each worker's full remaining balance; omit amount.")
            if request_id is None:
                raise ValueError("request_id is required when you specify a payment amount.")
            if len(requested) != 1:
                raise ValueError("A partial payment may only be recorded for one worker.")
            item["amount"] = _amount(item["amount"], "Payment amount")
        # Normalize reviewed balances before hashing so JSON strings and JSON
        # numbers representing the same cents may retry the same operation.
        item["expected_outstanding"] = _amount(item.get("expected_outstanding"), "Expected outstanding balance",
                                               allow_zero=True)
    fingerprint = _fingerprint("record", actor_user_id, [bulk, [requested[lid] for lid in sorted(requested)]])
    oid, bid = int(organization_id), int(batch_id)
    if not conn.in_transaction:
        conn.start_transaction()
    try:
        batch = _locked_batch(conn, oid, bid)
        if (replayed := _replayed_result(batch, request_id, fingerprint)) is not None:
            conn.commit()
            return replayed
        if not payment_workflow_ready(batch):
            raise PaymentConflict("Payroll details must be finalized and required approvals completed.")
        lines = batch["lines"]
        facts = dict(zip((line["id"] for line in lines), attach_payment_summary(batch, lines)))
        if requested.keys() - facts.keys():
            raise PaymentNotFound("Worker line not found.")
        plan = {}
        for lid, item in requested.items():
            fact = facts[lid]
            if fact["status"] == "paid" and "amount" not in item:
                continue
            if not fact["eligible"]:
                raise PaymentConflict("A selected worker no longer has a payable balance.")
            if item["expected_outstanding"] != fact["outstanding"]:
                raise PaymentConflict("An outstanding balance changed. Review the current payment amounts.")
            if request_id is None and any(event.get("kind") == "reversal" for event in fact["events"]):
                raise PaymentConflict("A new request_id is required to record a payment after a reversal.")
            amount = item.get("amount", fact["outstanding"])
            if amount > fact["outstanding"]:
                raise PaymentConflict("Payment amount exceeds the remaining balance.")
            plan[lid] = (_normalized_details(item, fact), amount)

        result = {"count": len(plan), "batch_id": bid}
        with closing(conn.cursor(dictionary=True)) as cursor:
            for line in lines:
                lid = line["id"]
                if lid not in plan:
                    continue
                payment, amount = plan[lid]
                fact = facts[lid]
                event = {
                    "kind": "correction" if fact["events"] else "original",
                    "payment_date": payment["date"], "method": payment["method"],
                    "reference": payment["reference"], "check_number": payment["check_number"],
                    "amount": float(amount), "actor_user_id": int(actor_user_id),
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                if request_id is not None:
                    event.update(event_id=str(uuid4()), request_id=request_id)
                _write_line(cursor, oid, bid, line, fact, [*fact["ledger_history"], event], fact["paid"] + amount,
                            compatibility_payment=_compatibility_payment(event)
                            if not active_payment_events(fact["events"]) else None)

            if plan or request_id is not None:
                if plan:
                    attach_payment_summary(batch, lines)
                complete = bool(plan and batch["payment_status"] == "paid")
                audit = _updated_audit(
                    batch, "external_payments_recorded" if plan else "external_payments_recording_noop",
                    actor_user_id, request_id, fingerprint, result,
                    detail=f"{len(plan)} worker(s)", reason="payment_recorded",
                )
                cursor.execute(
                    """UPDATE payout_batches SET payout_details_audit_json=%s,
                              status=IF(%s, 'paid', status), paid_at=IF(%s, COALESCE(paid_at, UTC_TIMESTAMP()), paid_at),
                              correction_reopened_at=IF(%s, NULL, correction_reopened_at),
                              updated_at=CURRENT_TIMESTAMP WHERE organization_id=%s AND id=%s""",
                    (audit, complete, complete, complete, oid, bid),
                )
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise


def reverse_batch_payment(conn, batch_id, organization_id, *, actor_user_id, line_id,
                          event_id, reason, request_id, effective_date):
    """Append a full bookkeeping reversal of one original payment; no money moves."""
    if not actor_user_id:
        raise ValueError("An authorized payment recorder is required.")
    lid = _line_id(line_id)
    event_id = _required_text(event_id, "Payment event ID", 128)
    reason = _required_text(reason, "Reversal reason", 1000)
    request_id = _required_text(request_id, "request_id", 128)
    day = payment_event_day(effective_date)
    if day is None:
        raise ValueError("Enter a reversal effective date in YYYY-MM-DD (ET).")
    fingerprint = _fingerprint("reverse", actor_user_id, [lid, event_id, reason, day])
    oid, bid = int(organization_id), int(batch_id)
    if not conn.in_transaction:
        conn.start_transaction()
    try:
        batch = _locked_batch(conn, oid, bid)
        if (replayed := _replayed_result(batch, request_id, fingerprint)) is not None:
            conn.commit()
            return replayed
        lines = batch["lines"]
        line = next((line for line in lines if line["id"] == lid), None)
        if line is None:
            raise PaymentNotFound("Worker line not found.")
        fact = payment_facts(line, batch)
        if fact["status"] == "excluded":
            raise PaymentConflict("An excluded worker or batch cannot be corrected here.")
        target = next((event for event in fact["events"] if event["event_id"] == event_id), None)
        if target is None:
            raise PaymentNotFound("Payment event not found.")
        active = active_payment_events(fact["events"])
        if target not in active:
            raise PaymentConflict("This event is not an unreversed payment.")
        original_day = payment_event_day(target.get("payment_date"))
        if original_day is not None and day < original_day:
            raise ValueError("The reversal effective date cannot be before the payment date (ET).")
        today = business_today()
        max_day = max(today, original_day) if original_day is not None else today
        if day > max_day:
            raise ValueError(
                "The reversal effective date cannot be after the future-dated payment date (ET)."
                if original_day is not None and original_day > today
                else "The reversal effective date cannot be after today (ET)."
            )
        amount = _amount(target.get("amount"), "Recorded payment amount")
        if amount > fact["paid"]:
            raise PaymentConflict("Historical payment balances must be reconciled before reversing this event.")
        reversal = {
            "kind": "reversal", "event_id": str(uuid4()), "reverses_event_id": event_id,
            "amount": float(-amount), "payment_date": day.isoformat(), "method": target.get("method"),
            "reason": reason, "request_id": request_id, "actor_user_id": int(actor_user_id),
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        result = {"count": 1, "batch_id": bid, "line_id": lid, "event_id": reversal["event_id"]}
        with closing(conn.cursor(dictionary=True)) as cursor:
            next_compatibility = _compatibility_payment(active[1]) if active[0] == target and len(active) > 1 else None
            _write_line(cursor, oid, bid, line, fact, [*fact["ledger_history"], reversal],
                        fact["paid"] - amount, compatibility_payment=next_compatibility)
            attach_payment_summary(batch, lines)
            status = batch["status"]
            if batch["payment_summary"]["outstanding"]:
                if batch_send_to_accountant_enabled(batch):
                    status = "sent_to_accountant"
                elif status in {"paid", "closed"}:
                    status = "approved_for_payment"
            audit = _updated_audit(
                batch, "payment_reversed_for_correction", actor_user_id, request_id, fingerprint, result,
                detail=f"Worker line {lid}, bookkeeping only", reason=reason,
                old_value={"event_id": event_id, "amount": float(amount)},
                new_value={"event_id": reversal["event_id"], "amount": reversal["amount"], "effective_date": day.isoformat()},
            )
            # paid_at remains the historical first completion stamp. Don't
            # unfinalize payroll, reopen wages, or change the official Pay Date.
            cursor.execute(
                """UPDATE payout_batches SET payout_details_audit_json=%s, status=%s, updated_at=CURRENT_TIMESTAMP
                    WHERE organization_id=%s AND id=%s""",
                (audit, status, oid, bid),
            )
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
