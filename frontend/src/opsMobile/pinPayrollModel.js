import { defaultPayPeriodRange } from "../payroll/payPeriodDefaults";
import {
  payrollLinePaymentStatus,
  payrollPaymentAmounts,
  payrollPaymentDate,
  payrollPaymentHistory,
} from "../payroll/payrollPaymentReview";

const APPROVED = new Set(["ready_for_payroll", "ready_to_pay", "paid"]);
const REVIEW_ACTIONS = ["mark_line_paid", "mark_paid"];
const USD = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function displayStatus(batch) {
  return batch?.payroll_display?.display_status || "draft";
}

export function displayStatusLabel(batch) {
  return batch?.payroll_display?.display_status_label || "Draft";
}

export function isApprovedBatch(batch) {
  return APPROVED.has(displayStatus(batch));
}

function money(value) {
  if (value == null || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function formatMoney(value) {
  const n = money(value);
  if (n == null) return "—";
  return USD.format(n);
}

/** Batch-level figures only. Used by the PIN dashboard as well as payroll. */
export function publicBatch(batch) {
  if (!batch || typeof batch !== "object") return null;
  const summary = batch.payroll_display?.payroll_summary || {};
  return {
    id: batch.id,
    name: batch.batch_name || "Payroll batch",
    status: displayStatus(batch),
    statusLabel: displayStatusLabel(batch),
    payPeriodStart: payrollPaymentDate(batch.pay_period_start),
    payPeriodEnd: payrollPaymentDate(batch.pay_period_end),
    category: batch.worker_category_label || batch.worker_category || "",
    categoryKey: String(batch.worker_category || "").toLowerCase(),
    employees: Number(batch.worker_count ?? summary.employee_count ?? 0),
    approvedHours: money(batch.total_approved_hours),
    grossWages: money(batch.total_gross_amount),
    payoutAmount: money(batch.total_payout_amount),
    adjustments: money(batch.total_adjustments),
  };
}

export function approvedPublicBatches(items) {
  return (items || []).map(publicBatch).filter((row) => row && APPROVED.has(row.status));
}

export function payrollSummary(summary = {}) {
  const amounts = payrollPaymentAmounts(summary);
  return {
    batches: money(summary.batch_count),
    uniqueWorkers: money(summary.worker_count),
    entries: money(summary.payroll_entry_count),
    paymentEvents: money(summary.payment_count),
    hours: money(summary.approved_hours),
    gross: money(summary.gross_amount),
    net: money(summary.obligation_amount ?? summary.payout_amount),
    paid: money(summary.paid_amount),
    outstanding: money(summary.remaining_to_record ?? summary.outstanding_amount),
    ...(amounts.split ? {
      recorded: money(summary.recorded_in_range ?? summary.recorded_paid),
      effective: money(amounts.effective),
      future: money(amounts.future),
    } : {}),
    adjustments: money(summary.adjustments),
    overpayment: money(summary.overpayment_amount),
  };
}

export function mobilePayrollBatch(batch) {
  const summary = payrollSummary(batch?.payment_summary);
  return {
    ...publicBatch(batch),
    summary: {
      ...summary,
      entries: summary.entries ?? (Array.isArray(batch?.lines) ? batch.lines.length : null),
    },
  };
}

export function payrollAccess(data) {
  const details = data?.details_allowed === true;
  return { details, payments: details && data?.payment_actions_allowed === true };
}

export function payrollListParams(basis, range) {
  return { basis, from_date: range.start, to_date: range.end };
}

export function validPayrollRange(range) {
  return Boolean(
    range?.start && range?.end &&
      payrollPaymentDate(range.start) === range.start &&
      payrollPaymentDate(range.end) === range.end &&
      range.start <= range.end,
  );
}

export function samePayrollRange(a, b) {
  return Boolean(a && b && a.start === b.start && a.end === b.end);
}

function comparePeriods(a, b) {
  return a.start.localeCompare(b.start) || a.end.localeCompare(b.end);
}

export function payrollPeriodControls(periods, today, selected) {
  const stored = [...(periods || [])].filter(validPayrollRange).sort(comparePeriods);
  const current = stored.filter((period) => period.start <= today && today <= period.end).at(-1)
    || defaultPayPeriodRange(0, today);
  const range = selected || current;
  const options = [...stored.filter((period) => !samePayrollRange(period, current)), current];
  options.sort(comparePeriods);
  return {
    current,
    range,
    previous: options.filter((period) => comparePeriods(period, range) < 0).at(-1),
    next: options.find((period) => comparePeriods(period, range) > 0),
  };
}

export function workerPaymentRows(batch, basis, range) {
  const cutoff = payrollPaymentDate(batch?.payment_cutoff_et);
  return (batch?.lines || []).flatMap((line) => {
    const events = payrollPaymentHistory(line).flatMap(({ date, amount, method, reference, checkNumber, reversal, reversed }) => {
      if (basis === "paid" && (!date || date < range.start || date > range.end)) return [];
      return [{
        date, amount: money(amount), method,
        ...(reference ? { reference } : {}),
        ...(checkNumber ? { checkNumber } : {}),
        ...(cutoff && date > cutoff && !reversal && !reversed ? { future: true } : {}),
        ...(reversal ? { reversal } : {}),
        ...(reversed ? { reversed } : {}),
      }];
    });
    if (basis === "paid" && !events.length) return [];
    const worker = {
      id: line.id,
      name: line.worker_name || line.worker_name_snapshot,
      events,
    };
    if (basis === "paid") return [worker];
    return [{
      ...worker,
      status: payrollLinePaymentStatus(line),
      approvedHours: money(line.approved_hours),
      gross: money(line.gross_amount),
      deductions: money(line.total_deductions),
      net: money(line.obligation_amount),
      paid: money(line.paid_amount),
      outstanding: money(line.remaining_to_record ?? line.outstanding_amount),
      ...(payrollPaymentAmounts(line).split ? {
        recorded: money(line.recorded_paid ?? line.paid_amount),
        effective: money(line.effective_paid),
        future: money(line.future_recorded),
      } : {}),
      overpayment: money(line.overpayment_amount),
    }];
  });
}

/** Only the mobile detail's explicit line capability can enable a review. */
export function mobilePayrollReviewBatch(batch, listPaymentsAllowed) {
  if (!listPaymentsAllowed || !payrollAccess(batch).payments) return null;
  return {
    batch_name: batch.batch_name,
    available_actions: Array.isArray(batch.available_actions)
      ? REVIEW_ACTIONS.filter((action) => batch.available_actions.includes(action))
      : REVIEW_ACTIONS,
    lines: (batch.lines || []).map((line) => ({
      id: line.id,
      worker_name: line.worker_name || line.worker_name_snapshot,
      can_record_payment: line.can_record_payment === true,
      payment_status: line.payment_status,
      payout_settlement: line.payout_settlement,
      payout_details: line.payout_details,
    })),
  };
}
