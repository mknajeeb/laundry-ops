"""Tests for payout details, accountant confirmation, paystub workflow."""

import json
from unittest.mock import MagicMock, patch

from backend.payroll_payout_details import (
    batch_ready_for_payout_details,
    can_confirm_accountant_payment,
    can_edit_payout_details,
    can_generate_paystub_for_line,
    can_generate_receipt_for_line,
    can_process_accountant_batch,
    can_view_accountant_queue,
    compute_line_totals,
    compute_tax_withheld_breakdown,
    confirm_accountant_payment,
    enrich_line_settlement_fields,
    finalize_payout_details,
    finalize_blockers,
    unfinalize_payout_details,
    is_accountant_batch_list_view,
    line_document_state,
    line_uses_payment_receipt,
    parse_line_payout_details,
    payout_workflow_state,
    receipt_required_for_line,
    set_batch_document_mode,
    sum_employee_deductions,
    sum_employer_taxes,
    update_payout_batch_details,
)


def test_sum_employee_deductions():
    details = {
        "employee_deductions": {
            "fit": 100,
            "ss": 50,
            "medicare": 10,
            "state": 20,
            "local": 5,
            "other1": 0,
            "other2": 0,
        }
    }
    assert sum_employee_deductions(details) == 185.0


def test_sum_employer_taxes():
    details = {
        "employer_taxes": {
            "er_ss": 50,
            "er_medicare": 10,
            "futa": 5,
            "suta": 15,
            "other": 0,
        }
    }
    assert sum_employer_taxes(details) == 80.0


def test_employer_cost_formula():
    line = {"gross_amount": 1000}
    details = parse_line_payout_details(
        {
            "payout_details_json": {
                "employer_taxes": {
                    "er_ss": 62,
                    "er_medicare": 14.5,
                    "futa": 6,
                    "suta": 40,
                    "other": 0,
                }
            }
        }
    )
    totals = compute_line_totals(line, details)
    assert totals["total_employer_taxes"] == 122.5
    assert totals["employer_cost"] == 1122.5


def test_settlement_scenario_a_full_payment():
    """Scenario A: full net paid, no withholding."""
    line = {"gross_amount": 800}
    details = parse_line_payout_details(
        {
            "payout_details_json": {
                "employee_deductions": {"fit": 80, "ss": 40, "medicare": 10},
                "settlement": {
                    "amount_paid": 670,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                },
            }
        }
    )
    totals = compute_line_totals(line, details)
    assert totals["net_pay"] == 670.0
    assert totals["amount_paid"] == 670.0
    assert totals["outstanding_balance"] == 0.0


def test_settlement_scenario_b_withheld():
    """Current-period withholding follows deductions; catch-up is separate."""
    line = {"gross_amount": 1000}
    details = parse_line_payout_details(
        {
            "gross_amount": 1000,
            "payout_details_json": {
                "employee_deductions": {"fit": 200},
                "settlement": {
                    "catch_up_withholding": 0,
                    "prior_unpaid_taxes": 0,
                },
            },
        }
    )
    totals = compute_line_totals(line, details)
    assert totals["net_pay"] == 800.0
    assert totals["amount_withheld"] == 200.0
    assert totals["amount_paid"] == 800.0
    assert totals["outstanding_balance"] == 0.0


def test_settlement_scenario_c_prior_unpaid_catchup():
    """Scenario C: prior unpaid taxes reduce net settlement."""
    line = {"gross_amount": 500}
    details = parse_line_payout_details(
        {
            "payout_details_json": {
                "employee_deductions": {"fit": 50},
                "settlement": {
                    "amount_paid": 400,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 50,
                },
            }
        }
    )
    totals = compute_line_totals(line, details)
    assert totals["prior_unpaid_taxes"] == 50.0
    assert totals["net_pay"] == 450.0


def test_payout_workflow_state_transitions():
    batch = {"status": "approved_for_payment"}
    wf = payout_workflow_state(batch)
    assert wf["awaiting_accountant_confirmation"] is False
    assert wf["can_edit_details"] is True
    assert wf["paystub_available"] is False

    batch_pending_confirm = {
        "status": "approved_for_payment",
        "payout_details_finalized_at": "2026-06-20",
    }
    wf_pending = payout_workflow_state(batch_pending_confirm)
    assert wf_pending["awaiting_accountant_confirmation"] is True

    batch2 = {
        "status": "approved_for_payment",
        "accountant_payment_confirmed_at": "2026-06-19",
    }
    wf2 = payout_workflow_state(batch2)
    assert wf2["can_edit_details"] is False
    assert wf2["awaiting_accountant_confirmation"] is False
    assert wf2["paystub_available"] is False

    batch3 = {
        "status": "paid",
        "accountant_payment_confirmed_at": "2026-06-19",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
    }
    wf3 = payout_workflow_state(batch3)
    assert wf3["paystub_available"] is True
    assert wf3["payment_receipt_available"] is False
    assert wf3["can_edit_details"] is False

    batch4 = {
        "status": "paid",
        "accountant_payment_confirmed_at": "2026-06-19",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "payment_receipt",
    }
    wf4 = payout_workflow_state(batch4)
    assert wf4["paystub_available"] is False
    assert wf4["payment_receipt_available"] is True

    batch5 = {"status": "paid", "payout_details_finalized_at": "2026-06-20"}
    wf5 = payout_workflow_state(batch5)
    assert wf5["awaiting_accountant_confirmation"] is False
    assert wf5["can_delete"] is False
    assert wf5["can_unfinalize"] is False
    assert wf5["delete_requires_unfinalize"] is False

    batch6 = {"status": "paid", "payout_details_finalized_at": None}
    wf6 = payout_workflow_state(batch6)
    assert wf6["can_delete"] is False
    assert wf6["delete_requires_unfinalize"] is False


def test_can_confirm_accountant_payment_role():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT"},
    ), patch(
        "backend.ta_routes.user_has_perm",
        return_value=True,
    ):
        assert can_confirm_accountant_payment(conn, 1) is True

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ADMIN"},
    ), patch(
        "backend.ta_routes.user_has_perm",
        return_value=True,
    ):
        assert can_confirm_accountant_payment(conn, 1) is False


def test_can_view_accountant_queue_roles():
    conn = MagicMock()
    for role in ("ADMIN", "PAYROLL_ADMIN", "SUPER_ADMIN"):
        with patch(
            "backend.payroll_payout_details.user_role_codes",
            return_value={role},
        ):
            assert can_view_accountant_queue(conn, 1) is True

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT"},
    ), patch(
        "backend.ta_routes.user_has_perm",
        return_value=True,
    ):
        assert can_view_accountant_queue(conn, 1) is True

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"EMPLOYEE"},
    ):
        assert can_view_accountant_queue(conn, 1) is False


def test_is_accountant_batch_list_view():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT"},
    ):
        assert is_accountant_batch_list_view(conn, 1) is True

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT", "ADMIN"},
    ):
        assert is_accountant_batch_list_view(conn, 1) is False

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"PAYROLL_ADMIN"},
    ):
        assert is_accountant_batch_list_view(conn, 1) is False


def test_accountant_may_access_batch_w2_only():
    from backend.payroll_payout_details import accountant_may_access_batch

    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT"},
    ):
        assert accountant_may_access_batch(conn, 1, {"worker_category": "w2"}) is True
        assert accountant_may_access_batch(conn, 1, {"worker_category": "temp"}) is False
        assert accountant_may_access_batch(conn, 1, {"worker_category": "contractor_1099"}) is False

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ADMIN"},
    ):
        assert accountant_may_access_batch(conn, 1, {"worker_category": "temp"}) is True


def test_can_process_accountant_batch_role():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ACCOUNTANT"},
    ), patch(
        "backend.ta_routes.user_has_perm",
        return_value=True,
    ):
        assert can_process_accountant_batch(conn, 1) is True

    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"ADMIN"},
    ):
        assert can_process_accountant_batch(conn, 1) is False


def test_can_edit_payout_details_admin():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"PAYROLL_ADMIN"},
    ):
        assert can_edit_payout_details(conn, 1) is True


def test_confirm_payment_blocks_wrong_status():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={"id": 1, "status": "draft"},
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ):
        try:
            confirm_accountant_payment(conn, 1, 1, actor_id=9)
            assert False, "expected ValueError"
        except ValueError as e:
            assert "approved for payment" in str(e).lower()


def test_can_edit_payout_details_super_admin():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.user_role_codes",
        return_value={"SUPER_ADMIN"},
    ):
        assert can_edit_payout_details(conn, 1) is True


def test_batch_ready_for_payout_details():
    assert batch_ready_for_payout_details({"status": "approved_for_payment"}) is True
    assert batch_ready_for_payout_details({"status": "draft"}) is False


def test_finalize_requires_approved_status():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={"id": 1, "status": "draft"},
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ):
        try:
            finalize_payout_details(conn, 1, 1, actor_id=9)
            assert False, "expected ValueError"
        except ValueError as e:
            assert "approved for payment" in str(e).lower()


def test_update_details_allowed_before_accountant_confirm():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.side_effect = [
        (None,),
        None,
    ]
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={
            "id": 1,
            "status": "approved_for_payment",
            "payout_details_finalized_at": None,
            "accountant_payment_confirmed_at": None,
        },
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ), patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value={"id": 1, "lines": []},
    ):
        update_payout_batch_details(
            conn, 1, 1, {"batch_note": "note"}, actor_id=9
        )
        conn.commit.assert_called()


def test_update_details_blocks_before_finalize_lock():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={
            "id": 1,
            "status": "approved_for_payment",
            "payout_details_finalized_at": "2026-06-19",
            "accountant_payment_confirmed_at": "2026-06-18",
        },
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ):
        try:
            update_payout_batch_details(
                conn, 1, 1, {"lines": [{"line_id": 1}]}, actor_id=9
            )
            assert False, "expected ValueError"
        except ValueError as e:
            assert "finalized" in str(e).lower()


def test_receipt_required_for_cash_only():
    cash = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "cash"}}}
    )
    dd = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "direct_deposit"}}}
    )
    zelle = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "zelle"}}}
    )
    assert receipt_required_for_line(cash) is True
    assert receipt_required_for_line(dd) is False
    assert receipt_required_for_line(zelle) is False


def test_line_uses_payment_receipt_modes():
    batch_receipt = {"document_mode": "payment_receipt"}
    batch_paystub = {"document_mode": "official_paystub"}
    cash_details = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "cash"}}}
    )
    dd_details = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "direct_deposit"}}}
    )
    override_details = parse_line_payout_details(
        {
            "payout_details_json": {
                "payment": {"method": "direct_deposit"},
                "use_payment_receipt": True,
            }
        }
    )
    assert line_uses_payment_receipt(batch_receipt, dd_details) is True
    assert line_uses_payment_receipt(batch_paystub, cash_details) is False
    assert line_uses_payment_receipt(batch_paystub, override_details) is True
    assert line_uses_payment_receipt(batch_paystub, dd_details) is False


def test_document_availability_per_line():
    finalized_batch = {
        "document_mode": "official_paystub",
        "payout_details_finalized_at": "2026-06-20",
    }
    line = {"id": 1, "gross_amount": 500}
    cash_details = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "cash"}}}
    )
    dd_details = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "direct_deposit"}}}
    )
    check_details = parse_line_payout_details(
        {"payout_details_json": {"payment": {"method": "check"}}}
    )
    assert can_generate_paystub_for_line(finalized_batch, cash_details) is True
    assert can_generate_receipt_for_line(finalized_batch, cash_details) is True
    assert can_generate_paystub_for_line(finalized_batch, dd_details) is True
    assert can_generate_receipt_for_line(finalized_batch, dd_details) is False
    assert can_generate_receipt_for_line(finalized_batch, check_details) is True

    doc_cash = line_document_state(finalized_batch, line, cash_details)
    assert doc_cash["effective_type"] == "official_paystub"
    assert doc_cash["receipt_required"] is True
    assert doc_cash["paystub_available"] is True
    assert doc_cash["receipt_available"] is True


def test_payment_receipt_html_content():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "payment_receipt",
        "payout_details_finalized_by": 2,
        "accountant_payment_confirmed_by": 3,
        "lines": [
            {
                "id": 10,
                "user_id": 5,
                "worker_name_snapshot": "Jane Doe",
                "approved_hours": 40,
                "rate": 20,
                "gross_amount": 800,
                "payout_details": {
                    "payment": {
                        "date": "2026-06-15",
                        "method": "cash",
                        "reference": "REF-1",
                    },
                    "settlement": {"amount_paid": 800},
                },
                "payout_totals": {
                    "gross_pay": 800,
                    "amount_paid": 800,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details._user_display_meta",
        side_effect=lambda _c, uid: {
            "display_name": f"User {uid}",
            "employee_id": "E-100",
        },
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={"company_name": "VeeWash", "logo_html": "<img src='data:image/png;base64,abc' />"},
    ):
        from backend.payroll_payout_details import generate_payment_receipt_html

        html = generate_payment_receipt_html(conn, 1, 1, 10)
        assert "Cash Payment Receipt" in html
        assert 'data:image/png;base64,' in html
        assert "Jane Doe" in html
        assert "VeeWash" in html
        assert "acknowledge receipt" in html
        assert "Net cash received" in html
        assert "Employee tax deductions" not in html
        assert "FIT" not in html


def test_paystub_html_zero_deductions():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "user_id": 5,
                "worker_name_snapshot": "New Hire",
                "approved_hours": 40,
                "rate": 20,
                "gross_amount": 800,
                "payout_details": {
                    "employee_deductions": {
                        "fit": 0,
                        "ss": 0,
                        "medicare": 0,
                        "state": 0,
                        "local": 0,
                        "other1": 0,
                        "other2": 0,
                    },
                    "settlement": {"prior_period_adjustment": 0},
                    "payment": {"method": "direct_deposit", "date": "2026-06-15"},
                },
                "payout_totals": {
                    "gross_pay": 800,
                    "total_employee_deductions": 0,
                    "net_pay": 800,
                    "amount_paid": 800,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 800,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={
            "company_name": "VeeWash",
            "logo_html": "<img />",
            "address_line": "123 Main St",
            "contact_line": "phone",
        },
    ), patch(
        "backend.payroll_payout_details.fetch_finalized_paystub_ytd",
        return_value={
            "gross_pay": 400.0,
            "fit": 0.0,
            "ss": 0.0,
            "medicare": 0.0,
            "state": 0.0,
            "local": 0.0,
            "total_employee_deductions": 0.0,
            "net_pay": 400.0,
            "amount_paid": 400.0,
        },
    ):
        from backend.payroll_payout_details import generate_paystub_html

        emp = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "EMPLOYEE COPY" in emp
        assert "Hours worked" in emp
        assert "YTD through 2026-06-15 (payment date, not pay period end)." in emp
        assert "YTD" in emp
        assert "$1,200.00" in emp or "$800.00" in emp
        assert "Earnings" in emp
        assert "Gross pay" in emp
        assert "Employee Taxes" in emp
        assert "FWT" in emp
        assert "SS W/H" in emp
        assert "MC W/H" in emp
        assert "NY State Tax" in emp
        assert "NYC Resident Tax" in emp
        assert "Total employee taxes" in emp
        assert "Net Pay" in emp
        assert "Amount paid to employee" not in emp
        assert "$800.00" in emp
        assert "pay-summary" not in emp
        assert "ACTUAL PAID" not in emp
        assert "Employer Taxes" not in emp

        er = generate_paystub_html(conn, 1, 1, 10, copy_mode="employer")
        assert "EMPLOYER COPY" in er
        assert "FWT" in er
        assert "Employer Taxes" in er
        assert "Tax Balances (Audit)" in er


def test_paystub_note_includes_period_tax_balance_when_gross_paid():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Cash Worker",
                "approved_hours": 10,
                "rate": 11.9,
                "gross_amount": 119,
                "payout_details": {
                    "employee_deductions": {"fit": 4.21, "ss": 7.38, "medicare": 1.73},
                    "payment": {"method": "cash", "date": "2026-06-14"},
                    "settlement": {
                        "amount_paid": 119,
                        "amount_withheld": 0,
                        "paid_full_gross_without_withholding": True,
                        "tax_balance_owed": 13.32,
                    },
                    "tax_summary": {"tax_balance_owed": 13.32, "current_period_taxes": 13.32},
                },
                "payout_totals": {
                    "gross_pay": 119,
                    "total_employee_deductions": 13.32,
                    "net_pay": 105.68,
                    "amount_paid": 119,
                    "amount_withheld": 0,
                    "tax_balance_owed": 13.32,
                    "current_period_taxes": 13.32,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Estimated tax liability" in html
        assert "$13.32" in html
        assert "Estimated tax balance" in html
        assert "taxes were not withheld" not in html.lower()
        assert "Finalized" not in html


def test_paystub_html_shows_batch_and_employee_notes():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "batch_note": "Payroll taxes were not withheld for this pay period.",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Jane Doe",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payout_details": {
                    "employee_note": "Employee requested payment in cash.",
                    "payment": {"method": "cash", "date": "2026-06-15"},
                    "settlement": {"amount_paid": 200, "prior_period_adjustment": 0},
                },
                "payout_totals": {
                    "gross_pay": 200,
                    "total_employee_deductions": 0,
                    "net_pay": 200,
                    "amount_paid": 200,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 200,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_paystub_html

        emp = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Payroll taxes were not withheld" not in emp
        assert "Employee requested payment in cash" not in emp

        er = generate_paystub_html(conn, 1, 1, 10, copy_mode="employer")
        assert "Batch Note" in er
        assert "Payroll taxes were not withheld" in er
        assert "Employee Note" in er
        assert "Employee requested payment in cash" in er


def test_paystub_html_available_for_cash_payment():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Cash Worker",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payment_status": "paid",
                "payout_details": {
                    "payment": {"method": "cash", "date": "2026-06-15"},
                    "settlement": {
                        "amount_paid": 200,
                        "prior_period_adjustment": 0,
                        "payment_recorded": "paid",
                    },
                },
                "payout_totals": {
                    "gross_pay": 200,
                    "total_employee_deductions": 0,
                    "net_pay": 200,
                    "amount_paid": 200,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 200,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={
            "company_name": "VeeWash",
            "logo_html": "<img src='data:image/png;base64,abc' />",
            "address_line": "123 Main St",
            "contact_line": "(212) 555-0100 • www.veewash.com",
        },
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Employee Paystub" in html
        assert 'data:image/png;base64,' in html
        assert "VeeWash" in html
        assert "YTD" in html
        assert "col-ytd" in html
        assert "Cash Worker" in html
        assert "Cash Payment Acknowledgment" in html
        assert "Net amount payable:" in html
        assert "By signing below, I acknowledge receipt of the cash payment shown above." in html
        assert "Amount received:" not in html
        assert "Employee Signature" in html
        assert ">Date<" in html or "sig-label\">Date" in html
        assert "sig-line-large" in html
        assert 'table class="sig-row"' in html
        assert "page-break-inside: avoid" in html
        assert "overflow: hidden" not in html
        assert "@page { size: letter portrait;" in html
        assert "height: 48px" in html
        assert "Employer Taxes" not in html
        assert "Finalized" not in html

        er = generate_paystub_html(conn, 1, 1, 10, copy_mode="employer")
        assert "Cash Receipt" not in er
        assert "Cash Payment Acknowledgment" not in er
        assert "Employer Taxes" in er
        assert "Finalized" in er

        dd_batch = dict(batch)
        dd_batch["lines"] = [{
            **batch["lines"][0],
            "payout_details": {
                **batch["lines"][0]["payout_details"],
                "payment": {"method": "direct_deposit", "date": "2026-06-15", "reference": "ACH123"},
            },
        }]
        with patch(
            "backend.payroll_payout_details.get_payout_batch_details",
            return_value=dd_batch,
        ):
            dd_html = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Cash Receipt" not in dd_html
        assert "Reference" not in dd_html
        assert "Direct Deposit" in dd_html


def test_unpaid_cash_paystub_includes_unsigned_acknowledgment():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-12-07",
        "pay_period_end": "2026-12-13",
        "payout_details_finalized_at": "2026-12-16",
        "document_mode": "official_paystub",
        "status": "approved_for_payment",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Unpaid Cash Worker",
                "approved_hours": 40,
                "ot_hours": 2,
                "rate": 20,
                "gross_amount": 860,
                "payment_status": "approved_unpaid",
                "payout_details": {
                    "payment": {"method": "cash", "date": "2026-12-16"},
                    "settlement": {
                        "amount_paid": 720,
                        "prior_period_adjustment": 0,
                        "payment_recorded": "unpaid",
                    },
                },
                "payout_totals": {
                    "gross_pay": 860,
                    "total_employee_deductions": 140,
                    "net_pay": 720,
                    "amount_paid": 720,
                    "amount_withheld": 140,
                    "outstanding_balance": 720,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 860,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={
            "company_name": "Washpro",
            "logo_html": "",
            "address_line": "",
            "contact_line": "",
        },
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Washpro" in html
        assert "Payment method" in html
        assert "Cash" in html
        assert "Cash Payment Acknowledgment" in html
        assert "Net amount payable:" in html
        assert "$720.00" in html
        assert "By signing below, I acknowledge receipt of the cash payment shown above." in html
        assert "Employee Signature" in html
        assert "Amount received:" not in html


def test_cash_paystub_preview_includes_acknowledgment_before_payment():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-12-14",
        "pay_period_end": "2026-12-20",
        "status": "approved_for_payment",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Preview Cash Worker",
                "approved_hours": 40,
                "ot_hours": 2,
                "rate": 20,
                "gross_amount": 860,
                "payment_status": "approved_unpaid",
                "payout_details_json": {
                    "payment": {"method": "cash", "date": "2026-12-24"},
                    "settlement": {
                        "amount_paid": 720,
                        "prior_period_adjustment": 0,
                        "payment_recorded": "unpaid",
                    },
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details.batch_ready_for_payout_details",
        return_value=True,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={
            "company_name": "VeeWash",
            "logo_html": "",
            "address_line": "",
            "contact_line": "",
        },
    ), patch(
        "backend.payroll_payout_details.compute_line_totals",
        return_value={
            "gross_pay": 860,
            "total_employee_deductions": 140,
            "net_pay": 720,
            "net_paid_to_employee": 720,
            "amount_paid": 720,
            "amount_withheld": 140,
            "outstanding_balance": 720,
            "prior_unpaid_taxes": 0,
            "total_employer_taxes": 0,
            "employer_cost": 860,
        },
    ):
        from backend.payroll_payout_details import preview_paystub_html

        html = preview_paystub_html(conn, 3, 1, 10, {}, copy_mode="employee")
        assert "PREVIEW" in html
        assert "Cash Payment Acknowledgment" in html
        assert "Net amount payable:" in html
        assert "$720.00" in html
        assert "By signing below, I acknowledge receipt of the cash payment shown above." in html
        assert "Employee Signature" in html
        assert "Amount received:" not in html
        assert "page-break-inside: avoid" in html


def test_batch_paystub_sheets_are_closed_siblings():
    from html.parser import HTMLParser

    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "batch_name": "W2-TEST",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Worker One",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payout_details": {
                    "payment": {"method": "direct_deposit", "date": "2026-06-15"},
                    "settlement": {"amount_paid": 200, "prior_period_adjustment": 0},
                },
                "payout_totals": {
                    "gross_pay": 200,
                    "total_employee_deductions": 0,
                    "net_pay": 200,
                    "amount_paid": 200,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 200,
                },
            },
            {
                "id": 11,
                "worker_name_snapshot": "Worker Two",
                "approved_hours": 8,
                "rate": 20,
                "gross_amount": 160,
                "payout_details": {
                    "payment": {"method": "direct_deposit", "date": "2026-06-15"},
                    "settlement": {"amount_paid": 160, "prior_period_adjustment": 0},
                },
                "payout_totals": {
                    "gross_pay": 160,
                    "total_employee_deductions": 0,
                    "net_pay": 160,
                    "amount_paid": 160,
                    "amount_withheld": 0,
                    "outstanding_balance": 0,
                    "prior_unpaid_taxes": 0,
                    "total_employer_taxes": 0,
                    "employer_cost": 160,
                },
            },
        ],
    }

    class SheetNestingParser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.sheet_parents = []

        def handle_starttag(self, tag, attrs):
            cls = dict(attrs).get("class", "")
            self.stack.append((tag, cls))
            if tag == "div" and "paystub-sheet" in str(cls).split():
                parents = [c for t, c in self.stack[:-1] if t == "div" and "paystub-sheet" in str(c).split()]
                self.sheet_parents.append(parents)

        def handle_endtag(self, tag):
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break

    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={"company_name": "VeeWash", "logo_html": "", "address_line": "", "contact_line": ""},
    ):
        from backend.payroll_payout_details import generate_batch_paystubs_html

        html = generate_batch_paystubs_html(conn, 1, 1, copy_mode="employee")
        parser = SheetNestingParser()
        parser.feed(html)
        assert parser.sheet_parents == [[], []]
        assert html.count('<div class="paystub-sheet">') == 2
        assert "Worker One" in html and "Worker Two" in html


def test_paystub_ytd_only_prior_pay_periods_in_year():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchall.return_value = []

    from backend.payroll_payout_details import fetch_finalized_paystub_ytd

    ytd = fetch_finalized_paystub_ytd(
        conn,
        3,
        42,
        2026,
        "2026-05-17",
        current_batch_id=5,
        exclude_line_id=100,
    )
    assert ytd["gross_pay"] == 0.0
    sql = cursor.execute.call_args[0][0]
    assert "worker_category = 'w2'" in sql
    assert "YEAR(pb.pay_period_end)" not in sql
    assert "payout_details_finalized_at IS NOT NULL" not in sql
    assert "payment_date" in sql


def test_paystub_employee_tax_balance_hidden_when_checkbox_off():
    conn = MagicMock()
    batch = {
        "id": 1,
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-14",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Worker",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payout_details": {
                    "employee_deductions": {"fit": 10},
                    "show_tax_payment_section": False,
                    "payment": {"method": "direct_deposit", "date": "2026-06-14"},
                    "settlement": {
                        "amount_paid": 190,
                        "paid_full_gross_without_withholding": True,
                        "tax_balance_owed": 10,
                    },
                    "tax_summary": {"tax_balance_owed": 10, "current_period_taxes": 10},
                },
                "payout_totals": {
                    "gross_pay": 200,
                    "total_employee_deductions": 10,
                    "net_pay": 190,
                    "amount_paid": 200,
                    "tax_balance_owed": 10,
                    "current_period_taxes": 10,
                    "remaining_tax_balance": 10,
                    "paid_full_gross_without_withholding": True,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 1, 10, copy_mode="employee")
        assert "Tax Balance" not in html
        assert "Estimated tax balance" not in html


def test_paystub_employee_tax_balance_catchup_flow():
    conn = MagicMock()
    batch = {
        "id": 6,
        "pay_period_start": "2026-06-15",
        "pay_period_end": "2026-06-21",
        "payout_details_finalized_at": "2026-06-22",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Worker",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payout_details": {
                    "employee_deductions": {"fit": 25},
                    "payment": {"method": "direct_deposit", "date": "2026-06-21"},
                    "settlement": {
                        "amount_paid": 135,
                        "amount_withheld": 65,
                        "prior_unpaid_taxes": 80,
                        "catch_up_withholding": 40,
                    },
                },
                    "payout_totals": {
                        "gross_pay": 200,
                        "total_employee_deductions": 25,
                        "net_pay": 135,
                        "amount_paid": 135,
                        "amount_withheld": 65,
                        "prior_tax_balance": 80,
                        "catch_up_withholding": 40,
                        "tax_catch_up_adjustment": 40,
                        "remaining_tax_balance": 40,
                        "current_period_taxes": 25,
                        "tax_balance_owed": 0,
                    },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 6, 10, copy_mode="employee")
        assert "This period estimated tax" in html
        assert "Prior tax balance" in html
        assert "Total estimated liability" in html
        assert "Remaining balance" in html
        assert "Catch-up collected" not in html
        assert "Withheld this period" not in html
        assert "$80.00" in html
        assert "$40.00" in html


def test_paystub_employee_tax_balance_prior_adj_collection_labels():
    from backend.payroll_payout_details import _employee_tax_balance_html

    html = _employee_tax_balance_html(
        {
            "prior_tax_balance": 18.21,
            "prior_period_adjustment": 17.0,
            "tax_catch_up_adjustment": 17.0,
            "tax_balance_owed": 18.21,
            "current_period_taxes": 18.21,
            "amount_withheld": 17.0,
            "total_tax_liability": 19.42,
            "remaining_tax_balance": 19.42,
        }
    )
    assert "This period estimated tax" in html
    assert "Prior period adjustment" in html
    assert "Remaining balance" in html
    assert "Withheld this period" not in html
    assert "Catch-up collected" not in html
    assert "Prior balance collected" not in html
    assert "$19.42" in html


def test_employee_paystub_prior_collection_shows_single_net_pay():
    """When prior balance is collected from pay, employee copy shows one net = amount paid."""
    from backend.payroll_payout_details import _employee_net_pay_ytd_html

    html = _employee_net_pay_ytd_html(
        111.0,
        45.85,
        {"net_pay": 1000.0, "amount_paid": 900.0},
    )
    assert "Net pay (after taxes)" not in html
    assert "Amount paid to employee" not in html
    assert "$45.85" in html
    assert "$900.00" in html
    assert "$111.00" not in html


def test_employee_net_ytd_keeps_prior_payment_difference_on_a_normal_stub():
    from backend.payroll_payout_details import _employee_net_pay_ytd_html

    html = _employee_net_pay_ytd_html(
        100.0, 100.0, {"net_pay": 180.0, "amount_paid": 200.0},
    )
    assert "$200.00" in html
    assert "$180.00" not in html


def test_employee_correction_stub_net_ytd_uses_corrected_wages_in_both_columns():
    from backend.payroll_payout_details import _employee_net_pay_ytd_html

    html = _employee_net_pay_ytd_html(
        100.0, 80.0, {"net_pay": 220.0, "amount_paid": 200.0},
        correction_accounting=True,
    )
    assert "Net pay (after deductions)" in html
    assert "$100.00" in html
    assert "$220.00" in html
    assert "$200.00" not in html


def test_employee_paystub_paths_share_paid_date_and_cumulative_cash_basis():
    from backend import payroll_payout_details as payout

    def line(line_id, gross, date, *, full_gross=False):
        return {
            "id": line_id,
            "line_id": line_id,
            "user_id": 7,
            "worker_name_snapshot": "Test Employee",
            "gross_amount": gross,
            "payment_status": "approved_unpaid",
            "payout_details_json": json.dumps({
                "employee_deductions": {"fit": 20 if full_gross else 0},
                "payment": {"method": "zelle", "date": date},
                "settlement": {
                    "payment_recorded": "paid",
                    "paid_full_gross_without_withholding": full_gross,
                },
            }),
        }

    current = line(30, 100, "2026-12-09")
    batch = {
        "id": 13,
        "organization_id": 3,
        "worker_category": "w2",
        "pay_period_start": "2026-11-30",
        "pay_period_end": "2026-12-06",
        "status": "approved_for_payment",
        "payout_details_finalized_at": "2026-12-12",
        "lines": [current],
    }
    history = [
        {
            **line(10, 125, "2026-12-11"),
            "batch_id": 10,
            "worker_category": "w2",
            "status": "approved_for_payment",
            "pay_period_end": "2026-11-22",
        },
        {
            **line(20, 100, "2026-12-07", full_gross=True),
            "batch_id": 12,
            "worker_category": "w2",
            "status": "approved_for_payment",
            "pay_period_end": "2026-11-29",
        },
    ]
    conn = MagicMock()
    conn.cursor.return_value.fetchall.return_value = history
    with patch.object(payout, "get_payout_batch_details", return_value=batch), patch.object(
        payout, "_organization_print_branding", return_value={}
    ), patch.object(
        payout, "fetch_finalized_archive_batches", return_value=[batch]
    ), patch.object(payout, "can_view_paystub", return_value=True):
        docs = [
            payout.preview_paystub_html(conn, 3, 13, 30, {}),
            payout.generate_paystub_html(conn, 3, 13, 30),
            payout.generate_batch_paystubs_html(conn, 3, 13),
            payout.generate_employee_paystub_archive_html(conn, 3, 1, user_id=7),
        ]
    for html in docs:
        assert "YTD through 2026-12-09 (payment date, not pay period end)." in html
        assert "<td>Net pay</td><td class='col-current amount'>$100.00</td>" in html
        assert "<td class='col-ytd amount'>$200.00</td>" in html
        assert "<td class='col-ytd amount'>$180.00</td>" not in html
        assert "<td class='col-ytd amount'>$325.00</td>" not in html


def test_employee_paystub_payment_section_shows_date():
    from backend.payroll_payout_details import _employee_payment_method_html

    html = _employee_payment_method_html(
        {"method": "zelle", "date": "2026-05-30"},
    )
    assert "Payment method" in html
    assert "Zelle" in html
    assert "Payment date" in html
    assert "2026-05-30" in html


def test_apply_carryover_prior_tax_balance_from_finalized_line():
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.return_value = {
        "payout_details_json": {
            "tax_summary": {"remaining_balance": 30.0},
            "settlement": {"tax_balance_owed": 30.0},
        }
    }
    from backend.payroll_payout_details import apply_carryover_prior_tax_balance, parse_line_payout_details

    line = {"gross_amount": 200, "user_id": 5}
    details = parse_line_payout_details(
        {
            "payout_details_json": {
                "employee_deductions": {"fit": 20},
                "settlement": {"prior_unpaid_taxes": 0, "catch_up_withholding": 10},
            }
        }
    )
    out = apply_carryover_prior_tax_balance(conn, 1, 99, line, details)
    assert out["settlement"]["prior_unpaid_taxes"] == 30.0
    assert out["tax_summary"]["remaining_balance"] == 20.0


def test_refresh_carryover_prior_tax_balances_replaces_stale_prior():
    from backend.payroll_payout_details import refresh_carryover_prior_tax_balances

    batch_cursor = MagicMock()
    updater = MagicMock()
    batch_conn = MagicMock()
    batch_conn.cursor.return_value = batch_cursor
    batch_cursor.execute = updater.execute

    with patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ), patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={
            "id": 23,
            "status": "approved_for_payment",
            "payout_details_finalized_at": None,
            "payout_details_audit_json": None,
            "lines": [
                {
                    "id": 100,
                    "user_id": 22,
                    "worker_name_snapshot": "Alec Coaxum",
                    "gross_amount": 120.19,
                    "total_amount": 120.19,
                    "payout_details_json": {
                        "employee_deductions": {"fit": 4.33, "ss": 7.45, "medicare": 1.74},
                        "settlement": {"prior_unpaid_taxes": 161.02},
                    },
                }
            ],
        },
    ), patch(
        "backend.payroll_payout_details.batch_ready_for_payout_details",
        return_value=True,
    ), patch(
        "backend.payroll_payout_details.fetch_carryover_prior_tax_balance",
        return_value=65.15,
    ), patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value={"id": 23, "lines": [], "prior_balance_refresh": {"updated": 1}},
    ):
        out = refresh_carryover_prior_tax_balances(batch_conn, 3, 23, actor_id=1)

    assert out["prior_balance_refresh"]["updated"] == 1
    line = out["prior_balance_refresh"]["lines"][0]
    assert line["prior_before"] == 161.02
    assert line["prior_after"] == 65.15
    assert updater.execute.call_count >= 2
    batch_conn.commit.assert_called_once()


def test_unfinalize_clears_finalized_timestamp():
    conn = MagicMock()
    finalized_batch = {
        "id": 1,
        "status": "approved_for_payment",
        "worker_category": "w2",
        "payout_details_finalized_at": "2026-06-20",
        "payout_details_audit_json": None,
    }
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value=finalized_batch,
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ), patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        side_effect=[
            finalized_batch,
            {"id": 1, "payout_details_finalized_at": None},
        ],
    ):
        unfinalize_payout_details(conn, 1, 1, actor_id=9)
        conn.commit.assert_called()


def test_finalize_blockers_clear_when_pay_period_can_default_cash_date():
    batch = {
        "status": "approved_for_payment",
        "worker_category": "w2",
        "send_to_accountant": 0,
        "document_mode": "official_paystub",
        "pay_period_start": "2026-05-11",
        "pay_period_end": "2026-05-17",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Alec",
                "gross_amount": 119,
                "payout_details": {
                    "payment": {"method": "cash"},
                    "settlement": {"amount_paid": 119},
                },
            }
        ],
    }
    assert finalize_blockers(batch, batch["lines"]) == []


def test_finalize_receipt_mode_leaves_actual_payment_recording_separate():
    conn = MagicMock()
    enriched = {
        "document_mode": "payment_receipt",
        "worker_category": "w2",
        "send_to_accountant": 0,
        "status": "approved_for_payment",
        "lines": [
            {
                "worker_name_snapshot": "Jane",
                "payout_details": {
                    "payment": {"method": "cash"},
                    "settlement": {"amount_paid": 0},
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.lock_payout_batch", return_value={"id": 1, **enriched},
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ), patch(
        "backend.payroll_payout_details.enrich_batch_payout_details", return_value=enriched,
    ), patch(
        "backend.payroll_supplemental.validate_batch_sessions_for_finalize",
    ), patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=enriched,
    ):
        finalize_payout_details(
            conn, 1, 1, actor_id=9, official_pay_date="2026-07-10", confirm_pay_date=True,
        )
    sql = " ".join(call.args[0] for call in conn.cursor.return_value.execute.call_args_list)
    assert "payout_details_finalized_at" in sql
    assert "payment_status" not in sql


def test_set_document_mode_blocks_after_finalize():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.lock_payout_batch",
        return_value={
            "id": 1,
            "status": "approved_for_payment",
            "accountant_payment_confirmed_at": "x",
            "payout_details_finalized_at": "y",
        },
    ), patch(
        "backend.payroll_payout_details.ensure_payout_details_columns",
    ):
        try:
            set_batch_document_mode(
                conn, 1, 1, "payment_receipt", actor_id=9
            )
            assert False, "expected ValueError"
        except ValueError as e:
            assert "finalize" in str(e).lower()


def test_paystub_preview_before_finalize():
    conn = MagicMock()
    batch = {
        "id": 1,
        "status": "approved_for_payment",
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-07",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "user_id": 5,
                "worker_name_snapshot": "Jane",
                "gross_amount": 500,
                "approved_hours": 10,
                "rate": 50,
                "payout_details_json": {
                    "employee_deductions": {"fit": 20, "ss": 30, "medicare": 7},
                    "payment": {"method": "cash"},
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_paystub_html

        html = generate_paystub_html(conn, 1, 1, 10, preview=True)
        assert "Jane" in html
        assert "PREVIEW" in html


def test_paystub_blocked_until_finalized():
    conn = MagicMock()
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value={"id": 1, "payout_details_finalized_at": None},
    ):
        from backend.payroll_payout_details import generate_paystub_html

        try:
            generate_paystub_html(conn, 1, 1, 1)
            assert False, "expected ValueError"
        except ValueError as e:
            assert "finalized" in str(e).lower()


def test_employee_paystub_archive_groups_by_employee():
    conn = MagicMock()
    batch_a = {
        "id": 1,
        "batch_name": "W2-2026-002",
        "pay_period_start": "2026-05-18",
        "pay_period_end": "2026-05-24",
        "payout_details_finalized_at": "2026-05-30",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "user_id": 5,
                "worker_name_snapshot": "Alec Coaxum",
                "approved_hours": 7,
                "rate": 17,
                "gross_amount": 119,
                "payout_details": {
                    "employee_deductions": {"fit": 0, "ss": 7.38, "medicare": 1.73},
                    "payment": {"method": "zelle", "date": "2026-05-30"},
                    "settlement": {"amount_paid": 119, "amount_withheld": 0},
                },
                "payout_totals": {
                    "gross_pay": 119,
                    "total_employee_deductions": 9.11,
                    "net_pay": 109.89,
                    "amount_paid": 119,
                    "amount_withheld": 0,
                },
            },
            {
                "id": 11,
                "user_id": 6,
                "worker_name_snapshot": "Paola Almiron",
                "approved_hours": 8,
                "rate": 18,
                "gross_amount": 144,
                "payout_details": {
                    "employee_deductions": {"fit": 0, "ss": 8.93, "medicare": 2.09},
                    "payment": {"method": "zelle", "date": "2026-05-30"},
                    "settlement": {"amount_paid": 144, "amount_withheld": 0},
                },
                "payout_totals": {
                    "gross_pay": 144,
                    "total_employee_deductions": 11.02,
                    "net_pay": 132.98,
                    "amount_paid": 144,
                    "amount_withheld": 0,
                },
            },
        ],
    }
    batch_b = {
        "id": 2,
        "batch_name": "W2-2026-003",
        "pay_period_start": "2026-05-25",
        "pay_period_end": "2026-05-31",
        "payout_details_finalized_at": "2026-06-06",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 20,
                "user_id": 5,
                "worker_name_snapshot": "Alec Coaxum",
                "approved_hours": 13,
                "rate": 17,
                "gross_amount": 221,
                "payout_details": {
                    "employee_deductions": {"fit": 0, "ss": 13.7, "medicare": 3.2},
                    "payment": {"method": "zelle", "date": "2026-06-06"},
                    "settlement": {"amount_paid": 204, "amount_withheld": 17},
                },
                "payout_totals": {
                    "gross_pay": 221,
                    "total_employee_deductions": 16.9,
                    "net_pay": 204,
                    "amount_paid": 204,
                    "amount_withheld": 17,
                },
            },
        ],
    }

    def fake_fetch(conn, org_id, **kwargs):
        return [
            {
                "id": 1,
                "batch_name": "W2-2026-002",
                "pay_period_start": "2026-05-18",
                "pay_period_end": "2026-05-24",
                "worker_category": "w2",
            },
            {
                "id": 2,
                "batch_name": "W2-2026-003",
                "pay_period_start": "2026-05-25",
                "pay_period_end": "2026-05-31",
                "worker_category": "w2",
            },
        ]

    def fake_details(conn, org_id, batch_id):
        return batch_a if int(batch_id) == 1 else batch_b

    with patch(
        "backend.payroll_payout_details.fetch_finalized_archive_batches",
        side_effect=fake_fetch,
    ), patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        side_effect=fake_details,
    ), patch(
        "backend.payroll_payout_details.can_view_paystub",
        return_value=True,
    ), patch(
        "backend.payroll_payout_details._organization_print_branding",
        return_value={
            "company_name": "VeeWash",
            "logo_html": "",
            "address_line": "",
            "contact_line": "",
        },
    ):
        from backend.payroll_payout_details import generate_employee_paystub_archive_html

        html = generate_employee_paystub_archive_html(
            conn, 1, 99, worker_category="w2", copy_mode="employee"
        )
        assert "Employee Paystub Archive" in html
        assert "employee-paystub-group" in html
        assert html.count("Alec Coaxum") >= 2
        assert "Paola Almiron" in html
        assert "2026-05-18" in html or "2026-05-24" in html

        single = generate_employee_paystub_archive_html(
            conn, 1, 99, worker_category="w2", user_id=5, copy_mode="employee"
        )
        assert "Alec Coaxum — Paystub Archive" in single
        assert "Paola Almiron" not in single


def test_employer_payroll_packet_combines_records():
    conn = MagicMock()
    batch = {
        "id": 1,
        "batch_name": "W2-2026-006",
        "pay_period_start": "2026-06-01",
        "pay_period_end": "2026-06-07",
        "payout_details_finalized_at": "2026-06-20",
        "document_mode": "official_paystub",
        "lines": [
            {
                "id": 10,
                "worker_name_snapshot": "Jane",
                "approved_hours": 10,
                "rate": 20,
                "gross_amount": 200,
                "payout_details": {
                    "payment": {"method": "direct_deposit", "date": "2026-06-15"},
                    "settlement": {"amount_paid": 200},
                },
                "payout_totals": {
                    "gross_pay": 200,
                    "total_employee_deductions": 0,
                    "net_pay": 200,
                    "amount_paid": 200,
                    "amount_withheld": 0,
                    "total_employer_taxes": 10,
                    "employer_cost": 210,
                },
            }
        ],
    }
    with patch(
        "backend.payroll_payout_details.get_payout_batch_details",
        return_value=batch,
    ):
        from backend.payroll_payout_details import generate_employer_payroll_packet_html

        html = generate_employer_payroll_packet_html(conn, 1, 1)
        assert "Employer Payroll Packet" in html
        assert "EMPLOYER COPY" in html
        assert "Pay Register" in html
        assert "Jane" in html


def test_compute_tax_withheld_breakdown_includes_all_components():
    details = parse_line_payout_details(
        {
            "payout_details_json": {
                "employee_deductions": {
                    "fit": 100,
                    "ss": 50,
                    "medicare": 10,
                    "state": 20,
                    "local": 5,
                    "other1": 3,
                    "other2": 2,
                },
                "settlement": {"prior_period_adjustment": 15},
            }
        }
    )
    breakdown = compute_tax_withheld_breakdown(details)
    assert breakdown["federal_income_tax"] == 100.0
    assert breakdown["social_security"] == 50.0
    assert breakdown["medicare"] == 10.0
    assert breakdown["state_tax"] == 20.0
    assert breakdown["local_tax"] == 5.0
    assert breakdown["other_deduction"] == 5.0
    assert breakdown["prior_period_adjustment"] == 15.0
    assert breakdown["total_employee_taxes"] == 190.0
    assert breakdown["actual_tax_withheld"] == 0.0
    assert breakdown["total_tax_withheld"] == 0.0


def test_enrich_line_settlement_fields_pending_before_finalize():
    line = {"id": 1, "gross_amount": 1000}
    batch = {"payout_details_finalized_at": None}
    row = enrich_line_settlement_fields(line, batch)
    assert row["payout_details_finalized"] is False
    assert row["net_paid"] is None
    assert row["tax_withheld"] is None
    assert row["tax_withheld_breakdown"] is None


def test_enrich_line_settlement_fields_after_finalize():
    line = {
        "id": 1,
        "gross_amount": 1000,
        "payout_details_json": {
            "employee_deductions": {"fit": 80, "ss": 40, "medicare": 10},
            "payment": {"date": "2026-06-01", "method": "direct_deposit"},
            "settlement": {"amount_paid": 870, "prior_period_adjustment": 0},
        },
    }
    batch = {"payout_details_finalized_at": "2026-06-02T12:00:00"}
    row = enrich_line_settlement_fields(line, batch)
    assert row["payout_details_finalized"] is True
    assert row["net_paid"] == 870.0
    assert row["tax_withheld"] == 130.0
    assert row["tax_liability"] == 130.0
    assert row["payment_date"] == "2026-06-01"
    assert row["payment_method_label"] == "Direct Deposit"


def test_user_display_meta_without_employee_id_column():
    conn = MagicMock()
    with patch("backend.payroll_payout_details.table_has_column", return_value=False):
        c = conn.cursor.return_value
        c.fetchone.return_value = {
            "display_name": "Jane Doe",
            "username": "jane",
        }
        from backend.payroll_payout_details import _user_display_meta

        meta = _user_display_meta(conn, 42)
    assert meta == {"display_name": "Jane Doe", "employee_id": ""}
    sql = c.execute.call_args[0][0]
    assert "employee_id" not in sql


def test_enrich_payout_batch_without_employee_id_column():
    conn = MagicMock()
    batch = {
        "worker_category": "w2",
        "status": "accountant_reviewed",
        "lines": [
            {
                "id": 1,
                "user_id": 42,
                "worker_name_snapshot": "Jane Doe",
                "payment_status": "approved_unpaid",
                "gross_amount": 800,
                "total_amount": 800,
                "rate": 20,
            }
        ],
    }
    with patch("backend.payroll_workflow.ensure_payout_batch_line_extensions"), patch(
        "backend.payroll_payout_details.table_has_column", return_value=False
    ), patch(
        "backend.payroll_payout_details._user_display_meta",
        return_value={"display_name": "Jane Doe", "employee_id": ""},
    ), patch(
        "backend.payroll_workflow.resolve_worker_hourly_rate",
        return_value={
            "worker_category_label": "W-2",
            "payment_method": "",
            "rate_missing": False,
            "hourly_rate": 20,
            "rate_source": "payroll_schedule",
        },
    ), patch(
        "backend.w2_payroll_tax_engine.fetch_employee_tax_profile",
        return_value={"w4_complete": True, "missing_fields": []},
    ), patch(
        "backend.payroll_workflow.fetch_w4_compliance_summary",
        return_value={"w4_on_file": True, "tax_calc_status": "estimated"},
    ), patch(
        "backend.payroll_accrual.get_sick_leave_balance",
        return_value={"balance_hours": 0},
    ):
        from backend.payroll_workflow import enrich_payout_batch

        out = enrich_payout_batch(conn, 1, batch)
    assert out["lines"][0]["employee_id"] == ""
    assert out["lines"][0]["worker_name_snapshot"] == "Jane Doe"


def _enrich_batch_for_summary(batch: dict) -> dict:
    """Run enrich_payout_batch with common mocks for summary headline tests."""
    conn = MagicMock()
    with patch("backend.payroll_workflow.ensure_payout_batch_line_extensions"), patch(
        "backend.payroll_payout_details.table_has_column", return_value=False
    ), patch(
        "backend.payroll_payout_details._user_display_meta",
        return_value={"display_name": "Worker", "employee_id": ""},
    ), patch(
        "backend.payroll_workflow.resolve_worker_hourly_rate",
        return_value={
            "worker_category_label": "W-2",
            "payment_method": "",
            "rate_missing": False,
            "hourly_rate": 17,
            "rate_source": "payroll_schedule",
        },
    ), patch(
        "backend.w2_payroll_tax_engine.fetch_employee_tax_profile",
        return_value={"w4_complete": True, "missing_fields": []},
    ), patch(
        "backend.payroll_workflow.fetch_w4_compliance_summary",
        return_value={"w4_on_file": True, "tax_calc_status": "estimated"},
    ), patch(
        "backend.payroll_accrual.get_sick_leave_balance",
        return_value={"balance_hours": 0},
    ):
        from backend.payroll_workflow import enrich_payout_batch

        return enrich_payout_batch(conn, 1, batch)


def _w2_line(name, uid, gross, withheld, net, *, paid=True):
    return {
        "id": uid,
        "user_id": uid,
        "worker_name_snapshot": name,
        "payment_status": "paid" if paid else "unpaid",
        "gross_amount": gross,
        "total_amount": gross,
        "rate": 17,
        "payout_details_json": {
            "employee_deductions": {
                "fit": withheld,
                "ss": 0,
                "medicare": 0,
                "state": 0,
                "local": 0,
                "other1": 0,
                "other2": 0,
            },
            "employer_taxes": {
                "er_ss": 50,
                "er_medicare": 10,
                "futa": 5,
                "suta": 20,
                "other": 0,
            },
            "tax_summary": {
                "actual_tax_withheld": withheld,
                "current_period_taxes": withheld,
                "total_tax_liability": withheld,
            },
            "settlement": {
                "amount_paid": net,
                "amount_withheld": withheld,
                "payment_recorded": "paid" if paid else "unpaid",
                "outstanding_balance": 0,
            },
            "payment": {"date": "2026-08-19", "method": "direct_deposit"},
        },
    }


def test_w2_batch_headline_aggregates_employee_withholding_015():
    """W2-2025-015 equivalent: Tax withheld and Net from settled lines, not Gross."""
    batch = {
        "worker_category": "w2",
        "status": "paid",
        "payout_details_finalized_at": "2026-08-19T06:22:37",
        "total_payout_amount": 3277.86,
        "worker_count": 5,
        "lines": [
            _w2_line("Amna Yousaf", 38, 701.42, 146.78, 554.64),
            _w2_line("Varun Kumar Mongia", 26, 913.84, 209.72, 704.12),
            _w2_line("Evelin Delgado Hernandez", 30, 810.05, 178.96, 631.09),
            _w2_line("Jasanpreet Singh", 28, 300.05, 35.74, 264.31),
            _w2_line("Tarannum Mithila", 35, 552.50, 78.33, 474.17),
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["gross_payroll"] == 3277.86
    assert ps["tax_withheld"] == 649.53
    assert ps["net_payroll"] == 2628.33
    assert abs(ps["gross_payroll"] - ps["tax_withheld"] - ps["net_payroll"]) < 0.02
    # Employer taxes on lines must not reduce employee net headline.
    assert ps["net_payroll"] == 2628.33


def test_w2_batch_headline_aggregates_employee_withholding_016():
    """W2-2026-016 equivalent."""
    batch = {
        "worker_category": "w2",
        "status": "paid",
        "payout_details_finalized_at": "2026-08-25T17:02:22",
        "total_payout_amount": 3169.06,
        "worker_count": 5,
        "lines": [
            _w2_line("Amna Yousaf", 38, 675.92, 139.24, 536.68),
            _w2_line("Varun Kumar Mongia", 26, 1085.71, 260.66, 825.05),
            _w2_line("Evelin Delgado Hernandez", 30, 804.44, 177.32, 627.12),
            _w2_line("Tarannum Mithila", 35, 290.19, 34.24, 255.95),
            _w2_line("Jasanpreet Singh", 28, 312.80, 38.02, 274.78),
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["gross_payroll"] == 3169.06
    assert ps["tax_withheld"] == 649.48
    assert ps["net_payroll"] == 2519.58
    assert abs(ps["gross_payroll"] - ps["tax_withheld"] - ps["net_payroll"]) < 0.02


def test_w2_batch_headline_zero_withholding_net_equals_gross():
    batch = {
        "worker_category": "w2",
        "status": "paid",
        "payout_details_finalized_at": "2026-06-01T12:00:00",
        "total_payout_amount": 1511.13,
        "worker_count": 1,
        "lines": [
            {
                "id": 1,
                "user_id": 1,
                "worker_name_snapshot": "Zero Tax",
                "payment_status": "paid",
                "gross_amount": 1511.13,
                "total_amount": 1511.13,
                "rate": 17,
                "payout_details_json": {
                    "employee_deductions": {},
                    "tax_summary": {"actual_tax_withheld": 0, "current_period_taxes": 0},
                    "settlement": {
                        "amount_paid": 1511.13,
                        "amount_withheld": 0,
                        "paid_full_gross_without_withholding": True,
                        "payment_recorded": "paid",
                    },
                    "payment": {"date": "2026-06-01", "method": "direct_deposit"},
                },
            }
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["gross_payroll"] == 1511.13
    assert ps["tax_withheld"] == 0.0
    assert ps["net_payroll"] == 1511.13


def test_w2_unfinalized_headline_does_not_invent_withholding():
    batch = {
        "worker_category": "w2",
        "status": "approved_for_payment",
        "payout_details_finalized_at": None,
        "total_payout_amount": 800,
        "lines": [
            {
                "id": 1,
                "user_id": 1,
                "worker_name_snapshot": "Draft",
                "payment_status": "pending",
                "gross_amount": 800,
                "total_amount": 800,
                "rate": 20,
            }
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["tax_withheld"] is None
    assert ps["net_payroll"] == 800


def test_w2_finalized_unpaid_headline_uses_settled_net():
    batch = {
        "worker_category": "w2",
        "status": "approved_for_payment",
        "payout_details_finalized_at": "2026-08-19T06:22:37",
        "total_payout_amount": 701.42,
        "lines": [
            _w2_line("Amna Yousaf", 38, 701.42, 146.78, 554.64, paid=False),
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["tax_withheld"] == 146.78
    assert ps["net_payroll"] == 554.64


def test_1099_batch_headline_net_equals_gross():
    batch = {
        "worker_category": "contractor_1099",
        "status": "paid",
        "payout_details_finalized_at": "2026-08-24T13:33:40",
        "total_payout_amount": 3276.16,
        "lines": [
            {
                "id": 1,
                "user_id": 19,
                "worker_name_snapshot": "Jennifer Farfan",
                "payment_status": "paid",
                "gross_amount": 3276.16,
                "total_amount": 3276.16,
                "rate": 17,
                "payout_details_json": {
                    "settlement": {
                        "amount_paid": 3276.16,
                        "amount_withheld": 0,
                        "paid_full_gross_without_withholding": True,
                        "payment_recorded": "paid",
                    },
                    "payment": {"date": "2026-08-22", "method": "check"},
                },
            }
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["gross_payroll"] == 3276.16
    assert ps["tax_withheld"] is None
    assert ps["net_payroll"] == 3276.16


def test_temp_batch_headline_net_equals_gross():
    batch = {
        "worker_category": "temp",
        "status": "paid",
        "payout_details_finalized_at": "2026-08-30T00:33:18",
        "total_payout_amount": 2730.29,
        "lines": [
            {
                "id": 1,
                "user_id": 27,
                "worker_name_snapshot": "Guiying Lin",
                "payment_status": "paid",
                "gross_amount": 2730.29,
                "total_amount": 2730.29,
                "rate": 17,
                "payout_details_json": {
                    "settlement": {
                        "amount_paid": 2730.29,
                        "amount_withheld": 0,
                        "paid_full_gross_without_withholding": True,
                        "payment_recorded": "paid",
                    },
                    "payment": {"date": "2026-08-22", "method": "cash"},
                },
            }
        ],
    }
    out = _enrich_batch_for_summary(batch)
    ps = out["payroll_display"]["payroll_summary"]
    assert ps["gross_payroll"] == 2730.29
    assert ps["tax_withheld"] is None
    assert ps["net_payroll"] == 2730.29


def test_temp_1099_parse_defaults_paid_full_gross_and_hide_tax_balance():
    """Unset temp/1099 lines default to paid-full-gross ON and tax-balance OFF."""
    from backend.payroll_payout_details import apply_vendor_receipt_detail_defaults

    empty_temp = parse_line_payout_details(
        {"gross_amount": 646, "payout_details_json": {}},
        worker_category="temp",
    )
    assert empty_temp["settlement"]["paid_full_gross_without_withholding"] is True
    assert empty_temp["show_tax_payment_section"] is False
    assert empty_temp["settlement"]["amount_paid"] == 646.0
    assert empty_temp["settlement"]["amount_withheld"] == 0.0

    empty_1099 = parse_line_payout_details(
        {"gross_amount": 646, "payout_details_json": {}},
        worker_category="contractor_1099",
    )
    assert empty_1099["settlement"]["paid_full_gross_without_withholding"] is True
    assert empty_1099["show_tax_payment_section"] is False

    # Explicit false is preserved on parse (backfill force overrides separately).
    explicit = parse_line_payout_details(
        {
            "gross_amount": 646,
            "payout_details_json": {
                "show_tax_payment_section": True,
                "settlement": {"paid_full_gross_without_withholding": False},
                "employee_deductions": {"fit": 50},
            },
        },
        worker_category="contractor_1099",
    )
    assert explicit["settlement"]["paid_full_gross_without_withholding"] is False
    assert explicit["show_tax_payment_section"] is True

    forced = apply_vendor_receipt_detail_defaults(explicit, "contractor_1099", force=True)
    forced = parse_line_payout_details(
        {
            "gross_amount": 646,
            "payout_details_json": forced,
        },
        worker_category="contractor_1099",
    )
    assert forced["settlement"]["paid_full_gross_without_withholding"] is True
    assert forced["show_tax_payment_section"] is False
    assert forced["settlement"]["amount_paid"] == 646.0
    assert forced["settlement"]["amount_withheld"] == 0.0


def test_w2_parse_keeps_default_show_tax_and_not_paid_full_gross():
    details = parse_line_payout_details(
        {"gross_amount": 1000, "payout_details_json": {}},
        worker_category="w2",
    )
    assert details["settlement"]["paid_full_gross_without_withholding"] is False
    assert details["show_tax_payment_section"] is True
