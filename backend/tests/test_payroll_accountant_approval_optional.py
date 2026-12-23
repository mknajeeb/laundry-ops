"""Accountant approval stays optional for payroll finalization and payment."""

import pytest

from backend.payroll_payment_facts import payment_workflow_ready
from backend.payroll_payout_details import finalize_blockers
from backend.payroll_status_display import (
    batch_ready_for_payout_details,
    can_finalize_payout_details,
    compute_primary_action,
)
from backend.payroll_workflow import _available_batch_actions


UNFINALIZED_W2 = {
    "status": "approved_for_payment",
    "worker_category": "w2",
    "send_to_accountant": 1,
    "payout_details_finalized_at": None,
    "payout_details_audit_json": {
        "events": [
            {"event": "accountant_approved", "actor_id": 37, "at": "2026-12-23T22:06:34+00:00"},
            {"event": "payout_details_finalized", "actor_id": 15, "at": "2026-12-23T22:07:16+00:00"},
            {"event": "payout_details_unfinalized", "actor_id": 15, "at": "2026-12-23T22:09:08+00:00"},
        ]
    },
}


@pytest.mark.parametrize("category,routed", [("w2", 1), ("contractor_1099", 0), ("temp", 0)])
def test_hours_approved_batches_can_finalize_without_accountant_approval(category, routed):
    batch = {
        "status": "hours_reviewed" if not routed else "approved_for_payment",
        "worker_category": category,
        "send_to_accountant": routed,
    }
    assert batch_ready_for_payout_details(batch)
    assert can_finalize_payout_details(batch)
    assert finalize_blockers(batch, []) == []


def test_unfinalized_w2_after_approval_reset_can_finalize():
    assert can_finalize_payout_details(UNFINALIZED_W2)
    assert finalize_blockers(UNFINALIZED_W2, []) == []
    assert compute_primary_action(UNFINALIZED_W2)["action"] == "enter_details"


def test_send_to_accountant_remains_optional_after_hours_approval():
    batch = {
        "status": "hours_reviewed",
        "worker_category": "w2",
        "send_to_accountant": 1,
    }
    assert batch_ready_for_payout_details(batch)
    assert compute_primary_action(batch)["action"] == "enter_details"
    assert "send_to_accountant" in _available_batch_actions(batch)


def test_payment_recording_requires_finalization_not_accountant_approval():
    finalized = {
        **UNFINALIZED_W2,
        "payout_details_finalized_at": "2026-12-23 17:07:16",
    }
    assert not payment_workflow_ready(UNFINALIZED_W2)
    assert payment_workflow_ready(finalized)


def test_draft_payroll_still_requires_hours_approval():
    draft = {"status": "draft", "worker_category": "w2", "send_to_accountant": 1}
    assert not batch_ready_for_payout_details(draft)
    assert not can_finalize_payout_details(draft)
    assert finalize_blockers(draft, []) == ["Batch is not ready to finalize payout details"]
