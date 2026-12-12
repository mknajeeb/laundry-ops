"""Combined release candidate: Planner behavior and paystub YTD.

This module is part of the same regression set as the Planner tests.
It does not deploy and it does not write payroll rows.
"""

from __future__ import annotations

from pathlib import Path

from backend.payroll_payout_details import paystub_ytd_line_is_preceding

ROOT = Path(__file__).resolve().parents[2]

RELEASE_CANDIDATE_TESTS = (
    "backend/tests/test_operations_planner_v2.py",
    "backend/tests/test_payroll_deploy_readiness.py",
    "backend/tests/test_payout_details_paystub.py",
    "backend/tests/test_paystub_ytd_regression.py",
    "backend/tests/test_production_release_candidate.py",
)


def test_release_candidate_covers_planner_and_paystub_ytd():
    for rel in RELEASE_CANDIDATE_TESTS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "def test_" in text, rel
    planner_routes = (ROOT / "backend/operations_planner_v2_routes.py").read_text(encoding="utf-8")
    assert "generate_paystub_html" in planner_routes
    payout = (ROOT / "backend/payroll_payout_details.py").read_text(encoding="utf-8")
    assert "def paystub_actual_payment_date" in payout
    assert "Pay-period end is not a payment date" in payout


def test_december_wages_paid_in_january_stay_out_of_the_prior_tax_year():
    december_paid_january = {
        "worker_category": "w2",
        "status": "approved_for_payment",
        "batch_id": 14,
        "line_id": 14,
        "pay_period_end": "2026-12-27",
        "official_pay_date": "2026-12-31",
        "payment_status": "approved_unpaid",
        "payout_details_json": {
            "payment": {"date": "2027-01-03"},
            "settlement": {"payment_recorded": "paid"},
            "employee_deductions": {"ss": 2.48},
        },
    }
    included_on_december_stub = paystub_ytd_line_is_preceding(
        december_paid_january,
        year=2026,
        payment_date="2026-12-28",
        period_end="2026-12-20",
        batch_id=13,
        line_id=13,
    )
    included_on_january_stub = paystub_ytd_line_is_preceding(
        december_paid_january,
        year=2027,
        payment_date="2027-01-10",
        period_end="2027-01-10",
        batch_id=15,
        line_id=15,
    )
    assert included_on_december_stub is False
    assert included_on_january_stub is True


def test_unpaid_draft_abandoned_and_voided_batches_are_not_historical_ytd():
    current = dict(year=2026, payment_date="2026-02-01", period_end="2026-01-25", batch_id=20, line_id=20)

    def counts(status, recorded):
        return paystub_ytd_line_is_preceding(
            {
                "worker_category": "w2",
                "status": status,
                "batch_id": 3,
                "line_id": 3,
                "pay_period_end": "2026-01-11",
                "payout_details_json": {
                    "payment": {"date": "2026-01-12"},
                    "settlement": {"payment_recorded": recorded},
                },
            },
            **current,
        )

    assert counts("approved_for_payment", "paid") is True
    assert counts("draft", "unpaid") is False
    assert counts("abandoned", "paid") is False
    assert counts("cancelled", "paid") is False
    assert counts("voided", "paid") is False
