"""Line-level settlement facts shared by desktop and Mobile PIN payroll."""

from datetime import date, datetime
from decimal import Decimal

from backend.payroll_operations import _money
from backend.payroll_worker_categories import batch_send_to_accountant_enabled, line_payment_recorded

VOID_STATUSES = frozenset({"cancelled", "canceled", "void", "voided", "replaced", "deleted", "abandoned"})
REVIEWED = frozenset({"hours_reviewed", "sent_to_accountant", "accountant_reviewed", "approved_for_payment"})
ZERO = Decimal("0.00")

PAYMENT_STATUS_LABELS = {
    "paid": "Paid",
    "partially_paid": "Partially Paid",
    "unpaid": "Unpaid",
    "not_payable": "No Payment Due",
    "excluded": "Excluded",
}


def payment_event_day(value):
    """Payment DATE fields are ET business days, not recording timestamps."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 10:
        try:
            day = date.fromisoformat(value)
        except ValueError:
            return None
        if day.isoformat() == value:
            return day
    return None


def payment_workflow_ready(batch):
    status = batch.get("status")
    if not batch.get("payout_details_finalized_at"):
        return False
    if batch_send_to_accountant_enabled(batch):
        # A legacy accountant-queue row still awaiting processing is not approval.
        return status in {"accountant_reviewed", "approved_for_payment", "paid"}
    return status in REVIEWED or status == "paid"


def payment_facts(line, batch):
    from backend.payroll_payout_details import _parse_json_blob, parse_line_payout_details

    raw = _parse_json_blob(line.get("payout_details_json"))
    if not raw and isinstance(line.get("payout_details"), dict):
        raw = line["payout_details"]
    stored = raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}
    payment = raw.get("payment") if isinstance(raw.get("payment"), dict) else {}
    details = parse_line_payout_details({**line, "payout_details_json": raw},
                                       worker_category=batch.get("worker_category"))
    settlement = details["settlement"]
    gross = _money(line.get("gross_amount") if line.get("gross_amount") is not None else line.get("total_amount"))
    base = _money(line.get("total_amount") if line.get("total_amount") is not None else gross)
    if any(str(value or "").lower() in VOID_STATUSES for value in
           (batch.get("status"), line.get("line_status"), line.get("payment_status"))):
        return dict(status="excluded", gross=ZERO, deductions=ZERO, net=ZERO, paid=ZERO,
                    outstanding=ZERO, overpayment=ZERO, events=[], payment={}, eligible=False)

    payment = dict(payment)
    payment["date"] = payment.get("date") or line.get("payment_date")
    payment["method"] = payment.get("method") or line.get("payment_method")
    payment["reference"] = payment.get("reference") or line.get("payment_reference")
    history = [event for event in stored.get("payment_history") or []
               if isinstance(event, dict) and _money(event.get("amount")) > 0]
    # Header status alone is not evidence that any individual was paid.
    explicit = line_payment_recorded(line, details)
    finalized = bool(batch.get("payout_details_finalized_at"))
    if stored.get("correction_accounting"):
        paid = _money(stored.get("cumulative_amount_paid", sum(_money(e["amount"]) for e in history)))
        net = _money(stored.get("corrected_net", settlement.get("corrected_net", base)))
        deductions = _money(settlement.get("amount_withheld"))
    else:
        deductions = _money(settlement.get("amount_withheld"))
        net = max(ZERO, base - deductions)
        amount = stored.get("amount_paid")
        # A preserved historical partial must remain paid to the extent recorded.
        if stored.get("preserve_amount_paid") and amount is not None:
            paid = _money(amount)
            # The preserved ledger may include an adjustment to the original obligation.
            net = max(net, paid + _money(stored.get("outstanding_balance")))
        elif explicit == "paid":
            paid = _money(amount) if amount is not None else net
        else:
            # Settlement math populates amount_paid during preparation; it is not cash evidence.
            paid = ZERO
    if paid > 0 and not history:
        history = [{
            "amount": float(paid), "payment_date": payment["date"],
            "method": payment["method"], "reference": payment["reference"], "kind": "original",
        }]
    outstanding = max(ZERO, net - paid)
    status = ("partially_paid" if paid > 0 else "unpaid") if outstanding else (
        "paid" if paid > 0 else "not_payable"
    )
    return dict(status=status, gross=gross, deductions=deductions, net=net, paid=paid,
                outstanding=outstanding, overpayment=max(ZERO, paid - net), events=history,
                payment=payment, eligible=finalized and outstanding > 0 and payment_workflow_ready(batch))


def summarize_payment_facts(facts):
    active = [fact for fact in facts if fact["status"] != "excluded"]
    fields = {
        "gross_payroll": "gross", "total_deductions": "deductions", "net_payroll": "net",
        "actual_paid": "paid", "outstanding": "outstanding", "overpayment": "overpayment",
    }
    out = {key: float(sum((row[field] for row in active), ZERO)) for key, field in fields.items()}
    for key, status in (("fully_paid_workers", "paid"), ("partially_paid_workers", "partially_paid"),
                        ("unpaid_workers", "unpaid"), ("nonpayable_workers", "not_payable")):
        out[key] = sum(row["status"] == status for row in active)
    out["total_workers"] = len(active)
    out["eligible_workers"] = sum(row["eligible"] for row in active)
    return out


def attach_payment_summary(batch, lines):
    facts = [payment_facts(line, batch) for line in lines]
    summary = summarize_payment_facts(facts)
    batch["payment_summary"] = summary
    batch["payment_status"] = payment_status_from_summary(summary)
    return facts


def payment_status_from_summary(summary):
    if summary["actual_paid"]:
        return "partially_paid" if summary["outstanding"] else "paid"
    return "not_payable" if summary["total_workers"] and not summary["outstanding"] else "unpaid"


def public_settlement(fact):
    return {
        "payment_status": fact["status"], "total_deductions": float(fact["deductions"]),
        "net_payroll": float(fact["net"]),
        "actual_paid": float(fact["paid"]), "outstanding": float(fact["outstanding"]),
        "overpayment": float(fact["overpayment"]),
    }


def projected_payment_events(fact):
    """Expose payment facts without preparation data, references, or audit clocks."""
    if not fact["paid"]:
        return []
    events = [
        {"payment_date": payment_event_day(event.get("payment_date")),
         "amount": float(_money(event["amount"])), "payment_method": event.get("method")}
        for event in fact["events"]
    ]
    return sorted(events, key=lambda event: event["payment_date"] or date.min)


def latest_payment_day(events):
    return max((day for event in events if (day := event["payment_date"]) is not None), default=None)


def count_actual_payment_days(rows):
    """Count distinct ET dates on the supplied report rows (already date-filtered)."""
    return len({
        day
        for row in rows
        for value in row.get("individual_payment_dates") or []
        if (day := payment_event_day(value)) is not None
    })
