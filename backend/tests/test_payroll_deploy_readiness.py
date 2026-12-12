"""Pre-deploy checks: unified payroll status, mounted UI labels, workflow lifecycle."""

from __future__ import annotations

import re
from pathlib import Path

from backend.payroll_payout_details import batch_ready_for_payout_details, compute_line_totals
from backend.payroll_status_display import (
    build_payroll_display,
    compute_display_status,
    enrich_batch_payroll_display,
)

ROOT = Path(__file__).resolve().parents[2]

MOUNTED_PAYROLL_UI = [
    "frontend/src/pages/PayrollManagementPage.jsx",
    "frontend/src/components/PayrollDashboard.jsx",
    "frontend/src/components/PayrollBatchSummaryCard.jsx",
    "frontend/src/components/PayoutBatchesPanel.jsx",
    "frontend/src/components/PayoutDetailsPanel.jsx",
    "frontend/src/components/AccountantPayrollPanel.jsx",
    "frontend/src/components/AccountantW2DocumentsPanel.jsx",
    "frontend/src/components/AccountantEmployeePaystubsPanel.jsx",
    "frontend/src/payroll/payrollBatchStatus.js",
    "frontend/src/payroll/payPeriodOptions.js",
    "frontend/src/components/PayPeriodSelect.jsx",
]

FORBIDDEN_UI_LABELS = [
    "sent to accountant",
    "accountant reviewed",
    "approved for payment",
    "ready to send",
    "approved unpaid",
    "approved — unpaid",
    "hours reviewed",
]

LEGACY_PANEL_IMPORTS = [
    "AccountantPaymentQueuePanel",
]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_accountant_reports_mounted_for_admin_payroll():
    mgmt = _read("frontend/src/pages/PayrollManagementPage.jsx")
    assert "AccountantW2DocumentsPanel" in mgmt
    assert "AccountantEmployeePaystubsPanel" in mgmt
    assert 'key: "accountant_documents"' in mgmt
    assert 'key: "accountant_employee"' in mgmt
    assert 'key: "accountant_payroll"' in mgmt
    section_block = mgmt.split("const accountantTabs = useMemo")[1].split("const sections = useMemo")[0]
    assert section_block.index('label: "Employee Detail"') < section_block.index('label: "Documents"')
    assert 'label: "By Batch"' in section_block
    admin_block = mgmt.split("const sections = useMemo")[1].split("}, [")[0]
    admin_block = admin_block.split("if (readOnlyAccountant) return")[1]
    batches_idx = admin_block.index('key: "batches"')
    accountant_tabs_idx = admin_block.index("out.push(...accountantTabs)")
    details_idx = admin_block.index('key: "payout_details"')
    assert batches_idx < accountant_tabs_idx < details_idx


def test_legacy_accountant_queue_not_imported():
    mgmt = _read("frontend/src/pages/PayrollManagementPage.jsx")
    for name in LEGACY_PANEL_IMPORTS:
        assert name not in mgmt, f"{name} still imported in PayrollManagementPage"
    assert "AccountantPayrollPanel" in mgmt


def test_mounted_payroll_ui_has_no_legacy_status_labels():
    for rel in MOUNTED_PAYROLL_UI:
        text = _read(rel).lower()
        for bad in FORBIDDEN_UI_LABELS:
            assert bad not in text, f"{bad!r} found in {rel}"


def test_display_status_lifecycle_draft_to_paid():
    assert compute_display_status({"status": "draft"}) == "draft"
    assert compute_display_status({"status": "hours_reviewed"}) == "ready_for_payroll"
    assert compute_display_status({"status": "sent_to_accountant"}) == "ready_for_payroll"
    assert compute_display_status({"status": "approved_for_payment"}) == "ready_for_payroll"
    assert compute_display_status(
        {"status": "approved_for_payment", "payout_details_finalized_at": "2026-06-20"}
    ) == "ready_to_pay"
    assert compute_display_status({"status": "paid"}) == "paid"
    assert compute_display_status({"status": "closed"}) == "paid"


def test_payout_details_unlock_after_hours_approved():
    assert batch_ready_for_payout_details(
        {"status": "hours_reviewed", "worker_category": "temp"}
    )
    assert batch_ready_for_payout_details(
        {"status": "hours_reviewed", "worker_category": "contractor_1099"}
    )
    assert not batch_ready_for_payout_details(
        {"status": "hours_reviewed", "worker_category": "w2"}
    )
    assert batch_ready_for_payout_details(
        {"status": "sent_to_accountant", "worker_category": "w2"}
    )
    assert batch_ready_for_payout_details(
        {"status": "approved_for_payment", "worker_category": "w2"}
    )
    assert not batch_ready_for_payout_details({"status": "draft", "worker_category": "w2"})


def test_finalize_net_pay_from_deductions():
    line = {"gross_amount": 1500.0, "total_amount": 1500.0}
    details = {
        "employee_deductions": {
            "fit": 200.0,
            "ss": 93.0,
            "medicare": 21.75,
            "state": 50.0,
            "local": 0,
            "other1": 0,
            "other2": 0,
        },
        "employer_taxes": {},
        "payment": {},
        "settlement": {},
    }
    totals = compute_line_totals(line, details)
    assert totals["total_employee_deductions"] == 364.75
    assert totals["net_pay"] == 1135.25


def test_paid_batch_display_and_summary():
    batch = enrich_batch_payroll_display(
        {
            "status": "paid",
            "total_payout_amount": 2000,
            "worker_count": 4,
            "payout_details_finalized_at": "2026-06-20",
            "summary": {
                "gross_total": 2000,
                "taxes_withheld_total": 400,
                "net_pay_total": 1600,
                "paid_amount": 1600,
                "unpaid_amount": 0,
            },
        }
    )
    pd = batch["payroll_display"]
    assert pd["display_status"] == "paid"
    assert pd["display_status_label"] == "Paid"
    assert pd["primary_action"]["action"] == "view_documents"
    assert pd["payroll_summary"]["paid_amount"] == 1600
    assert pd["payroll_summary"]["outstanding_amount"] == 0


def test_paystub_ytd_release_gate_includes_unfinalized_batches():
    """Production release validation: YTD follows payment date and paid wages."""
    src = _read("backend/payroll_payout_details.py")
    start = src.index("def fetch_finalized_paystub_ytd")
    body = src[start : src.index("def compute_paystub_ytd")]
    assert "payout_details_finalized_at IS NOT NULL" not in body
    assert "YEAR(pb.pay_period_end)" not in body
    assert "paystub_actual_payment_date" in src
    assert "abandoned" in src
    for fn in (
        "def generate_paystub_html",
        "def preview_paystub_html",
        "def generate_batch_paystubs_html",
        "def generate_employee_paystub_archive_html",
    ):
        region = src[src.index(fn) : src.index(fn) + 4000]
        assert "_render_paystub_html" in region, fn
    render = src[src.index("def _render_paystub_html") : src.index("def _combine_paystub_documents")]
    assert "compute_paystub_ytd" in render
    planner = _read("backend/operations_planner_v2_routes.py")
    assert "generate_paystub_html" in planner


def test_read_only_accountant_lands_on_single_tab():
    page = _read("frontend/src/pages/PayrollManagementPage.jsx")
    assert "readOnlyAccountant" in page
    assert 'key: "accountant_payroll"' in page
    assert "AccountantPayrollPanel" in page
    assert re.search(
        r"readOnlyAccountant.*accountant_payroll|accountant_payroll.*readOnlyAccountant",
        page,
        re.DOTALL,
    )
