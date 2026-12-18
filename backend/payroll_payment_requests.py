"""Shared validation for desktop and PIN payment confirmation requests."""

PAYMENT_FIELDS = frozenset({
    "line_id", "payment_method", "payment_date", "check_number", "reference",
    "expected_outstanding", "amount",
})


def parse_payment_confirmation(body, *, bulk=None):
    """Return one normalized call contract without trusting a client balance."""
    if not isinstance(body, dict):
        raise ValueError("Provide a payment confirmation.")
    payments = body.get("payments")
    if not isinstance(payments, list) or not payments:
        raise ValueError("Provide at least one payment.")
    if any(not isinstance(item, dict) or item.keys() - PAYMENT_FIELDS for item in payments):
        raise ValueError("Invalid payment fields.")
    mode = body.get("mode")
    if mode is not None and mode not in ("individual", "bulk"):
        raise ValueError("Select an individual or batch payment confirmation.")
    if bulk is None:
        bulk = mode == "bulk" or (mode is None and len(payments) > 1)
    if mode is not None and (mode == "bulk") != bulk:
        raise ValueError("Payment confirmation does not match the requested action.")
    if not bulk and len(payments) != 1:
        raise ValueError("Confirm one payment for the selected worker.")
    request_id = body.get("request_id")
    if request_id is not None and (
        not isinstance(request_id, str)
        or not 1 <= len(request_id) <= 128
        or not request_id.isascii()
        or not all(c.isalnum() or c in "-_" for c in request_id)
    ):
        raise ValueError("Invalid payment request ID.")
    if any("amount" in item for item in payments):
        if bulk:
            raise ValueError("Mark All Paid records the full outstanding balances.")
        if not request_id:
            raise ValueError("A request ID is required for an individual payment amount.")
    return payments, request_id, bulk
