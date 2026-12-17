from datetime import date
from unittest.mock import MagicMock

import pytest

from backend import payroll_report_analytics as analytics
from backend.labor_cost_analysis import _load_overlapping_rows
from backend.payroll_hourly_cost import project_open_classifications
from backend.payroll_period_coverage import load_effective_batch_coverage


@pytest.mark.parametrize("organization_id", [1, 3])
def test_month_analytics_reuse_official_report_filters_and_rows(monkeypatch, organization_id):
    seen = []
    current = {
        "user_id": 7, "worker_category": "temp", "payroll_status_key": "partially_paid",
        "payment_status_key": "partially_paid", "pay_period_start": "2026-06-22",
        "pay_period_end": "2026-06-28", "official_pay_date": "2026-07-03",
        "individual_payment_dates": ["2026-08-03"], "amount_paid": 35, "outstanding_balance": 15,
        "gross_pay": 50, "total_payroll_cost": 50,
    }
    previous = {**current, "official_pay_date": "2026-06-26", "amount_paid": 20}

    def query(conn, oid, **kwargs):
        assert oid == organization_id
        assert kwargs["report_type"] == "monthly_paid"
        assert kwargs["date_basis"] == "pay_date"
        assert kwargs["payment_status"] == "partially_paid"
        assert kwargs["payroll_status"] == "partially_paid"
        assert kwargs["user_id"] == 7
        assert kwargs["worker_category"] == "temp"
        assert kwargs["include_analytics"] is False
        seen.append((kwargs["year"], kwargs["month"]))
        return {"rows": [previous] if kwargs["month"] == 6 else []}

    monkeypatch.setattr("backend.payroll_report.query_payroll_report", query)
    monkeypatch.setattr(analytics, "business_today", lambda: date(2026, 8, 1))
    result = analytics.build_report_analytics(
        object(), organization_id, detail_rows=[current], report_type="monthly_paid",
        filters={
            "year": 2026, "month": 7, "user_id": 7, "worker_category": "temp",
            "payroll_status": "partially_paid", "payment_status": "partially_paid",
            "include_employee_detail": False,
        },
        trend_range=3,
    )
    assert seen == [(2026, 5), (2026, 6)]
    assert result["summary"]["amount_paid"] == 35
    assert result["summary"]["outstanding_balance"] == 15
    assert result["summary"]["focus_is_partial"] is False
    assert result["month_comparison"][1]["amount_paid"] == 20
    assert result["month_comparison"][2]["periods"][0]["pay_dates"] == ["2026-07-03"]
    assert result["employment_mix"][1]["temp_cost"] == 50
    assert result["groups"] == []


@pytest.mark.parametrize("organization_id", [1, 3])
def test_empty_payment_filter_keeps_selected_week_and_unfiltered_coverage(monkeypatch, organization_id):
    prior = ("2026-06-01", "2026-06-07")
    focus = ("2026-06-08", "2026-06-14")
    seen = []
    monkeypatch.setattr(analytics, "list_org_periods_asc", lambda *a, **k: [prior, focus])

    def completeness(conn, oid, periods):
        assert oid == organization_id
        assert periods == [prior, focus]
        return {prior: {"is_complete": True}, focus: {"is_complete": False, "unbatched_eligible_count": 1}}

    def query(conn, oid, **kwargs):
        assert oid == organization_id
        assert kwargs["include_analytics"] is False
        assert kwargs["report_type"] == "payroll_period"
        assert kwargs["payment_status"] == "unpaid"
        assert kwargs["payroll_status"] == "ready_to_pay"
        seen.extend(zip(kwargs["period_starts"], kwargs["period_ends"]))
        return {"rows": []}

    monkeypatch.setattr(analytics, "build_period_completeness_map", completeness)
    monkeypatch.setattr("backend.payroll_report.query_payroll_report", query)
    result = analytics.build_report_analytics(
        object(), organization_id, detail_rows=[], report_type="payroll_period",
        filters={
            "period_starts": [focus[0]], "period_ends": ["2026-06-15"],
            "payment_status": "unpaid", "payroll_status": "ready_to_pay",
        },
    )
    assert seen == [prior]
    assert result["summary"]["selected_period_count"] == 1
    assert result["summary"]["focus_is_incomplete"] is True
    assert result["summary"]["amount_paid"] == 0
    assert result["period_comparison"][1]["unbatched_eligible_count"] == 1


def test_actual_paid_range_analytics_never_refetch_unscoped_cash(monkeypatch):
    def no_period_query(*args, **kwargs):
        pytest.fail("Actual paid range must use only the event-scoped report rows")

    monkeypatch.setattr(analytics, "list_org_periods_asc", no_period_query)
    monkeypatch.setattr("backend.payroll_report.query_payroll_report", no_period_query)
    result = analytics.build_report_analytics(
        object(), 3, report_type="custom_range",
        filters={"date_basis": "actual_paid_date", "date_from": "2026-08-01", "date_to": "2026-08-31"},
        detail_rows=[{
            "worker_category": "temp", "user_id": 7, "amount_paid": 35,
            "pay_period_start": "2026-06-22", "pay_period_end": "2026-06-28",
            "official_pay_date": "2026-07-03", "individual_payment_dates": ["2026-08-03"],
        }],
    )
    assert result["summary"]["amount_paid"] == 35
    assert result["summary"]["actual_payment_date_count"] == 1
    assert result["comparison_mode"] == "range"
    assert result["summary"]["focus_period"] == "2026-08-01 – 2026-08-31"
    assert result["period_comparison"] == result["month_comparison"] == []


@pytest.mark.parametrize("organization_id", [1, 3])
def test_unpublished_pay_period_payments_remain_in_report_analysis(monkeypatch, organization_id):
    unpublished = ("2026-11-16", "2026-11-22")
    published = ("2026-11-09", "2026-11-15")
    monkeypatch.setattr(analytics, "list_org_periods_asc", lambda *a, **k: [published])
    monkeypatch.setattr(analytics, "build_period_completeness_map", lambda *a, **k: {})
    monkeypatch.setattr(
        "backend.payroll_report.query_payroll_report",
        lambda *a, **k: pytest.fail("No unpublished-period trend should be fetched"),
    )
    result = analytics.build_report_analytics(
        object(), organization_id, report_type="payroll_period",
        filters={
            "period_starts": [unpublished[0]], "period_ends": [unpublished[1]],
            "payment_status": "paid",
        },
        detail_rows=[
            {
                "user_id": 7, "worker_category": "w2", "payment_status_key": "paid",
                "pay_period_start": unpublished[0], "pay_period_end": unpublished[1],
                "gross_pay": 50, "net_pay": 40, "amount_paid": 40, "outstanding_balance": 0,
            },
        ],
    )
    assert result["summary"]["amount_paid"] == 40
    assert result["summary"]["outstanding_balance"] == 0
    assert result["summary"]["selected_period_count"] == 1
    assert result["summary"]["unpublished_focus_period_count"] == 1
    assert result["summary"]["previous_period"] is None
    assert result["period_comparison"] == []


def test_void_payment_rows_do_not_cover_approved_work():
    conn = MagicMock()
    cursor = conn.cursor.return_value
    cursor.fetchall.return_value = [
        {"status": "voided", "payout_details_finalized_at": "stamp", "worker_category": "temp",
         "user_id": 7, "source_shift_session_ids": [1]},
        {"status": "paid", "line_status": "voided", "worker_category": "temp",
         "user_id": 8, "source_shift_session_ids": [2]},
        {"status": "approved_for_payment", "payout_details_finalized_at": "stamp",
         "payment_status": "unpaid", "worker_category": "w2", "user_id": 9,
         "source_shift_session_ids": [3]},
    ]
    assert load_effective_batch_coverage(conn, 3, "2026-06-08", "2026-06-14") == ({3}, {(9, "w2")})
    assert analytics.period_batches_are_complete(cursor.fetchall.return_value) is True
    assert analytics.period_batches_are_complete(cursor.fetchall.return_value[:1]) is False


@pytest.mark.parametrize("organization_id", [1, 3])
def test_labor_work_date_query_uses_line_facts_without_changing_earned_hours(monkeypatch, organization_id):
    monkeypatch.setattr("backend.payroll_operations.ensure_payout_batches_tables", lambda c: None)
    monkeypatch.setattr("backend.ta_helpers.table_has_column", lambda *a: True)
    raw = {
        "worker_category": "temp", "batch_status": "paid", "line_id": 1,
        "payment_status": "pending", "payment_date": "2026-07-03",
        "pay_period_start": "2026-06-22", "pay_period_end": "2026-06-28",
        "approved_hours": 4, "rate": 25, "total_amount": 100,
        "payout_details_json": {"settlement": {
            "preserve_amount_paid": True, "amount_paid": 40, "outstanding_balance": 60,
        }},
    }
    conn = MagicMock()
    cursor = conn.cursor.return_value
    cursor.fetchall.return_value = [raw, {**raw, "line_id": 2, "line_status": "voided"}]
    rows, truncated = _load_overlapping_rows(conn, organization_id, date(2026, 6, 1), date(2026, 6, 30))
    assert cursor.execute.call_args.args[1][:4] == (organization_id, organization_id, "2026-06-01", "2026-06-30")
    assert truncated is False
    assert len(rows) == 1
    assert rows[0]["regular_hours"] == 4
    assert rows[0]["amount_paid"] == 40
    assert rows[0]["outstanding_balance"] == 60
    assert rows[0]["individual_payment_dates"] == ["2026-07-03"]


def test_open_work_projection_keeps_a_reopened_lines_posted_cash():
    reopened = {
        "line_id": 2, "worker_category": "temp", "user_id": 7, "pay_period_start": "2026-06-22",
        "pay_period_end": "2026-06-28", "batch_status": "approved_for_payment",
        "payment_status_key": "partially_paid", "amount_paid": 40,
        "source_shift_session_ids": [1],
    }
    records = [{
        "id": 1, "user_id": 7, "work_date": "2026-06-22", "worker_category": "w2",
        "approved_hours": 4, "hourly_rate": 25,
    }]
    assert project_open_classifications([reopened], records) == [reopened]
