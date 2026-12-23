"""Discretionary Other Earnings math and paystub display."""

from backend.payroll_other_earnings import (
    apply_other_earnings_delta,
    include_other_earnings_in_wage_gross,
    require_discretionary_confirmation,
    residual_other_earnings_for_display,
    resolve_other_earnings_line_edit,
)
from backend.payroll_payout_details import (
    _employee_earnings_html,
    _employee_earnings_ytd_html,
    _empty_paystub_ytd,
)


def test_other_earnings_delta_is_idempotent():
    line = {"gross_amount": 400, "total_amount": 400, "bonus_tip_amount": 0}
    first = apply_other_earnings_delta(line, 35, raw_details={})
    assert first["gross_amount"] == 435
    assert first["total_amount"] == 435
    saved = {
        "gross_amount": first["gross_amount"],
        "total_amount": first["total_amount"],
        "bonus_tip_amount": first["bonus_tip_amount"],
    }
    again = apply_other_earnings_delta(
        saved, 35, raw_details={"other_earnings_included_amount": 35}
    )
    assert again["gross_amount"] == 435
    assert again["total_amount"] == 435
    changed = apply_other_earnings_delta(
        saved, 50, raw_details={"other_earnings_included_amount": 35}
    )
    assert changed["gross_amount"] == 450
    cleared = apply_other_earnings_delta(
        {
            "gross_amount": 450,
            "total_amount": 450,
            "bonus_tip_amount": 50,
        },
        0,
        raw_details={"other_earnings_included_amount": 50},
    )
    assert cleared["gross_amount"] == 400
    assert cleared["total_amount"] == 400


def test_other_earnings_preserves_unrelated_total_components():
    line = {"gross_amount": 400, "total_amount": 415, "bonus_tip_amount": 0}
    applied = apply_other_earnings_delta(line, 35, raw_details={})
    assert applied["gross_amount"] == 435
    assert applied["total_amount"] == 450


def test_wage_recompute_adds_other_earnings_once():
    assert include_other_earnings_in_wage_gross(400, 35) == 435
    assert include_other_earnings_in_wage_gross(400, 35) == 435


def test_draft_line_edit_requires_confirmation_and_keeps_hours_only_saves():
    previous = {"bonus_tip_amount": 0}
    try:
        resolve_other_earnings_line_edit(
            {"other_earnings_amount": 35, "other_earnings_discretionary_confirmed": False},
            previous,
            {},
        )
    except ValueError as exc:
        assert "discretionary bonus" in str(exc)
    else:
        raise AssertionError("expected confirmation error")

    saved = resolve_other_earnings_line_edit(
        {
            "other_earnings_amount": "35.00",
            "other_earnings_description": " Year-end bonus ",
            "other_earnings_discretionary_confirmed": True,
        },
        previous,
        {},
    )
    assert saved["bonus_tip_amount"] == 35
    assert saved["other_earnings_description"] == "Year-end bonus"
    assert saved["other_earnings_discretionary_confirmed"] is True
    assert saved["amount_changed"] is True
    assert saved["other_earnings_tax_review_required"] is True

    hours_only = resolve_other_earnings_line_edit(
        {"approved_hours": 32},
        {"bonus_tip_amount": 35},
        {
            "other_earnings_description": "Year-end bonus",
            "other_earnings_discretionary_confirmed": True,
            "other_earnings_tax_review_required": True,
        },
    )
    assert hours_only["bonus_tip_amount"] == 35
    assert hours_only["other_earnings_description"] == "Year-end bonus"
    assert hours_only["other_earnings_discretionary_confirmed"] is True
    assert hours_only["submitting"] is False

    refresh = resolve_other_earnings_line_edit(
        {"bonus_tip_amount": 35, "rate": 18},
        {"bonus_tip_amount": 35},
        {"other_earnings_discretionary_confirmed": True},
    )
    assert refresh["submitting"] is False
    assert refresh["bonus_tip_amount"] == 35


def test_discretionary_confirmation_required_for_positive_amount():
    try:
        require_discretionary_confirmation(35, False)
    except ValueError as exc:
        assert "discretionary bonus" in str(exc)
    else:
        raise AssertionError("expected confirmation error")
    require_discretionary_confirmation(35, True)
    require_discretionary_confirmation(0, False)


def test_paystub_shows_other_earnings_without_overtime_and_hides_zero():
    line = {
        "approved_hours": 32,
        "ot_hours": 0,
        "rate": 17,
        "bonus_tip_amount": 35,
        "gross_amount": 579,
        "payout_details_json": {"other_earnings_included_amount": 35},
    }
    ytd = _empty_paystub_ytd()
    ytd["gross_pay"] = 579
    ytd["other_earnings"] = 35
    html = _employee_earnings_ytd_html(32, 17, 579, ytd, line=line)
    assert "Other Earnings" in html
    assert "$35.00" in html
    assert html.index("Other Earnings") < html.index("Gross pay")
    assert "discretionary" not in html.lower()
    assert "Internal" not in html
    assert "OT Premium represents only" not in html

    zero = dict(line, bonus_tip_amount=0, gross_amount=544)
    zero_ytd = _empty_paystub_ytd()
    zero_html = _employee_earnings_ytd_html(32, 17, 544, zero_ytd, line=zero)
    assert "Other Earnings" not in zero_html


def test_pending_paystub_ytd_uses_projected_payment_date_when_unassigned():
    from backend.business_time import business_today
    from backend.payroll_payout_details import (
        paystub_ytd_as_of_date,
        paystub_ytd_is_projected,
    )

    batch = {"official_pay_date": None, "payout_details_finalized_at": None, "status": "sent_to_accountant"}
    line = {"payment_date": None, "payment_status": "approved_unpaid"}
    assert paystub_ytd_as_of_date(batch, line, {}) == business_today().isoformat()
    assert paystub_ytd_is_projected(batch, line, {}, preview=True) is True
    paid = {
        "official_pay_date": "2026-12-16",
        "payout_details_finalized_at": "2026-12-16 12:00:00",
        "status": "paid",
    }
    paid_line = {"payment_date": "2026-12-16", "payment_status": "paid"}
    paid_details = {"settlement": {"payment_recorded": "paid"}, "payment": {"date": "2026-12-16"}}
    assert paystub_ytd_as_of_date(paid, paid_line, paid_details["payment"]) == "2026-12-16"
    assert paystub_ytd_is_projected(paid, paid_line, paid_details, preview=False) is False


def test_terminated_final_paystub_keeps_wages_overtime_and_other_earnings():
    line = {
        "approved_hours": 40,
        "ot_hours": 2.49,
        "rate": 17,
        "ot_rate": 25.50,
        "bonus_tip_amount": 35,
        "gross_amount": 778.50,
        "payout_details_json": {"other_earnings_included_amount": 35},
    }
    html = _employee_earnings_html(42.49, 17, 778.50, line=line)
    assert "OT premium" in html
    assert "$21.17" in html or "$21.16" in html
    assert "Other Earnings" in html
    assert "$35.00" in html
    assert html.index("Other Earnings") < html.index("Gross pay")
    assert "$778.50" in html
    assert "OT Premium represents only" not in html
    assert "Regular/Base earnings include overtime hours" not in html


def test_paystub_overtime_keeps_premium_and_separates_other_earnings():
    line = {
        "approved_hours": 40,
        "ot_hours": 2,
        "rate": 20,
        "ot_rate": 30,
        "bonus_tip_amount": 35,
        "gross_amount": 895,
        "payout_details_json": {"other_earnings_included_amount": 35},
    }
    html = _employee_earnings_html(40, 20, 895, line=line)
    assert "OT premium" in html
    assert "$20.00" in html
    assert "Other Earnings" in html
    assert "$35.00" in html
    assert html.index("Other Earnings") < html.index("Gross pay")
    assert residual_other_earnings_for_display(35, line) == 0
