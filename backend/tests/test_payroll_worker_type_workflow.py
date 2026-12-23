"""Worker-type payroll workflow primary actions."""

from backend.payroll_status_display import (
    batch_ready_for_payout_details,
    can_finalize_payout_details,
    compute_primary_action,
    enrich_batch_payroll_display,
)


def test_w2_primary_enter_details_after_approve():
    batch = enrich_batch_payroll_display(
        {
            "status": "hours_reviewed",
            "worker_category": "w2",
            "send_to_accountant": 1,
            "total_payout_amount": 500,
        }
    )
    action = batch["payroll_display"]["primary_action"]
    assert action["action"] == "enter_details"
    assert action["label"] == "Enter Payroll Details"


def test_w2_primary_enter_details_after_handoff_without_accountant_click():
    batch = enrich_batch_payroll_display(
        {
            "status": "sent_to_accountant",
            "worker_category": "w2",
            "send_to_accountant": 1,
            "total_payout_amount": 500,
        }
    )
    action = batch["payroll_display"]["primary_action"]
    assert action["action"] == "enter_details"
    assert action.get("disabled") is not True


def test_w2_primary_enter_details_after_accountant():
    batch = enrich_batch_payroll_display(
        {
            "status": "approved_for_payment",
            "worker_category": "w2",
            "send_to_accountant": 1,
            "total_payout_amount": 500,
        }
    )
    action = batch["payroll_display"]["primary_action"]
    assert action["action"] == "enter_details"


def test_temp_primary_enter_details_after_approve():
    batch = enrich_batch_payroll_display(
        {
            "status": "hours_reviewed",
            "worker_category": "temp",
            "send_to_accountant": 0,
            "total_payout_amount": 300,
        }
    )
    action = batch["payroll_display"]["primary_action"]
    assert action["action"] == "enter_details"


def test_contractor_primary_enter_details_after_approve():
    batch = enrich_batch_payroll_display(
        {
            "status": "hours_reviewed",
            "worker_category": "contractor_1099",
            "send_to_accountant": 0,
            "total_payout_amount": 400,
        }
    )
    action = batch["payroll_display"]["primary_action"]
    assert action["action"] == "enter_details"
    assert action["label"] == "Enter Payment Record"


def test_batch_ready_w2_after_hours_reviewed():
    assert batch_ready_for_payout_details(
        {"status": "hours_reviewed", "worker_category": "w2", "send_to_accountant": 1}
    )
    assert batch_ready_for_payout_details(
        {"status": "approved_for_payment", "worker_category": "w2", "send_to_accountant": 1}
    )
    assert batch_ready_for_payout_details(
        {"status": "sent_to_accountant", "worker_category": "w2", "send_to_accountant": 1}
    )


def test_batch_ready_temp_after_hours_reviewed():
    assert batch_ready_for_payout_details(
        {"status": "hours_reviewed", "worker_category": "temp", "send_to_accountant": 0}
    )


def test_finalize_does_not_require_accountant_approval():
    assert can_finalize_payout_details(
        {"status": "hours_reviewed", "worker_category": "w2", "send_to_accountant": 1}
    )
    assert can_finalize_payout_details(
        {"status": "approved_for_payment", "worker_category": "w2", "send_to_accountant": 1}
    )
    assert can_finalize_payout_details({
        "status": "approved_for_payment", "worker_category": "w2", "send_to_accountant": 1,
        "payout_details_audit_json": {"events": [
            {"event": "accountant_approved", "actor_id": 25, "at": "2026-06-20T14:00:00Z"},
            {"event": "payout_details_unfinalized", "actor_id": 15, "at": "2026-12-23T22:09:08Z"},
        ]},
    })
    assert can_finalize_payout_details(
        {"status": "sent_to_accountant", "worker_category": "w2", "send_to_accountant": 1}
    )
    assert can_finalize_payout_details(
        {"status": "hours_reviewed", "worker_category": "temp", "send_to_accountant": 0}
    )
    assert not can_finalize_payout_details(
        {"status": "draft", "worker_category": "w2", "send_to_accountant": 1}
    )
