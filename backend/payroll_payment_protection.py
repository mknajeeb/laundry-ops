"""Persisted approval evidence and lock ordering for payroll lifecycle mutations."""

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps

from backend.payroll_worker_categories import batch_send_to_accountant_enabled

ACCOUNTANT_APPROVED = "accountant_approved"
ACCOUNTANT_APPROVAL_INVALIDATED = "accountant_approval_invalidated"
_APPROVAL_RESET_EVENTS = {
    ACCOUNTANT_APPROVAL_INVALIDATED,
    "correction_wages_updated",
    "correction_line_added",
    "correction_line_deleted",
    "payment_reversed_for_correction",
    "payroll_reopened_for_correction",
    "payout_details_unfinalized",
}
_PAYMENT_AUDIT_EVENTS = {
    "external_payments_recorded", "payment_reversed_for_correction", "payroll_reopened_for_correction",
}


def stored_dict(value):
    if isinstance(value, dict):
        return value
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def batch_audit_events(batch):
    events = stored_dict(batch.get("payout_details_audit_json")).get("events")
    return [event for event in events if isinstance(event, dict)] if isinstance(events, list) else []


def audit_json_with_events(batch, events):
    return json.dumps({**stored_dict(batch.get("payout_details_audit_json")), "events": events})


def _actor(value):
    return (
        isinstance(value, int) and not isinstance(value, bool) and value > 0
    ) or (isinstance(value, str) and value.isdecimal() and int(value) > 0)


def require_authenticated_actor(actor_id) -> int:
    """Reject missing or zero actor IDs on audited payroll mutations."""
    if not _actor(actor_id):
        raise ValueError("An authenticated user is required.")
    return int(actor_id)


def _timestamp(value):
    if isinstance(value, datetime):
        return True
    try:
        datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return "T" in value or " " in value


def has_required_accountant_approval(batch):
    """Return persisted accountant-approval evidence for audit and accountant UI.

    Approval is optional for finalization and payment recording. Unrouted
    batches need none. Routed batches report evidence for the current review.

    The historical payment confirmation was accountant-only and recorded a
    dedicated timestamp and actor. A workflow status, generic approved_by,
    sent timestamp, or finance finalization is not accountant approval.
    """
    if not batch_send_to_accountant_enabled(batch):
        return True
    for event in reversed(batch_audit_events(batch)):
        name = event.get("event")
        if name in _APPROVAL_RESET_EVENTS:
            return False
        if name == ACCOUNTANT_APPROVED and _actor(event.get("actor_id")) and _timestamp(event.get("at")):
            return True
    # A legacy reopened row cannot fall back to the original confirmation.
    if batch.get("correction_reopened_at"):
        return False
    return _actor(batch.get("accountant_payment_confirmed_by")) and _timestamp(
        batch.get("accountant_payment_confirmed_at")
    )


def positive_money(value):
    try:
        amount = Decimal(str(value))
        return amount.is_finite() and amount > 0
    except (TypeError, InvalidOperation, ValueError):
        return False


def line_has_payment_history(line):
    """Conservative deletion guard; even excluded/void rows can hold real history."""
    settlement = stored_dict(stored_dict(line.get("payout_details_json")).get("settlement"))
    if any(str(value or "").strip().lower() in {"paid", "partially_paid", "partial"} for value in (
        line.get("payment_status"), settlement.get("payment_recorded"),
    )):
        return True
    if positive_money(settlement.get("cumulative_amount_paid")):
        return True
    if settlement.get("preserve_amount_paid") and positive_money(settlement.get("amount_paid")):
        return True
    history = settlement.get("payment_history")
    return isinstance(history, list) and bool(history)


def batch_has_payment_history(batch):
    """Historical markers protect records, but never manufacture individual paid facts."""
    return bool(
        batch.get("paid_at")
        or batch.get("correction_reopened_at")
        or str(batch.get("status") or "").lower() in {"paid", "closed"}
        or positive_money((batch.get("payment_summary") or {}).get("actual_paid"))
        or batch.get("accountant_payment_confirmed_at")
        or any(
            event.get("event") in _PAYMENT_AUDIT_EVENTS or (
                event.get("event") == "payment_recorded_set" and event.get("new_value") == "paid"
            )
            for event in batch_audit_events(batch)
        )
        or any(line_has_payment_history(line) for line in batch.get("lines") or [])
    )


class PayrollLifecycleConflict(ValueError):
    status = 409


def require_no_payment_history(batch, message="Recorded payroll payments require the audited correction workflow."):
    if batch_has_payment_history(batch):
        raise PayrollLifecycleConflict(message)


def lock_payout_batch(conn, organization_id, batch_id):
    """Lock header then current line rows, in the same order as payment recording."""
    if getattr(conn, "in_transaction", None) is False:
        conn.start_transaction()
    cursor = conn.cursor(dictionary=True)
    try:
        key = (int(organization_id), int(batch_id))
        cursor.execute(
            "SELECT * FROM payout_batches WHERE organization_id=%s AND id=%s FOR UPDATE",
            key,
        )
        row = cursor.fetchone()
        if not row:
            return None
        cursor.execute(
            "SELECT * FROM payout_batch_lines WHERE organization_id=%s AND batch_id=%s ORDER BY id FOR UPDATE",
            key,
        )
        return {**row, "lines": cursor.fetchall() or []}
    finally:
        cursor.close()


def rollback_on_failure(fn):
    @wraps(fn)
    def wrapped(conn, *args, **kwargs):
        try:
            return fn(conn, *args, **kwargs)
        except Exception:
            conn.rollback()
            raise

    return wrapped
