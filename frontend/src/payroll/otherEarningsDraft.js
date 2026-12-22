/** Draft Edit Line helpers for the existing Other Earnings storage. */

export const DISCRETIONARY_CONFIRMATION_ERROR =
  "Other Earnings requires confirmation that the payment is a discretionary bonus excluded from the overtime regular rate.";

export const DISCRETIONARY_CONFIRMATION_LABEL =
  "I confirm this payment is a discretionary bonus excluded from the overtime regular rate. Promised or nondiscretionary incentives cannot use Other Earnings.";

function parseDetails(line) {
  if (line?.payout_details && typeof line.payout_details === "object") {
    return line.payout_details;
  }
  const raw = line?.payout_details_json;
  if (!raw) return {};
  if (typeof raw === "object") return raw;
  try {
    const decoded = JSON.parse(raw);
    return decoded && typeof decoded === "object" ? decoded : {};
  } catch {
    return {};
  }
}

export function otherEarningsDraftFromLine(line) {
  const details = parseDetails(line);
  return {
    other_earnings_amount: line?.bonus_tip_amount ?? 0,
    other_earnings_description: details.other_earnings_description || "",
    other_earnings_discretionary_confirmed: Boolean(
      details.other_earnings_discretionary_confirmed,
    ),
  };
}

export function otherEarningsSaveError(amount, confirmed) {
  if (amount == null || String(amount).trim() === "") return "";
  const value = Number(amount);
  if (!Number.isFinite(value) || value < 0) {
    return "Other Earnings cannot be negative.";
  }
  if (value > 0 && !confirmed) return DISCRETIONARY_CONFIRMATION_ERROR;
  return "";
}
