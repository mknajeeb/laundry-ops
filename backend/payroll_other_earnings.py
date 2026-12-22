"""Discretionary Other Earnings on an existing payout line.

The dollar amount is stored in payout_batch_lines.bonus_tip_amount.
Description, discretionary confirmation, the amount already included in gross,
and the tax-review flag live in payout_details_json.

Other Earnings is a discretionary bonus. It is added to taxable gross once.
It does not change hours, hourly rates, overtime hours, or overtime rates,
and it is excluded from the overtime regular-rate calculation.
"""

from __future__ import annotations

from typing import Any, Optional

OTHER_EARNINGS_JSON_KEYS = (
    "other_earnings_description",
    "other_earnings_discretionary_confirmed",
    "other_earnings_included_amount",
    "other_earnings_tax_review_required",
)

DISCRETIONARY_CONFIRMATION_ERROR = (
    "Other Earnings requires confirmation that the payment is a discretionary "
    "bonus excluded from the overtime regular rate."
)


def _money(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def other_earnings_amount(line: Optional[dict]) -> float:
    if not line:
        return 0.0
    return _money(line.get("bonus_tip_amount"))


def included_other_earnings_amount(line: Optional[dict], raw_details: Optional[dict] = None) -> float:
    """Amount of Other Earnings already reflected in stored gross_amount.

    A missing marker means a legacy bonus_tip_amount was not added to gross.
    """
    raw = raw_details if isinstance(raw_details, dict) else {}
    if "other_earnings_included_amount" not in raw and line:
        for key in ("payout_details", "payout_details_json"):
            blob = line.get(key)
            if isinstance(blob, dict):
                raw = blob
                break
            if isinstance(blob, str) and blob.strip():
                try:
                    import json

                    decoded = json.loads(blob)
                except (TypeError, ValueError):
                    decoded = None
                if isinstance(decoded, dict):
                    raw = decoded
                    break
    if "other_earnings_included_amount" not in raw:
        return 0.0
    return _money(raw.get("other_earnings_included_amount"))


def copy_other_earnings_fields(source: Optional[dict], target: dict) -> dict:
    raw = source if isinstance(source, dict) else {}
    for key in OTHER_EARNINGS_JSON_KEYS:
        if key in raw:
            target[key] = raw[key]
    return target


def normalize_other_earnings_amount(value: Any) -> float:
    if value is None or str(value).strip() == "":
        return 0.0
    amount = _money(value)
    if amount < 0:
        raise ValueError("Other Earnings cannot be negative.")
    return amount


def require_discretionary_confirmation(amount: float, confirmed: Any) -> None:
    if amount > 0 and not bool(confirmed):
        raise ValueError(DISCRETIONARY_CONFIRMATION_ERROR)


OTHER_EARNINGS_EDIT_KEYS = (
    "other_earnings_amount",
    "other_earnings_description",
    "other_earnings_discretionary_confirmed",
)


def resolve_other_earnings_line_edit(
    body: Optional[dict],
    previous_line: Optional[dict],
    previous_raw: Optional[dict] = None,
) -> dict[str, Any]:
    """Resolve a draft line edit onto the existing Other Earnings storage.

    Hours-only edits omit these keys and keep the stored amount, description,
    and confirmation. A changed amount still requires discretionary confirmation.
    """
    request = body if isinstance(body, dict) else {}
    raw = previous_raw if isinstance(previous_raw, dict) else {}
    prior_amount = other_earnings_amount(previous_line)
    prior_confirmed = bool(raw.get("other_earnings_discretionary_confirmed"))
    prior_description = str(raw.get("other_earnings_description") or "").strip()

    if "other_earnings_amount" in request or "bonus_tip_amount" in request:
        amount_raw = request.get("other_earnings_amount", request.get("bonus_tip_amount"))
        new_amount = normalize_other_earnings_amount(amount_raw)
    else:
        new_amount = prior_amount

    if "other_earnings_discretionary_confirmed" in request:
        new_confirmed = bool(request.get("other_earnings_discretionary_confirmed"))
    else:
        new_confirmed = prior_confirmed

    if "other_earnings_description" in request:
        new_description = str(request.get("other_earnings_description") or "").strip()
    else:
        new_description = prior_description

    amount_changed = abs(new_amount - prior_amount) > 0.001
    submitting = any(key in request for key in OTHER_EARNINGS_EDIT_KEYS) or (
        "bonus_tip_amount" in request and amount_changed
    )
    if submitting:
        require_discretionary_confirmation(new_amount, new_confirmed)

    tax_review = bool(raw.get("other_earnings_tax_review_required"))
    if amount_changed:
        tax_review = True
    return {
        "bonus_tip_amount": new_amount,
        "other_earnings_description": new_description,
        "other_earnings_discretionary_confirmed": bool(new_confirmed and new_amount > 0),
        "other_earnings_tax_review_required": tax_review,
        "amount_changed": amount_changed,
        "submitting": submitting,
    }


def apply_other_earnings_delta(
    line: dict,
    new_amount: Any,
    *,
    raw_details: Optional[dict] = None,
) -> dict[str, float]:
    """Return gross, total, and bonus after replacing Other Earnings once.

    The previously included amount is removed before the new amount is added,
    so saving the same amount again cannot increase gross a second time.
    Unrelated total_amount components stay in place.
    """
    amount = normalize_other_earnings_amount(new_amount)
    raw = raw_details if isinstance(raw_details, dict) else {}
    included = included_other_earnings_amount(line, raw)
    prior_bonus = other_earnings_amount(line)
    # Legacy rows may have stored the bonus on total_amount only.
    prior_in_total = included if "other_earnings_included_amount" in raw else prior_bonus
    gross = _money(line.get("gross_amount") or line.get("total_amount") or 0)
    total = _money(line.get("total_amount") if line.get("total_amount") is not None else gross)
    return {
        "bonus_tip_amount": amount,
        "gross_amount": _money(gross - included + amount),
        "total_amount": _money(total - prior_in_total + amount),
        "other_earnings_included_amount": amount,
    }


def include_other_earnings_in_wage_gross(wage_gross: Any, other_amount: Any) -> float:
    """Add Other Earnings to recomputed wage gross exactly once."""
    return _money(_money(wage_gross) + _money(other_amount))


def residual_other_earnings_for_display(breakdown_other: Any, line: Optional[dict]) -> float:
    """Keep the existing residual row, excluding discretionary Other Earnings already shown separately."""
    residual = _money(breakdown_other) - included_other_earnings_amount(line)
    if abs(residual) < 0.005:
        return 0.0
    return residual


def paystub_other_earnings_visible(current: Any, ytd: Any = 0) -> bool:
    return abs(_money(current)) >= 0.005 or abs(_money(ytd)) >= 0.005


def taxable_w2_gross_sql(alias: str = "pbl") -> str:
    """Taxable W-2 gross: wage component plus discretionary Other Earnings.

    gross_wages stays the wage component. When it is present, add the stored
    Other Earnings amount. When it is absent, gross_amount already includes
    Other Earnings after this feature writes the line.
    """
    return (
        f"CASE WHEN {alias}.gross_wages IS NOT NULL "
        f"THEN {alias}.gross_wages + COALESCE({alias}.bonus_tip_amount, 0) "
        f"ELSE COALESCE({alias}.gross_amount, 0) END"
    )
