"""Atomic recording of externally completed payments; never moves money."""

import json
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from backend.business_time import business_today
from backend.payroll_payment_facts import attach_payment_summary, payment_workflow_ready
from backend.payroll_payout_details import PAYMENT_METHODS, _audit_append, _parse_json_blob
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


def _normalized_details(item, fact):
    prior = fact["payment"]
    method = _text(item.get("payment_method") or prior.get("method"), "Payment method", 64).lower()
    if method not in PAYMENT_METHODS:
        raise ValueError("Select a valid payment method for each worker.")
    raw_date = item.get("payment_date") or prior.get("date")
    try:
        effective = date.fromisoformat(str(raw_date))
        if effective.isoformat() != str(raw_date) or effective > business_today():
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Enter a completed payment date in YYYY-MM-DD (ET).") from None
    same_method = method == prior.get("method") and not fact["paid"]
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


def _check_balance(value, outstanding):
    try:
        if isinstance(value, bool) or Decimal(str(value)) != outstanding:
            raise PaymentConflict("An outstanding balance changed. Review the current payment amounts.")
    except InvalidOperation:
        raise ValueError("A valid expected outstanding amount is required.") from None


def record_batch_payments(conn, batch_id, organization_id, *, actor_user_id, payments):
    """Lock header then lines in a single transaction; retries on settled lines are no-ops.

    Both HTTP callers authorize their own session before entering here. There are no
    schema ensures or enrichment writes inside the lock. The line JSON ledger and
    compatibility date/status columns commit together with the batch completion stamp.
    """
    if not actor_user_id:
        raise ValueError("An authorized payment recorder is required.")
    if not isinstance(payments, list) or not payments or any(not isinstance(item, dict) for item in payments):
        raise ValueError("Provide at least one payment to record.")
    requested = {_line_id(item.get("line_id")): item for item in payments}
    if len(requested) != len(payments):
        raise ValueError("Include each worker only once.")
    oid, bid = int(organization_id), int(batch_id)
    if not conn.in_transaction:
        conn.start_transaction()
    try:
        with closing(conn.cursor(dictionary=True)) as cursor:
            cursor.execute("SELECT * FROM payout_batches WHERE organization_id=%s AND id=%s FOR UPDATE", (oid, bid))
            batch = cursor.fetchone()
            if not batch:
                raise PaymentNotFound("Batch not found.")
            if not payment_workflow_ready(batch):
                raise PaymentConflict("Payroll details must be finalized and required approvals completed.")
            cursor.execute(
                "SELECT * FROM payout_batch_lines WHERE organization_id=%s AND batch_id=%s ORDER BY id FOR UPDATE",
                (oid, bid),
            )
            lines = cursor.fetchall()
            facts = dict(zip((line["id"] for line in lines), attach_payment_summary(batch, lines)))
            if requested.keys() - facts.keys():
                raise PaymentNotFound("Worker line not found.")
            plan = {}
            for lid, item in requested.items():
                fact = facts[lid]
                if fact["status"] == "paid":
                    continue
                if not fact["eligible"]:
                    raise PaymentConflict("A selected worker no longer has a payable balance.")
                _check_balance(item.get("expected_outstanding"), fact["outstanding"])
                plan[lid] = _normalized_details(item, fact)

            for line in lines:
                lid = line["id"]
                if lid not in plan:
                    continue
                payment = plan[lid]
                fact = facts[lid]
                amount = fact["outstanding"]
                history = [*fact["events"], {
                    "kind": "correction" if fact["paid"] else "original",
                    "payment_date": payment["date"], "method": payment["method"],
                    "reference": payment["reference"], "check_number": payment["check_number"],
                    "amount": float(amount), "actor_user_id": int(actor_user_id),
                    "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
                }]
                raw = _parse_json_blob(line.get("payout_details_json"))
                settlement = dict(raw["settlement"]) if isinstance(raw.get("settlement"), dict) else {}
                settlement.update(payment_recorded="paid", amount_paid=float(fact["paid"] + amount),
                                  outstanding_balance=0.0, payment_history=history,
                                  amount_withheld=float(fact["deductions"]))
                if settlement.get("correction_accounting"):
                    settlement.update(corrected_net=float(fact["net"]), remaining_due=0.0,
                                      cumulative_amount_paid=float(fact["paid"] + amount), overpayment=0.0)
                raw["settlement"] = settlement
                # The document date of a previously paid portion remains its original date.
                # The new effective date lives on the additional ledger event.
                if not fact["paid"]:
                    prior = raw.get("payment") if isinstance(raw.get("payment"), dict) else {}
                    raw["payment"] = {**prior, **payment,
                                      "cash_amount": float(amount) if payment["method"] == "cash" else None}
                persisted = raw.get("payment") if isinstance(raw.get("payment"), dict) else fact["payment"]
                cursor.execute(
                    """UPDATE payout_batch_lines SET payout_details_json=%s, payment_status='paid',
                              payment_method=%s, payment_date=%s, payment_reference=%s,
                              updated_at=CURRENT_TIMESTAMP
                        WHERE organization_id=%s AND batch_id=%s AND id=%s""",
                    (json.dumps(json_safe(raw)), persisted.get("method"), persisted.get("date"),
                     persisted.get("reference") or None, oid, bid, lid),
                )
                line.update(payout_details_json=raw, payment_status="paid")

            if plan:
                attach_payment_summary(batch, lines)
                events = _audit_append(batch, "external_payments_recorded", int(actor_user_id),
                                       detail=f"{len(plan)} worker(s)", reason="payment_recorded")
                complete = batch["payment_status"] == "paid"
                cursor.execute(
                    """UPDATE payout_batches SET payout_details_audit_json=%s,
                              status=IF(%s, 'paid', status), paid_at=IF(%s, COALESCE(paid_at, UTC_TIMESTAMP()), paid_at),
                              correction_reopened_at=IF(%s, NULL, correction_reopened_at),
                              updated_at=CURRENT_TIMESTAMP WHERE organization_id=%s AND id=%s""",
                    (json.dumps({"events": events}), complete, complete, complete, oid, bid),
                )
        conn.commit()
        return {"count": len(plan), "batch_id": bid}
    except Exception:
        conn.rollback()
        raise
