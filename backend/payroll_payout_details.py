"""Payout details, accountant payment confirmation, paystub generation."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from backend.payroll_operations import _money
from backend.payroll_payment_protection import (
    PayrollLifecycleConflict,
    audit_json_with_events,
    batch_has_payment_history,
    has_required_accountant_approval,
    line_has_payment_history,
    lock_payout_batch,
    require_authenticated_actor,
    require_no_payment_history,
    rollback_on_failure,
)
from backend.payroll_week_period import display_pay_period
from backend.ta_helpers import invalidate_schema_cache, json_safe, table_has_column

EMPLOYEE_DEDUCTION_KEYS = (
    "fit",
    "ss",
    "medicare",
    "state",
    "local",
    "other1",
    "other2",
)
PAYSTUB_DEDUCTION_LINES = (
    ("fit", "FWT"),
    ("ss", "SS W/H"),
    ("medicare", "MC W/H"),
    ("state", "NY State Tax"),
    ("local", "NYC Resident Tax"),
    ("other2", "NY SDI"),
    ("other1", "NY PFML"),
)
PAYSTUB_EMPLOYER_TAX_LINES = (
    ("er_ss", "ER SS"),
    ("er_medicare", "ER MC"),
    ("futa", "FUTA"),
    ("suta", "NY SUTA"),
    ("ny_reemploy", "NY Re-employ"),
)
EMPLOYER_TAX_KEYS = ("er_ss", "er_medicare", "futa", "suta", "ny_reemploy", "other")
PAYMENT_METHODS = ("direct_deposit", "check", "cash", "zelle", "other")
DOCUMENT_MODES = ("payment_receipt", "official_paystub")
DEFAULT_DOCUMENT_MODE = "official_paystub"

PAYSTUB_LOGO_HEIGHT_PX = 40

ORG_WEBSITE_BY_SLUG = {
    "veewash": "www.veewash.com",
    "washpro": "www.washpro.com",
}

PAYMENT_METHOD_LABELS = {
    "direct_deposit": "Direct Deposit",
    "check": "Check",
    "cash": "Cash",
    "zelle": "Zelle",
    "other": "Other",
}

ADMIN_OFFICER_ROLES = frozenset(
    {
        "ADMIN",
        "PAYROLL_ADMIN",
        "SUPER_ADMIN",
        "PLATFORM_ADMIN",
        "OPS",
        "OPERATIONS",
        "SUPERVISOR",
        "FINANCE",
    }
)
VIEW_FINALIZED_ROLES = frozenset(
    {"ADMIN", "PAYROLL_ADMIN", "OPS", "OPERATIONS", "SUPERVISOR", "FINANCE", "ACCOUNTANT"}
)

ACCOUNTANT_QUEUE_STATUSES = frozenset({"approved_for_payment", "paid", "closed"})

PAYOUT_DETAILS_EDIT_STATUSES = frozenset(
    {
        "hours_reviewed",
        "sent_to_accountant",
        "accountant_reviewed",
        "approved_for_payment",
        "paid",
        "closed",
    }
)


def ensure_payout_details_columns(cursor) -> None:
    from backend.payroll_operations import ensure_payout_batches_tables

    ensure_payout_batches_tables(cursor)
    batch_cols = [
        ("accountant_payment_confirmed_at", "DATETIME NULL"),
        ("accountant_payment_confirmed_by", "INT NULL"),
        ("payout_details_finalized_at", "DATETIME NULL"),
        ("payout_details_finalized_by", "INT NULL"),
        ("payout_details_audit_json", "JSON NULL"),
        ("document_mode", "VARCHAR(32) NULL"),
        ("batch_note", "TEXT NULL"),
        # Phase 1: authoritative Pay Date for Monthly Payroll Paid (no historical backfill).
        ("official_pay_date", "DATE NULL"),
        # Set only by Reopen for Correction. NULL on every historical batch.
        ("correction_reopened_at", "DATETIME NULL"),
    ]
    for col, typedef in batch_cols:
        if not table_has_column(cursor, "payout_batches", col):
            try:
                cursor.execute(
                    f"ALTER TABLE payout_batches ADD COLUMN {col} {typedef}"
                )
            except Exception as exc:
                if getattr(exc, "args", (None,))[0] != 1060:
                    raise
            invalidate_schema_cache()
    if not table_has_column(cursor, "payout_batch_lines", "payout_details_json"):
        try:
            cursor.execute(
                "ALTER TABLE payout_batch_lines ADD COLUMN payout_details_json JSON NULL"
            )
        except Exception as exc:
            if getattr(exc, "args", (None,))[0] != 1060:
                raise
        invalidate_schema_cache()
    from backend.payroll_vendors import ensure_payroll_vendor_tables

    ensure_payroll_vendor_tables(cursor)


def user_role_codes(conn, user_id: int) -> set[str]:
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT r.code FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id = %s
        """,
        (int(user_id),),
    )
    return {str(row["code"]).upper() for row in c.fetchall() or []}


ACCOUNTANT_QUEUE_VIEW_ROLES = frozenset(
    {"ACCOUNTANT", "ADMIN", "PAYROLL_ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"}
)

ACCOUNTANT_BATCH_ADMIN_ROLES = frozenset(
    {
        "ADMIN",
        "PAYROLL_ADMIN",
        "SUPER_ADMIN",
        "PLATFORM_ADMIN",
        "OPS",
        "OPERATIONS",
        "SUPERVISOR",
        "FINANCE",
    }
)


def can_view_accountant_queue(conn, user_id: int) -> bool:
    from backend.ta_routes import user_has_perm

    codes = user_role_codes(conn, user_id)
    if codes & (ACCOUNTANT_QUEUE_VIEW_ROLES - {"ACCOUNTANT"}):
        return True
    if "ACCOUNTANT" in codes:
        return user_has_perm(conn, user_id, "users.view")
    return False


def can_record_payroll_payment(conn, user_id: int) -> bool:
    """Payment-status changes require an administrator or ta.settings.

    users.view and a supervisor role are not enough.
    """
    from backend.attendance_pin_punch import ADMIN_ROLE_CODES
    from backend.ta_routes import user_has_perm

    if user_role_codes(conn, user_id) & ADMIN_ROLE_CODES:
        return True
    return bool(user_has_perm(conn, user_id, "ta.settings"))


def can_confirm_accountant_payment(conn, user_id: int) -> bool:
    from backend.ta_routes import user_has_perm

    codes = user_role_codes(conn, user_id)
    if "ACCOUNTANT" in codes:
        return user_has_perm(conn, user_id, "users.view")
    return False


def is_accountant_batch_list_view(conn, user_id: int) -> bool:
    """External accountants see only batches sent to them or already processed."""
    codes = user_role_codes(conn, user_id)
    if "ACCOUNTANT" not in codes:
        return False
    return not codes & ACCOUNTANT_BATCH_ADMIN_ROLES


def accountant_w2_only_scope(conn, user_id: int) -> bool:
    """External accountants are restricted to W-2 payroll data (no 1099/temp)."""
    return is_accountant_batch_list_view(conn, user_id)


def accountant_may_access_batch(conn, user_id: int, batch: Optional[dict]) -> bool:
    """Deny external accountants access to batches not routed to them."""
    if not batch:
        return False
    if not accountant_w2_only_scope(conn, user_id):
        return True
    from backend.payroll_worker_categories import batch_send_to_accountant_enabled

    return batch_send_to_accountant_enabled(batch)


def can_process_accountant_batch(conn, user_id: int) -> bool:
    from backend.ta_routes import user_has_perm

    codes = user_role_codes(conn, user_id)
    if "ACCOUNTANT" not in codes:
        return False
    return user_has_perm(conn, user_id, "users.view")


def can_edit_payout_details(conn, user_id: int) -> bool:
    from backend.ta_routes import user_has_perm

    codes = user_role_codes(conn, user_id)
    if codes & ADMIN_OFFICER_ROLES:
        return True
    return (
        user_has_perm(conn, user_id, "ta.settings")
        or user_has_perm(conn, user_id, "users.edit")
    )


def can_view_paystub(conn, user_id: int, batch: dict, *, preview: bool = False) -> bool:
    from backend.ta_routes import user_has_perm

    if batch.get("payout_details_finalized_at"):
        codes = user_role_codes(conn, user_id)
        if codes & VIEW_FINALIZED_ROLES:
            return True
        return user_has_perm(conn, user_id, "users.view")
    if not preview:
        return False
    if not batch_ready_for_payout_details(batch):
        return False
    codes = user_role_codes(conn, user_id)
    if codes & VIEW_FINALIZED_ROLES:
        return True
    return (
        user_has_perm(conn, user_id, "ta.settings")
        or user_has_perm(conn, user_id, "users.edit")
        or user_has_perm(conn, user_id, "users.view")
    )


def can_view_finalized_paystub(conn, user_id: int, batch: dict) -> bool:
    return can_view_paystub(conn, user_id, batch, preview=False)


def _empty_details() -> dict[str, Any]:
    return {
        "employee_deductions": {k: 0.0 for k in EMPLOYEE_DEDUCTION_KEYS},
        "employer_taxes": {k: 0.0 for k in EMPLOYER_TAX_KEYS},
        "payment": {
            "date": None,
            "method": "direct_deposit",
            "check_number": "",
            "reference": "",
            "notes": "",
            "cash_amount": None,
            "paid_by": "",
            "receipt_number": "",
            "employee_signature": "",
        },
        "settlement": {
            "amount_paid": 0.0,
            "amount_withheld": 0.0,
            "outstanding_balance": 0.0,
            "prior_unpaid_taxes": 0.0,
            "prior_period_adjustment": 0.0,
            "catch_up_withholding": 0.0,
            "withheld_from_payment": None,
            "paid_full_gross_without_withholding": False,
            "tax_balance_owed": 0.0,
        },
        "tax_summary": {
            "estimated": False,
            "current_period_taxes": 0.0,
            "prior_tax_balance": 0.0,
            "total_tax_liability": 0.0,
            "actual_tax_withheld": 0.0,
            "tax_balance_owed": 0.0,
            "remaining_balance": 0.0,
            "tax_catch_up_adjustment": 0.0,
        },
        "use_payment_receipt": False,
        "show_tax_payment_section": True,
        "employee_note": "",
        "other_earnings_description": "",
        "other_earnings_discretionary_confirmed": False,
        "other_earnings_included_amount": 0.0,
        "other_earnings_tax_review_required": False,
    }


def _parse_json_blob(val: Any) -> dict[str, Any]:
    if val is None:
        return {}
    if isinstance(val, dict):
        return dict(val)
    try:
        decoded = json.loads(val) if val else None
        return decoded if isinstance(decoded, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def parse_line_payout_details(
    line: dict, *, worker_category: Optional[str] = None
) -> dict[str, Any]:
    raw = _parse_json_blob(line.get("payout_details_json"))
    base = _empty_details()
    for section in ("employee_deductions", "employer_taxes", "payment", "settlement", "tax_summary"):
        if section in raw and isinstance(raw[section], dict):
            base[section].update(raw[section])
    if "use_payment_receipt" in raw:
        base["use_payment_receipt"] = bool(raw.get("use_payment_receipt"))
    if "show_tax_payment_section" in raw:
        base["show_tax_payment_section"] = bool(raw.get("show_tax_payment_section"))
    if "employee_note" in raw:
        base["employee_note"] = str(raw.get("employee_note") or "").strip()
    if "other_earnings_description" in raw:
        base["other_earnings_description"] = str(raw.get("other_earnings_description") or "").strip()
    if "other_earnings_discretionary_confirmed" in raw:
        base["other_earnings_discretionary_confirmed"] = bool(
            raw.get("other_earnings_discretionary_confirmed")
        )
    if "other_earnings_included_amount" in raw:
        base["other_earnings_included_amount"] = float(
            _money(raw.get("other_earnings_included_amount"))
        )
    if "other_earnings_tax_review_required" in raw:
        base["other_earnings_tax_review_required"] = bool(
            raw.get("other_earnings_tax_review_required")
        )
    if isinstance(raw.get("vendor"), dict) and raw["vendor"].get("name"):
        v = raw["vendor"]
        base["vendor"] = {
            "id": v.get("id"),
            "name": v.get("name"),
            "address": v.get("address"),
            "logo_url": v.get("logo_url"),
            "representative_name": v.get("representative_name"),
            "representative_title": v.get("representative_title"),
        }
    for k in EMPLOYEE_DEDUCTION_KEYS:
        base["employee_deductions"][k] = float(_money(base["employee_deductions"].get(k)))
    for k in EMPLOYER_TAX_KEYS:
        base["employer_taxes"][k] = float(_money(base["employer_taxes"].get(k)))
    for k in (
        "amount_paid",
        "amount_withheld",
        "outstanding_balance",
        "prior_unpaid_taxes",
        "prior_period_adjustment",
        "catch_up_withholding",
        "tax_balance_owed",
    ):
        base["settlement"][k] = float(_money(base["settlement"].get(k)))
    if "paid_full_gross_without_withholding" in base["settlement"]:
        base["settlement"]["paid_full_gross_without_withholding"] = bool(
            base["settlement"].get("paid_full_gross_without_withholding")
        )
    raw_settlement_early = raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}
    if "preserve_amount_paid" in raw_settlement_early:
        base["settlement"]["preserve_amount_paid"] = bool(
            raw_settlement_early.get("preserve_amount_paid")
        )
    if raw_settlement_early.get("correction_accounting"):
        base["settlement"]["correction_accounting"] = True
        history = raw_settlement_early.get("payment_history")
        if isinstance(history, list):
            base["settlement"]["payment_history"] = history
        for key in (
            "cumulative_amount_paid",
            "corrected_net",
            "remaining_due",
            "overpayment",
        ):
            if raw_settlement_early.get(key) is not None:
                base["settlement"][key] = float(_money(raw_settlement_early.get(key)))
    from backend.payroll_worker_categories import normalize_payment_recorded

    raw_recorded = normalize_payment_recorded(
        (raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}).get(
            "payment_recorded"
        )
    )
    if raw_recorded:
        base["settlement"]["payment_recorded"] = raw_recorded
    else:
        base["settlement"].pop("payment_recorded", None)
    if "withheld_from_payment" in base["settlement"]:
        wfp = base["settlement"].get("withheld_from_payment")
        if wfp is None or str(wfp).strip() == "":
            base["settlement"]["withheld_from_payment"] = None
        else:
            base["settlement"]["withheld_from_payment"] = float(_money(wfp))
    if base["payment"].get("cash_amount") is not None:
        base["payment"]["cash_amount"] = float(_money(base["payment"].get("cash_amount")))
    for k in (
        "current_period_taxes",
        "prior_tax_balance",
        "total_tax_liability",
        "actual_tax_withheld",
        "tax_balance_owed",
        "remaining_balance",
        "tax_catch_up_adjustment",
    ):
        base["tax_summary"][k] = float(_money(base["tax_summary"].get(k)))
    if "estimated" in base["tax_summary"]:
        base["tax_summary"]["estimated"] = bool(base["tax_summary"].get("estimated"))

    cat = worker_category or line.get("worker_category")
    # Temp/1099: default paid-full-gross ON and tax-balance section OFF when unset.
    raw_settlement = raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}
    if _is_vendor_receipt_category(cat):
        if "paid_full_gross_without_withholding" not in raw_settlement:
            base["settlement"]["paid_full_gross_without_withholding"] = True
        if "show_tax_payment_section" not in raw:
            base["show_tax_payment_section"] = False

    correction = bool(base["settlement"].get("correction_accounting"))
    basis = line.get("total_amount") if correction and line.get("total_amount") is not None else (
        line.get("gross_amount") or line.get("total_amount")
    )
    gross = float(_money(basis))
    base = reconcile_tax_summary(base)
    if gross > 0 or (correction and basis is not None):
        base = apply_settlement_math(base, gross)
    return base


def sum_employee_deductions(details: dict) -> float:
    ded = details.get("employee_deductions") or {}
    return float(sum(_money(ded.get(k)) for k in EMPLOYEE_DEDUCTION_KEYS))


def sum_employer_taxes(details: dict) -> float:
    er = details.get("employer_taxes") or {}
    return float(sum(_money(er.get(k)) for k in EMPLOYER_TAX_KEYS))


def expected_employer_taxes_for_period(
    conn,
    organization_id: int,
    user_id: int,
    gross: float,
    *,
    worker_name: str = "",
    pay_period_start: Optional[str] = None,
    pay_frequency: Optional[str] = None,
    tax_settings_override: Optional[dict] = None,
) -> dict[str, float]:
    """Canonical employer-tax components for one period gross (engine path)."""
    from backend.w2_payroll_tax_engine import calculate_w2_line_taxes
    from backend import w2_payroll_tax_engine as eng

    orig_fetch = eng.fetch_payroll_tax_settings
    if tax_settings_override:

        def _fetch(conn_, oid):
            base = dict(orig_fetch(conn_, oid) or {})
            base.update(tax_settings_override)
            return base

        eng.fetch_payroll_tax_settings = _fetch
    try:
        calc = calculate_w2_line_taxes(
            conn,
            organization_id,
            int(user_id),
            gross_pay=float(gross or 0),
            pay_period_start=pay_period_start,
            minimum_withholding=True,
            worker_name_snapshot=worker_name or None,
            pay_frequency=pay_frequency,
        )
    finally:
        eng.fetch_payroll_tax_settings = orig_fetch

    if calc.get("tax_calc_status") == "profile_incomplete":
        raise ValueError(calc.get("tax_calc_notes") or "Tax profile incomplete")

    return {
        "er_ss": float(calc.get("employer_social_security") or 0),
        "er_medicare": float(calc.get("employer_medicare") or 0),
        "futa": float(calc.get("futa_estimate") or 0),
        "suta": round(
            float(calc.get("ny_suta_estimate") or 0)
            - float(calc.get("ny_reemployment_estimate") or 0),
            2,
        ),
        "ny_reemploy": float(calc.get("ny_reemployment_estimate") or 0),
        "other": float(calc.get("employer_other_tax_estimate") or 0),
    }


# Cent rounding — employer components must match the engine within one cent.
_EMPLOYER_TAX_CENT_TOL = 0.01


def _employer_component_mismatch(label: str, stored: float, expected: float, gross: float) -> Optional[str]:
    # Compare at cent precision so 43.48 vs 43.49 (float noise / half-up) is within one cent.
    if round(abs(float(stored) - float(expected)), 2) <= _EMPLOYER_TAX_CENT_TOL:
        return None
    return (
        f"Employer {label} ${float(stored):.2f} does not match period calculation "
        f"${float(expected):.2f} for gross ${float(gross):.2f}"
    )


def validate_employer_taxes_for_period(
    conn,
    organization_id: int,
    *,
    user_id: int,
    gross: float,
    details: dict,
    worker_name: str = "",
    pay_period_start: Optional[str] = None,
    pay_frequency: Optional[str] = None,
    worker_category: Optional[str] = None,
    require_reconcile: bool = False,
    tax_settings_override: Optional[dict] = None,
) -> Optional[str]:
    """Compare stored employer taxes to the canonical engine (advisory / tests only).

    Employee and employer tax fields on payout lines are entered by the accountant
    from an external payroll run — this helper is not enforced on save or finalize.
    """
    cat = str(worker_category or "").strip().lower()
    if cat and cat != "w2":
        return None
    gross_f = float(_money(gross))
    if gross_f <= 0:
        return None

    er = (details or {}).get("employer_taxes") or {}
    stored = {k: float(_money(er.get(k))) for k in EMPLOYER_TAX_KEYS}
    stored_total = round(sum(stored.values()), 2)
    if not require_reconcile and stored_total <= _EMPLOYER_TAX_CENT_TOL:
        return None

    from backend.payroll_tax_settings import fetch_payroll_tax_settings

    settings = dict(fetch_payroll_tax_settings(conn, organization_id) or {})
    if tax_settings_override:
        settings.update(tax_settings_override)

    try:
        expected = expected_employer_taxes_for_period(
            conn,
            organization_id,
            int(user_id),
            gross_f,
            worker_name=worker_name,
            pay_period_start=pay_period_start,
            pay_frequency=pay_frequency,
            tax_settings_override=tax_settings_override,
        )
    except ValueError as exc:
        if require_reconcile:
            return str(exc) or "Tax profile incomplete — cannot finalize employer taxes"
        # Draft path: statutory wage-base fallback when profile is incomplete.
        return _validate_employer_taxes_wage_base_fallback(stored, gross_f, settings)

    # Component-level reconciliation to engine taxable wages × rates / caps.
    for label, key in (
        ("SS", "er_ss"),
        ("Medicare", "er_medicare"),
        ("FUTA", "futa"),
        ("other", "other"),
    ):
        msg = _employer_component_mismatch(label, stored[key], expected[key], gross_f)
        if msg:
            return msg

    # SUTA + NY re-employ may be packaged with RSF folded into ``suta``.
    stored_suta_all = round(stored["suta"] + stored["ny_reemploy"], 2)
    expected_suta_all = round(
        float(expected.get("suta") or 0) + float(expected.get("ny_reemploy") or 0), 2
    )
    suta_rate = settings.get("ny_suta_rate")
    if suta_rate in (None, ""):
        if stored_suta_all > _EMPLOYER_TAX_CENT_TOL and expected_suta_all <= _EMPLOYER_TAX_CENT_TOL:
            return (
                f"Employer SUTA ${stored_suta_all:.2f} is set but NY SUTA rate is not "
                f"configured and period calculation is ${expected_suta_all:.2f}"
            )
    else:
        msg = _employer_component_mismatch(
            "SUTA", stored_suta_all, expected_suta_all, gross_f
        )
        if msg:
            return msg

    expected_total = round(sum(float(expected.get(k) or 0) for k in EMPLOYER_TAX_KEYS), 2)
    if round(abs(stored_total - expected_total), 2) > _EMPLOYER_TAX_CENT_TOL:
        return (
            f"Employer tax total ${stored_total:.2f} does not match period calculation "
            f"${expected_total:.2f} for gross ${gross_f:.2f}"
        )
    return None


def _validate_employer_taxes_wage_base_fallback(
    stored: dict[str, float], gross_f: float, settings: dict
) -> Optional[str]:
    """When the engine cannot run, still reject impossible FICA/FUTA wage bases."""
    ss_rate = float(settings.get("employer_social_security_rate") or 0.062)
    med_rate = float(settings.get("employer_medicare_rate") or 0.0145)
    futa_rate = float(settings.get("futa_rate") or 0.006)
    tol = _EMPLOYER_TAX_CENT_TOL

    if ss_rate > 0:
        implied = stored["er_ss"] / ss_rate
        if abs(implied - gross_f) > max(tol, gross_f * 0.01):
            return (
                f"Employer SS implies wages ${implied:.2f} but period gross is "
                f"${gross_f:.2f}"
            )
    if med_rate > 0:
        expected_med = round(gross_f * med_rate, 2)
        if expected_med > tol and stored["er_medicare"] <= tol:
            return (
                f"Employer Medicare ${stored['er_medicare']:.2f} does not match "
                f"period calculation ${expected_med:.2f} for gross ${gross_f:.2f}"
            )
        if stored["er_medicare"] > tol:
            implied = stored["er_medicare"] / med_rate
            if abs(implied - gross_f) > max(tol, gross_f * 0.01):
                return (
                    f"Employer Medicare implies wages ${implied:.2f} but period gross is "
                    f"${gross_f:.2f}"
                )
    if futa_rate > 0 and stored["futa"] > tol:
        implied = stored["futa"] / futa_rate
        if implied > gross_f + max(tol, gross_f * 0.01):
            return (
                f"Employer FUTA implies wages ${implied:.2f} but period gross is "
                f"${gross_f:.2f}"
            )
    return None


def _effective_prior_tax_balance(prior_balance: float, prior_adj: float) -> float:
    """Prior-period adjustment credits against carryover prior balance (not added on top)."""
    return round(max(0.0, float(prior_balance) - float(prior_adj)), 2)


def _prior_collected_from_pay(settlement: dict) -> float:
    """Prior balance collected from this paycheck (catch-up field or partial prior-period adj.)."""
    catch_up = float(_money(settlement.get("catch_up_withholding")))
    if catch_up > 0:
        return round(catch_up, 2)
    prior_balance = float(_money(settlement.get("prior_unpaid_taxes")))
    prior_adj = float(_money(settlement.get("prior_period_adjustment")))
    if prior_adj <= 0:
        return 0.0
    return round(min(prior_adj, prior_balance), 2)


def _prior_still_owed(
    prior_balance: float,
    effective_prior: float,
    prior_adj: float,
    prior_collected: float,
) -> float:
    """Outstanding prior portion after adj. credit and/or catch-up collection."""
    if prior_adj > 0:
        return round(effective_prior, 2)
    if prior_collected > 0:
        return round(max(0.0, prior_balance - prior_collected), 2)
    return round(effective_prior, 2)


def reconcile_tax_summary(details: dict) -> dict:
    """Compute tax liability vs withheld amounts (catch-up is manager-entered only)."""
    ded = details.get("employee_deductions") or {}
    settlement = dict(details.get("settlement") or {})
    tax_summary = dict(details.get("tax_summary") or {})

    current_period = float(sum(_money(ded.get(k)) for k in EMPLOYEE_DEDUCTION_KEYS))
    prior_balance = float(_money(settlement.get("prior_unpaid_taxes")))
    prior_adj = float(_money(settlement.get("prior_period_adjustment")))
    effective_prior = _effective_prior_tax_balance(prior_balance, prior_adj)
    prior_collected = _prior_collected_from_pay(settlement)
    paid_full_gross = bool(settlement.get("paid_full_gross_without_withholding"))
    if paid_full_gross:
        settlement["catch_up_withholding"] = 0.0

    actual_withheld = float(_money(settlement.get("amount_withheld")))
    total_liability = round(current_period + effective_prior, 2)

    if paid_full_gross:
        period_balance = round(current_period, 2)
        prior_still = _prior_still_owed(
            prior_balance, effective_prior, prior_adj, prior_collected
        )
        remaining = round(prior_still + period_balance, 2)
    else:
        withheld_for_current = round(
            min(current_period, max(0.0, actual_withheld - prior_collected)),
            2,
        )
        period_balance = round(current_period - withheld_for_current, 2)
        prior_still = _prior_still_owed(
            prior_balance, effective_prior, prior_adj, prior_collected
        )
        remaining = round(prior_still + period_balance, 2)
    settlement["tax_balance_owed"] = period_balance

    tax_summary.update(
        {
            "current_period_taxes": current_period,
            "prior_tax_balance": prior_balance,
            "total_tax_liability": total_liability,
            "actual_tax_withheld": actual_withheld,
            "tax_balance_owed": period_balance,
            "remaining_balance": remaining,
            "tax_catch_up_adjustment": prior_collected,
        }
    )
    details["settlement"] = settlement
    details["tax_summary"] = tax_summary
    return details


def fetch_carryover_prior_tax_balance(
    conn,
    organization_id: int,
    user_id: int,
    *,
    exclude_batch_id: Optional[int] = None,
) -> float:
    """Remaining estimated tax balance from the employee's latest finalized payout line."""
    c = conn.cursor(dictionary=True)
    params: list[Any] = [int(organization_id), int(user_id)]
    exclude_sql = ""
    if exclude_batch_id is not None:
        exclude_sql = "AND pb.id <> %s"
        params.append(int(exclude_batch_id))
    c.execute(
        f"""
        SELECT pbl.payout_details_json
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pb.organization_id = %s
          AND pbl.user_id = %s
          AND pb.payout_details_finalized_at IS NOT NULL
          {exclude_sql}
        ORDER BY pb.payout_details_finalized_at DESC, pbl.id DESC
        LIMIT 1
        """,
        tuple(params),
    )
    row = c.fetchone()
    if not row:
        return 0.0
    raw = _parse_json_blob(row.get("payout_details_json"))
    tax_summary = raw.get("tax_summary") or {}
    settlement = raw.get("settlement") or {}
    remaining = float(tax_summary.get("remaining_balance") or 0)
    if remaining > 0:
        return round(remaining, 2)
    return round(float(settlement.get("tax_balance_owed") or 0), 2)


def apply_carryover_prior_tax_balance(
    conn,
    organization_id: int,
    batch_id: int,
    line: dict,
    details: dict,
) -> dict:
    """Default prior_unpaid_taxes from last finalized remaining balance when unset."""
    settlement = dict(details.get("settlement") or {})
    if float(_money(settlement.get("prior_unpaid_taxes"))) > 0:
        return details
    uid = line.get("user_id")
    if not uid:
        return details
    carry = fetch_carryover_prior_tax_balance(
        conn,
        organization_id,
        int(uid),
        exclude_batch_id=int(batch_id),
    )
    if carry <= 0:
        return details
    settlement["prior_unpaid_taxes"] = carry
    out = dict(details)
    out["settlement"] = settlement
    gross = float(_money(line.get("gross_amount") or line.get("total_amount") or 0))
    out = reconcile_tax_summary(out)
    if gross > 0:
        out = apply_settlement_math(out, gross)
    return out


@rollback_on_failure
def refresh_carryover_prior_tax_balances(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    actor_id: int,
    line_ids: Optional[list[int]] = None,
) -> dict:
    """Replace stale prior_unpaid_taxes with each worker's latest finalized remaining balance."""
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before refreshing prior balances")
    if batch.get("payout_details_finalized_at"):
        raise ValueError("Payout details are finalized — prior balances are locked")
    require_no_payment_history(batch, "Enter balance changes manually in the audited correction workflow.")

    rows = batch["lines"]
    want = {int(x) for x in (line_ids or [])} if line_ids else None
    updater = conn.cursor()
    refreshed: list[dict[str, Any]] = []
    updated = 0

    for row in rows:
        lid = int(row["id"])
        if want is not None and lid not in want:
            continue
        uid = row.get("user_id")
        if not uid:
            continue
        carry = fetch_carryover_prior_tax_balance(
            conn,
            int(organization_id),
            int(uid),
            exclude_batch_id=int(batch_id),
        )
        details = parse_line_payout_details(row)
        settlement = dict(details.get("settlement") or {})
        old_prior = round(float(_money(settlement.get("prior_unpaid_taxes"))), 2)
        new_prior = round(float(carry), 2)
        if old_prior == new_prior:
            continue
        settlement["prior_unpaid_taxes"] = new_prior
        details["settlement"] = settlement
        gross = float(_money(row.get("gross_amount") or row.get("total_amount") or 0))
        details = reconcile_tax_summary(details)
        if gross > 0:
            details = apply_settlement_math(details, gross)
        updater.execute(
            """
            UPDATE payout_batch_lines SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s
            """,
            (
                json.dumps(details),
                lid,
                int(batch_id),
                int(organization_id),
            ),
        )
        refreshed.append(
            {
                "line_id": lid,
                "worker_name": str(row.get("worker_name_snapshot") or ""),
                "prior_before": old_prior,
                "prior_after": new_prior,
            }
        )
        updated += 1

    if updated:
        events = _audit_append(
            batch,
            "prior_balances_refreshed",
            actor_id,
            f"{updated} line(s)",
        )
        updater.execute(
            """
            UPDATE payout_batches SET payout_details_audit_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND organization_id=%s
            """,
            (audit_json_with_events(batch, events), int(batch_id), int(organization_id)),
        )
    conn.commit()

    out = get_payout_batch_details(conn, organization_id, batch_id) or {}
    out["prior_balance_refresh"] = {
        "updated": updated,
        "lines": refreshed,
    }
    return out


def _withheld_for_current_period(
    settlement: dict, current_period: float, *, paid_full_gross: bool
) -> float:
    """Current-period withholding taken from this pay (optional manual override)."""
    if paid_full_gross:
        return 0.0
    raw = settlement.get("withheld_from_payment")
    if raw is not None and str(raw).strip() != "":
        return round(min(float(_money(raw)), round(current_period, 2)), 2)
    prior_adj = float(_money(settlement.get("prior_period_adjustment")))
    if prior_adj > 0:
        return 0.0
    return round(current_period, 2)


def apply_settlement_math(details: dict, gross: float) -> dict:
    """Derive withheld and net pay from current taxes + optional catch-up withholding.

    When settlement.preserve_amount_paid is True (e.g. approved OT catch-up), keep the
    recorded amount_paid and set outstanding_balance = gross − amount_paid so a
    partial payment is never rewritten to look fully paid.
    """
    details = reconcile_tax_summary(dict(details))
    settlement = details.get("settlement") or {}
    tax_summary = details.get("tax_summary") or {}
    gross_f = float(_money(gross))
    current_period = float(tax_summary.get("current_period_taxes") or 0)
    paid_full_gross = bool(settlement.get("paid_full_gross_without_withholding"))
    preserve_paid = bool(settlement.get("preserve_amount_paid"))

    if settlement.get("correction_accounting"):
        if paid_full_gross:
            settlement["catch_up_withholding"] = 0.0
            settlement["withheld_from_payment"] = None
            withheld = 0.0
            net = round(gross_f, 2)
        else:
            prior_collected = _prior_collected_from_pay(settlement)
            withheld_current = _withheld_for_current_period(
                settlement, current_period, paid_full_gross=False
            )
            withheld = round(withheld_current + prior_collected, 2)
            net = round(max(0.0, gross_f - withheld), 2)
        settlement["amount_withheld"] = withheld
        from backend.payroll_correction_settlement import stamp_settlement

        settlement = stamp_settlement(settlement, net)
        details["settlement"] = settlement
        return reconcile_tax_summary(details)

    if preserve_paid and settlement.get("amount_paid") is not None:
        paid = round(float(_money(settlement.get("amount_paid"))), 2)
        withheld = round(float(_money(settlement.get("amount_withheld") or 0)), 2)
        settlement["amount_withheld"] = withheld
        settlement["amount_paid"] = paid
        settlement["outstanding_balance"] = round(max(0.0, gross_f - paid), 2)
        settlement["preserve_amount_paid"] = True
        if settlement.get("payment_recorded") not in ("paid", "unpaid"):
            pass
        details["settlement"] = settlement
        return reconcile_tax_summary(details)

    if paid_full_gross:
        settlement["catch_up_withholding"] = 0.0
        settlement["withheld_from_payment"] = None
        withheld = 0.0
        paid = round(gross_f, 2)
    else:
        prior_collected = _prior_collected_from_pay(settlement)
        withheld_current = _withheld_for_current_period(
            settlement, current_period, paid_full_gross=False
        )
        withheld = round(withheld_current + prior_collected, 2)
        paid = round(max(0.0, gross_f - withheld), 2)

    settlement["amount_withheld"] = withheld
    settlement["amount_paid"] = paid
    settlement["outstanding_balance"] = 0.0
    details["settlement"] = settlement
    return reconcile_tax_summary(details)


def compute_tax_withheld_breakdown(details: dict) -> dict[str, float]:
    """Employee tax liability components plus actual withheld and balance fields."""
    details = reconcile_tax_summary(dict(details))
    ded = details.get("employee_deductions") or {}
    settlement = details.get("settlement") or {}
    tax_summary = details.get("tax_summary") or {}
    other = float(_money(ded.get("other1"))) + float(_money(ded.get("other2")))
    prior_adj = float(_money(settlement.get("prior_period_adjustment")))
    components = {
        "federal_income_tax": float(_money(ded.get("fit"))),
        "social_security": float(_money(ded.get("ss"))),
        "medicare": float(_money(ded.get("medicare"))),
        "state_tax": float(_money(ded.get("state"))),
        "local_tax": float(_money(ded.get("local"))),
        "ny_pfml": float(_money(ded.get("other1"))),
        "ny_sdi": float(_money(ded.get("other2"))),
        "other_deduction": other,
        "prior_period_adjustment": prior_adj,
        "total_employee_taxes": float(tax_summary.get("current_period_taxes") or 0),
        "prior_tax_balance": float(tax_summary.get("prior_tax_balance") or 0),
        "total_tax_liability": float(tax_summary.get("total_tax_liability") or 0),
        "actual_tax_withheld": float(tax_summary.get("actual_tax_withheld") or 0),
        "tax_balance_owed": float(tax_summary.get("tax_balance_owed") or 0),
        "remaining_balance": float(tax_summary.get("remaining_balance") or 0),
        "tax_catch_up_adjustment": float(tax_summary.get("tax_catch_up_adjustment") or 0),
        "catch_up_withholding": float(_money(settlement.get("catch_up_withholding"))),
    }
    components["total_tax_withheld"] = components["actual_tax_withheld"]
    return components


def enrich_line_settlement_fields(line: dict, batch: dict, *, legacy_payment_status=True) -> dict:
    """Attach net_paid, tax_withheld, and breakdown for API consumers."""
    row = dict(line)
    details = parse_line_payout_details(row)
    finalized = bool(batch.get("payout_details_finalized_at"))
    row["payout_details_finalized"] = finalized
    if finalized:
        settlement = details.get("settlement") or {}
        payment = details.get("payment") or {}
        gross = float(_money(row.get("gross_amount") or row.get("total_amount") or 0))
        breakdown = compute_tax_withheld_breakdown(details)
        paid_full_gross = bool(settlement.get("paid_full_gross_without_withholding"))
        row["net_paid"] = float(_money(settlement.get("amount_paid")))
        if paid_full_gross:
            row["tax_withheld"] = 0.0
            if row["net_paid"] <= 0 and gross > 0:
                row["net_paid"] = gross
        else:
            row["tax_withheld"] = breakdown["actual_tax_withheld"]
        row["tax_liability"] = breakdown["total_employee_taxes"]
        row["prior_tax_balance"] = breakdown["prior_tax_balance"]
        row["catch_up_withholding"] = float(_money(settlement.get("catch_up_withholding")))
        row["tax_withheld_breakdown"] = json_safe(breakdown)
        row["tax_summary"] = json_safe(details.get("tax_summary") or {})
        row["payment_date"] = payment.get("date") or row.get("payment_date")
        row["payment_method_settlement"] = payment_method_key(details)
        row["payment_method_label"] = _payment_method_label(payment.get("method"))
        if legacy_payment_status:
            from backend.payroll_worker_categories import line_payment_recorded

            recorded = line_payment_recorded(row, details, batch)
            row["payment_recorded"] = recorded
            if recorded == "unpaid":
                row["payment_status"] = "unpaid"
                row["payment_status_label"] = "UNPAID"
    else:
        row["net_paid"] = None
        row["tax_withheld"] = None
        row["tax_withheld_breakdown"] = None
    return row


def sum_employer_taxes(details: dict) -> float:
    er = details.get("employer_taxes") or {}
    return float(sum(_money(er.get(k)) for k in EMPLOYER_TAX_KEYS))


def compute_line_totals(line: dict, details: Optional[dict] = None) -> dict[str, float]:
    details = details or parse_line_payout_details(line)
    details = reconcile_tax_summary(dict(details))
    gross = float(_money(line.get("gross_amount") or line.get("total_amount") or 0))
    emp_ded = sum_employee_deductions(details)
    er_tax = sum_employer_taxes(details)
    catch_up = float(_money((details.get("settlement") or {}).get("catch_up_withholding")))
    net = round(gross - emp_ded - catch_up, 2)
    employer_cost = round(gross + er_tax, 2)
    details = apply_settlement_math(details, gross)
    settlement = details.get("settlement") or {}
    if settlement.get("correction_accounting"):
        from backend.payroll_correction_settlement import stamp_settlement

        settlement = stamp_settlement(settlement, net)
        details["settlement"] = settlement
    tax_summary = details.get("tax_summary") or {}
    amount_paid = float(_money(settlement.get("amount_paid")))
    amount_withheld = float(_money(settlement.get("amount_withheld")))
    outstanding = float(_money(settlement.get("outstanding_balance")))
    prior_unpaid = float(_money(settlement.get("prior_unpaid_taxes")))
    prior_adj = float(_money(settlement.get("prior_period_adjustment")))
    catch_up = float(_money(settlement.get("catch_up_withholding")))
    paid_full_gross = bool(settlement.get("paid_full_gross_without_withholding"))
    net_paid_to_employee = amount_paid if amount_paid > 0 else (gross if paid_full_gross else net)
    return {
        "gross_pay": gross,
        "total_employee_deductions": emp_ded,
        "net_pay": net,
        "net_paid_to_employee": round(net_paid_to_employee, 2),
        "total_employer_taxes": er_tax,
        "employer_cost": employer_cost,
        "amount_paid": amount_paid,
        "amount_withheld": amount_withheld,
        "outstanding_balance": outstanding,
        "prior_unpaid_taxes": prior_unpaid,
        "prior_period_adjustment": prior_adj,
        "current_period_taxes": float(tax_summary.get("current_period_taxes") or emp_ded),
        "prior_tax_balance": float(tax_summary.get("prior_tax_balance") or prior_unpaid),
        "total_tax_liability": float(tax_summary.get("total_tax_liability") or 0),
        "tax_balance_owed": float(tax_summary.get("tax_balance_owed") or 0),
        "remaining_tax_balance": float(tax_summary.get("remaining_balance") or 0),
        "catch_up_withholding": catch_up,
        "tax_catch_up_adjustment": float(tax_summary.get("tax_catch_up_adjustment") or 0),
        "paid_full_gross_without_withholding": paid_full_gross,
        "correction_accounting": bool(settlement.get("correction_accounting")),
        "corrected_net": float(_money(settlement.get("corrected_net") or net))
        if settlement.get("correction_accounting")
        else net,
        "cumulative_amount_paid": float(
            _money(settlement.get("cumulative_amount_paid") or amount_paid)
        ),
        "remaining_due": float(_money(settlement.get("remaining_due") or outstanding)),
        "overpayment": float(_money(settlement.get("overpayment") or 0)),
        "payment_history": list(settlement.get("payment_history") or []),
    }


# Categories whose finalized document is a vendor-branded Contractor Invoice &
# Payment Receipt (replaces the paystub entirely). W-2 keeps official paystubs.
from backend.payroll_worker_categories import VENDOR_RECEIPT_CATEGORIES


def _is_vendor_receipt_category(worker_category: Optional[str]) -> bool:
    from backend.payroll_worker_categories import is_vendor_receipt_category

    return is_vendor_receipt_category(worker_category)


def apply_vendor_receipt_detail_defaults(
    details: dict, worker_category: Optional[str], *, force: bool = False
) -> dict:
    """Temp / 1099 / Try Out defaults: paid full gross ON, show tax balance on paystub OFF.

    When force=True (backfill), always write the defaults. Otherwise only fill
    missing keys so explicit user edits are preserved on new drafts.
    """
    if not _is_vendor_receipt_category(worker_category):
        return details
    out = dict(details or {})
    settlement = dict(out.get("settlement") or {})
    if force or "paid_full_gross_without_withholding" not in settlement:
        settlement["paid_full_gross_without_withholding"] = True
    out["settlement"] = settlement
    if force or "show_tax_payment_section" not in out:
        out["show_tax_payment_section"] = False
    return out


def batch_uses_vendor_receipt(batch: dict) -> bool:
    return _is_vendor_receipt_category(batch.get("worker_category"))


def backfill_vendor_receipt_settlement_defaults(
    conn,
    organization_id: int,
    *,
    apply: bool = False,
    batch_ids: Optional[list[int]] = None,
) -> dict:
    """Force temp/1099 settlement defaults on all matching lines (incl. finalized).

    Sets paid_full_gross_without_withholding=True and show_tax_payment_section=False,
    then recomputes settlement math so amount_paid/withheld stay consistent.
    Preserves vendor snapshots and other payout_details keys.
    """
    ensure_payout_details_columns(conn.cursor())
    c = conn.cursor(dictionary=True)
    params: list[Any] = [int(organization_id)]
    batch_filter = ""
    if batch_ids:
        placeholders = ",".join(["%s"] * len(batch_ids))
        batch_filter = f" AND pb.id IN ({placeholders})"
        params.extend(int(x) for x in batch_ids)
    c.execute(
        f"""
        SELECT
          pbl.id AS line_id,
          pbl.batch_id,
          pbl.gross_amount,
          pbl.total_amount,
          pbl.payout_details_json,
          pb.batch_name,
          pb.worker_category,
          pb.status AS batch_status,
          pb.payout_details_finalized_at
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pb.organization_id = %s
          AND pb.worker_category IN ('temp', 'contractor_1099', 'tryout')
          {batch_filter}
        ORDER BY pb.id, pbl.id
        """,
        tuple(params),
    )
    rows = c.fetchall() or []
    report: dict[str, Any] = {
        "organization_id": int(organization_id),
        "apply": bool(apply),
        "scanned": len(rows),
        "changed": 0,
        "unchanged": 0,
        "lines": [],
    }
    updater = conn.cursor()
    for row in rows:
        cat = row.get("worker_category")
        gross = float(_money(row.get("gross_amount") or row.get("total_amount") or 0))
        before = parse_line_payout_details(row, worker_category=cat)
        after = apply_vendor_receipt_detail_defaults(before, cat, force=True)
        after = reconcile_tax_summary(after)
        if gross > 0:
            after = apply_settlement_math(after, gross)
        before_flags = {
            "paid_full_gross_without_withholding": bool(
                (before.get("settlement") or {}).get("paid_full_gross_without_withholding")
            ),
            "show_tax_payment_section": bool(before.get("show_tax_payment_section")),
            "amount_paid": float(_money((before.get("settlement") or {}).get("amount_paid"))),
            "amount_withheld": float(
                _money((before.get("settlement") or {}).get("amount_withheld"))
            ),
        }
        after_flags = {
            "paid_full_gross_without_withholding": bool(
                (after.get("settlement") or {}).get("paid_full_gross_without_withholding")
            ),
            "show_tax_payment_section": bool(after.get("show_tax_payment_section")),
            "amount_paid": float(_money((after.get("settlement") or {}).get("amount_paid"))),
            "amount_withheld": float(
                _money((after.get("settlement") or {}).get("amount_withheld"))
            ),
        }
        changed = before_flags != after_flags or json.dumps(
            before, sort_keys=True, default=str
        ) != json.dumps(after, sort_keys=True, default=str)
        entry = {
            "line_id": int(row["line_id"]),
            "batch_id": int(row["batch_id"]),
            "batch_name": row.get("batch_name"),
            "batch_status": row.get("batch_status"),
            "finalized": bool(row.get("payout_details_finalized_at")),
            "worker_category": cat,
            "before": before_flags,
            "after": after_flags,
            "changed": changed,
        }
        report["lines"].append(entry)
        if not changed:
            report["unchanged"] += 1
            continue
        report["changed"] += 1
        if apply:
            updater.execute(
                """
                UPDATE payout_batch_lines
                SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
                WHERE id=%s AND batch_id=%s AND organization_id=%s
                """,
                (
                    json.dumps(after),
                    int(row["line_id"]),
                    int(row["batch_id"]),
                    int(organization_id),
                ),
            )
    if apply and report["changed"]:
        conn.commit()
    return report


def batch_document_mode(batch: dict) -> str:
    raw = batch.get("document_mode")
    if raw is None or str(raw).strip() == "":
        if str(batch.get("worker_category") or "") == "contractor_1099":
            return "payment_receipt"
        return DEFAULT_DOCUMENT_MODE
    mode = str(raw).strip().lower()
    if mode not in DOCUMENT_MODES:
        return DEFAULT_DOCUMENT_MODE
    return mode


def payment_method_key(details: dict) -> str:
    payment = details.get("payment") or {}
    return str(payment.get("method") or "direct_deposit").strip().lower()


def is_cash_payment(details: dict) -> bool:
    return payment_method_key(details) == "cash"


def line_uses_payment_receipt(batch: dict, details: dict) -> bool:
    if batch_document_mode(batch) == "payment_receipt":
        return True
    return bool(details.get("use_payment_receipt"))


def receipt_required_for_line(details: dict) -> bool:
    return is_cash_payment(details)


def _default_payment_date(batch: dict) -> str:
    return str(batch.get("pay_period_end") or batch.get("pay_period_start") or "").strip()


def apply_payment_defaults(batch: dict, details: dict) -> dict:
    """Fill missing payment date from pay period end when method is set or cash receipt required."""
    out = dict(details)
    payment = dict(out.get("payment") or {})
    needs_date = receipt_required_for_line(out) or str(payment.get("method") or "").strip()
    if needs_date and not str(payment.get("date") or "").strip():
        default = _default_payment_date(batch)
        if default:
            payment["date"] = default
    out["payment"] = payment
    return out


def finalize_blockers(batch: dict, lines: list[dict]) -> list[str]:
    from backend.payroll_status_display import can_finalize_payout_details

    if batch.get("payout_details_finalized_at"):
        return ["Payout details already finalized"]
    if not can_finalize_payout_details(batch):
        return ["Batch is not ready to finalize payout details"]
    blockers: list[str] = []
    from backend.payroll_worker_categories import is_payment_vendor_name, is_vendor_receipt_category

    for ln in lines:
        details = ln.get("payout_details") or parse_line_payout_details(ln)
        name = ln.get("worker_name_snapshot") or ln.get("id")
        if str(ln.get("line_status") or "").lower() in PAYSTUB_YTD_EXCLUDED_BATCH_STATUSES:
            continue
        if is_vendor_receipt_category(batch.get("worker_category")):
            vendor = details.get("vendor") if isinstance(details.get("vendor"), dict) else None
            vendor_name = (vendor or {}).get("name") or (ln.get("vendor") or {}).get("name")
            vendor_id = ln.get("vendor_id")
            if not vendor_id and not vendor_name:
                blockers.append(f"Vendor is required for {name}")
            elif vendor_name and not is_payment_vendor_name(vendor_name):
                blockers.append(f"Vendor must be VeeWash or Washmate for {name}")
    return blockers


def can_generate_paystub_for_line(batch: dict, details: dict, *, preview: bool = False) -> bool:
    # Temp/1099 never get a paystub — they get the vendor receipt instead.
    if batch_uses_vendor_receipt(batch):
        return False
    if line_uses_payment_receipt(batch, details):
        return False
    if preview:
        return batch_ready_for_payout_details(batch)
    return bool(batch.get("payout_details_finalized_at"))


def can_generate_vendor_receipt_for_line(
    batch: dict, details: dict, *, preview: bool = False
) -> bool:
    """Vendor receipt is the finalized document for temp/1099/tryout (preview when ready)."""
    if not batch_uses_vendor_receipt(batch):
        return False
    if preview:
        return batch_ready_for_payout_details(batch)
    return bool(batch.get("payout_details_finalized_at"))


def can_generate_receipt_for_line(batch: dict, details: dict) -> bool:
    if not batch.get("payout_details_finalized_at"):
        return False
    if batch_document_mode(batch) == "payment_receipt":
        return True
    if line_uses_payment_receipt(batch, details):
        return True
    if receipt_required_for_line(details):
        return True
    if payment_method_key(details) == "check":
        return True
    return False


def line_document_state(batch: dict, line: dict, details: Optional[dict] = None) -> dict[str, Any]:
    details = details or parse_line_payout_details(line)
    uses_vendor_receipt = batch_uses_vendor_receipt(batch)
    if uses_vendor_receipt:
        effective = "vendor_receipt"
    elif line_uses_payment_receipt(batch, details):
        effective = "payment_receipt"
    else:
        effective = "official_paystub"
    vendor_snapshot = None
    if uses_vendor_receipt and isinstance(details, dict):
        v = details.get("vendor")
        if isinstance(v, dict) and v.get("name"):
            vendor_snapshot = json_safe(v)
    return json_safe(
        {
            "effective_type": effective,
            "receipt_available": can_generate_receipt_for_line(batch, details),
            "receipt_required": receipt_required_for_line(details),
            "paystub_available": can_generate_paystub_for_line(batch, details),
            "paystub_preview_available": can_generate_paystub_for_line(
                batch, details, preview=True
            ),
            "vendor_receipt_available": can_generate_vendor_receipt_for_line(batch, details),
            "vendor_receipt_preview_available": can_generate_vendor_receipt_for_line(
                batch, details, preview=True
            ),
            "vendor": vendor_snapshot,
            "use_payment_receipt": bool(details.get("use_payment_receipt")),
        }
    )


def _user_display_meta(conn, user_id: Optional[int]) -> dict[str, str]:
    if not user_id:
        return {"display_name": "", "employee_id": ""}
    chk = conn.cursor()
    select_cols = ["display_name", "username"]
    if table_has_column(chk, "users", "employee_id"):
        select_cols.insert(0, "employee_id")
    c = conn.cursor(dictionary=True)
    c.execute(
        f"SELECT {', '.join(select_cols)} FROM users WHERE id=%s LIMIT 1",
        (int(user_id),),
    )
    row = c.fetchone() or {}
    name = str(row.get("display_name") or row.get("username") or "").strip()
    emp_id = str(row.get("employee_id") or "").strip()
    return {"display_name": name, "employee_id": emp_id}


def _format_organization_address(row: dict) -> list[str]:
    lines: list[str] = []
    street = str(row.get("employer_street") or row.get("address") or "").strip()
    apt = str(row.get("employer_apt") or "").strip()
    if street:
        lines.append(f"{street}, {apt}" if apt else street)
    city = str(row.get("employer_city") or "").strip()
    state = str(row.get("employer_state") or "").strip()
    zip_code = str(row.get("employer_zip") or "").strip()
    locality = ", ".join(p for p in [city, state] if p)
    if zip_code:
        locality = f"{locality} {zip_code}".strip()
    if locality:
        lines.append(locality)
    if not lines and row.get("address"):
        lines.append(str(row.get("address") or "").strip())
    return lines


def _format_us_phone_display(raw: str) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    return str(raw or "").strip()


def _organization_website(row: dict) -> str:
    slug = str(row.get("slug") or "").lower()
    if slug in ORG_WEBSITE_BY_SLUG:
        return ORG_WEBSITE_BY_SLUG[slug]
    email = str(row.get("email") or "").strip()
    if "@" in email:
        domain = email.split("@", 1)[1].strip().lower()
        if domain and "." in domain:
            return domain
    return ""


def _organization_print_branding(conn, organization_id: int, *, logo_height_px: int = 52) -> dict[str, str]:
    """Company name, logo, and compact contact lines for payroll print documents."""
    c = conn.cursor(dictionary=True)
    base_cols = ["slug", "display_name"]
    optional_cols = [
        "logo_url",
        "address",
        "phone",
        "email",
        "employer_street",
        "employer_apt",
        "employer_city",
        "employer_state",
        "employer_zip",
    ]
    cols = list(base_cols)
    for col in optional_cols:
        if table_has_column(c, "organizations", col):
            cols.append(col)
    c.execute(
        f"SELECT {', '.join(cols)} FROM organizations WHERE id=%s LIMIT 1",
        (int(organization_id),),
    )
    row = c.fetchone() or {}
    slug = str(row.get("slug") or "").lower()
    company_name = str(row.get("display_name") or "").strip()
    if not company_name:
        company_name = {
            "veewash": "VeeWash",
            "washpro": "WashPro Inc.",
        }.get(slug, "Payroll")

    logo_url_raw = row.get("logo_url")
    from backend.org_logo_embed import organization_logo_img_html

    logo_html = organization_logo_img_html(
        int(organization_id),
        logo_url_raw,
        company_name,
        height_px=logo_height_px,
    )

    address_lines = _format_organization_address(row)
    phone = _format_us_phone_display(str(row.get("phone") or ""))
    website = _organization_website(row)

    return {
        "company_name": company_name,
        "logo_html": logo_html,
        "address_line": address_lines[0] if address_lines else "",
        "address_line2": address_lines[1] if len(address_lines) > 1 else "",
        "phone_display": phone,
        "website": website,
        "contact_line": " • ".join(p for p in [phone, website] if p),
    }


def _payment_method_label(method: str) -> str:
    key = str(method or "").strip().lower()
    return PAYMENT_METHOD_LABELS.get(key, method or "—")


def enrich_line_with_payout_details(
    line: dict,
    batch: Optional[dict] = None,
    *,
    conn: Optional[Any] = None,
    organization_id: Optional[int] = None,
    batch_id: Optional[int] = None,
) -> dict:
    row = dict(line)
    cat = None
    if batch:
        cat = batch.get("worker_category")
    if not cat:
        cat = row.get("worker_category")
    details = parse_line_payout_details(row, worker_category=cat)
    if (
        conn is not None
        and organization_id is not None
        and batch_id is not None
        and batch
        and not batch.get("payout_details_finalized_at")
    ):
        details = apply_carryover_prior_tax_balance(
            conn, int(organization_id), int(batch_id), row, details
        )
    totals = compute_line_totals(row, details)
    row["payout_details"] = json_safe(details)
    row["payout_totals"] = json_safe(totals)
    if batch:
        if "payout_settlement" not in row:
            row = enrich_line_settlement_fields(row, batch)
        row["document"] = line_document_state(batch, row, details)
        if (
            batch_uses_vendor_receipt(batch)
            and conn is not None
            and organization_id is not None
        ):
            try:
                from backend.payroll_vendors import resolve_line_vendor

                row["vendor"] = resolve_line_vendor(
                    conn, int(organization_id), row, batch
                )
            except Exception:  # pragma: no cover - vendor resolution is best-effort
                row["vendor"] = None
    return json_safe(row)


def _audit_append(
    batch: dict,
    event: str,
    actor_id: int,
    detail: str = "",
    *,
    old_value: Any = None,
    new_value: Any = None,
    reason: str = "",
) -> list:
    audit = _parse_json_blob(batch.get("payout_details_audit_json"))
    events = list(audit["events"]) if isinstance(audit.get("events"), list) else []
    entry: dict[str, Any] = {
        "event": event,
        "actor_id": require_authenticated_actor(actor_id),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "detail": detail,
    }
    if old_value is not None or new_value is not None:
        entry["old_value"] = old_value
        entry["new_value"] = new_value
    if reason:
        entry["reason"] = str(reason).strip()
    events.append(entry)
    return events


def _parse_official_pay_date(raw: Any) -> Optional[str]:
    """Return YYYY-MM-DD or None. Never invents a date from period end."""
    if raw is None:
        return None
    if hasattr(raw, "isoformat"):
        try:
            return raw.isoformat()[:10]
        except Exception:
            return None
    s = str(raw).strip()[:10]
    if not s:
        return None
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None
    return s


def batch_official_pay_date(batch: dict) -> Optional[str]:
    return _parse_official_pay_date(batch.get("official_pay_date"))


def batch_pay_date_missing(batch: dict) -> bool:
    return batch_official_pay_date(batch) is None


def suggested_pay_date_for_ui(batch: dict) -> Optional[str]:
    """Suggestion only — never treated as a confirmed official Pay Date."""
    pe = batch.get("pay_period_end") or batch.get("pay_period_start")
    return _parse_official_pay_date(pe)


def compute_batch_finalize_cost_summary(batch: dict, lines: Optional[list] = None) -> dict:
    """Gross / net / stored employer taxes / total payroll cost for finalize confirmation.

    Total Payroll Cost = Gross + stored employer-side taxes only (no invented burdens).
    Employee withholding is not added on top of gross.
    """
    rows = lines if lines is not None else (batch.get("lines") or [])
    employee_count = len(rows)
    gross_total = 0.0
    net_total = 0.0
    employer_total = 0.0
    for ln in rows:
        details = ln.get("payout_details") or parse_line_payout_details(ln)
        totals = ln.get("payout_totals") or compute_line_totals(ln, details)
        if isinstance(totals, dict):
            gross_total += float(_money(totals.get("gross_pay")))
            net_total += float(
                _money(totals.get("net_paid_to_employee") or totals.get("net_pay"))
            )
            employer_total += float(_money(totals.get("total_employer_taxes")))
        else:
            gross_total += float(_money(ln.get("gross_amount") or ln.get("total_amount")))
            er = details.get("employer_taxes") or {}
            if isinstance(er, dict):
                employer_total += sum(float(_money(v)) for v in er.values())
    gross_total = round(gross_total, 2)
    net_total = round(net_total, 2)
    employer_total = round(employer_total, 2)
    return {
        "employee_count": employee_count,
        "gross_pay": gross_total,
        "net_pay": net_total,
        "employer_taxes": employer_total,
        "total_payroll_cost": round(gross_total + employer_total, 2),
        "pay_period_start": str(batch.get("pay_period_start") or "")[:10],
        "pay_period_end": str(batch.get("pay_period_end") or "")[:10],
        "official_pay_date": batch_official_pay_date(batch),
        "suggested_pay_date": suggested_pay_date_for_ui(batch),
        "pay_date_missing": batch_pay_date_missing(batch),
        "pay_date_note": (
            "The Pay Date determines which monthly payroll report this batch appears in."
        ),
    }


def batch_ready_for_payout_details(batch: dict) -> bool:
    from backend.payroll_status_display import batch_ready_for_payout_details as _ready

    return _ready(batch)


def payout_workflow_state(batch: dict) -> dict[str, Any]:
    st = str(batch.get("status") or "")
    confirmed = batch.get("accountant_payment_confirmed_at")
    finalized = batch.get("payout_details_finalized_at")
    doc_mode = batch_document_mode(batch)
    ready = batch_ready_for_payout_details(batch)
    lines = batch.get("lines") or []
    receipt_required_pending = False
    finalize_blockers_list: list[str] = []
    if ready and not finalized:
        finalize_blockers_list = finalize_blockers(batch, lines)
        for ln in lines:
            details = ln.get("payout_details") or parse_line_payout_details(ln)
            if receipt_required_for_line(details):
                settlement = details.get("settlement") or {}
                payment = details.get("payment") or {}
                if not settlement.get("amount_paid") or not payment.get("date"):
                    receipt_required_pending = True
                    break
    from backend.payroll_status_display import can_finalize_payout_details

    can_finalize = (
        ready
        and not finalized
        and can_finalize_payout_details(batch)
        and not finalize_blockers_list
    )
    can_unfinalize = can_unfinalize_payout_details(batch)
    from backend.payroll_operations import can_delete_payout_batch

    can_delete = can_delete_payout_batch(batch)
    opd = batch_official_pay_date(batch)
    return json_safe(
        {
            "batch_status": st,
            "awaiting_accountant_confirmation": (
                st == "approved_for_payment" and not confirmed and bool(finalized)
            ),
            "accountant_payment_confirmed": bool(confirmed),
            "accountant_payment_confirmed_at": batch.get("accountant_payment_confirmed_at"),
            "accountant_payment_confirmed_by": batch.get("accountant_payment_confirmed_by"),
            "payout_details_finalized": bool(finalized),
            "payout_details_finalized_at": batch.get("payout_details_finalized_at"),
            "payout_details_finalized_by": batch.get("payout_details_finalized_by"),
            "document_mode": doc_mode,
            "can_set_document_mode": ready and not finalized,
            "uses_vendor_receipt": batch_uses_vendor_receipt(batch),
            "paystub_available": (
                bool(finalized)
                and doc_mode == "official_paystub"
                and not batch_uses_vendor_receipt(batch)
            ),
            "paystub_preview_available": (
                ready
                and doc_mode == "official_paystub"
                and not batch_uses_vendor_receipt(batch)
            ),
            "vendor_receipt_available": bool(finalized) and batch_uses_vendor_receipt(batch),
            "vendor_receipt_preview_available": ready and batch_uses_vendor_receipt(batch),
            "payment_receipt_available": bool(finalized) and doc_mode == "payment_receipt",
            "receipt_required_pending": receipt_required_pending,
            "can_edit_details": ready and not finalized and (
                bool(batch.get("correction_reopened_at")) or not batch_has_payment_history(batch)
            ),
            "can_finalize": can_finalize,
            "can_unfinalize": can_unfinalize,
            "can_reopen_paid_for_correction": _can_reopen_payments(batch),
            "can_delete": can_delete,
            "delete_requires_unfinalize": can_delete and bool(finalized),
            "finalize_blockers": finalize_blockers_list,
            "official_pay_date": opd,
            "pay_date_missing": opd is None,
            "pay_date_status": "set" if opd else "missing",
            "suggested_pay_date": suggested_pay_date_for_ui(batch),
            "can_correct_official_pay_date": bool(finalized),
        }
    )


def enrich_batch_payout_details(
    conn,
    organization_id: int,
    batch: dict,
    *,
    enrich_cache: Optional[Any] = None,
    bulk: bool = True,
) -> dict:
    from backend.payroll_workflow import enrich_payout_batch

    lines_in = batch.get("lines") or []
    uids = [int(ln["user_id"]) for ln in lines_in if ln.get("user_id")]
    if enrich_cache is None and bulk and uids:
        from backend.payroll_batch_enrich_cache import build_payroll_batch_enrich_cache

        cat = str(batch.get("worker_category") or "")
        enrich_cache = build_payroll_batch_enrich_cache(
            conn,
            int(organization_id),
            uids,
            include_sick=(cat == "w2"),
        )

    batch = enrich_payout_batch(
        conn, organization_id, batch, enrich_cache=enrich_cache, bulk=bulk
    )
    lines = []
    for ln in batch.get("lines") or []:
        row = dict(ln)
        uid = row.get("user_id")
        if uid and enrich_cache is not None:
            meta = enrich_cache.meta_for(int(uid))
            row["employee_id"] = meta["employee_id"]
        elif uid:
            meta = _user_display_meta(conn, int(uid))
            row["employee_id"] = meta["employee_id"]
        lines.append(
            enrich_line_with_payout_details(
                row,
                batch,
                conn=conn,
                organization_id=int(organization_id),
                batch_id=int(batch.get("id") or 0),
            )
        )
    batch["lines"] = lines
    batch["payout_workflow"] = payout_workflow_state(batch)
    batch["official_pay_date"] = batch_official_pay_date(batch)
    batch["pay_date_missing"] = batch_pay_date_missing(batch)
    batch["pay_date_status"] = "set" if batch["official_pay_date"] else "missing"
    batch["suggested_pay_date"] = suggested_pay_date_for_ui(batch)
    batch["finalize_cost_summary"] = compute_batch_finalize_cost_summary(batch, lines)
    from backend.payroll_status_display import enrich_batch_payroll_display

    batch = enrich_batch_payroll_display(batch)
    audit = _parse_json_blob(batch.get("payout_details_audit_json"))
    batch["payout_details_audit"] = audit.get("events") or []
    return json_safe(batch)

def list_accountant_payment_queue(
    conn, organization_id: int, *, worker_category: Optional[str] = None
) -> list[dict]:
    ensure_payout_details_columns(conn.cursor())
    c = conn.cursor(dictionary=True)
    q = """
        SELECT * FROM payout_batches
        WHERE organization_id = %s
          AND status IN ('approved_for_payment', 'paid', 'closed')
          AND accountant_payment_confirmed_at IS NULL
    """
    params: list[Any] = [int(organization_id)]
    if worker_category:
        q += " AND worker_category = %s"
        params.append(str(worker_category))
    q += " ORDER BY pay_period_start DESC, id DESC"
    c.execute(q, tuple(params))
    rows = [dict(row) for row in c.fetchall() or []]
    from backend.payroll_operations import attach_list_payment_facts
    from backend.payroll_status_display import enrich_list_item_payroll_display

    attach_list_payment_facts(c, organization_id, rows)
    out = []
    for item in rows:
        item["payout_workflow"] = payout_workflow_state(item)
        enrich_list_item_payroll_display(item)
        out.append(json_safe(item))
    return out


def get_payout_batch_details(conn, organization_id: int, batch_id: int) -> Optional[dict]:
    """Load batch details with a single enrichment pass (no double enrich)."""
    from backend.payroll_operations import _fetch_payout_batch_core
    from backend.payroll_workflow import backfill_batch_line_rates

    batch = _fetch_payout_batch_core(conn, organization_id, batch_id)
    if not batch:
        return None
    if backfill_batch_line_rates(conn, organization_id, batch):
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM payout_batch_lines WHERE batch_id=%s ORDER BY worker_name_snapshot",
            (int(batch_id),),
        )
        batch["lines"] = [json_safe(r) for r in c.fetchall() or []]
    return enrich_batch_payout_details(conn, organization_id, batch)


def _filter_batches_by_history_range(batches: list[dict], range_key: str) -> list[dict]:
    """Mirror AccountantEmployeePaystubsPanel.filterBatchesByRange (ET calendar year)."""
    from backend.business_time import business_today

    year = business_today().year
    key = str(range_key or "this_year").strip().lower()
    if key == "this_year":
        return [
            b
            for b in batches
            if str(b.get("pay_period_end") or "")[:4] == str(year)
        ]
    if key == "last_year":
        return [
            b
            for b in batches
            if str(b.get("pay_period_end") or "")[:4] == str(year - 1)
        ]
    if key == "last_5":
        return batches[:5]
    if key == "last_10":
        return batches[:10]
    return batches


def list_employee_payroll_history(
    conn,
    organization_id: int,
    user_id: int,
    *,
    range_key: str = "this_year",
    worker_category: Optional[str] = None,
    batch_id: Optional[int] = None,
) -> list[dict]:
    """Payroll-document history for one worker — no all-batch fan-out.

    Returns enriched lines (same fields as batch ``/details`` lines) scoped to
    ``user_id``, with batch/pay-period associations attached.
    """
    from backend.payroll_batch_enrich_cache import build_payroll_batch_enrich_cache
    from backend.payroll_operations import ensure_payout_batches_tables
    from backend.payroll_workflow import ACCOUNTANT_VISIBLE_STATUSES

    ensure_payout_batches_tables(conn.cursor())
    ensure_payout_details_columns(conn.cursor())
    uid = int(user_id)
    oid = int(organization_id)
    cat = str(worker_category or "").strip()
    statuses = sorted(ACCOUNTANT_VISIBLE_STATUSES)
    ph = ",".join(["%s"] * len(statuses))
    params: list[Any] = [oid, uid, *statuses]
    cat_sql = ""
    if cat and cat != "all":
        cat_sql = " AND b.worker_category=%s"
        params.append(cat)
    batch_sql = ""
    if batch_id:
        batch_sql = " AND b.id=%s"
        params.append(int(batch_id))

    c = conn.cursor(dictionary=True)
    # One join load: worker lines + batch header fields needed for document/settlement.
    c.execute(
        f"""
        SELECT
          l.*,
          b.id AS _batch_id,
          b.batch_name AS _batch_name,
          b.worker_category AS _batch_worker_category,
          b.pay_period_start AS _pay_period_start,
          b.pay_period_end AS _pay_period_end,
          b.status AS _batch_status,
          b.payout_details_finalized_at AS _payout_details_finalized_at,
          b.document_mode AS _document_mode,
          b.accountant_payment_confirmed_at AS _accountant_payment_confirmed_at
        FROM payout_batch_lines l
        JOIN payout_batches b
          ON b.id = l.batch_id AND b.organization_id = l.organization_id
        WHERE b.organization_id=%s
          AND l.user_id=%s
          AND b.status IN ({ph})
          {cat_sql}
          {batch_sql}
        ORDER BY b.pay_period_end DESC, b.id DESC, l.worker_name_snapshot ASC
        """,
        tuple(params),
    )
    joined = [json_safe(r) for r in c.fetchall() or []]
    if not joined:
        return []

    # Group into batch stubs (preserve period DESC order from SQL).
    by_batch: dict[int, dict] = {}
    batch_order: list[int] = []
    for row in joined:
        bid = int(row["_batch_id"])
        if bid not in by_batch:
            by_batch[bid] = {
                "id": bid,
                "batch_name": row.get("_batch_name"),
                "worker_category": row.get("_batch_worker_category"),
                "pay_period_start": row.get("_pay_period_start"),
                "pay_period_end": row.get("_pay_period_end"),
                "status": row.get("_batch_status"),
                "payout_details_finalized_at": row.get("_payout_details_finalized_at"),
                "document_mode": row.get("_document_mode"),
                "accountant_payment_confirmed_at": row.get(
                    "_accountant_payment_confirmed_at"
                ),
                "lines": [],
            }
            batch_order.append(bid)
        line = {
            k: v
            for k, v in row.items()
            if not str(k).startswith("_")
        }
        by_batch[bid]["lines"].append(line)

    batch_headers = [
        {
            "id": bid,
            "pay_period_end": by_batch[bid].get("pay_period_end"),
            "worker_category": by_batch[bid].get("worker_category"),
        }
        for bid in batch_order
    ]
    keep_ids = {
        int(b["id"]) for b in _filter_batches_by_history_range(batch_headers, range_key)
    }
    if not keep_ids:
        return []

    enrich_cache = build_payroll_batch_enrich_cache(
        conn,
        oid,
        [uid],
        include_sick=any(
            str(by_batch[bid].get("worker_category") or "") == "w2"
            for bid in keep_ids
        ),
    )

    out: list[dict] = []
    for bid in batch_order:
        if bid not in keep_ids:
            continue
        batch = by_batch[bid]
        for ln in batch.get("lines") or []:
            row = dict(ln)
            meta = enrich_cache.meta_for(uid)
            row["employee_id"] = meta["employee_id"]
            rate_info = enrich_cache.rate_info_for(conn, uid)
            row["worker_category_label"] = rate_info.get("worker_category_label")
            row["payment_method"] = row.get("payment_method") or rate_info.get(
                "payment_method"
            )
            if str(batch.get("worker_category") or "") == "w2":
                sb = enrich_cache.sick_for(uid) or {}
                row["sick_balance_hours"] = sb.get("balance_hours")
                row["sick_hours_accrued_ytd"] = sb.get("ytd_accrued_hours")
                row["sick_hours_used_ytd"] = sb.get("ytd_used_hours")
            row = enrich_line_with_payout_details(
                row,
                batch,
                conn=conn,
                organization_id=oid,
                batch_id=bid,
            )
            row["batch_id"] = bid
            row["batch_name"] = batch.get("batch_name")
            row["worker_category"] = batch.get("worker_category")
            row["pay_period_start"] = batch.get("pay_period_start")
            row["pay_period_end"] = batch.get("pay_period_end")
            row["batch_status"] = batch.get("status")
            out.append(json_safe(row))

    out.sort(key=lambda r: str(r.get("worker_name_snapshot") or ""))
    out.sort(key=lambda r: str(r.get("pay_period_end") or ""), reverse=True)
    return out


def infer_pay_frequency_from_batch(batch: dict) -> str:
    """Infer weekly vs biweekly from pay period length."""
    start = batch.get("pay_period_start")
    end = batch.get("pay_period_end")
    try:
        from datetime import datetime

        d0 = datetime.strptime(str(start)[:10], "%Y-%m-%d")
        d1 = datetime.strptime(str(end)[:10], "%Y-%m-%d")
        days = (d1 - d0).days + 1
        if days <= 8:
            return "weekly"
        if days <= 16:
            return "biweekly"
    except (TypeError, ValueError):
        pass
    return "weekly"


def build_estimated_payout_details_patch(
    conn,
    organization_id: int,
    user_id: int,
    gross: float,
    *,
    worker_name: str = "",
    pay_period_start: Optional[str] = None,
    pay_frequency: Optional[str] = None,
) -> dict[str, Any]:
    """Estimated employee/employer taxes for payout_details_json (accountant may override)."""
    from backend.w2_payroll_tax_engine import calculate_w2_line_taxes

    calc = calculate_w2_line_taxes(
        conn,
        organization_id,
        int(user_id),
        gross_pay=float(gross or 0),
        pay_period_start=pay_period_start,
        minimum_withholding=True,
        worker_name_snapshot=worker_name or None,
        pay_frequency=pay_frequency,
    )
    if calc.get("tax_calc_status") == "profile_incomplete":
        raise ValueError(calc.get("tax_calc_notes") or "Tax profile incomplete")

    medicare = float(calc.get("medicare_employee") or 0) + float(
        calc.get("additional_medicare_employee") or 0
    )
    employee_deductions = {
        "fit": float(calc.get("federal_withholding_estimate") or 0),
        "ss": float(calc.get("social_security_employee") or 0),
        "medicare": round(medicare, 2),
        "state": float(calc.get("ny_state_withholding_estimate") or 0),
        "local": float(calc.get("nyc_withholding_estimate") or 0),
        "other1": float(calc.get("ny_pfl_deduction") or 0),
        "other2": float(calc.get("ny_dbl_deduction") or 0),
    }
    employer_taxes = {
        "er_ss": float(calc.get("employer_social_security") or 0),
        "er_medicare": float(calc.get("employer_medicare") or 0),
        "futa": float(calc.get("futa_estimate") or 0),
        "suta": round(
            float(calc.get("ny_suta_estimate") or 0)
            - float(calc.get("ny_reemployment_estimate") or 0),
            2,
        ),
        "ny_reemploy": float(calc.get("ny_reemployment_estimate") or 0),
        "other": float(calc.get("employer_other_tax_estimate") or 0),
    }
    patch = {
        "employee_deductions": employee_deductions,
        "employer_taxes": employer_taxes,
        "tax_summary": {
            "estimated": True,
            "minimum_withholding": True,
            "calc_notes": str(calc.get("tax_calc_notes") or ""),
        },
    }
    return reconcile_tax_summary(parse_line_payout_details({"payout_details_json": patch}))


@rollback_on_failure
def estimate_payout_batch_taxes(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    actor_id: int,
    line_ids: Optional[list[int]] = None,
) -> dict:
    """Auto-fill estimated withholding on batch lines (editable until finalize)."""
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before estimating taxes")
    if batch.get("payout_details_finalized_at"):
        raise ValueError("Payout details are finalized — estimates are locked")
    require_no_payment_history(batch, "Enter tax changes manually in the audited correction workflow.")

    pay_freq = infer_pay_frequency_from_batch(batch)
    rows = batch["lines"]
    want = {int(x) for x in (line_ids or [])} if line_ids else None
    updated = 0
    for row in rows:
        lid = int(row["id"])
        if want is not None and lid not in want:
            continue
        gross = float(_money(row.get("gross_amount") or row.get("total_amount") or 0))
        if gross <= 0 or not row.get("user_id"):
            continue
        existing = parse_line_payout_details(row)
        estimate = build_estimated_payout_details_patch(
            conn,
            organization_id,
            int(row["user_id"]),
            gross,
            worker_name=str(row.get("worker_name_snapshot") or ""),
            pay_period_start=str(batch.get("pay_period_start") or ""),
            pay_frequency=pay_freq,
        )
        merged = dict(existing)
        merged["employee_deductions"] = estimate["employee_deductions"]
        merged["employer_taxes"] = estimate["employer_taxes"]
        merged["tax_summary"] = {
            **(merged.get("tax_summary") or {}),
            **(estimate.get("tax_summary") or {}),
            "estimated": True,
        }
        merged = apply_settlement_math(merged, gross)
        from backend.payroll_other_earnings import copy_other_earnings_fields

        copy_other_earnings_fields(_parse_json_blob(row.get("payout_details_json")), merged)
        merged["other_earnings_tax_review_required"] = False
        c2 = conn.cursor()
        c2.execute(
            """UPDATE payout_batch_lines SET payout_details_json=%s
               WHERE id=%s AND batch_id=%s AND organization_id=%s""",
            (json.dumps(merged), lid, int(batch_id), int(organization_id)),
        )
        updated += 1

    events = _audit_append(batch, "tax_estimates_applied", actor_id, f"{updated} lines")
    c3 = conn.cursor()
    c3.execute(
        """
        UPDATE payout_batches SET payout_details_audit_json=%s, updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (audit_json_with_events(batch, events), int(batch_id), int(organization_id)),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


def _merge_line_details(existing: dict, patch: dict, *, gross: float = 0) -> dict:
    base = parse_line_payout_details(
        {
            "payout_details_json": existing,
            "gross_amount": gross,
            "total_amount": gross,
        }
    )
    for section in ("employee_deductions", "employer_taxes", "payment", "settlement", "tax_summary"):
        if section in patch and isinstance(patch[section], dict):
            for key, val in patch[section].items():
                if key in base[section]:
                    if section == "settlement" and key == "paid_full_gross_without_withholding":
                        base[section][key] = bool(val)
                    elif section == "settlement" and key == "payment_recorded":
                        from backend.payroll_worker_categories import normalize_payment_recorded

                        rec = normalize_payment_recorded(val)
                        if rec:
                            base[section][key] = rec
                        else:
                            base[section].pop("payment_recorded", None)
                    elif section == "settlement" and key == "withheld_from_payment":
                        if val is None or str(val).strip() == "":
                            base[section][key] = None
                        else:
                            base[section][key] = float(_money(val))
                    elif section == "tax_summary" and key == "estimated":
                        base[section][key] = bool(val)
                    elif section in ("employee_deductions", "employer_taxes", "settlement", "tax_summary"):
                        base[section][key] = float(_money(val))
                    else:
                        base[section][key] = val
    if "paid_full_gross_without_withholding" in (patch.get("settlement") or {}):
        base["settlement"]["paid_full_gross_without_withholding"] = bool(
            patch["settlement"]["paid_full_gross_without_withholding"]
        )
    if "estimated" in (patch.get("tax_summary") or {}):
        base["tax_summary"]["estimated"] = bool(patch["tax_summary"]["estimated"])
    if "use_payment_receipt" in patch:
        base["use_payment_receipt"] = bool(patch.get("use_payment_receipt"))
    if "show_tax_payment_section" in patch:
        base["show_tax_payment_section"] = bool(patch.get("show_tax_payment_section"))
    if "employee_note" in patch:
        base["employee_note"] = str(patch.get("employee_note") or "").strip()
    from backend.payroll_other_earnings import copy_other_earnings_fields

    copy_other_earnings_fields(existing if isinstance(existing, dict) else {}, base)
    copy_other_earnings_fields(patch, base)
    if "other_earnings_description" in base:
        base["other_earnings_description"] = str(base.get("other_earnings_description") or "").strip()
    gross_f = float(_money(gross))
    base = reconcile_tax_summary(base)
    if gross_f > 0 or base["settlement"].get("correction_accounting"):
        base = apply_settlement_math(base, gross_f)
    return base


def _persist_line_payment_defaults(
    conn,
    organization_id: int,
    batch_id: int,
    batch: dict,
    lines: list[dict],
) -> int:
    """Write default payment dates onto lines before finalize validation."""
    c = conn.cursor()
    updated = 0
    for ln in lines:
        details = ln.get("payout_details") or parse_line_payout_details(ln)
        merged = apply_payment_defaults(batch, details)
        if merged == details:
            continue
        gross = float(_money(ln.get("gross_amount") or ln.get("total_amount") or 0))
        merged = reconcile_tax_summary(merged)
        if gross > 0:
            merged = apply_settlement_math(merged, gross)
        from backend.payroll_other_earnings import copy_other_earnings_fields

        copy_other_earnings_fields(_parse_json_blob(ln.get("payout_details_json")), merged)
        copy_other_earnings_fields(details, merged)
        c.execute(
            """
            UPDATE payout_batch_lines SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s
            """,
            (
                json.dumps(merged),
                int(ln["id"]),
                int(batch_id),
                int(organization_id),
            ),
        )
        updated += 1
    return updated


def _persist_line_vendor_snapshots(
    conn,
    organization_id: int,
    batch_id: int,
    batch: dict,
    lines: list[dict],
) -> int:
    """Freeze the resolved vendor branding onto each temp/1099 line before finalize."""
    if not batch_uses_vendor_receipt(batch):
        return 0
    from backend.payroll_vendors import (
        resolve_line_vendor,
        vendor_snapshot_for_finalize,
    )

    c = conn.cursor()
    updated = 0
    for ln in lines:
        details = _parse_json_blob(ln.get("payout_details_json"))
        if isinstance(details.get("vendor"), dict) and details["vendor"].get("name"):
            continue  # already snapshotted
        vendor = resolve_line_vendor(conn, int(organization_id), ln, batch)
        snapshot = vendor_snapshot_for_finalize(vendor)
        if not snapshot:
            continue
        merged = dict(details)
        merged["vendor"] = snapshot
        c.execute(
            """
            UPDATE payout_batch_lines SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s
            """,
            (
                json.dumps(merged),
                int(ln["id"]),
                int(batch_id),
                int(organization_id),
            ),
        )
        updated += 1
    return updated


@rollback_on_failure
def _other_earnings_request(item: dict, patch: dict) -> tuple[bool, Any, Any, Any]:
    sources = (item, patch)
    present = False
    amount = description = confirmed = None
    for source in sources:
        if not isinstance(source, dict):
            continue
        if "other_earnings_amount" in source or "bonus_tip_amount" in source:
            present = True
            amount = source.get("other_earnings_amount", source.get("bonus_tip_amount"))
        if "other_earnings_description" in source:
            present = True
            description = source.get("other_earnings_description")
        if "other_earnings_discretionary_confirmed" in source:
            present = True
            confirmed = source.get("other_earnings_discretionary_confirmed")
    return present, amount, description, confirmed


def _apply_other_earnings_save(
    conn,
    organization_id: int,
    batch_id: int,
    row_dict: dict,
    raw: dict,
    item: dict,
) -> bool:
    """Persist Other Earnings on an unfinalized line. Returns True when the amount changed."""
    from backend.payroll_other_earnings import (
        apply_other_earnings_delta,
        normalize_other_earnings_amount,
        other_earnings_amount,
        require_discretionary_confirmation,
    )

    patch = item.get("payout_details") if isinstance(item.get("payout_details"), dict) else {}
    present, amount_raw, description, confirmed = _other_earnings_request(item, patch)
    if not present:
        return False
    prior_amount = other_earnings_amount(row_dict)
    new_amount = prior_amount if amount_raw is None else normalize_other_earnings_amount(amount_raw)
    prior_confirmed = bool(raw.get("other_earnings_discretionary_confirmed"))
    new_confirmed = prior_confirmed if confirmed is None else bool(confirmed)
    require_discretionary_confirmation(new_amount, new_confirmed)
    amounts = apply_other_earnings_delta(row_dict, new_amount, raw_details=raw)
    amount_changed = abs(new_amount - prior_amount) > 0.001 or abs(
        float(amounts["gross_amount"]) - float(_money(row_dict.get("gross_amount") or 0))
    ) > 0.001
    new_description = (
        str(raw.get("other_earnings_description") or "").strip()
        if description is None
        else str(description or "").strip()
    )
    raw["other_earnings_description"] = new_description
    raw["other_earnings_discretionary_confirmed"] = bool(new_confirmed and new_amount > 0)
    raw["other_earnings_included_amount"] = amounts["other_earnings_included_amount"]
    if amount_changed:
        raw["other_earnings_tax_review_required"] = True
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batch_lines
        SET bonus_tip_amount=%s, gross_amount=%s, total_amount=%s,
            payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND batch_id=%s AND organization_id=%s
        """,
        (
            amounts["bonus_tip_amount"],
            amounts["gross_amount"],
            amounts["total_amount"],
            json.dumps(raw),
            int(row_dict["id"]),
            int(batch_id),
            int(organization_id),
        ),
    )
    row_dict["bonus_tip_amount"] = amounts["bonus_tip_amount"]
    row_dict["gross_amount"] = amounts["gross_amount"]
    row_dict["total_amount"] = amounts["total_amount"]
    row_dict["payout_details_json"] = raw
    if amount_changed:
        from backend.payroll_operations import _recompute_batch_totals

        _recompute_batch_totals(conn, int(batch_id))
    return amount_changed


def update_payout_batch_details(
    conn,
    organization_id: int,
    batch_id: int,
    body: dict,
    *,
    actor_id: int,
) -> dict:
    actor = require_authenticated_actor(actor_id)
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before editing payout details")
    if batch.get("payout_details_finalized_at"):
        raise ValueError("Payout details are finalized — edits are locked")
    if not batch.get("correction_reopened_at"):
        require_no_payment_history(batch)
    lines_patch = body.get("lines") or []
    batch_note = body.get("batch_note")
    if not lines_patch and batch_note is None:
        raise ValueError("lines array or batch_note required")
    c = conn.cursor()
    if batch_note is not None:
        c.execute(
            """
            UPDATE payout_batches SET batch_note=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND organization_id=%s
            """,
            (str(batch_note or "").strip() or None, int(batch_id), int(organization_id)),
        )
    if not lines_patch:
        events = _audit_append(batch, "details_updated", actor, "batch note")
        c.execute(
            """
            UPDATE payout_batches SET payout_details_audit_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND organization_id=%s
            """,
            (audit_json_with_events(batch, events), int(batch_id), int(organization_id)),
        )
        conn.commit()
        return get_payout_batch_details(conn, organization_id, batch_id) or {}
    lines_by_id = {int(line["id"]): line for line in batch["lines"]}
    correction_changed_finances = False
    for item in lines_patch:
        line_id = item.get("line_id") or item.get("id")
        if not line_id:
            continue
        row_dict = lines_by_id.get(int(line_id))
        if not row_dict:
            raise ValueError(f"Line {line_id} not found in batch")
        raw = _parse_json_blob(row_dict.get("payout_details_json"))
        raw_settlement = raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}
        protected_line = line_has_payment_history(row_dict)
        correction_line = bool(raw_settlement.get("correction_accounting"))
        if protected_line and not correction_line:
            raise PayrollLifecycleConflict("Payment history on this worker line cannot be safely edited.")
        other_changed = _apply_other_earnings_save(
            conn,
            organization_id,
            batch_id,
            row_dict,
            raw,
            item,
        )
        if other_changed:
            correction_changed_finances = True
            raw = _parse_json_blob(row_dict.get("payout_details_json"))
        gross_basis = row_dict.get("total_amount") if correction_line and row_dict.get("total_amount") is not None else (
            row_dict.get("gross_amount") or row_dict.get("total_amount")
        )
        patch = dict(item.get("payout_details") or item)
        inputs = patch.get("settlement") or {}
        patch["settlement"] = {key: inputs[key] for key in (
            "withheld_from_payment", "catch_up_withholding", "prior_unpaid_taxes",
            "prior_period_adjustment", "paid_full_gross_without_withholding",
        ) if key in inputs}
        if protected_line:
            patch.pop("payment", None)
            patch.pop("use_payment_receipt", None)
        merged = _merge_line_details(
            raw,
            patch,
            gross=float(_money(gross_basis)),
        )
        if not other_changed and merged.get("other_earnings_tax_review_required"):
            merged["other_earnings_tax_review_required"] = False
        if protected_line:
            merged = {**raw, **merged, "payment": raw.get("payment")}
        if batch.get("correction_reopened_at"):
            before_details = parse_line_payout_details(row_dict)
            before = compute_line_totals(row_dict, before_details)
            after = compute_line_totals({**row_dict, "payout_details_json": merged}, merged)
            before_s = before_details.get("settlement") or {}
            after_s = merged.get("settlement") or {}
            correction_changed_finances |= (
                any(before.get(key) != after.get(key) for key in (
                    "net_pay", "amount_withheld", "total_employee_deductions", "total_employer_taxes",
                    "catch_up_withholding", "prior_period_adjustment", "prior_unpaid_taxes",
                    "balance_owed_or_overpaid",
                ))
                or bool(before_s.get("paid_full_gross_without_withholding")) != bool(after_s.get("paid_full_gross_without_withholding"))
                or before_s.get("withheld_from_payment") != after_s.get("withheld_from_payment")
            )
        c.execute(
            """
            UPDATE payout_batch_lines SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s
            """,
            (
                json.dumps(merged),
                int(line_id),
                int(batch_id),
                int(organization_id),
            ),
        )
        if "vendor_id" in item and batch_uses_vendor_receipt(batch) and not protected_line:
            from backend.payroll_vendors import get_vendor

            raw_vendor = item.get("vendor_id")
            vendor_val = None
            if raw_vendor not in (None, "", "null"):
                v = get_vendor(conn, int(organization_id), int(raw_vendor))
                if not v:
                    raise ValueError("Vendor not found")
                vendor_val = int(raw_vendor)
            c.execute(
                """
                UPDATE payout_batch_lines SET vendor_id=%s, updated_at=CURRENT_TIMESTAMP
                WHERE id=%s AND batch_id=%s AND organization_id=%s
                """,
                (vendor_val, int(line_id), int(batch_id), int(organization_id)),
            )
    events = _audit_append(batch, "details_updated", actor, f"{len(lines_patch)} line(s)")
    from backend.payroll_worker_categories import batch_send_to_accountant_enabled

    if correction_changed_finances and batch_send_to_accountant_enabled(batch) and has_required_accountant_approval(batch):
        events = _audit_append(
            {**batch, "payout_details_audit_json": {"events": events}},
            "accountant_approval_invalidated", actor, "Financial details changed after accountant approval.",
        )
    c.execute(
        """
        UPDATE payout_batches SET payout_details_audit_json=%s, updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (audit_json_with_events(batch, events), int(batch_id), int(organization_id)),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


@rollback_on_failure
def confirm_accountant_payment(
    conn, organization_id: int, batch_id: int, *, actor_id: int
) -> dict:
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    st = str(batch.get("status") or "")
    if st not in ACCOUNTANT_QUEUE_STATUSES:
        raise ValueError(
            "Batch must be approved for payment before accountant confirmation"
        )
    if batch.get("accountant_payment_confirmed_at"):
        raise ValueError("Payment already confirmed by accountant")
    from backend.payroll_payment_facts import payment_facts

    if not batch.get("payout_details_finalized_at") or not any(
        payment_facts(line, batch)["paid"] for line in batch["lines"]
    ):
        raise ValueError("Only finalized payroll with recorded payments can be confirmed.")
    events = _audit_append(batch, "accountant_payment_confirmed", actor_id)
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batches SET
          accountant_payment_confirmed_at=NOW(),
          accountant_payment_confirmed_by=%s,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            int(actor_id),
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


@rollback_on_failure
def set_batch_document_mode(
    conn,
    organization_id: int,
    batch_id: int,
    document_mode: str,
    *,
    actor_id: int,
) -> dict:
    ensure_payout_details_columns(conn.cursor())
    mode = str(document_mode or "").strip().lower()
    if mode not in DOCUMENT_MODES:
        raise ValueError("document_mode must be payment_receipt or official_paystub")
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before setting document mode")
    if batch.get("payout_details_finalized_at"):
        raise ValueError("Document mode cannot be changed after finalize")
    require_no_payment_history(batch, "Document mode cannot be changed after payments have been recorded.")
    events = _audit_append(batch, "document_mode_set", actor_id, mode)
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batches SET
          document_mode=%s,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            mode,
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


def _validate_finalize_batch(
    conn,
    organization_id: int,
    batch: dict,
    *,
    official_pay_date: Optional[str] = None,
) -> None:
    blockers = finalize_blockers(
        batch,
        batch.get("lines") or [],
    )
    if not _parse_official_pay_date(official_pay_date or batch.get("official_pay_date")):
        blockers = [
            "Official Pay Date is required to finalize. "
            "Confirm the batch date used in monthly payroll reports."
        ] + blockers
    if blockers:
        raise ValueError(blockers[0])
    from backend.payroll_supplemental import validate_batch_sessions_for_finalize

    validate_batch_sessions_for_finalize(conn, organization_id, batch)


@rollback_on_failure
def finalize_payout_details(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    actor_id: int,
    official_pay_date: Optional[str] = None,
    confirm_pay_date: bool = False,
) -> dict:
    actor_id = require_authenticated_actor(actor_id)
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before finalize")
    if batch.get("payout_details_finalized_at"):
        raise ValueError("Payout details already finalized")
    if not batch.get("correction_reopened_at"):
        require_no_payment_history(batch)
    pay_date = _parse_official_pay_date(official_pay_date)
    if not pay_date:
        raise ValueError(
            "Official Pay Date is required to finalize. "
            "Confirm the batch date used in monthly payroll reports."
        )
    if not confirm_pay_date:
        raise ValueError(
            "Confirm the Official Pay Date explicitly before finalizing. "
            "A suggested date is not applied automatically."
        )
    enriched = enrich_batch_payout_details(conn, organization_id, json_safe(batch))
    _validate_finalize_batch(
        conn, organization_id, enriched, official_pay_date=pay_date
    )
    _persist_line_vendor_snapshots(
        conn,
        organization_id,
        batch_id,
        enriched,
        enriched.get("lines") or [],
    )
    events = _audit_append(
        batch,
        "payout_details_finalized",
        actor_id,
        detail=f"official_pay_date={pay_date}",
        old_value=batch_official_pay_date(batch),
        new_value=pay_date,
        reason="finalization",
    )
    events = _audit_append(
        {**batch, "payout_details_audit_json": audit_json_with_events(batch, events)},
        "official_pay_date_set",
        actor_id,
        detail="Set at finalization",
        old_value=batch_official_pay_date(batch),
        new_value=pay_date,
        reason="finalization",
    )
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batches SET
          official_pay_date=%s,
          payout_details_finalized_at=NOW(),
          payout_details_finalized_by=%s,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            pay_date,
            int(actor_id),
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


def _sync_line_payment_recorded_status(conn, organization_id: int, batch_id: int) -> None:
    """Copy settlement.payment_recorded onto payout_batch_lines.payment_status."""
    from backend.payroll_worker_categories import normalize_payment_recorded

    c = conn.cursor()
    c.execute(
        """
        SELECT id, payout_details_json, payment_status
        FROM payout_batch_lines
        WHERE batch_id=%s AND organization_id=%s
        """,
        (int(batch_id), int(organization_id)),
    )
    rows = c.fetchall() or []
    upd = conn.cursor()
    for row in rows:
        if isinstance(row, dict):
            line_id, blob, current = row.get("id"), row.get("payout_details_json"), row.get("payment_status")
        else:
            line_id, blob, current = row[0], row[1], row[2]
        details = parse_line_payout_details({"payout_details_json": blob})
        recorded = normalize_payment_recorded((details.get("settlement") or {}).get("payment_recorded"))
        if not recorded:
            continue
        # approved_unpaid is the workflow token mark_paid still accepts.
        # Copying payment_recorded=unpaid onto it would exclude the line from
        # the next mark_paid (that action skips payment_status unpaid).
        if str(current or "") == "approved_unpaid" and recorded == "unpaid":
            continue
        if str(current or "") == recorded:
            continue
        upd.execute(
            """
            UPDATE payout_batch_lines
            SET payment_status=%s, line_status='approved', updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s
            """,
            (recorded, int(line_id), int(batch_id), int(organization_id)),
        )


def set_line_payment_recorded(
    conn,
    organization_id: int,
    batch_id: int,
    line_id: int,
    *,
    recorded: str,
    actor_id: Optional[int] = None,
    payment_date: Optional[str] = None,
    payment_reference: Optional[str] = None,
) -> dict:
    """The legacy binary writer cannot append or reverse a payment event."""
    raise PayrollLifecycleConflict("Use the audited payment recording or reversal workflow.")


@rollback_on_failure
def set_official_pay_date(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    actor_id: int,
    official_pay_date: str,
    reason: str,
) -> dict:
    """Assign or correct batch official_pay_date. Affects report membership only."""
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch.get("payout_details_finalized_at"):
        raise ValueError(
            "Official Pay Date for unfinalized batches is set during finalization"
        )
    pay_date = _parse_official_pay_date(official_pay_date)
    if not pay_date:
        raise ValueError("A valid Official Pay Date (YYYY-MM-DD) is required")
    reason_s = str(reason or "").strip()
    if len(reason_s) < 3:
        raise ValueError("A reason is required when setting or correcting Official Pay Date")
    old = batch_official_pay_date(batch)
    if old == pay_date:
        conn.commit()
        return get_payout_batch_details(conn, organization_id, batch_id) or {}
    event_name = "official_pay_date_corrected" if old else "official_pay_date_set"
    events = _audit_append(
        batch,
        event_name,
        actor_id,
        detail="Report membership only; wages/taxes unchanged",
        old_value=old,
        new_value=pay_date,
        reason=reason_s,
    )
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batches SET
          official_pay_date=%s,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            pay_date,
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}

def _audit_events(batch: dict) -> list:
    audit = _parse_json_blob(batch.get("payout_details_audit_json"))
    events = audit.get("events") if isinstance(audit.get("events"), list) else []
    return list(events)


def _line_is_explicitly_unpaid(line: dict, batch: dict) -> bool:
    """A line the operator already marked unpaid, not merely 'not yet paid'."""
    from backend.payroll_worker_categories import (
        is_payment_recorded_unpaid,
        normalize_payment_recorded,
    )

    details = parse_line_payout_details(line)
    settlement = details.get("settlement") if isinstance(details.get("settlement"), dict) else {}
    explicit = normalize_payment_recorded(settlement.get("payment_recorded"))
    ps = str(line.get("payment_status") or "").strip().lower()
    if explicit == "unpaid" or ps == "unpaid":
        return True
    return is_payment_recorded_unpaid(line, details, batch) and ps == "unpaid"


def _line_effective_paid(line: dict, batch: dict) -> bool:
    from backend.payroll_worker_categories import is_payment_recorded_paid

    if _line_is_explicitly_unpaid(line, batch):
        return False
    details = parse_line_payout_details(line)
    return is_payment_recorded_paid(line, details, batch)


def sync_payment_recorded_for_paid_lines(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    payment_date: Optional[str] = None,
    payment_reference: Optional[str] = None,
) -> None:
    """mark_paid writes payment_status only. The read path trusts payment_recorded.

    After a correction sets payment_recorded=unpaid, the next mark_paid must
    flip that flag on the lines it actually marks paid. A correction ledger
    appends only the remaining due — it does not replace the original payment.
    Lines left payment_status unpaid stay unpaid.
    """
    c = conn.cursor()
    c.execute(
        """
        SELECT id, payout_details_json, payment_status, payment_date, payment_reference
        FROM payout_batch_lines
        WHERE batch_id=%s AND organization_id=%s AND payment_status='paid'
        """,
        (int(batch_id), int(organization_id)),
    )
    rows = c.fetchall() or []
    upd = conn.cursor()
    for row in rows:
        if isinstance(row, dict):
            line_id = row.get("id")
            blob = row.get("payout_details_json")
            line_date = row.get("payment_date")
            line_ref = row.get("payment_reference")
        else:
            line_id, blob = row[0], row[1]
            line_date = row[3] if len(row) > 3 else None
            line_ref = row[4] if len(row) > 4 else None
        details = parse_line_payout_details({"payout_details_json": blob})
        settlement = dict(details.get("settlement") or {})
        if settlement.get("payment_ledger_version") == 1:
            continue  # The payment ledger must only be written by payment recording.
        if settlement.get("correction_accounting"):
            from backend.payroll_correction_settlement import record_additional_payment

            settlement = record_additional_payment(
                settlement,
                payment_date=payment_date or line_date,
                reference=payment_reference or line_ref,
            )
            settlement["payment_recorded"] = (
                "paid" if float(settlement.get("remaining_due") or 0) <= 0 else "unpaid"
            )
            details["settlement"] = settlement
            upd.execute(
                """
                UPDATE payout_batch_lines
                SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
                WHERE id=%s AND batch_id=%s AND organization_id=%s AND payment_status='paid'
                """,
                (
                    json.dumps(details),
                    int(line_id),
                    int(batch_id),
                    int(organization_id),
                ),
            )
            continue
        if str(settlement.get("payment_recorded") or "") == "paid":
            continue
        settlement["payment_recorded"] = "paid"
        details["settlement"] = settlement
        upd.execute(
            """
            UPDATE payout_batch_lines
            SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
            WHERE id=%s AND batch_id=%s AND organization_id=%s AND payment_status='paid'
            """,
            (
                json.dumps(details),
                int(line_id),
                int(batch_id),
                int(organization_id),
            ),
        )


def _can_reopen_payments(batch: dict) -> bool:
    if not batch_ready_for_payout_details(batch) or (
        batch.get("correction_reopened_at") and not batch.get("payout_details_finalized_at")
    ):
        return False
    if "lines" not in batch:
        return _money((batch.get("payment_summary") or {}).get("actual_paid")) > 0
    from backend.payroll_payment_facts import payment_facts

    for line in batch.get("lines") or []:
        fact = payment_facts(line, batch)
        if fact["status"] != "excluded" and (fact["paid"] > 0 or fact["ledger_history"]):
            return True
    return False


@rollback_on_failure
def reopen_paid_status_for_correction(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    actor_id: int,
    reason: str,
) -> dict:
    """Reopen the calculation, carrying forward cash and original document facts."""
    actor_id = require_authenticated_actor(actor_id)
    ensure_payout_details_columns(conn.cursor())
    reason_s = str(reason or "").strip()
    if len(reason_s) < 3:
        raise ValueError("A reason is required to reopen a paid batch for correction")
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if batch.get("correction_reopened_at") and not batch.get("payout_details_finalized_at"):
        conn.commit()
        return get_payout_batch_details(conn, organization_id, batch_id) or {}
    if not _can_reopen_payments(batch):
        raise PayrollLifecycleConflict("Only payroll with verifiable recorded payment amounts can be reopened.")

    from backend.payroll_correction_settlement import stamp_settlement
    from backend.payroll_payment_facts import payment_facts

    c = conn.cursor()
    affected = []
    for ln in batch["lines"]:
        fact = payment_facts(ln, batch)
        if fact["status"] == "excluded" or (not fact["paid"] and not fact["ledger_history"]):
            continue
        raw = _parse_json_blob(ln.get("payout_details_json"))
        raw_settlement = raw.get("settlement") if isinstance(raw.get("settlement"), dict) else {}
        raw_payment = raw.get("payment") if isinstance(raw.get("payment"), dict) else {}
        payment = {**fact["payment"], **raw_payment}
        for field in ("date", "reference", "method"):
            if not payment.get(field):
                payment[field] = fact["payment"].get(field)
        # Preserve event identity and all metadata. If a truly legacy row has
        # no ledger, payment_facts synthesizes just its evidenced original cash.
        history = fact["ledger_history"]
        settlement = stamp_settlement(
            {
                **raw_settlement,
                "payment_history": history,
                "cumulative_amount_paid": float(fact["paid"]),
                "payment_recorded": "paid" if fact["paid"] else "unpaid",
                "amount_withheld": float(fact["deductions"]),
            },
            fact["net"],
        )
        affected.append(
            {
                "line_id": ln["id"],
                "prior_payment_status": ln.get("payment_status"),
                "prior_payment_date": json_safe(payment.get("date")),
                "prior_payment_reference": payment.get("reference") or payment.get("check_number"),
                "prior_amount_paid": float(fact["paid"]),
                "prior_payment_recorded": raw_settlement.get("payment_recorded"),
            }
        )
        c.execute(
            """UPDATE payout_batch_lines SET payout_details_json=%s, updated_at=CURRENT_TIMESTAMP
               WHERE id=%s AND batch_id=%s AND organization_id=%s""",
            (
                json.dumps(json_safe({**raw, "payment": payment, "settlement": settlement})),
                int(ln["id"]), int(batch_id), int(organization_id),
            ),
        )

    events = _audit_append(
        batch,
        "payroll_reopened_for_correction",
        actor_id,
        "Calculation reopened. Original payment facts remain recorded.",
        reason=reason_s,
    )
    events[-1].update(
        prior_batch_status=batch.get("status"),
        prior_paid_at=json_safe(batch.get("paid_at")),
        prior_finalized_at=json_safe(batch.get("payout_details_finalized_at")),
        prior_finalized_by=batch.get("payout_details_finalized_by"),
        lines=affected,
    )
    c.execute(
        """
        UPDATE payout_batches SET
          status='approved_for_payment',
          correction_reopened_at=UTC_TIMESTAMP(),
          payout_details_finalized_at=NULL,
          payout_details_finalized_by=NULL,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


def can_unfinalize_payout_details(batch: dict) -> bool:
    """Allow reopening finalized payout details for corrections (same readiness as edit)."""
    if not batch.get("payout_details_finalized_at"):
        return False
    return batch_ready_for_payout_details(batch) and not batch_has_payment_history(batch)


@rollback_on_failure
def unfinalize_payout_details(
    conn, organization_id: int, batch_id: int, *, actor_id: int
) -> dict:
    actor_id = require_authenticated_actor(actor_id)
    ensure_payout_details_columns(conn.cursor())
    batch = lock_payout_batch(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch.get("payout_details_finalized_at"):
        raise ValueError("Payout details are not finalized")
    require_no_payment_history(batch, "Use Reopen for Correction to change finalized payroll with recorded payments.")
    if not can_unfinalize_payout_details(batch):
        raise ValueError("Batch is not in a state that allows reopening payout details")
    events = _audit_append(
        batch, "payout_details_unfinalized", actor_id,
        old_value={
            "at": json_safe(batch.get("payout_details_finalized_at")),
            "by": batch.get("payout_details_finalized_by"),
        },
    )
    c = conn.cursor()
    c.execute(
        """
        UPDATE payout_batches SET
          payout_details_finalized_at=NULL,
          payout_details_finalized_by=NULL,
          payout_details_audit_json=%s,
          updated_at=CURRENT_TIMESTAMP
        WHERE id=%s AND organization_id=%s
        """,
        (
            audit_json_with_events(batch, events),
            int(batch_id),
            int(organization_id),
        ),
    )
    conn.commit()
    return get_payout_batch_details(conn, organization_id, batch_id) or {}


def _other_deduction_amount(ded: dict) -> float:
    return round(
        float(_money(ded.get("other1"))) + float(_money(ded.get("other2"))),
        2,
    )


def paystub_deduction_rows(details: dict) -> tuple[list[tuple[str, float]], float]:
    """Return labeled deduction rows and total deductions for paystub display."""
    ded = details.get("employee_deductions") or {}
    rows: list[tuple[str, float]] = []
    for key, label in PAYSTUB_DEDUCTION_LINES:
        rows.append((label, float(_money(ded.get(key)))))
    total = round(sum(amt for _, amt in rows), 2)
    return rows, total


def _paystub_notes_html(batch: dict, details: dict) -> str:
    batch_note = str(batch.get("batch_note") or "").strip()
    employee_note = str(details.get("employee_note") or "").strip()
    if not batch_note and not employee_note:
        return ""
    parts: list[str] = []
    if batch_note:
        parts.append(f"<h2>Batch Note</h2>\n<p>{batch_note}</p>")
    if employee_note:
        parts.append(f"<h2>Employee Note</h2>\n<p>{employee_note}</p>")
    return "\n".join(parts)


def _paystub_copy_mode(raw: Optional[str]) -> str:
    c = str(raw or "employee").strip().lower()
    if c in ("employer", "employer_copy", "employer_packet"):
        return "employer"
    return "employee"


def _paystub_base_css() -> str:
    return """
  @page { size: letter portrait; margin: 0.4in; }
  * { box-sizing: border-box; }
  body { font-family: system-ui, -apple-system, sans-serif; color: #0f172a; margin: 0; padding: 12px 16px; font-size: 9.5px; line-height: 1.3; background: #f1f5f9; }
  h1 { color: #0097b2; font-size: 1rem; margin: 0; }
  h2 { color: #007a91; font-size: 0.8rem; margin: 6px 0 3px; font-weight: 700; }
  .meta { color: #475569; margin: 2px 0 6px; font-size: 9px; }
  table.compact { width: 100%; border-collapse: collapse; margin: 2px 0 6px; table-layout: fixed; }
  table.compact th, table.compact td { padding: 3px 8px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }
  table.compact th { text-align: left; color: #007a91; font-size: 9px; font-weight: 600; }
  table.compact td:first-child, table.compact th:first-child { width: 58%; padding-left: 8px; }
  table.compact td:last-child, table.compact th:last-child { width: 42%; text-align: right; padding-right: 8px; }
  table.compact td.amount, table.compact th.amount { text-align: right; white-space: nowrap; }
  table.compact tr.total td { font-weight: 700; border-top: 1px solid #cbd5e1; }
  .paystub-sheet {
    page-break-after: always;
    break-after: page;
    page-break-inside: avoid;
    break-inside: avoid;
    overflow: visible;
    padding: 14px 16px 16px;
    margin: 0 auto 12px;
    max-width: 7.5in;
    background: #fff;
    border-radius: 12px;
    border: 1px solid #e2e8f0;
    box-shadow: 0 4px 18px rgba(15, 23, 42, 0.08);
  }
  .paystub-sheet:last-child { page-break-after: auto; break-after: auto; margin-bottom: 0; }
  .copy-badge { font-size: 8.5px; font-weight: 700; letter-spacing: 0.05em; color: #64748b; margin-bottom: 4px; }
  .preview-banner { background: #fef3c7; color: #92400e; padding: 5px 8px; border-radius: 6px; margin-bottom: 6px; font-size: 9px; }
  .info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 3px 16px; margin: 4px 0 8px; font-size: 9.5px; }
  .info-grid dt { color: #64748b; font-size: 9px; }
  .info-grid dd { margin: 0 0 3px; font-weight: 600; }
  .note-box { font-size: 8.5px; color: #64748b; margin: 4px 0; padding: 6px 8px; background: #f8fafc; border-radius: 6px; }
  .brand-head { display: flex; align-items: center; margin-bottom: 6px; padding: 8px 12px; border-top: 3px solid #0097b2; background: #f0fdfa; border-radius: 8px; }
  .brand-logo-wrap { flex-shrink: 0; padding: 2px 0; margin-right: 12px; }
  .paystub-logo { height: 40px; width: auto; display: block; }
  .brand-text { flex: 1; min-width: 0; }
  .company-name { font-size: 1.02rem; font-weight: 700; color: #0f766e; line-height: 1.2; }
  .brand-contact-line { font-size: 8.5px; color: #64748b; margin: 1px 0 0; line-height: 1.3; }
  .brand-contact-line .sep { color: #94a3b8; margin: 0 5px; }
  .doc-title-row { margin: 6px 0 4px; padding-bottom: 3px; border-bottom: 1px solid #e2e8f0; }
  .doc-title { color: #0097b2; font-size: 0.78rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; }
  table.compact.ytd th.col-current, table.compact.ytd td.col-current { width: 18%; text-align: right; padding-right: 8px; }
  table.compact.ytd th.col-ytd, table.compact.ytd td.col-ytd { width: 18%; text-align: right; padding-right: 4px; }
  table.compact.ytd td:first-child, table.compact.ytd th:first-child { width: 64%; padding-left: 8px; }
  .cash-receipt {
    margin-top: 8px; padding: 8px 10px 10px; border: 1px dashed #94a3b8; border-radius: 4px; font-size: 9px;
    page-break-inside: avoid; break-inside: avoid;
  }
  .cash-receipt h2 { margin: 0 0 4px; font-size: 0.8rem; }
  .cash-receipt .row { margin: 3px 0; }
  .cash-receipt .ack { margin: 4px 0 8px; font-size: 9px; color: #334155; }
  table.sig-row { width: 100%; border-collapse: collapse; margin: 2px 0 0; }
  table.sig-row td { border: none; padding: 0; vertical-align: top; }
  table.sig-row td.sig-field { width: 62%; padding-right: 18px; }
  table.sig-row td.sig-date { width: 38%; }
  .sig-label { display: block; font-size: 9px; font-weight: 700; color: #0f172a; margin: 0 0 4px; }
  .sig-line { display: block; margin: 0; border-bottom: 1px solid #334155; }
  .sig-line-large { height: 48px; }
  .sig-line-date { height: 48px; }
  .employee-meta { margin: 3px 0 6px; font-size: 9.5px; color: #334155; }
  .internal { font-size: 8.5px; color: #64748b; margin: 2px 0; }
  .notes p { white-space: pre-wrap; margin: 2px 0 4px; font-size: 9px; }
  .employee-paystub-group { margin-top: 8px; }
  .employee-paystub-group .employee-name {
    font-size: 1.05rem; margin: 14px 0 8px; color: #0f766e;
    border-bottom: 2px solid #0097b2; padding-bottom: 4px;
  }
  .archive-intro { color: #475569; font-size: 9px; margin: 4px 0 10px; }
  @media print {
    body { background: #fff; padding: 0; }
    .paystub-sheet {
      box-shadow: none; border: none; border-radius: 0; margin: 0; padding: 0;
      max-width: none;
    }
  }
"""


def _paystub_money_row(label: str, amt: float, bold: bool = False) -> str:
    cls = " class='total'" if bold else ""
    return (
        f"<tr{cls}><td>{label}</td>"
        f"<td class='amount'>${amt:,.2f}</td></tr>"
    )


def _other_earnings_money_row(line: Optional[dict]) -> str:
    from backend.payroll_other_earnings import other_earnings_amount, paystub_other_earnings_visible

    current = other_earnings_amount(line)
    if not paystub_other_earnings_visible(current):
        return ""
    return _paystub_money_row("Other Earnings", current)


def _other_earnings_ytd_row(line: Optional[dict], ytd: Optional[dict]) -> str:
    from backend.payroll_other_earnings import other_earnings_amount, paystub_other_earnings_visible

    current = other_earnings_amount(line)
    ytd_amount = float((ytd or {}).get("other_earnings") or 0)
    if not paystub_other_earnings_visible(current, ytd_amount):
        return ""
    return _paystub_ytd_money_row("Other Earnings", current, ytd_amount)


def _paystub_ytd_money_row(
    label: str, current: float, ytd: float, *, bold: bool = False
) -> str:
    cls = " class='total'" if bold else ""
    ytd_cell = "—" if ytd is None else f"${float(ytd):,.2f}"
    return (
        f"<tr{cls}><td>{label}</td>"
        f"<td class='col-current amount'>${current:,.2f}</td>"
        f"<td class='col-ytd amount'>{ytd_cell}</td></tr>"
    )


def _paystub_ytd_table_head() -> str:
    return (
        "<tr><th>Description</th>"
        "<th class='col-current amount'>Current</th>"
        "<th class='col-ytd amount'>YTD</th></tr>"
    )


def _empty_paystub_ytd() -> dict[str, float]:
    return {
        "gross_pay": 0.0,
        "fit": 0.0,
        "ss": 0.0,
        "medicare": 0.0,
        "state": 0.0,
        "local": 0.0,
        "other1": 0.0,
        "other2": 0.0,
        "total_employee_deductions": 0.0,
        "net_pay": 0.0,
        "amount_paid": 0.0,
        "other_earnings": 0.0,
    }


def _line_paystub_ytd_components(line: dict, details: dict, totals: dict) -> dict[str, float]:
    ded = details.get("employee_deductions") or {}
    return {
        "gross_pay": float(totals.get("gross_pay") or 0),
        "fit": float(_money(ded.get("fit"))),
        "ss": float(_money(ded.get("ss"))),
        "medicare": float(_money(ded.get("medicare"))),
        "state": float(_money(ded.get("state"))),
        "local": float(_money(ded.get("local"))),
        "other1": float(_money(ded.get("other1"))),
        "other2": float(_money(ded.get("other2"))),
        "total_employee_deductions": float(totals.get("total_employee_deductions") or 0),
        "net_pay": float(totals.get("net_pay") or 0),
        "amount_paid": float(
            totals.get("net_paid_to_employee") or totals.get("amount_paid") or 0
        ),
        "other_earnings": float(_money(line.get("bonus_tip_amount"))),
    }


def _add_paystub_ytd(accum: dict[str, float], components: dict[str, float]) -> dict[str, float]:
    out = dict(accum)
    for key in out:
        out[key] = round(out[key] + float(components.get(key) or 0), 2)
    return out


def _paystub_date_text(raw: Any) -> str:
    text = str(raw or "")[:10]
    if len(text) == 10 and text[4] == "-" and text[:4].isdigit():
        return text
    return ""


def paystub_actual_payment_date(batch: dict, line: dict, payment: Optional[dict] = None) -> str:
    """Date the employee was paid. Pay-period end is not a payment date."""
    payment = payment if isinstance(payment, dict) else {}
    for raw in (
        payment.get("date"),
        (line or {}).get("payment_date"),
        (batch or {}).get("official_pay_date"),
    ):
        found = _paystub_date_text(raw)
        if found:
            return found
    return ""


def _paystub_year_from_batch(batch: dict, line: dict, payment: dict) -> Optional[int]:
    paid_on = paystub_actual_payment_date(batch, line, payment)
    if not paid_on:
        return None
    return int(paid_on[:4])


def paystub_ytd_as_of_date(batch: dict, line: dict, payment: Optional[dict] = None) -> str:
    """Payment date used for YTD. Pending payroll without a date projects from today ET."""
    paid_on = paystub_actual_payment_date(batch, line, payment or {})
    if paid_on:
        return paid_on
    from backend.business_time import business_today

    return business_today().isoformat()


def paystub_ytd_is_projected(
    batch: dict,
    line: dict,
    details: Optional[dict] = None,
    *,
    preview: bool = False,
) -> bool:
    """Preview YTD is projected until payroll is finalized and paid."""
    if preview or not batch.get("payout_details_finalized_at"):
        return True
    from backend.payroll_worker_categories import PAYMENT_RECORDED_PAID, line_payment_recorded

    return line_payment_recorded(line, details or {}, batch) != PAYMENT_RECORDED_PAID


# A voided, cancelled, replaced, or abandoned batch is not historical pay.
# An unpaid draft is excluded separately because it has not been paid.
PAYSTUB_YTD_EXCLUDED_BATCH_STATUSES = (
    "cancelled",
    "void",
    "voided",
    "replaced",
    "deleted",
    "abandoned",
)


def paystub_line_counts_toward_ytd(row: dict, details: Optional[dict] = None) -> bool:
    """Paid W-2 wages belong in YTD. Unpaid drafts and voided batches do not."""
    if str(row.get("worker_category") or "") != "w2":
        return False
    status = str(row.get("status") or "").strip().lower()
    if status in PAYSTUB_YTD_EXCLUDED_BATCH_STATUSES:
        return False
    if details is None:
        details = parse_line_payout_details(row) if row.get("payout_details_json") is not None else {}
    from backend.payroll_worker_categories import PAYMENT_RECORDED_PAID, line_payment_recorded

    recorded = line_payment_recorded(
        {"payment_status": row.get("payment_status")},
        details if isinstance(details, dict) else {},
        {"status": status},
    )
    if recorded != PAYMENT_RECORDED_PAID:
        return False
    return bool(
        paystub_actual_payment_date(
            {"official_pay_date": row.get("official_pay_date")},
            row,
            (details or {}).get("payment") if isinstance(details, dict) else {},
        )
    )


def paystub_ytd_line_is_preceding(
    row: dict,
    *,
    year: Optional[int],
    payment_date: str,
    period_end: str,
    batch_id: int,
    line_id: int,
) -> bool:
    """Whether a stored line is earlier paid W-2 wages in this payment's tax year.

    The tax year is the year of the actual payment date. December wages paid
    in January belong to January's year. Several batches in one pay period are
    ordered by payment date, then period end, batch id, and line id, so each
    line is included once and a later payment stays off an earlier stub.
    """
    if year is None or not payment_date:
        return False
    details = parse_line_payout_details(row) if row.get("payout_details_json") is not None else {}
    if not paystub_line_counts_toward_ytd(row, details):
        return False
    row_pay = paystub_actual_payment_date(
        {"official_pay_date": row.get("official_pay_date")},
        row,
        details.get("payment") if isinstance(details.get("payment"), dict) else {},
    )
    if not row_pay or int(row_pay[:4]) != int(year):
        return False
    row_key = (
        row_pay,
        str(row.get("pay_period_end") or "")[:10],
        int(row.get("batch_id") or 0),
        int(row.get("line_id") or row.get("id") or 0),
    )
    current_key = (
        str(payment_date)[:10],
        str(period_end or "")[:10],
        int(batch_id),
        int(line_id),
    )
    return row_key < current_key


def fetch_finalized_paystub_ytd(
    conn,
    organization_id: int,
    user_id: int,
    year: int,
    pay_period_end: str,
    *,
    current_batch_id: Optional[int] = None,
    exclude_line_id: Optional[int] = None,
    payment_date: Optional[str] = None,
) -> dict[str, float]:
    """Sum YTD from eligible preceding W-2 lines in the payment's tax year.

    The name is historical. A batch counts when the payment is recorded as
    paid, including unfinalized, supplemental, and manual batches. Unpaid
    drafts and cancelled, voided, or abandoned batches do not. Each line is
    included once.
    """
    c = conn.cursor(dictionary=True)
    period_end = str(pay_period_end or "")[:10]
    batch_id = int(current_batch_id or 0)
    line_id = int(exclude_line_id or 0)
    paid_on = _paystub_date_text(payment_date)
    bonus_sql = (
        "pbl.bonus_tip_amount,"
        if table_has_column(c, "payout_batch_lines", "bonus_tip_amount")
        else "0 AS bonus_tip_amount,"
    )
    c.execute(
        f"""
        SELECT pbl.id AS line_id, pbl.gross_amount, pbl.total_amount, {bonus_sql}
               pbl.payout_details_json, pbl.payment_date, pbl.payment_status,
               pb.id AS batch_id, pb.status, pb.worker_category,
               pb.pay_period_start, pb.pay_period_end, pb.official_pay_date
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pb.organization_id = %s
          AND pbl.user_id = %s
          AND pb.worker_category = 'w2'
        ORDER BY pb.pay_period_end, pb.id, pbl.id
        """,
        (int(organization_id), int(user_id)),
    )
    ytd = _empty_paystub_ytd()
    for row in c.fetchall() or []:
        if exclude_line_id is not None and int(row.get("line_id") or 0) == line_id:
            continue
        if not paystub_ytd_line_is_preceding(
            row,
            year=int(year),
            payment_date=paid_on,
            period_end=period_end,
            batch_id=batch_id,
            line_id=line_id,
        ):
            continue
        ln = {
            "gross_amount": row.get("gross_amount"),
            "total_amount": row.get("total_amount"),
            "bonus_tip_amount": row.get("bonus_tip_amount"),
            "payout_details_json": row.get("payout_details_json"),
        }
        details = parse_line_payout_details(ln)
        totals = compute_line_totals(ln, details)
        ytd = _add_paystub_ytd(ytd, _line_paystub_ytd_components(ln, details, totals))
    return ytd


def compute_paystub_ytd(
    conn,
    organization_id: int,
    batch: dict,
    line: dict,
    details: dict,
    totals: dict,
) -> dict[str, float]:
    payment = details.get("payment") or {}
    as_of = paystub_ytd_as_of_date(batch, line, payment)
    year = int(as_of[:4]) if as_of else None
    uid = line.get("user_id")
    if not uid or not conn or year is None:
        return _add_paystub_ytd(
            _empty_paystub_ytd(),
            _line_paystub_ytd_components(line, details, totals),
        )
    ytd = fetch_finalized_paystub_ytd(
        conn,
        int(organization_id),
        int(uid),
        year,
        str(batch.get("pay_period_end") or "")[:10],
        current_batch_id=int(batch.get("id") or 0),
        exclude_line_id=int(line.get("id") or 0) or None,
        payment_date=as_of,
    )
    return _add_paystub_ytd(
        ytd,
        _line_paystub_ytd_components(line, details, totals),
    )


def audit_w2_paystub_ytd(
    conn,
    *,
    organization_id: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Compare each W-2 paystub YTD with the eligible-line running total.

    Read-only. Does not change wages, taxes, payments, or batch status.
    An empty list means preview, finalized, and reprinted stubs share one total.
    """
    c = conn.cursor(dictionary=True)
    org_sql = ""
    params: list[Any] = []
    if organization_id is not None:
        org_sql = "AND pb.organization_id = %s"
        params.append(int(organization_id))
    c.execute(
        f"""
        SELECT pb.organization_id, pb.id AS batch_id, pb.batch_name, pb.status,
               pb.worker_category, pb.pay_period_start, pb.pay_period_end,
               pb.official_pay_date,
               pbl.id AS line_id, pbl.user_id, pbl.worker_name_snapshot,
               pbl.gross_amount, pbl.total_amount,
               {"pbl.bonus_tip_amount," if table_has_column(c, "payout_batch_lines", "bonus_tip_amount") else "0 AS bonus_tip_amount,"}
               pbl.payout_details_json,
               pbl.payment_date, pbl.payment_status, pbl.approved_hours, pbl.rate,
               pb.payout_details_finalized_at
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pb.worker_category = 'w2'
          AND pbl.user_id IS NOT NULL
          {org_sql}
        ORDER BY pb.organization_id, pbl.user_id, pb.pay_period_end, pb.id, pbl.id
        """,
        tuple(params),
    )
    rows = list(c.fetchall() or [])
    c.close()
    by_worker: dict[tuple[int, int], list[dict]] = {}
    for row in rows:
        key = (int(row["organization_id"]), int(row["user_id"]))
        by_worker.setdefault(key, []).append(row)

    mismatches: list[dict[str, Any]] = []
    for (org_id, user_id), worker_rows in by_worker.items():
        for row in worker_rows:
            period_end = str(row.get("pay_period_end") or "")[:10]
            batch = {
                "id": int(row["batch_id"]),
                "pay_period_start": str(row.get("pay_period_start") or "")[:10],
                "pay_period_end": period_end,
                "worker_category": "w2",
                "organization_id": org_id,
                "status": row.get("status"),
                "official_pay_date": row.get("official_pay_date"),
                "payout_details_finalized_at": row.get("payout_details_finalized_at"),
            }
            line = {
                "id": int(row["line_id"]),
                "user_id": user_id,
                "gross_amount": row.get("gross_amount"),
                "total_amount": row.get("total_amount"),
                "bonus_tip_amount": row.get("bonus_tip_amount"),
                "payout_details_json": row.get("payout_details_json"),
                "payment_date": row.get("payment_date"),
                "payment_status": row.get("payment_status"),
                "approved_hours": row.get("approved_hours"),
                "rate": row.get("rate"),
            }
            details = parse_line_payout_details(line)
            totals = compute_line_totals(line, details)
            payment = details.get("payment") or {}
            paid_on = paystub_ytd_as_of_date(batch, line, payment)
            year = int(paid_on[:4]) if paid_on else None
            expected = _empty_paystub_ytd()
            for prior in worker_rows:
                if paystub_ytd_line_is_preceding(
                    prior,
                    year=year,
                    payment_date=paid_on,
                    period_end=period_end,
                    batch_id=int(row["batch_id"]),
                    line_id=int(row["line_id"]),
                ):
                    prior_line = {
                        "gross_amount": prior.get("gross_amount"),
                        "total_amount": prior.get("total_amount"),
                        "bonus_tip_amount": prior.get("bonus_tip_amount"),
                        "payout_details_json": prior.get("payout_details_json"),
                    }
                    prior_details = parse_line_payout_details(prior_line)
                    prior_totals = compute_line_totals(prior_line, prior_details)
                    expected = _add_paystub_ytd(
                        expected,
                        _line_paystub_ytd_components(prior_line, prior_details, prior_totals),
                    )
            expected = _add_paystub_ytd(
                expected,
                _line_paystub_ytd_components(line, details, totals),
            )
            actual = compute_paystub_ytd(conn, org_id, batch, line, details, totals)
            for key in expected:
                if abs(float(expected[key]) - float(actual.get(key) or 0)) > 0.02:
                    mismatches.append(
                        {
                            "organization_id": org_id,
                            "user_id": user_id,
                            "worker_name": str(row.get("worker_name_snapshot") or ""),
                            "batch_id": int(row["batch_id"]),
                            "batch_name": str(row.get("batch_name") or ""),
                            "line_id": int(row["line_id"]),
                            "pay_period_end": period_end,
                            "field": key,
                            "expected": expected[key],
                            "actual": float(actual.get(key) or 0),
                        }
                    )
    return mismatches


def _paystub_brand_head_html(branding: dict[str, str], doc_title: str) -> str:
    address_parts = []
    if branding.get("address_line"):
        address_parts.append(str(branding["address_line"]))
    if branding.get("address_line2"):
        address_parts.append(str(branding["address_line2"]))
    address_html = ""
    if address_parts:
        address_html = f"<div class='brand-contact-line'>{' • '.join(address_parts)}</div>"

    contact_bits = []
    if branding.get("phone_display"):
        contact_bits.append(f"<span>{branding['phone_display']}</span>")
    if branding.get("website"):
        contact_bits.append(f"<span>{branding['website']}</span>")
    contact_html = ""
    if contact_bits:
        contact_html = (
            "<div class='brand-contact-line'>"
            + "<span class='sep'>•</span>".join(contact_bits)
            + "</div>"
        )

    return f"""
<div class="brand-head">
<div class="brand-logo-wrap">{branding.get("logo_html") or ""}</div>
<div class="brand-text">
<div class="company-name">{branding.get("company_name") or ""}</div>
{address_html}
{contact_html}
</div>
</div>
<div class="doc-title-row"><span class="doc-title">{doc_title}</span></div>"""


def _employee_earnings_ytd_html(
    hours: float,
    rate: float,
    gross: float,
    ytd: dict[str, float],
    *,
    line: Optional[dict] = None,
) -> str:
    from backend.payroll_overtime import earnings_breakdown_from_line

    breakdown = None
    if line is not None:
        breakdown = earnings_breakdown_from_line(
            {
                **line,
                "gross_amount": gross,
                "approved_hours": line.get("approved_hours", hours),
                "rate": line.get("rate", rate),
            }
        )
    from backend.payroll_other_earnings import residual_other_earnings_for_display

    residual_other = (
        residual_other_earnings_for_display(breakdown.get("other_earnings"), line)
        if breakdown
        else 0.0
    )
    if breakdown and float(breakdown.get("ot_hours") or 0) > 0:
        return f"""
<h2>Earnings</h2>
<table class="compact ytd">
{_paystub_ytd_table_head()}
<tr><td>Regular hours</td><td class="col-current amount">{breakdown['regular_hours']:.2f}</td><td class="col-ytd amount">—</td></tr>
<tr><td>OT hours</td><td class="col-current amount">{breakdown['ot_hours']:.2f}</td><td class="col-ytd amount">—</td></tr>
<tr><td>Hourly rate</td><td class="col-current amount">${rate:,.2f}</td><td class="col-ytd amount">—</td></tr>
{_paystub_ytd_money_row("Regular/Base earnings", breakdown["base_earnings"], None)}
{_paystub_ytd_money_row("OT premium", breakdown["ot_premium"], None)}
{_paystub_ytd_money_row("Other earnings", residual_other, None) if residual_other else ""}
{_other_earnings_ytd_row(line, ytd)}
{_paystub_ytd_money_row("Gross pay", gross, ytd["gross_pay"], bold=True)}
</table>"""
    return f"""
<h2>Earnings</h2>
<table class="compact ytd">
{_paystub_ytd_table_head()}
<tr><td>Hours worked</td><td class="col-current amount">{hours:.2f}</td><td class="col-ytd amount">—</td></tr>
<tr><td>Hourly rate</td><td class="col-current amount">${rate:,.2f}</td><td class="col-ytd amount">—</td></tr>
{_other_earnings_ytd_row(line, ytd)}
{_paystub_ytd_money_row("Gross pay", gross, ytd["gross_pay"], bold=True)}
</table>"""


def _employee_taxes_ytd_html(details: dict, totals: dict, ytd: dict[str, float]) -> str:
    rows = []
    for key, label in PAYSTUB_DEDUCTION_LINES:
        current = float(_money((details.get("employee_deductions") or {}).get(key)))
        rows.append(_paystub_ytd_money_row(label, current, ytd.get(key, 0.0)))
    rows.append(
        _paystub_ytd_money_row(
            "Total employee taxes",
            float(totals.get("total_employee_deductions") or 0),
            ytd["total_employee_deductions"],
            bold=True,
        )
    )
    return f"""
<h2>Employee Taxes</h2>
<table class="compact ytd">
{_paystub_ytd_table_head()}
{"".join(rows)}
</table>"""


def _employee_net_pay_ytd_html(
    net_pay: float,
    net_paid: float,
    ytd: dict[str, float],
    *,
    correction_accounting: bool = False,
) -> str:
    """Keep both columns on the same basis, even if a prior payment differed."""
    if correction_accounting:
        # A corrected stub shows corrected net wages. The separate settlement
        # section shows the payments already made and any difference still due.
        label = "Net pay (after deductions)"
        current = net_pay
        ytd_key = "net_pay"
    else:
        label = "Net pay"
        current = net_paid
        ytd_key = "amount_paid"
    return f"""
<h2>Net Pay</h2>
<table class="compact ytd">
{_paystub_ytd_table_head()}
{_paystub_ytd_money_row(label, float(current), float(ytd[ytd_key]), bold=True)}
</table>"""


def _payment_detail_rows(payment: dict, totals: dict, *, cash_receipt_separate: bool = False) -> str:
    method_key = payment_method_key({"payment": payment})
    label = _payment_method_label(payment.get("method"))
    rows = [f"<tr><td>Payment method</td><td>{label}</td></tr>"]
    if method_key == "cash" and not cash_receipt_separate:
        amt = payment.get("cash_amount")
        if amt is None or str(amt).strip() == "":
            amt = totals.get("net_paid_to_employee") or totals.get("amount_paid")
        rows.append(
            f"<tr><td>Amount received</td><td class='amount'>${float(_money(amt)):,.2f}</td></tr>"
        )
    elif method_key == "check":
        chk = str(payment.get("check_number") or "").strip() or "—"
        rows.append(f"<tr><td>Check number</td><td>{chk}</td></tr>")
    elif method_key in ("zelle", "direct_deposit"):
        ref = str(payment.get("reference") or "").strip() or "—"
        rows.append(f"<tr><td>Reference</td><td>{ref}</td></tr>")
    elif method_key == "other":
        ref = str(payment.get("reference") or "").strip()
        if ref:
            rows.append(f"<tr><td>Reference</td><td>{ref}</td></tr>")
    if method_key != "cash" or not cash_receipt_separate:
        pay_date = payment.get("date")
        if pay_date:
            rows.append(f"<tr><td>Pay date</td><td>{pay_date}</td></tr>")
    return "\n".join(rows)


def _employee_tax_balance_html(totals: dict) -> str:
    """Compact tax balance block for employee paystub copy."""
    prior = float(totals.get("prior_tax_balance") or 0)
    prior_adj = float(totals.get("prior_period_adjustment") or 0)
    prior_collected = float(totals.get("tax_catch_up_adjustment") or 0)
    period_balance = float(totals.get("tax_balance_owed") or 0)
    current_period = float(totals.get("current_period_taxes") or 0)
    total_liability = float(totals.get("total_tax_liability") or 0)
    remaining = float(totals.get("remaining_tax_balance") or 0)

    if current_period <= 0 and prior <= 0 and prior_collected <= 0 and remaining <= 0:
        return ""

    if prior > 0 or prior_collected > 0:
        prior_adj_row = (
            _paystub_money_row("Prior period adjustment", -prior_adj)
            if prior_adj > 0
            else ""
        )
        rows_html = (
            _paystub_money_row("This period estimated tax", current_period)
            + _paystub_money_row("Prior tax balance", prior)
            + prior_adj_row
            + _paystub_money_row("Total estimated liability", total_liability)
            + _paystub_money_row("Remaining balance", remaining, True)
        )
        return f"""
<h2>Tax Balance</h2>
<table class="compact">
{rows_html}
</table>"""

    if period_balance <= 0 and remaining <= 0:
        return ""
    balance = period_balance if period_balance > 0 else remaining
    rows_html = (
        _paystub_money_row("Estimated tax liability", current_period)
        + _paystub_money_row("Estimated tax balance", balance, True)
    )
    return f"""
<h2>Tax Balance</h2>
<table class="compact">
{rows_html}
</table>"""


def _employee_earnings_html(
    hours: float, rate: float, gross: float, *, line: Optional[dict] = None
) -> str:
    from backend.payroll_overtime import earnings_breakdown_from_line

    breakdown = None
    if line is not None:
        breakdown = earnings_breakdown_from_line(
            {
                **line,
                "gross_amount": gross,
                "approved_hours": line.get("approved_hours", hours),
                "rate": line.get("rate", rate),
            }
        )
    if breakdown and float(breakdown.get("ot_hours") or 0) > 0:
        from backend.payroll_other_earnings import residual_other_earnings_for_display

        residual_other = residual_other_earnings_for_display(breakdown.get("other_earnings"), line)
        other_row = (
            _paystub_money_row("Other earnings", residual_other)
            if residual_other
            else ""
        )
        return f"""
<h2>Earnings</h2>
<table class="compact">
<tr><td>Regular hours</td><td class="amount">{breakdown['regular_hours']:.2f}</td></tr>
<tr><td>OT hours</td><td class="amount">{breakdown['ot_hours']:.2f}</td></tr>
<tr><td>Hourly rate</td><td class="amount">${rate:,.2f}</td></tr>
{_paystub_money_row("Regular/Base earnings", float(breakdown["base_earnings"]))}
{_paystub_money_row("OT premium", float(breakdown["ot_premium"]))}
{other_row}
{_other_earnings_money_row(line)}
{_paystub_money_row("Gross pay", gross, True)}
</table>"""
    return f"""
<h2>Earnings</h2>
<table class="compact">
<tr><td>Hours worked</td><td class="amount">{hours:.2f}</td></tr>
<tr><td>Hourly rate</td><td class="amount">${rate:,.2f}</td></tr>
{_other_earnings_money_row(line)}
{_paystub_money_row("Gross pay", gross, True)}
</table>"""


def _correction_settlement_rows(settlement: dict, totals: dict) -> str:
    """Corrected net vs cash already paid. Does not present the new net as one payment."""
    if not (settlement or {}).get("correction_accounting") and not totals.get("correction_accounting"):
        return ""
    net = totals.get("corrected_net", totals.get("net_pay"))
    paid = totals.get("cumulative_amount_paid", totals.get("amount_paid"))
    due = float(totals.get("remaining_due") or 0)
    over = float(totals.get("overpayment") or 0)
    rows = _paystub_money_row("Corrected net", float(net or 0))
    rows += _paystub_money_row("Previously paid", float(paid or 0))
    if over > 0:
        rows += _paystub_money_row("Overpayment", over)
    else:
        rows += _paystub_money_row("Additional amount due", due)
    history = (settlement or {}).get("payment_history") or totals.get("payment_history") or []
    for entry in history:
        if not isinstance(entry, dict):
            continue
        kind = "Original payment" if entry.get("kind") == "original" else "Correction payment"
        bits = [
            str(entry.get("payment_date") or "").strip(),
            str(entry.get("reference") or "").strip(),
        ]
        extra = " ".join(bit for bit in bits if bit)
        label = f"{kind} — {extra}" if extra else kind
        rows += _paystub_money_row(label, float(entry.get("amount") or 0))
    return rows


def _correction_settlement_html(settlement: dict, totals: dict) -> str:
    rows = _correction_settlement_rows(settlement, totals)
    if not rows:
        return ""
    return f"""
<h2>Correction settlement</h2>
<table class="compact">
{rows}
</table>"""


def _employee_payment_method_html(payment: dict) -> str:
    label = _payment_method_label(payment.get("method"))
    pay_date = payment.get("date")
    date_row = (
        f"<tr><td>Payment date</td><td>{pay_date}</td></tr>" if pay_date else ""
    )
    return f"""
<h2>Payment</h2>
<table class="compact">
<tr><td>Payment method</td><td>{label}</td></tr>
{date_row}
</table>"""


def _cash_amount_received(batch: dict, line: dict, details: dict, totals: dict) -> float:
    """Return cash actually recorded as received. Preparation amounts are not cash receipts."""
    from backend.payroll_payment_facts import payment_facts

    fact = payment_facts(line, batch or {})
    paid = float(fact.get("paid") or 0)
    if paid > 0:
        return paid
    status = str(line.get("payment_status") or "").strip().lower()
    recorded = str((details.get("settlement") or {}).get("payment_recorded") or "").strip().lower()
    if status in {"paid", "partially_paid", "partial"} or recorded in {"paid", "partially_paid", "partial"}:
        payment = details.get("payment") or {}
        amt = payment.get("cash_amount")
        if amt is None or str(amt).strip() == "":
            amt = (details.get("settlement") or {}).get("amount_paid") or totals.get("amount_paid")
        return float(_money(amt))
    return 0.0


def _cash_receipt_section_html(
    line: dict, payment: dict, totals: dict, *, batch: Optional[dict] = None, details: Optional[dict] = None
) -> str:
    details = details or {"payment": payment, "settlement": {}}
    received = _cash_amount_received(batch or {}, line, details, totals)
    if received <= 0:
        return ""
    amt_str = f"${received:,.2f}"
    return f"""
<div class="cash-receipt">
<h2>Cash Payment Acknowledgment</h2>
<div class="row"><strong>Amount received:</strong> {amt_str}</div>
<p class="ack">I acknowledge receipt of the cash payment shown above.</p>
<table class="sig-row">
<tr>
<td class="sig-field">
<div class="sig-label">Employee Signature</div>
<div class="sig-line sig-line-large"></div>
</td>
<td class="sig-field sig-date">
<div class="sig-label">Date</div>
<div class="sig-line sig-line-date"></div>
</td>
</tr>
</table>
</div>"""


def _render_paystub_html(
    batch: dict,
    line: dict,
    details: dict,
    totals: dict,
    *,
    preview: bool = False,
    copy_mode: str = "employee",
    conn: Optional[Any] = None,
    organization_id: Optional[int] = None,
) -> str:
    if not can_generate_paystub_for_line(batch, details, preview=preview):
        raise ValueError("Official paystub not available for this payment — use payment receipt")
    copy = _paystub_copy_mode(copy_mode)
    is_employee = copy == "employee"
    er = details.get("employer_taxes") or {}
    payment = details.get("payment") or {}
    settlement = details.get("settlement") or {}
    tax_summary = details.get("tax_summary") or {}
    method_key = payment_method_key(details)
    gross = float(totals["gross_pay"])
    net_pay = float(totals["net_pay"])
    net_paid = float(totals.get("net_paid_to_employee") or totals["amount_paid"])
    emp_tax_total = float(totals["total_employee_deductions"])
    withheld = float(totals.get("amount_withheld") or 0)
    paid_full_gross = bool(settlement.get("paid_full_gross_without_withholding"))

    preview_banner = (
        "<p class='preview-banner'><strong>PREVIEW</strong> — not finalized. Verify before locking.</p>"
        if preview
        else ""
    )
    copy_badge = "EMPLOYEE COPY" if is_employee else "EMPLOYER COPY — INTERNAL RECORD"
    title = "Employee Paystub" if is_employee else "Employer Payroll Record"
    estimated_note = (
        "<p class='internal'>Estimated withholding — verify with accountant before finalizing.</p>"
        if tax_summary.get("estimated") and not is_employee
        else ""
    )

    org_id = organization_id or batch.get("organization_id")
    branding = (
        _organization_print_branding(conn, int(org_id), logo_height_px=PAYSTUB_LOGO_HEIGHT_PX)
        if conn is not None and org_id
        else {
            "company_name": "",
            "logo_html": "",
            "address_line": "",
            "address_line2": "",
            "contact_line": "",
        }
    )
    brand_head_html = _paystub_brand_head_html(branding, title)

    worker = line.get("worker_name_snapshot") or ""
    emp_id = line.get("employee_id") or ""
    hours = float(line.get("approved_hours") or 0)
    rate = float(line.get("rate") or 0)

    cash_receipt_separate = is_employee and method_key == "cash"

    if is_employee:
        ytd = (
            compute_paystub_ytd(conn, int(org_id), batch, line, details, totals)
            if conn is not None and org_id
            else _add_paystub_ytd(
                _empty_paystub_ytd(),
                _line_paystub_ytd_components(line, details, totals),
            )
        )
        employee_meta = f"""
<p class="employee-meta"><strong>{worker}</strong><br>
Pay period: {display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}</p>"""
        paid_on = paystub_ytd_as_of_date(batch, line, payment)
        if paid_on:
            from html import escape

            assigned = paystub_actual_payment_date(batch, line, payment)
            date_basis = (
                "official pay date"
                if assigned
                and not any(_paystub_date_text(raw) for raw in (payment.get("date"), line.get("payment_date")))
                else "payment date"
            )
            if not assigned:
                date_basis = "projected payment date"
            projected = paystub_ytd_is_projected(batch, line, details, preview=preview)
            label = "Projected YTD" if projected else "YTD"
            employee_meta += (
                f'<p class="meta">{label} through {escape(paid_on)} ({date_basis}, not pay period end).</p>'
            )
        earnings_html = _employee_earnings_ytd_html(hours, rate, gross, ytd, line=line)
        emp_tax_table = _employee_taxes_ytd_html(details, totals, ytd)
        net_pay_html = _employee_net_pay_ytd_html(
            net_pay, net_paid, ytd, correction_accounting=bool(settlement.get("correction_accounting"))
        )
        tax_balance_html = ""
        if bool(details.get("show_tax_payment_section", True)):
            tax_balance_html = _employee_tax_balance_html(totals)
        payment_html = _employee_payment_method_html(payment) + _correction_settlement_html(
            settlement, totals
        )
        cash_receipt_html = (
            _cash_receipt_section_html(line, payment, totals, batch=batch, details=details)
            if cash_receipt_separate
            else ""
        )

        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title} — {worker}</title>
<style>{_paystub_base_css()}</style></head><body>
<div class="paystub-sheet">
<div class="copy-badge">{copy_badge}</div>
{brand_head_html}
{preview_banner}
{employee_meta}
{earnings_html}
{emp_tax_table}
{net_pay_html}
{tax_balance_html}
{payment_html}
{cash_receipt_html}
</div>
</body></html>"""

    emp_ded_rows = []
    for key, label in PAYSTUB_DEDUCTION_LINES:
        val = float(_money((details.get("employee_deductions") or {}).get(key)))
        emp_ded_rows.append(_paystub_money_row(label, val))
    emp_tax_table = f"""
<h2>Employee Taxes</h2>
<table class="compact">
<tr><th>Tax</th><th class="amount">Amount</th></tr>
{"".join(emp_ded_rows)}
{_paystub_money_row('Total employee taxes', emp_tax_total, True)}
</table>"""

    net_pay_html = f"""
<h2>Net Pay</h2>
<table class="compact">
{_paystub_money_row('Net pay (after taxes)', net_pay)}
{_paystub_money_row('Amount paid to employee', net_paid, True)}
</table>"""

    employee_info_html = f"""
<h2>Employee Information</h2>
<dl class="info-grid">
<dt>Employee name</dt><dd>{worker}</dd>
{f'<dt>Employee ID</dt><dd>{emp_id}</dd>' if emp_id else ''}
<dt>Pay period</dt><dd>{display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}</dd>
<dt>Hours worked</dt><dd>{hours:.2f}</dd>
<dt>Hourly rate</dt><dd>${rate:,.2f}</dd>
</dl>"""

    earnings_html = _employee_earnings_html(hours, rate, gross, line=line)

    gross_paid_note = ""
    tax_balance = float(totals.get("tax_balance_owed") or 0)
    if not settlement.get("correction_accounting") and (
        paid_full_gross or (net_paid > net_pay and withheld < emp_tax_total * 0.5)
    ):
        parts = [
            "Amount paid exceeds net pay because taxes were not withheld from this payment."
        ]
        if tax_balance > 0:
            parts.append(
                f"Estimated tax balance for this period: ${tax_balance:,.2f} "
                "(not collected with this payment)."
            )
        gross_paid_note = f"<p class='note-box'>{' '.join(parts)}</p>"

    paid_to_employee_label = (
        "Cumulative amount paid"
        if settlement.get("correction_accounting")
        else "Amount paid to employee"
    )
    net_pay_html = f"""
<h2>Net Pay</h2>
<table class="compact">
{_paystub_money_row('Net pay (after taxes)', net_pay)}
{_paystub_money_row(paid_to_employee_label, net_paid, True)}
</table>
{gross_paid_note}"""

    catch_up = float(totals.get("tax_catch_up_adjustment") or 0)
    catch_up_html = ""
    if catch_up > 0 or float(totals.get("prior_tax_balance") or 0) > 0:
        catch_up_html = f"""
<h2>Tax Catch-Up</h2>
<table class="compact">
{_paystub_money_row('Current period taxes', float(totals.get('current_period_taxes') or 0))}
{_paystub_money_row('Prior tax balance', float(totals.get('prior_tax_balance') or 0))}
{_paystub_money_row('Catch-up withholding', catch_up)}
{_paystub_money_row('Total taxes collected', withheld)}
</table>"""
    tax_balance_html = f"""
<h2>Tax Balances (Audit)</h2>
<table class="compact">
{_paystub_money_row('Prior period tax balance', float(totals.get('prior_tax_balance') or 0))}
{_paystub_money_row('Prior period adjustment', -float(totals.get('prior_period_adjustment') or 0)) if float(totals.get('prior_period_adjustment') or 0) > 0 else ''}
{_paystub_money_row('Current period taxes', float(totals.get('current_period_taxes') or 0))}
{_paystub_money_row('Total tax liability', float(totals.get('total_tax_liability') or 0))}
{_paystub_money_row('Actual tax withheld', withheld)}
{_paystub_money_row('Remaining balance', float(totals.get('remaining_tax_balance') or 0), True)}
{_paystub_money_row('Tax balance owed (period)', float(totals.get('tax_balance_owed') or 0))}
</table>
{catch_up_html}"""

    payment_html = f"""
<h2>Payment Information</h2>
<table class="compact">
{_payment_detail_rows(payment, totals, cash_receipt_separate=False)}
</table>
{_correction_settlement_html(settlement, totals)}"""

    employer_html = ""
    if not is_employee:
        er_rows = "".join(
            _paystub_money_row(label, float(_money(er.get(key))))
            for key, label in PAYSTUB_EMPLOYER_TAX_LINES
        )
        mctmt = float(_money(er.get("other")))
        if mctmt > 0:
            er_rows += _paystub_money_row("MCTMT", mctmt)
        employer_html = f"""
<h2>Employer Taxes</h2>
<table class="compact">
<tr><th>Tax</th><th class="amount">Amount</th></tr>
{er_rows}
{_paystub_money_row('Total employer taxes', float(totals['total_employer_taxes']), True)}
<tr class="total"><td>Employer cost</td><td class="amount">${totals['employer_cost']:,.2f}</td></tr>
</table>
<h2>Settlement</h2>
<table class="compact">
{_paystub_money_row('Cumulative amount paid' if settlement.get('correction_accounting') else 'Amount paid', float(totals.get('amount_paid') or 0))}
{_paystub_money_row('Amount withheld', withheld)}
{_paystub_money_row('Prior unpaid taxes', float(totals.get('prior_unpaid_taxes') or 0))}
{_paystub_money_row('Catch-up withholding', float(settlement.get('catch_up_withholding') or 0))}
</table>"""

    notes_html = _paystub_notes_html(batch, details)
    notes_block = f'<div class="notes">{notes_html}</div>' if notes_html else ""

    finalized_footer = ""
    if batch.get("payout_details_finalized_at") and not preview:
        finalized_footer = f"<p class='meta'>Finalized {batch.get('payout_details_finalized_at')}</p>"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title} — {worker}</title>
<style>{_paystub_base_css()}</style></head><body>
<div class="paystub-sheet">
<div class="copy-badge">{copy_badge}</div>
{brand_head_html}
{preview_banner}
{estimated_note}
{employee_info_html}
{earnings_html}
{emp_tax_table}
{net_pay_html}
{tax_balance_html}
{payment_html}
{employer_html}
{notes_block}
{finalized_footer}
</div>
</body></html>"""


def _extract_paystub_sheet(html: str) -> str:
    start = html.find("<div class=\"paystub-sheet\">")
    end = html.rfind("</div>\n</body>")
    if start >= 0 and end > start:
        return html[start : end + len("</div>")]
    return html


def _combine_paystub_documents(
    batch: dict,
    sheets: list[str],
    *,
    title: str,
    subtitle: str = "",
) -> str:
    if not sheets:
        raise ValueError("No paystub sheets to combine")
    sub = subtitle or f"Pay period: {display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>{_paystub_base_css()}</style></head><body>
<h1>{title}</h1>
<p class="meta">{sub}</p>
{"".join(sheets)}
</body></html>"""


def generate_paystub_html(
    conn,
    organization_id: int,
    batch_id: int,
    line_id: int,
    *,
    preview: bool = False,
    copy_mode: str = "employee",
) -> str:
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not preview and not batch.get("payout_details_finalized_at"):
        raise ValueError("Paystub not available until payout details are finalized")
    line = next(
        (ln for ln in batch.get("lines") or [] if int(ln.get("id")) == int(line_id)),
        None,
    )
    if not line:
        raise ValueError("Line not found")
    details = line.get("payout_details") or parse_line_payout_details(line)
    totals = line.get("payout_totals") or compute_line_totals(line, details)
    return _render_paystub_html(
        batch,
        line,
        details,
        totals,
        preview=preview,
        copy_mode=copy_mode,
        conn=conn,
        organization_id=int(organization_id),
    )


def preview_paystub_html(
    conn,
    organization_id: int,
    batch_id: int,
    line_id: int,
    payout_details_patch: dict,
    *,
    batch_note: Optional[str] = None,
    copy_mode: str = "employee",
) -> str:
    """Render paystub from unsaved draft values (preview before finalize)."""
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_ready_for_payout_details(batch):
        raise ValueError("Batch must be approved for payment before previewing paystubs")
    line = next(
        (ln for ln in batch.get("lines") or [] if int(ln.get("id")) == int(line_id)),
        None,
    )
    if not line:
        raise ValueError("Line not found")
    gross = float(_money(line.get("gross_amount") or line.get("total_amount") or 0))
    existing = _parse_json_blob(line.get("payout_details_json"))
    merged = _merge_line_details(existing, payout_details_patch or {}, gross=gross)
    preview_batch = dict(batch)
    if batch_note is not None:
        preview_batch["batch_note"] = str(batch_note or "").strip() or None
    preview_line = dict(line)
    totals = compute_line_totals(preview_line, merged)
    return _render_paystub_html(
        preview_batch,
        preview_line,
        merged,
        totals,
        preview=True,
        copy_mode=copy_mode,
        conn=conn,
        organization_id=int(organization_id),
    )


def generate_batch_paystubs_html(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    preview: bool = False,
    copy_mode: str = "employee",
) -> str:
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not preview and not batch.get("payout_details_finalized_at"):
        raise ValueError("Paystubs not available until payout details are finalized")
    sheets: list[str] = []
    for line in batch.get("lines") or []:
        details = line.get("payout_details") or parse_line_payout_details(line)
        if not can_generate_paystub_for_line(batch, details, preview=preview):
            continue
        totals = line.get("payout_totals") or compute_line_totals(line, details)
        html = _render_paystub_html(
            batch,
            line,
            details,
            totals,
            preview=preview,
            copy_mode=copy_mode,
            conn=conn,
            organization_id=int(organization_id),
        )
        sheets.append(_extract_paystub_sheet(html))
    if not sheets:
        raise ValueError("No paystubs available for this batch")
    copy = _paystub_copy_mode(copy_mode)
    title = (
        f"Batch {batch.get('batch_name')} — Employee Paystubs"
        if copy == "employee"
        else f"Batch {batch.get('batch_name')} — Employer Records"
    )
    return _combine_paystub_documents(batch, sheets, title=title)


def _parse_archive_batch_ids(raw: Optional[str]) -> Optional[list[int]]:
    if raw is None or str(raw).strip() == "":
        return None
    ids: list[int] = []
    for part in str(raw).replace(" ", ",").split(","):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    return ids or None


def _archive_batch_filters_sql(
    *,
    worker_category: Optional[str] = None,
    pay_period_start: Optional[str] = None,
    pay_period_end: Optional[str] = None,
    batch_ids: Optional[list[int]] = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if worker_category and worker_category != "all":
        clauses.append("pb.worker_category = %s")
        params.append(str(worker_category))
    if pay_period_start:
        clauses.append("pb.pay_period_end >= %s")
        params.append(str(pay_period_start))
    if pay_period_end:
        clauses.append("pb.pay_period_start <= %s")
        params.append(str(pay_period_end))
    if batch_ids:
        placeholders = ",".join(["%s"] * len(batch_ids))
        clauses.append(f"pb.id IN ({placeholders})")
        params.extend([int(x) for x in batch_ids])
    clauses.append(
        "(pb.document_mode IS NULL OR pb.document_mode = '' OR pb.document_mode = 'official_paystub')"
    )
    sql = " AND ".join(clauses)
    return sql, params


def fetch_finalized_archive_batches(
    conn,
    organization_id: int,
    *,
    worker_category: Optional[str] = None,
    pay_period_start: Optional[str] = None,
    pay_period_end: Optional[str] = None,
    batch_ids: Optional[list[int]] = None,
) -> list[dict]:
    """Finalized payout batches eligible for paystub archive (official paystub mode)."""
    ensure_payout_details_columns(conn.cursor())
    extra_sql, extra_params = _archive_batch_filters_sql(
        worker_category=worker_category,
        pay_period_start=pay_period_start,
        pay_period_end=pay_period_end,
        batch_ids=batch_ids,
    )
    c = conn.cursor(dictionary=True)
    c.execute(
        f"""
        SELECT pb.id, pb.batch_name, pb.pay_period_start, pb.pay_period_end, pb.worker_category
        FROM payout_batches pb
        WHERE pb.organization_id = %s
          AND pb.payout_details_finalized_at IS NOT NULL
          AND {extra_sql}
        ORDER BY pb.pay_period_start ASC, pb.id ASC
        """,
        tuple([int(organization_id)] + extra_params),
    )
    return [json_safe(r) for r in c.fetchall() or []]


def list_paystub_archive_employees(
    conn,
    organization_id: int,
    *,
    worker_category: Optional[str] = None,
    pay_period_start: Optional[str] = None,
    pay_period_end: Optional[str] = None,
    batch_ids: Optional[list[int]] = None,
) -> list[dict]:
    extra_sql, extra_params = _archive_batch_filters_sql(
        worker_category=worker_category,
        pay_period_start=pay_period_start,
        pay_period_end=pay_period_end,
        batch_ids=batch_ids,
    )
    c = conn.cursor(dictionary=True)
    c.execute(
        f"""
        SELECT DISTINCT pbl.user_id, pbl.worker_name_snapshot AS worker_name
        FROM payout_batch_lines pbl
        JOIN payout_batches pb ON pb.id = pbl.batch_id
        WHERE pb.organization_id = %s
          AND pb.payout_details_finalized_at IS NOT NULL
          AND pbl.user_id IS NOT NULL
          AND {extra_sql}
        ORDER BY pbl.worker_name_snapshot ASC, pbl.user_id ASC
        """,
        tuple([int(organization_id)] + extra_params),
    )
    return [
        {
            "user_id": int(r["user_id"]),
            "worker_name": str(r.get("worker_name") or ""),
        }
        for r in c.fetchall() or []
        if r.get("user_id")
    ]


def generate_employee_paystub_archive_html(
    conn,
    organization_id: int,
    viewing_user_id: int,
    *,
    worker_category: Optional[str] = None,
    pay_period_start: Optional[str] = None,
    pay_period_end: Optional[str] = None,
    user_id: Optional[int] = None,
    batch_ids: Optional[list[int]] = None,
    copy_mode: str = "employee",
) -> str:
    """All paystubs grouped by employee, spanning multiple finalized pay periods."""
    batches = fetch_finalized_archive_batches(
        conn,
        organization_id,
        worker_category=worker_category,
        pay_period_start=pay_period_start,
        pay_period_end=pay_period_end,
        batch_ids=batch_ids,
    )
    if not batches:
        raise ValueError("No finalized payout batches match filters")

    entries: list[dict[str, Any]] = []
    for batch_row in batches:
        batch_id = int(batch_row["id"])
        batch = get_payout_batch_details(conn, organization_id, batch_id)
        if not batch:
            continue
        if not can_view_paystub(conn, viewing_user_id, batch, preview=False):
            continue
        for line in batch.get("lines") or []:
            line_uid = line.get("user_id")
            if user_id is not None and int(line_uid or 0) != int(user_id):
                continue
            details = line.get("payout_details") or parse_line_payout_details(line)
            if not can_generate_paystub_for_line(batch, details):
                continue
            totals = line.get("payout_totals") or compute_line_totals(line, details)
            html = _render_paystub_html(
                batch,
                line,
                details,
                totals,
                preview=False,
                copy_mode=copy_mode,
                conn=conn,
                organization_id=int(organization_id),
            )
            sheet = _extract_paystub_sheet(html)
            worker_name = str(line.get("worker_name_snapshot") or "Employee")
            entries.append(
                {
                    "user_id": int(line_uid or 0),
                    "worker_name": worker_name,
                    "pay_period_start": str(batch.get("pay_period_start") or ""),
                    "batch_id": batch_id,
                    "sheet": sheet,
                }
            )

    if not entries:
        raise ValueError("No paystubs available for archive filters")

    entries.sort(
        key=lambda e: (
            e["worker_name"].lower(),
            e["user_id"],
            e["pay_period_start"],
            e["batch_id"],
        )
    )

    from itertools import groupby

    groups: list[tuple[int, list[dict[str, Any]]]] = []
    for uid, group in groupby(entries, key=lambda e: e["user_id"]):
        groups.append((uid, list(group)))

    sections: list[str] = []
    for _uid, group_entries in groups:
        name = group_entries[0]["worker_name"]
        sheets = "".join(e["sheet"] for e in group_entries)
        sections.append(
            f"<div class='employee-paystub-group'>"
            f"<h2 class='employee-name'>{name}</h2>"
            f"{sheets}</div>"
        )

    copy = _paystub_copy_mode(copy_mode)
    title = (
        "Employee Paystub Archive"
        if copy == "employee"
        else "Employer Payroll Record Archive"
    )
    period_bits = [
        str(pay_period_start or "").strip(),
        str(pay_period_end or "").strip(),
    ]
    period_label = ""
    if period_bits[0] and period_bits[1]:
        period_label = f"Pay periods {period_bits[0]} – {period_bits[1]}"
    elif period_bits[0]:
        period_label = f"From {period_bits[0]}"
    elif period_bits[1]:
        period_label = f"Through {period_bits[1]}"
    else:
        starts = [str(b.get("pay_period_start") or "") for b in batches]
        ends = [str(b.get("pay_period_end") or "") for b in batches]
        if starts and ends:
            period_label = f"Pay periods {min(starts)} – {max(ends)}"

    employee_count = len(groups)
    paystub_count = len(entries)
    intro = (
        f"<p class='archive-intro'>{period_label} · "
        f"{employee_count} employee(s) · {paystub_count} paystub(s)</p>"
    )
    if user_id is not None and groups:
        title = f"{groups[0][1][0]['worker_name']} — Paystub Archive"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>{_paystub_base_css()}</style></head><body>
<h1>{title}</h1>
{intro}
{"".join(sections)}
</body></html>"""


def generate_employer_payroll_packet_html(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    preview: bool = False,
) -> str:
    """Employer copies of all paystubs plus pay register summary."""
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    paystubs_html = generate_batch_paystubs_html(
        conn, organization_id, batch_id, preview=preview, copy_mode="employer"
    )
    register_html = generate_pay_register_html(
        conn, organization_id, batch_id, preview=preview
    )
    paystub_sheets = _extract_paystub_sheet(paystubs_html)
    # Pay register is a full document — append its body content after paystubs.
    reg_start = register_html.find("<body>")
    reg_end = register_html.rfind("</body>")
    register_body = ""
    if reg_start >= 0 and reg_end > reg_start:
        register_body = register_html[reg_start + 6:reg_end].strip()
    title = f"Employer Payroll Packet — {batch.get('batch_name')}"
    combined_sheets = [paystub_sheets]
    if register_body:
        combined_sheets.append(
            f"<div class='paystub-sheet'><h1>Pay Register</h1>{register_body}</div>"
        )
    return _combine_paystub_documents(
        batch,
        combined_sheets,
        title=title,
        subtitle=f"Employer internal record · Pay period {display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}",
    )


def generate_pay_register_html(
    conn,
    organization_id: int,
    batch_id: int,
    *,
    preview: bool = False,
) -> str:
    from backend.payroll_overtime import earnings_breakdown_from_line

    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not preview and not batch.get("payout_details_finalized_at"):
        raise ValueError("Pay register not available until payout details are finalized")
    if not batch_ready_for_payout_details(batch) and preview:
        raise ValueError("Batch must be approved for payment before previewing pay register")

    rows_html = []
    sum_base = sum_ot_prem = sum_other = sum_gross = sum_net = sum_wh = 0.0
    sum_reg_h = sum_ot_h = 0.0
    for line in batch.get("lines") or []:
        details = line.get("payout_details") or parse_line_payout_details(line)
        totals = line.get("payout_totals") or compute_line_totals(line, details)
        breakdown = earnings_breakdown_from_line({**line, "gross_amount": totals["gross_pay"]})
        gross = float(breakdown["gross_pay"])
        net = float(totals.get("net_paid_to_employee") or totals["amount_paid"])
        withheld = float(totals.get("amount_withheld") or 0)
        method = _payment_method_label((details.get("payment") or {}).get("method"))
        sum_base += float(breakdown["base_earnings"])
        sum_ot_prem += float(breakdown["ot_premium"])
        sum_other += float(breakdown["other_earnings"])
        sum_reg_h += float(breakdown["regular_hours"])
        sum_ot_h += float(breakdown["ot_hours"])
        sum_gross += gross
        sum_net += net
        sum_wh += withheld
        rows_html.append(
            f"<tr><td>{line.get('worker_name_snapshot')}</td>"
            f"<td style='text-align:right'>{breakdown['regular_hours']:.2f}</td>"
            f"<td style='text-align:right'>{breakdown['ot_hours']:.2f}</td>"
            f"<td style='text-align:right'>${breakdown['base_earnings']:,.2f}</td>"
            f"<td style='text-align:right'>${breakdown['ot_premium']:,.2f}</td>"
            f"<td style='text-align:right'>${breakdown['other_earnings']:,.2f}</td>"
            f"<td style='text-align:right'>${gross:,.2f}</td>"
            f"<td style='text-align:right'>${withheld:,.2f}</td>"
            f"<td style='text-align:right'>${net:,.2f}</td>"
            f"<td>{method}</td></tr>"
        )

    preview_banner = (
        "<p class='preview-banner'><strong>PREVIEW</strong> — not finalized.</p>"
        if preview
        else ""
    )
    from backend.veewash_branding import veewash_logo_img_html

    logo_html = veewash_logo_img_html(height_px=48)
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Pay Register — {batch.get('batch_name')}</title>
<style>
  body {{ font-family: system-ui, sans-serif; color: #0f172a; margin: 24px; }}
  h1 {{ color: #0097b2; font-size: 1.35rem; }}
  .meta {{ color: #475569; margin-bottom: 16px; }}
  .note {{ color: #64748b; font-size: 0.85rem; margin-bottom: 12px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; }}
  th {{ text-align: left; color: #007a91; background: #f8fafc; }}
  .total {{ font-weight: 700; background: #f1f5f9; }}
  .preview-banner {{ background: #fef3c7; color: #92400e; padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; }}
</style></head><body>
{logo_html}
<h1>Pay Register — {batch.get('batch_name')}</h1>
{preview_banner}
<p class="meta">Pay period: {display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}</p>
<p class="note">OT Premium represents only the additional amount paid above the employee’s regular hourly rate.
Regular/Base earnings include overtime hours at the regular rate.</p>
<table>
<thead><tr>
<th>Employee</th>
<th style="text-align:right">Reg hrs</th>
<th style="text-align:right">OT hrs</th>
<th style="text-align:right">Regular/Base</th>
<th style="text-align:right">OT Premium</th>
<th style="text-align:right">Other</th>
<th style="text-align:right">Gross</th>
<th style="text-align:right">Withheld</th>
<th style="text-align:right">Net paid</th>
<th>Method</th>
</tr></thead>
<tbody>
{"".join(rows_html)}
<tr class="total">
<td>Total</td>
<td style="text-align:right">{sum_reg_h:,.2f}</td>
<td style="text-align:right">{sum_ot_h:,.2f}</td>
<td style="text-align:right">${sum_base:,.2f}</td>
<td style="text-align:right">${sum_ot_prem:,.2f}</td>
<td style="text-align:right">${sum_other:,.2f}</td>
<td style="text-align:right">${sum_gross:,.2f}</td>
<td style="text-align:right">${sum_wh:,.2f}</td>
<td style="text-align:right">${sum_net:,.2f}</td>
<td></td>
</tr>
</tbody>
</table>
</body></html>"""


def generate_payment_receipt_html(
    conn, organization_id: int, batch_id: int, line_id: int
) -> str:
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch.get("payout_details_finalized_at"):
        raise ValueError("Payment receipt not available until payout details are finalized")
    line = next(
        (ln for ln in batch.get("lines") or [] if int(ln.get("id")) == int(line_id)),
        None,
    )
    if not line:
        raise ValueError("Line not found")
    details = line.get("payout_details") or parse_line_payout_details(line)
    if not can_generate_receipt_for_line(batch, details):
        raise ValueError("Payment receipt not available for this line")
    totals = line.get("payout_totals") or compute_line_totals(line, details)
    payment = details.get("payment") or {}
    settlement = details.get("settlement") or {}
    method = _payment_method_label(payment.get("method"))
    is_cash = payment_method_key(details) == "cash"
    user_meta = _user_display_meta(conn, line.get("user_id"))
    employee_id = user_meta.get("employee_id") or "—"
    prepared = _user_display_meta(conn, batch.get("payout_details_finalized_by"))
    confirmed = _user_display_meta(conn, batch.get("accountant_payment_confirmed_by"))
    notes = str(payment.get("notes") or payment.get("reference") or "").strip() or "—"
    branding = _organization_print_branding(conn, organization_id, logo_height_px=52)
    logo_html = branding["logo_html"]
    company_name = branding["company_name"]

    gross = float(totals["gross_pay"])
    taxes_withheld = float(totals.get("amount_withheld") or 0)
    net_cash = float(
        payment.get("cash_amount") or totals.get("net_paid_to_employee") or totals["amount_paid"]
    )
    if is_cash and net_cash <= 0:
        net_cash = round(gross - taxes_withheld, 2)

    def row(label: str, val: str) -> str:
        return f"<tr><td>{label}</td><td>{val}</td></tr>"

    def money_row(label: str, amt: float) -> str:
        return f"<tr><td>{label}</td><td style='text-align:right'>${amt:,.2f}</td></tr>"

    title = "Cash Payment Receipt" if is_cash else "Payment Receipt"
    cash_fields = ""
    signature_block = ""
    if is_cash:
        cash_fields = f"""
<table>
{money_row('Gross pay', gross)}
{money_row('Taxes withheld', taxes_withheld)}
{money_row('Net cash received', net_cash)}
</table>
<table>
{row('Cash amount', f"${float(_money(payment.get('cash_amount') or net_cash)):,.2f}")}
{row('Date paid', str(payment.get('date') or '—'))}
{row('Paid by', str(payment.get('paid_by') or prepared.get('display_name') or '—'))}
{row('Receipt number', str(payment.get('receipt_number') or '—'))}
</table>"""
        sig_name = str(payment.get("employee_signature") or "").strip()
        signature_block = f"""
<p class="ack">I acknowledge receipt of the above cash payment.</p>
<p class="sig-line">Employee signature: {sig_name or '________________________'}</p>
<p class="sig-line">Date: ________________________</p>"""

    body_table = cash_fields if is_cash else f"""
<table>
{row('Employee', str(line.get('worker_name_snapshot') or '—'))}
{row('Employee ID', employee_id)}
{row('Pay period', f"{display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}")}
{row('Approved hours', f"{float(line.get('approved_hours') or 0):.2f}")}
{row('Rate', f"${float(line.get('rate') or 0):,.2f}/hr")}
{row('Gross earnings', f"${gross:,.2f}")}
{row('Amount paid', f"${totals['amount_paid']:,.2f}")}
{row('Payment method', method)}
{row('Payment date', str(payment.get('date') or '—'))}
{row('Notes / reference', notes)}
</table>
<table>
{row('Prepared by', prepared.get('display_name') or '—')}
{row('Payment confirmed by', confirmed.get('display_name') or '—')}
</table>"""

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{title} — {line.get('worker_name_snapshot')}</title>
<style>
  body {{ font-family: system-ui, sans-serif; color: #0f172a; margin: 24px; }}
  h1 {{ color: #0097b2; font-size: 1.4rem; }}
  .meta {{ color: #475569; margin-bottom: 16px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
  td {{ padding: 6px 8px; border-bottom: 1px solid #e2e8f0; }}
  .brand {{ border-top: 3px solid #0097b2; padding-top: 12px; }}
  .brand-head {{ display: flex; align-items: center; gap: 12px; margin-bottom: 8px; }}
  .notice {{ font-size: 0.85rem; color: #64748b; margin-top: 20px; }}
  .ack {{ margin-top: 28px; font-weight: 600; }}
  .sig-line {{ margin: 16px 0; }}
</style></head><body>
<div class="brand">
<div class="brand-head">{logo_html}<h1 style="margin:0">{company_name}</h1></div>
<p class="meta"><strong>{title}</strong></p>
<p class="meta">Employee: <strong>{line.get('worker_name_snapshot')}</strong><br>
Pay period: {display_pay_period(batch.get('pay_period_start'), batch.get('pay_period_end'))}</p>
{body_table}
{signature_block}
<p class="notice">{'Retain signed copy for payroll records.' if is_cash else 'Proof of manual payment — not a wage statement or official paystub.'}</p>
<p class="meta" style="margin-top:12px">Finalized {batch.get('payout_details_finalized_at')}</p>
</div>
</body></html>"""
    return html


def fetch_vendor_receipt_ytd_prior(
    conn,
    organization_id: int,
    user_id: int,
    *,
    year: int,
    pay_date: str,
    current_batch_id: Optional[int] = None,
    exclude_line_id: Optional[int] = None,
) -> float:
    from backend.payroll_cash_ytd import contractor_cash_ytd_prior

    return contractor_cash_ytd_prior(conn, organization_id, user_id, year=year, pay_date=pay_date,
                                     current_batch_id=current_batch_id, exclude_line_id=exclude_line_id)


def _vendor_worker_contact(conn, user_id: Optional[int]) -> dict[str, str]:
    if not user_id:
        return {"phone": "", "email": ""}
    c = conn.cursor(dictionary=True)
    try:
        c.execute(
            "SELECT email, mobile FROM payroll_profiles WHERE user_id=%s LIMIT 1",
            (int(user_id),),
        )
    except Exception:
        return {"phone": "", "email": ""}
    row = c.fetchone() or {}
    return {
        "phone": str(row.get("mobile") or "").strip(),
        "email": str(row.get("email") or "").strip(),
    }


def _vendor_receipt_type_label(worker_category: str) -> str:
    if worker_category == "temp":
        return "Temporary / Short-Term Contractor"
    if worker_category == "contractor_1099":
        return "1099 Contractor"
    return "Contractor"


def _org_service_recipient(conn, organization_id) -> dict[str, str]:
    """Legal/display name + full address of the client the work was performed for.

    Reuses the existing employer/organization settings resolver (legal name,
    structured address). Identifies the service recipient, not the vendor.
    """
    if not organization_id:
        return {"name": "", "address": ""}
    name = ""
    address = ""
    try:
        from backend.hr_compliance import fetch_hr_org_settings

        settings = fetch_hr_org_settings(conn, int(organization_id)) or {}
        name = str(settings.get("employer_name") or "").strip()
        address = str(settings.get("employer_address") or "").strip()
    except Exception:  # pragma: no cover - settings lookup is best-effort
        pass
    if not name:
        name = _org_display_name(conn, organization_id)
    return {"name": name, "address": address}


def _org_display_name(conn, organization_id) -> str:
    """Display name of the organization the work was performed for (the client).

    Identifies the service recipient, not the contractor vendor, so it resolves
    from the batch's organization record.
    """
    if not organization_id:
        return ""
    c = conn.cursor(dictionary=True)
    try:
        c.execute(
            "SELECT display_name, slug FROM organizations WHERE id=%s LIMIT 1",
            (int(organization_id),),
        )
    except Exception:
        return ""
    row = c.fetchone() or {}
    return str(row.get("display_name") or row.get("slug") or "").strip()


def generate_vendor_receipt_html(
    conn,
    organization_id: int,
    batch_id: int,
    line_id: int,
    *,
    preview: bool = False,
) -> str:
    """Contractor Invoice & Payment Receipt for a temp/1099 line (replaces paystub).

    Branding (name/address/logo) comes from the line's resolved vendor. YTD is the
    payout-based total paid this calendar year, including this payment.
    """
    import html as _html

    from backend.business_time import business_today
    from backend.payroll_overtime import compute_contractor_invoice_earnings
    from backend.payroll_payment_facts import payment_facts, projected_payment_events
    from backend.payroll_vendors import resolve_line_vendor

    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_uses_vendor_receipt(batch):
        raise ValueError("Vendor receipt applies to temp / 1099 batches only")
    if not preview and not batch.get("payout_details_finalized_at"):
        raise ValueError("Vendor receipt not available until payout details are finalized")
    line = next(
        (ln for ln in batch.get("lines") or [] if int(ln.get("id")) == int(line_id)),
        None,
    )
    if not line:
        raise ValueError("Line not found")
    details = line.get("payout_details") or parse_line_payout_details(line)
    totals = line.get("payout_totals") or compute_line_totals(line, details)
    payment = details.get("payment") or {}

    vendor = resolve_line_vendor(conn, int(organization_id), line, batch) or {}
    contact = _vendor_worker_contact(conn, line.get("user_id"))

    gross = float(
        _money(line.get("total_amount") or line.get("gross_amount") or totals.get("gross_pay") or 0)
    )
    today = business_today()
    facts = payment_facts(line, batch, cutoff=today)
    events = projected_payment_events(facts)
    amount_paid = float(facts["effective_paid"])
    invoice = compute_contractor_invoice_earnings({**line, "gross_amount": gross})
    reg_hours = float(invoice.get("regular_hours") or 0)
    ot_hours = float(invoice.get("ot_hours") or 0)
    reg_rate = float(invoice.get("regular_rate") or 0)
    ot_rate = float(invoice.get("ot_rate") or 0)
    reg_earn = float(invoice.get("regular_earnings") or 0)
    ot_earn = float(invoice.get("overtime_earnings") or 0)
    other_earn = float(invoice.get("other_earnings") or 0)
    # Receipt total must reconcile to stored total (never invent OT that wasn't paid).
    total_due = float(invoice.get("gross_pay") or gross)

    pay_date = min(max((event["payment_date"] for event in events if event["payment_date"]), default=today), today)
    year = pay_date.year
    prior_ytd = fetch_vendor_receipt_ytd_prior(
        conn,
        int(organization_id),
        int(line.get("user_id") or 0),
        year=year,
        pay_date=pay_date.isoformat(),
        current_batch_id=int(batch.get("id") or 0),
        exclude_line_id=int(line.get("id") or 0) or None,
    )
    current_ytd = sum((_money(event["amount"]) for event in events
                       if event["payment_date"] and event["payment_date"].year == year
                       and event["payment_date"] <= pay_date), Decimal("0.00"))
    ytd_including = round(prior_ytd + float(current_ytd), 2)

    worker_name = str(line.get("worker_name_snapshot") or "").strip()
    reference = str(payment.get("reference") or "").strip()
    type_label = _vendor_receipt_type_label(str(batch.get("worker_category") or ""))
    vendor_name = str(vendor.get("name") or "").strip()
    vendor_address = str(vendor.get("address") or "").strip()
    vendor_logo = str(vendor.get("logo_url") or "").strip()

    def esc(val: Any) -> str:
        return _html.escape(str(val)) if val is not None else ""

    def money(val: float) -> str:
        return f"${val:,.2f}"

    def row(label: str, value: str, *, strong: bool = False, left: bool = True) -> str:
        if value is None or value == "":
            return ""
        align = "left" if left else "right"
        cell = f"<strong>{value}</strong>" if strong else value
        lbl = f"<strong>{label}</strong>" if strong else label
        return f"<tr><td>{lbl}</td><td style='text-align:{align}'>{cell}</td></tr>"

    logo_html = ""
    if vendor_logo:
        logo_html = (
            f"<img src='{esc(vendor_logo)}' alt='{esc(vendor_name)}' "
            "style='max-height:60px;max-width:240px;object-fit:contain' />"
        )
    else:
        logo_html = f"<h1 style='margin:0;color:#0f2f66'>{esc(vendor_name)}</h1>"

    work_period = display_pay_period(batch.get("pay_period_start"), batch.get("pay_period_end"))

    earnings_rows = []
    if reg_hours > 0 or reg_rate > 0:
        earnings_rows.extend(
            [
                row("Regular hours", f"{reg_hours:.2f}", left=False),
                row("Regular rate", money(reg_rate), left=False) if reg_rate else "",
                row("Regular earnings", money(reg_earn), left=False),
            ]
        )
    if ot_hours > 0:
        earnings_rows.extend(
            [
                row("Overtime hours", f"{ot_hours:.2f}", left=False),
                row("Overtime rate", money(ot_rate), left=False) if ot_rate else "",
                row("Overtime earnings", money(ot_earn), left=False),
            ]
        )
    if abs(other_earn) >= 0.005:
        earnings_rows.append(row("Other earnings", money(other_earn), left=False))
    if not earnings_rows:
        # Fallback for non-hourly / empty hour lines: still show total due.
        earnings_rows.append(row("Service amount", money(total_due), left=False))

    outstanding = float(facts["remaining_to_record"])
    effective_days = [event["payment_date"].isoformat() for event in events
                      if event["payment_date"] and event["payment_date"] <= today]
    methods = sorted({_payment_method_label(event["payment_method"]) for event in events
                      if event["payment_date"] and event["payment_date"] <= today and event["payment_method"]})

    part1_rows = "".join(
        [
            row("Contractor / worker name", esc(worker_name), strong=True),
            row("Phone", esc(contact["phone"])) if contact["phone"] else "",
            row("Email", esc(contact["email"])) if contact["email"] else "",
            row("Work period", esc(work_period)),
            *earnings_rows,
            row("Total amount due", money(total_due), strong=True, left=False),
            (
                row("Effective paid to date", money(amount_paid), left=False)
                if facts["paid"] or outstanding > 0.005
                else ""
            ),
            (
                row("Remaining to record", money(outstanding), strong=True, left=False)
                if outstanding > 0.005
                else ""
            ),
            (row("Total paid this year (before this payment)", money(prior_ytd), left=False)
             if prior_ytd > 0 else ""),
            row(
                f"Effective cash YTD through {pay_date.isoformat()} ET",
                money(ytd_including),
                strong=True,
                left=False,
            ),
        ]
    )

    part2_rows = "".join(
        [
            row("Payments recorded (all dates)", money(float(facts["paid"])), left=False),
            row("Effective paid to date", money(amount_paid), strong=True, left=False),
            row("Future-dated payment recorded", money(float(facts["future_recorded"])), left=False)
            if facts["future_recorded"] else "",
            row("Recorded without payment date", money(float(facts["unknown_date_recorded"])), left=False)
            if facts["unknown_date_recorded"] else "",
            (
                row("Remaining to record", money(outstanding), strong=True, left=False)
                if outstanding > 0.005
                else ""
            ),
            row("Effective payment method", esc(", ".join(methods))),
            row("Payment reference", esc(reference)) if reference and len(events) == 1 and effective_days else "",
            row("Effective payment dates (ET)", esc(", ".join(sorted(set(effective_days))) or "—"), strong=True),
        ]
    )

    recipient = _org_service_recipient(conn, organization_id)
    org_name = str(recipient.get("name") or "").strip()
    org_address = str(recipient.get("address") or "").strip()

    def party(title: str, name: str, address: str) -> str:
        if not (name or address):
            return ""
        addr = (
            f"<p class='party-addr'>{esc(address)}</p>" if address else ""
        )
        return (
            "<div class='party'>"
            f"<span class='party-label'>{title}</span>"
            f"<p class='party-name'>{esc(name)}</p>{addr}</div>"
        )

    issued_party = party("Issued from", vendor_name, vendor_address)
    recipient_party = party("Work performed for", org_name, org_address)
    parties_html = (
        f"<div class='parties'>{issued_party}{recipient_party}</div>"
        if (issued_party or recipient_party)
        else ""
    )

    # Signature: contractor (from worker + category) and vendor representative
    # (from the finalized vendor snapshot for historical immutability).
    contractor_designation = type_label
    rep_name = str(vendor.get("representative_name") or "").strip()
    rep_title = str(vendor.get("representative_title") or "").strip()

    draft_banner = (
        "<p class='draft'>DRAFT PREVIEW — not finalized</p>" if preview and not batch.get(
            "payout_details_finalized_at"
        ) else ""
    )

    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>Contractor Invoice &amp; Payment Receipt — {esc(worker_name)}</title>
<style>
  @page {{ size: letter portrait; margin: 0.5in; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: system-ui, -apple-system, sans-serif; color: #0f172a; margin: 0; padding: 28px; font-size: 12px; line-height: 1.35; }}
  @media print {{ body {{ padding: 0; }} }}
  .head {{ border-bottom: 2px solid #0f2f66; padding-bottom: 8px; margin-bottom: 8px; }}
  .head img {{ max-height: 48px; max-width: 220px; object-fit: contain; }}
  .head h1 {{ margin: 0; color: #0f2f66; font-size: 1.3rem; }}
  h2.doc {{ font-size: 1.1rem; margin: 4px 0 0; }}
  h3.section {{ color: #0f2f66; font-size: 0.95rem; margin: 12px 0 3px; border-bottom: 1px solid #cbd5e1; padding-bottom: 3px; page-break-after: avoid; }}
  .hint {{ font-size: 0.72rem; color: #64748b; margin: 0 0 4px; }}
  .parties {{ display: flex; align-items: flex-start; gap: 28px; margin: 10px 0; page-break-inside: avoid; }}
  .party {{ flex: 1; min-width: 0; }}
  .party-label {{ font-weight: 700; }}
  .party-name {{ margin: 2px 0 0; font-weight: 600; }}
  .party-addr {{ margin: 2px 0 0; color: #475569; white-space: pre-line; }}
  table {{ width: 100%; border-collapse: collapse; margin: 4px 0; page-break-inside: avoid; }}
  td {{ padding: 4px 8px; border: 1px solid #e2e8f0; font-size: 0.82rem; }}
  td:first-child {{ background: #f8fafc; width: 55%; }}
  .draft {{ color: #b45309; font-weight: 700; letter-spacing: 0.05em; margin: 4px 0; }}
  .sig {{ display: grid; grid-template-columns: 1fr 1fr; gap: 28px; margin-top: 18px; page-break-inside: avoid; }}
  .sig-col {{ min-width: 0; }}
  .sig-title {{ font-weight: 700; display: block; }}
  .sig-meta {{ margin: 4px 0 0; font-size: 0.82rem; }}
  .sig-line {{ border-top: 1px solid #334155; margin-top: 26px; padding-top: 3px; font-size: 0.78rem; color: #475569; }}
  .footnote {{ font-size: 0.7rem; color: #64748b; margin-top: 12px; }}
</style></head><body>
<div class="head">
  {logo_html}
  <h2 class="doc">Contractor Invoice &amp; Payment Receipt</h2>
</div>
{draft_banner}
{parties_html}
<p class="hint"><strong>Contractor type:</strong> {esc(type_label)}</p>

<h3 class="section">Part 1 — Invoice / Work Summary</h3>
<p class="hint">Work summary for the pay period. Signature is not required for this section.</p>
<table><tbody>{part1_rows}</tbody></table>

<h3 class="section">Part 2 — Payment Receipt</h3>
<p class="hint">Worker/Contractor confirms that the work listed above was completed and that
payment listed below was received. This receipt confirms payment only and does not waive any
legal rights. This form does not guarantee future work.</p>
<table><tbody>{part2_rows}</tbody></table>

<div class="sig">
  <div class="sig-col">
    <span class="sig-title">Contractor / worker signature</span>
    <p class="sig-meta">Name: {esc(worker_name) or "&nbsp;"}</p>
    <p class="sig-meta">Designation: {esc(contractor_designation) or "&nbsp;"}</p>
    <div class="sig-line">Signature</div>
    <div class="sig-line">Date</div>
  </div>
  <div class="sig-col">
    <span class="sig-title">Vendor representative signature</span>
    <p class="sig-meta">Name: {esc(rep_name) if rep_name else "&nbsp;"}</p>
    <p class="sig-meta">Designation: {esc(rep_title) if rep_title else "&nbsp;"}</p>
    <div class="sig-line">Signature</div>
    <div class="sig-line">Date</div>
  </div>
</div>
<p class="hint footnote">Total paid this year is based on finalized payouts for {year}.
{"Finalized " + str(batch.get('payout_details_finalized_at')) if batch.get('payout_details_finalized_at') else ""}</p>
</body></html>"""
    return html


def generate_batch_vendor_receipts_html(
    conn, organization_id: int, batch_id: int, *, preview: bool = False
) -> str:
    """Concatenate every temp/1099 line's vendor receipt into one printable doc."""
    batch = get_payout_batch_details(conn, organization_id, batch_id)
    if not batch:
        raise ValueError("Batch not found")
    if not batch_uses_vendor_receipt(batch):
        raise ValueError("Vendor receipt applies to temp / 1099 batches only")
    parts: list[str] = []
    for ln in batch.get("lines") or []:
        try:
            parts.append(
                generate_vendor_receipt_html(
                    conn, organization_id, batch_id, int(ln.get("id")), preview=preview
                )
            )
        except ValueError:
            continue
    if not parts:
        raise ValueError("No vendor receipts available for this batch")
    bodies = []
    for doc in parts:
        start = doc.find("<body>")
        end = doc.find("</body>")
        if start != -1 and end != -1:
            body = doc[start + len("<body>") : end]
            # Capture targets so Download batch PDF / html2canvas emits one
            # page per receipt instead of shrinking everything onto a blank page.
            bodies.append(
                f'<div class="paystub-sheet pdf-capture-page">{body}</div>'
            )
    combined = (
        "<div style='page-break-after:always'></div>".join(bodies) if bodies else ""
    )
    style_start = parts[0].find("<style>")
    style_end = parts[0].find("</style>")
    style = parts[0][style_start : style_end + len("</style>")] if style_start != -1 else ""
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>Vendor Receipts — {batch.get('batch_name')}</title>{style}"
        f"</head><body>{combined}</body></html>"
    )
