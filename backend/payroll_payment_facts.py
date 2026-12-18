"""Line-level settlement facts shared by desktop and Mobile PIN payroll."""

from datetime import date, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from backend.business_time import business_today
from backend.payroll_operations import _money
from backend.payroll_worker_categories import line_payment_recorded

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
EFFECTIVE_PAYMENT_STATUS_LABELS = {
    **PAYMENT_STATUS_LABELS,
    "recorded_future": "Recorded for a Future Date",
    "recorded_date_unknown": "Recorded — Date Unknown",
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
    from backend.payroll_payment_protection import has_required_accountant_approval

    status = batch.get("status")
    return bool(batch.get("payout_details_finalized_at")
                and (status in REVIEWED or status == "paid")
                and has_required_accountant_approval(batch))


def _cutoff_day(cutoff):
    if cutoff is None:
        return business_today()
    day = payment_event_day(cutoff)
    if day is None:
        raise ValueError("Payment cutoff must be an ET calendar date.")
    return day


def _event_amount(event):
    value = _money(event.get("amount"))
    if not value.is_finite():
        return ZERO
    return -abs(value) if event.get("kind") == "reversal" else value


def _legacy_event_id(line, batch, position):
    # Existing unkeyed history is append-only. A position distinguishes two
    # identical old entries. The global batch/line primary keys are present
    # in both desktop and PIN projections, even when organization_id isn't.
    batch_id = line.get("batch_id") or batch.get("id")
    line_id = line.get("line_id") or line.get("id")
    return str(uuid5(NAMESPACE_URL, f"laundry-payroll:{batch_id}:{line_id}:{position}"))


def _ledger_events(stored, line, batch):
    return [
        {**event, "event_id": event.get("event_id") or _legacy_event_id(line, batch, position)}
        for position, event in enumerate(stored)
        if isinstance(event, dict) and _event_amount(event)
    ]


def active_payment_events(events):
    """Original/correction payments still on the books, in recording order."""
    reversed_ids = {event.get("reverses_event_id") for event in events if event.get("kind") == "reversal"}
    return [
        event for event in events
        if _event_amount(event) > 0 and event.get("kind") != "legacy_adjustment"
        and event["event_id"] not in reversed_ids
    ]


def _status(net, paid):
    if paid > 0:
        return "partially_paid" if paid < net else "paid"
    return "unpaid" if net > 0 else "not_payable"


def _effective_status(net, paid, future, unknown):
    status = _status(net, paid)
    if status in {"unpaid", "partially_paid"}:
        if future > 0:
            return "recorded_future"
        if unknown > 0:
            return "recorded_date_unknown"
    return status


def payment_facts(line, batch, cutoff=None):
    """Keep the all-time balance separate from signed movement through an ET day."""
    from backend.payroll_payout_details import _parse_json_blob, parse_line_payout_details

    cutoff = _cutoff_day(cutoff)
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
        return dict(status="excluded", effective_payment_status="excluded", gross=ZERO, deductions=ZERO,
                    net=ZERO, paid=ZERO, outstanding=ZERO, remaining_to_record=ZERO, overpayment=ZERO,
                    effective_paid=ZERO, future_recorded=ZERO, unknown_date_recorded=ZERO,
                    events=[], ledger_history=[], payment={}, eligible=False)

    payment = dict(payment)
    payment["date"] = payment.get("date") or line.get("payment_date")
    payment["method"] = payment.get("method") or line.get("payment_method")
    payment["reference"] = payment.get("reference") or line.get("payment_reference")
    saved_history = stored.get("payment_history")
    ledger_history = list(saved_history) if isinstance(saved_history, list) else []
    events = _ledger_events(ledger_history, line, batch)
    history_total = sum((_event_amount(event) for event in events), ZERO)
    ledger_managed = stored.get("payment_ledger_version") == 1 or any(
        event.get("kind") == "reversal" for event in events
    )
    # Header status alone is not evidence that any individual was paid.
    explicit = line_payment_recorded(line, details)
    finalized = bool(batch.get("payout_details_finalized_at"))
    legacy_net_floor = ZERO
    if stored.get("correction_accounting"):
        cumulative = stored.get("cumulative_amount_paid")
        paid = _money(cumulative) if cumulative is not None else history_total
        net = _money(stored.get("corrected_net", settlement.get("corrected_net", base)))
        deductions = _money(settlement.get("amount_withheld"))
    else:
        deductions = _money(settlement.get("amount_withheld"))
        net = max(ZERO, base - deductions)
        amount = stored.get("amount_paid")
        # A preserved historical partial must remain paid to the extent recorded.
        if ledger_managed:
            paid = history_total
            # A historical preserve_amount_paid row may have had a justified
            # net above base; snapshot it on the first write without letting
            # future overpayments silently raise the obligation.
            legacy_net_floor = _money(stored.get("payment_ledger_net_floor"))
            net = max(net, legacy_net_floor)
        elif stored.get("preserve_amount_paid") and amount is not None:
            paid = _money(amount)
            # The preserved ledger may include an adjustment to the original obligation.
            preserved_net = paid + _money(stored.get("outstanding_balance"))
            if preserved_net > net:
                legacy_net_floor = net = preserved_net
        elif explicit == "paid":
            paid = _money(amount) if amount is not None else history_total if events else net
        else:
            # Settlement math populates amount_paid during preparation; it is not cash evidence.
            paid = history_total
    if ledger_managed:
        paid = history_total
    # Preserve both the old recorded amount and the raw events when historical
    # summaries and event lists don't match. Only a sole legacy payment can
    # inherit the line's individual payment date; never invent a date for a gap.
    if (gap := paid - history_total) and not ledger_managed:
        legacy = {
            "event_id": _legacy_event_id(line, batch, len(ledger_history)),
            "amount": float(gap), "payment_date": payment_event_day(payment["date"]) if not events else None,
            "method": payment["method"] if not events else None,
            "reference": payment["reference"] if not events else None,
            "kind": "original" if not events and gap > 0 else "legacy_adjustment",
        }
        if not events and payment.get("check_number"):
            legacy["check_number"] = payment["check_number"]
        events.append(legacy)
        ledger_history.append(legacy)
    effective_paid = future = unknown = ZERO
    for event in events:
        day = payment_event_day(event.get("payment_date"))
        amount = _event_amount(event)
        if day is None:
            unknown += amount
        elif day <= cutoff:
            effective_paid += amount
        else:
            future += amount
    outstanding = max(ZERO, net - paid)
    return dict(status=_status(net, paid), effective_payment_status=_effective_status(net, effective_paid, future, unknown),
                gross=gross, deductions=deductions, net=net, paid=paid,
                outstanding=outstanding, remaining_to_record=outstanding, overpayment=max(ZERO, paid - net),
                effective_paid=effective_paid, future_recorded=future, unknown_date_recorded=unknown,
                events=events, ledger_history=ledger_history, legacy_net_floor=legacy_net_floor,
                payment=payment, eligible=finalized and outstanding > 0 and payment_workflow_ready(batch))


def summarize_payment_facts(facts):
    active = [fact for fact in facts if fact["status"] != "excluded"]
    fields = {
        "gross_payroll": "gross", "total_deductions": "deductions", "net_payroll": "net",
        "actual_paid": "paid", "outstanding": "outstanding", "overpayment": "overpayment",
        "remaining_to_record": "outstanding", "effective_paid": "effective_paid",
        "future_recorded": "future_recorded", "unknown_date_recorded": "unknown_date_recorded",
    }
    out = {key: float(sum((row[field] for row in active), ZERO)) for key, field in fields.items()}
    for key, status in (("fully_paid_workers", "paid"), ("partially_paid_workers", "partially_paid"),
                        ("unpaid_workers", "unpaid"), ("nonpayable_workers", "not_payable")):
        out[key] = sum(row["status"] == status for row in active)
    out["total_workers"] = len(active)
    out["eligible_workers"] = sum(row["eligible"] for row in active)
    out["has_payment_history"] = any(row["events"] for row in facts)
    effective_statuses = {row["effective_payment_status"] for row in active}
    out["effective_payment_status"] = (
        "recorded_future" if "recorded_future" in effective_statuses else
        "recorded_date_unknown" if "recorded_date_unknown" in effective_statuses else
        "partially_paid" if out["effective_paid"] > 0 and effective_statuses & {"unpaid", "partially_paid"} else
        "paid" if out["effective_paid"] > 0 else
        "not_payable" if active and effective_statuses == {"not_payable"} else "unpaid"
    )
    return out


def attach_payment_summary(batch, lines, cutoff=None):
    day = _cutoff_day(cutoff)
    facts = [payment_facts(line, batch, day) for line in lines]
    summary = summarize_payment_facts(facts)
    batch["payment_summary"] = summary
    batch["payment_status"] = payment_status_from_summary(summary)
    batch["effective_payment_status"] = summary["effective_payment_status"]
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
        "remaining_to_record": float(fact["outstanding"]),
        "effective_paid": float(fact["effective_paid"]), "future_recorded": float(fact["future_recorded"]),
        "unknown_date_recorded": float(fact["unknown_date_recorded"]),
        "effective_payment_status": fact["effective_payment_status"],
        "overpayment": float(fact["overpayment"]),
    }


def projected_payment_events(fact):
    """Expose payment facts without preparation data, references, or audit clocks."""
    events = [
        {"payment_date": payment_event_day(event.get("payment_date")),
         "amount": float(_event_amount(event)), "payment_method": event.get("method"),
         "event_id": event["event_id"], "kind": event.get("kind") or "original",
         **({"reverses_event_id": event["reverses_event_id"]} if event.get("reverses_event_id") else {})}
        for event in fact["events"] if event.get("kind") != "legacy_adjustment"
    ]
    return sorted(events, key=lambda event: event["payment_date"] or date.min)


def active_projected_events(events):
    """Return unreversed positive payment events from projected/ledger events."""
    events = tuple(events)
    reversed_ids = {
        event.get("reverses_event_id")
        for event in events
        if event.get("kind") == "reversal" and event.get("reverses_event_id")
    }
    return [
        event for event in events
        if event.get("kind") != "reversal"
        and event.get("amount", 0) > 0
        and event.get("event_id") not in reversed_ids
    ]


def uncancelled_events(events):
    """Drop original+reversal pairs that both occur inside the same event bucket."""
    events = tuple(events)
    present_ids = {event.get("event_id") for event in events if event.get("event_id")}
    cancelled_orig = {
        event.get("reverses_event_id")
        for event in events
        if event.get("kind") == "reversal" and event.get("reverses_event_id") in present_ids
    }
    return [
        event for event in events
        if not (
            event.get("event_id") in cancelled_orig
            or (event.get("kind") == "reversal" and event.get("reverses_event_id") in cancelled_orig)
        )
    ]


def latest_payment_day(events):
    return max(
        (event["payment_date"] for event in active_projected_events(events)
         if event["payment_date"] is not None),
        default=None,
    )


def payment_event_dates(events, cutoff=None):
    """Keep the effective date display distinct from the latest date recorded."""
    events = tuple(events)
    cutoff = _cutoff_day(cutoff)
    effective = [event for event in events if event["payment_date"] and event["payment_date"] <= cutoff]
    active_future = [
        event for event in active_projected_events(events)
        if event["payment_date"] and event["payment_date"] > cutoff
    ]
    return {
        "last_payment_date": latest_payment_day(effective),
        "last_recorded_payment_date": latest_payment_day(events),
        "last_future_recorded_date": max(
            (event["payment_date"] for event in active_future),
            default=None,
        ),
    }


def count_actual_payment_days(rows):
    """Count distinct ET dates on the supplied report rows (already date-filtered)."""
    return len({
        day
        for row in rows
        for value in row.get("individual_payment_dates") or []
        if (day := payment_event_day(value)) is not None
    })
