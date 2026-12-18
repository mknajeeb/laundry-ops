"""User-facing payroll status — one workflow label for managers, accountants, and employees."""

from __future__ import annotations

from typing import Any, Optional

from backend.ta_helpers import json_safe

DISPLAY_STATUSES = ("draft", "ready_for_payroll", "ready_to_pay", "partially_paid", "paid", "no_payment_due", "cancelled", "voided")

DISPLAY_STATUS_LABELS = {
    "draft": "Draft",
    "ready_for_payroll": "Ready For Payroll",
    "ready_to_pay": "Ready To Pay",
    "partially_paid": "Partially Paid",
    "paid": "Paid",
    "no_payment_due": "No Payment Due",
    "cancelled": "Cancelled",
    "voided": "Voided",
}

PRIMARY_ACTIONS = {
    "draft": {"action": "approve_hours", "label": "Approve Hours"},
    "ready_for_payroll": {"action": "enter_details", "label": "Enter Payroll Details"},
    "ready_to_pay": {"action": "mark_paid", "label": "Mark All Paid"},
    "paid": {"action": "view_documents", "label": "View Documents"},
}

DISPLAY_STATUS_COLORS = {
    "draft": "default",
    "ready_for_payroll": "info",
    "ready_to_pay": "warning",
    "partially_paid": "warning",
    "paid": "success",
}

PAID_INTERNAL_STATUSES = frozenset({"paid", "closed"})
READY_FOR_PAYROLL_INTERNAL = frozenset(
    {
        "hours_reviewed",
        "sent_to_accountant",
        "accountant_reviewed",
        "approved_for_payment",
    }
)


PAYABLE_WORKER_CATEGORIES = frozenset({"contractor_1099", "temp", "tryout"})


def worker_category_key(batch: dict) -> str:
    return str(batch.get("worker_category") or "").strip().lower()


def compute_display_status(batch: dict) -> str:
    """Keep the persisted workflow separate from the line-derived payment status."""
    from backend.payroll_payment_facts import VOID_STATUSES, payment_workflow_ready

    st = str(batch.get("status") or "draft")
    if st in VOID_STATUSES:
        return "cancelled" if st in ("cancelled", "canceled") else "voided"
    state = batch.get("payment_status")
    if state in ("paid", "partially_paid"):
        return state
    if state is None and st in PAID_INTERNAL_STATUSES:
        return "paid"  # Legacy lightweight document projections without settlement facts.
    if st == "draft":
        return "draft"
    if payment_workflow_ready(batch):
        return "no_payment_due" if state == "not_payable" else "ready_to_pay"
    if st in READY_FOR_PAYROLL_INTERNAL or st in PAID_INTERNAL_STATUSES:
        return "ready_for_payroll"
    return "draft"


def recorded_status_label(label: str, *, has_future: bool) -> str:
    """Qualify the recorded status without changing its filter key or actions."""
    return f"{label} (future-dated record)" if has_future else label


def display_status_label(batch: dict, *, status: str | None = None) -> str:
    status = status if status is not None else compute_display_status(batch)
    settlement = batch.get("payment_summary") or {}
    return recorded_status_label(
        DISPLAY_STATUS_LABELS.get(status, status),
        has_future=bool(
            (settlement.get("future_recorded") or 0) > 0
            or (settlement.get("future_payment_entry_count") or 0) > 0
            or settlement.get("effective_payment_status") == "recorded_future"
        ),
    )


def effective_payment_status_fields(status: str | None) -> dict[str, Any]:
    from backend.payroll_payment_facts import EFFECTIVE_PAYMENT_STATUS_LABELS

    return {
        "effective_payment_status": status,
        "effective_payment_status_label": EFFECTIVE_PAYMENT_STATUS_LABELS.get(status),
    }


def _skips_accountant_review(batch: dict) -> bool:
    """True when this batch does not route to accountant (persisted flag)."""
    from backend.payroll_worker_categories import batch_send_to_accountant_enabled

    return not batch_send_to_accountant_enabled(batch)


def compute_primary_action(batch: dict) -> dict[str, str]:
    """Worker-type-aware primary CTA — simple labels only in UI."""
    ds = compute_display_status(batch)
    st = str(batch.get("status") or "draft")
    skips_accountant = _skips_accountant_review(batch)

    if ds == "draft":
        return {"action": "approve_hours", "label": "Approve Hours"}
    if ds == "ready_for_payroll":
        if not skips_accountant:
            if st == "hours_reviewed":
                return {"action": "send_to_accountant", "label": "Send to Accountant"}
            return {"action": "enter_details", "label": "Enter Payroll Details"}
        cat = str(batch.get("worker_category") or "")
        if cat == "contractor_1099":
            return {"action": "enter_details", "label": "Enter Payment Record"}
        if cat in ("temp", "tryout"):
            return {"action": "enter_details", "label": "Enter Deductions & Payment"}
        return {"action": "enter_details", "label": "Enter Payroll Details"}
    if ds in ("ready_to_pay", "partially_paid") and (batch.get("payment_summary") or {}).get("eligible_workers"):
        return dict(PRIMARY_ACTIONS["ready_to_pay"])
    if ds in ("paid", "no_payment_due", "ready_to_pay", "partially_paid"):
        return {"action": "view_documents", "label": "View Documents"}
    if ds in ("cancelled", "voided"):
        return {"action": "", "label": ""}
    return dict(PRIMARY_ACTIONS["draft"])


def batch_ready_for_payout_details(batch: dict) -> bool:
    """Whether payment/deduction details can be entered (varies by routing flag)."""
    st = str(batch.get("status") or "")
    if _skips_accountant_review(batch):
        return st in (
            "hours_reviewed",
            "approved_for_payment",
            "paid",
            "closed",
        )
    # Routed to accountant: Finance may proceed once handed off (including legacy
    # sent_to_accountant rows that never got a Payroll Processed click).
    return st in (
        "sent_to_accountant",
        "accountant_reviewed",
        "approved_for_payment",
        "paid",
        "closed",
    )


def can_finalize_payout_details(batch: dict) -> bool:
    """Finance may prepare details after handoff; required approval gates finalization."""
    from backend.payroll_payment_protection import has_required_accountant_approval

    return batch_ready_for_payout_details(batch) and has_required_accountant_approval(batch)


def _money_summary(batch: dict) -> dict[str, Any]:
    if (payment := batch.get("payment_summary")) is not None:
        deductions = payment["total_deductions"]
        show_withholding = batch.get("payout_details_finalized_at") and (
            worker_category_key(batch) == "w2" or deductions
        )
        return {**payment, "employee_count": payment["total_workers"],
                "tax_withheld": deductions if show_withholding else None,
                "paid_amount": payment["actual_paid"], "outstanding_amount": payment["outstanding"],
                "recorded_paid": payment["actual_paid"],
                "overpayment_amount": payment["overpayment"], "obligation_amount": payment["net_payroll"]}
    summary = batch.get("summary") or {}
    gross = summary.get("gross_total") or batch.get("total_payout_amount") or 0
    paid = summary.get("paid_amount") or 0
    unpaid = summary.get("unpaid_amount") or 0
    taxes = summary.get("taxes_withheld_total")
    net = summary.get("net_pay_total")

    # Prefer authoritative settled line fields when summary tax/net were left unset.
    line_taxes = 0.0
    line_nets = 0.0
    n_line_taxes = 0
    n_line_nets = 0
    for ln in batch.get("lines") or []:
        if ln.get("tax_withheld") is not None and str(ln.get("tax_withheld")).strip() != "":
            line_taxes += float(ln.get("tax_withheld") or 0)
            n_line_taxes += 1
        if ln.get("net_paid") is not None and str(ln.get("net_paid")).strip() != "":
            line_nets += float(ln.get("net_paid") or 0)
            n_line_nets += 1

    if taxes is None and n_line_taxes:
        # Only promote line withholding into the headline for W-2. Temp/1099 keep
        # Tax withheld as unset (—) even when settled lines store 0.0.
        cat = str(
            batch.get("worker_category")
            or summary.get("worker_category")
            or ""
        ).strip().lower()
        if cat == "w2":
            taxes = round(line_taxes, 2)
    if net is None and n_line_nets:
        cat = str(
            batch.get("worker_category")
            or summary.get("worker_category")
            or ""
        ).strip().lower()
        if cat == "w2":
            net = round(line_nets, 2)

    if net is None and taxes is not None:
        try:
            net = float(gross) - float(taxes)
        except (TypeError, ValueError):
            net = None
    # Never silently equate net to gross when employee lines carry withholding.
    if net is None and not taxes and n_line_taxes == 0:
        net = gross
    worker_count = batch.get("worker_count")
    if worker_count is None:
        worker_count = len(batch.get("lines") or [])
    return {
        "employee_count": int(worker_count or 0),
        "gross_payroll": float(gross or 0),
        "tax_withheld": float(taxes) if taxes is not None else None,
        "net_payroll": float(net) if net is not None else None,
        "paid_amount": float(paid or 0),
        "recorded_paid": float(paid or 0),
        "outstanding_amount": float(unpaid or 0),
        "remaining_to_record": float(unpaid or 0),
        "effective_paid": None,
        "future_recorded": None,
        "overpayment_amount": float(summary.get("overpayment_amount") or 0),
        "obligation_amount": (
            float(summary.get("obligation_amount"))
            if summary.get("obligation_amount") is not None
            else None
        ),
    }


def build_payroll_display(batch: dict) -> dict[str, Any]:
    from backend.payroll_worker_categories import batch_send_to_accountant_enabled

    display_status = compute_display_status(batch)
    primary = compute_primary_action(batch)
    send_flag = batch_send_to_accountant_enabled(batch)
    return json_safe(
        {
            "display_status": display_status,
            "display_status_label": display_status_label(batch, status=display_status),
            **effective_payment_status_fields((batch.get("payment_summary") or {}).get("effective_payment_status")),
            "display_status_color": DISPLAY_STATUS_COLORS.get(display_status, "default"),
            "primary_action": primary,
            "payroll_summary": _money_summary(batch),
            "pay_period_start": batch.get("pay_period_start"),
            "pay_period_end": batch.get("pay_period_end"),
            "worker_category": batch.get("worker_category"),
            "skips_accountant_review": not send_flag,
            "send_to_accountant": send_flag,
            "accountant_routing_label": "Required" if send_flag else "Not required",
        }
    )


def enrich_batch_payroll_display(batch: dict) -> dict:
    batch["payroll_display"] = build_payroll_display(batch)
    return batch


def enrich_list_item_payroll_display(batch: dict) -> dict:
    """Light enrichment for batch list rows (no line-level summary)."""
    if "payment_summary" in batch:
        return enrich_batch_payroll_display(batch)
    from backend.payroll_worker_categories import batch_send_to_accountant_enabled

    display_status = compute_display_status(batch)
    primary = compute_primary_action(batch)
    gross = float(batch.get("total_payout_amount") or 0)
    worker_count = batch.get("worker_count")
    send_flag = batch_send_to_accountant_enabled(batch)
    batch["payroll_display"] = json_safe(
        {
            "display_status": display_status,
            "display_status_label": display_status_label(batch, status=display_status),
            **effective_payment_status_fields(None),
            "display_status_color": DISPLAY_STATUS_COLORS.get(display_status, "default"),
            "primary_action": primary,
            "payroll_summary": {
                "employee_count": int(worker_count or 0),
                "gross_payroll": gross,
                "tax_withheld": None,
                "net_payroll": None,
                "paid_amount": None,
                "recorded_paid": None,
                "outstanding_amount": None,
                "remaining_to_record": None,
                "effective_paid": None,
                "future_recorded": None,
            },
            "pay_period_start": batch.get("pay_period_start"),
            "pay_period_end": batch.get("pay_period_end"),
            "worker_category": batch.get("worker_category"),
            "skips_accountant_review": not send_flag,
            "send_to_accountant": send_flag,
            "accountant_routing_label": "Required" if send_flag else "Not required",
        }
    )
    return batch
