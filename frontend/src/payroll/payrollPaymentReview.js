import { businessTodayYmd, ymdInBusinessTz } from "../utils/businessTime";

export const PAYROLL_PAYMENT_METHODS = [
  { value: "direct_deposit", label: "Direct Deposit" },
  { value: "check", label: "Check" },
  { value: "cash", label: "Cash" },
  { value: "zelle", label: "Zelle" },
  { value: "other", label: "Other" },
];

export function payrollPaymentMethod(value) {
  const key = String(value ?? "").trim().toLowerCase().replace(/[\s-]+/g, "_");
  return PAYROLL_PAYMENT_METHODS.some(({ value: method }) => method === key) ? key : "";
}

export function payrollPaymentMethodLabel(value) {
  const key = payrollPaymentMethod(value);
  return PAYROLL_PAYMENT_METHODS.find(({ value: method }) => method === key)?.label || value || "";
}

export function payrollPaymentDate(value) {
  const raw = String(value ?? "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const date = new Date(`${raw}T12:00:00Z`);
    return Number.isFinite(date.getTime()) && ymdInBusinessTz(date) === raw ? raw : "";
  }
  // Only interpret a timestamp as an instant when its zone is explicit.
  if (/^\d{4}-\d{2}-\d{2}[T ].*(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) {
    const date = new Date(raw);
    return Number.isFinite(date.getTime()) ? ymdInBusinessTz(date) : "";
  }
  return "";
}

export function payrollPaymentHistory(line) {
  const events = line?.payment_audit ?? line?.payment_history ?? line?.payments ?? [];
  const reversedIds = new Set(events.map((event) => event.reverses_event_id).filter(Boolean));
  return events.map((event) => ({
    id: event.event_id ?? event.id,
    date: payrollPaymentDate(event.payment_date ?? event.effective_date),
    method: payrollPaymentMethodLabel(event.payment_method ?? event.method),
    amount: event.amount,
    reference: event.payment_reference ?? event.reference,
    checkNumber: event.check_number,
    reversal: (event.kind ?? event.event_type) === "reversal",
    reversed: reversedIds.has(event.event_id ?? event.id) || event.reversed === true || event.is_reversed === true,
    reason: event.reason,
    canReverse: event.can_reverse ?? (event.kind !== "reversal" && event.kind !== "legacy_adjustment" && Number(event.amount) > 0),
  }));
}

export function payrollPaymentActionAllowed(batch, action) {
  return batch?.available_actions?.includes(action) === true;
}

export function payrollPaymentAmounts(settlement = {}) {
  const { actual_paid, effective_paid, future_recorded, outstanding, remaining_to_record, overpayment } = settlement ?? {};
  return {
    recorded: settlement?.recorded_paid ?? settlement?.total_recorded ?? actual_paid,
    effective: effective_paid,
    future: future_recorded,
    remaining: remaining_to_record ?? outstanding,
    overpayment: overpayment ?? settlement?.overpayment_amount,
    split: effective_paid != null || future_recorded != null || remaining_to_record != null,
  };
}

export function payrollLinePaymentStatus(line) {
  const settlement = line?.payout_settlement || {};
  const status = String(settlement.payment_status || settlement.status || line?.payment_status || "").toLowerCase();
  if (settlement.effective_payment_status === "recorded_future" || line?.effective_payment_status === "recorded_future" ||
      status === "future_dated_payment_recorded" || status === "future_dated_recorded" ||
      Number(settlement.future_recorded ?? line?.future_recorded) > 0) return "future_dated_payment_recorded";
  if (status === "fully_paid" || status === "paid") return "paid";
  if (status === "partially_paid" || status === "partial") return "partially_paid";
  if (status === "not_payable" || status === "excluded") return status;
  return "unpaid";
}

export function payrollLinePaymentLabel(line) {
  const status = payrollLinePaymentStatus(line);
  if (status === "future_dated_payment_recorded") return "Future-dated payment recorded";
  if (status === "paid") return "Paid";
  if (status === "partially_paid") return "Partially Paid";
  if (status === "not_payable") return "No Payment Due";
  if (status === "excluded") return "Excluded";
  return "Unpaid";
}

export function canReviewPayrollLine(batch, line, action = "mark_line_paid") {
  const outstanding = Number(payrollPaymentAmounts(line?.payout_settlement).remaining);
  return payrollPaymentActionAllowed(batch, action) &&
    line?.id != null &&
    line?.can_record_payment === true &&
    payrollLinePaymentStatus(line) !== "paid" &&
    Number.isFinite(outstanding) && outstanding > 0;
}

export function reviewPayrollLines(batch, lineId = null) {
  const action = lineId == null ? "mark_paid" : "mark_line_paid";
  return (batch?.lines || []).filter((line) =>
    (lineId == null || String(line.id) === String(lineId)) && canReviewPayrollLine(batch, line, action),
  );
}

export function canReviewAllPayrollPayments(batch) {
  if (!payrollPaymentActionAllowed(batch, "mark_paid")) return false;
  return Array.isArray(batch.lines)
    ? reviewPayrollLines(batch).length > 0
    : Number(payrollPaymentAmounts(batch.payment_summary).remaining) > 0;
}

export function payrollLineSavedPayment(line) {
  // The expanded details can synthesize a Direct Deposit default. When raw
  // persisted details are provided, prefer them over the synthesized value.
  let saved = line?.payout_details?.payment || {};
  const hasRawDetails = line && Object.hasOwn(line, "payout_details_json");
  if (hasRawDetails) {
    try {
      const raw = typeof line.payout_details_json === "string"
        ? JSON.parse(line.payout_details_json)
        : line.payout_details_json;
      saved = raw?.payment || {};
    } catch {
      saved = {};
    }
  }
  return {
    payment_method:
      payrollPaymentMethod(saved.method) ||
      (!hasRawDetails && payrollPaymentMethod(line?.payment_method_settlement)) ||
      payrollPaymentMethod(line?.payment_method),
    payment_date: payrollPaymentDate(saved.date) || payrollPaymentDate(line?.payment_date),
    check_number: String(saved.check_number ?? line?.check_number ?? "").trim(),
    reference: String(saved.reference ?? line?.payment_reference ?? "").trim(),
  };
}

export function buildPayrollPaymentReview(batch, lineId = null) {
  return reviewPayrollLines(batch, lineId).map((line) => {
    const outstanding = Number(payrollPaymentAmounts(line.payout_settlement).remaining);
    return {
      line_id: line.id,
      name: line.worker_name_snapshot || line.worker_name || `Worker #${line.id}`,
      net: line.payout_settlement.net_payroll ?? line.payout_settlement.net,
      outstanding,
      ...(lineId != null ? { amount: outstanding.toFixed(2) } : {}),
      ...payrollLineSavedPayment(line),
    };
  });
}

function paymentCents(amount) {
  const value = String(amount ?? "").trim();
  if (!/^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/.test(value)) return null;
  const [whole, fraction = ""] = value.split(".");
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return Number.isSafeInteger(cents) && cents > 0 ? cents : null;
}

export function payrollPaymentReviewTotal(rows, lineId = null) {
  return rows.reduce((cents, row) => cents + (paymentCents(lineId == null ? row.outstanding : row.amount ?? row.outstanding) ?? 0), 0) / 100;
}

function payrollRequestId() {
  const crypto = globalThis.crypto;
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function createPayrollPaymentSubmission(createId = payrollRequestId) {
  let busy = false;
  let requestId;

  return {
    get busy() { return busy; },
    edited() {
      if (!busy) requestId = undefined;
    },
    async submit(payload, onConfirm) {
      if (busy) return;
      busy = true;
      try {
        requestId ??= createId();
        await onConfirm({ ...payload, request_id: requestId });
      } finally {
        busy = false;
      }
    },
  };
}

export function buildPayrollDetailsSave(draft, line) {
  // Maintain the accounting inputs, but don't write derived financial facts or
  // correction history. Those values come from the payment ledger.
  const settlement = Object.fromEntries([
    "withheld_from_payment",
    "catch_up_withholding",
    "prior_unpaid_taxes",
    "prior_period_adjustment",
    "paid_full_gross_without_withholding",
  ].filter((key) => Object.hasOwn(draft.settlement || {}, key))
    .map((key) => [key, draft.settlement[key]]));
  return {
    employee_deductions: draft.employee_deductions,
    employer_taxes: draft.employer_taxes,
    ...(!line || payrollLinePaymentStatus(line) === "unpaid" ? { payment: draft.payment } : {}),
    settlement,
    tax_summary: draft.tax_summary,
    use_payment_receipt: draft.use_payment_receipt,
    show_tax_payment_section: draft.show_tax_payment_section,
    employee_note: draft.employee_note || "",
  };
}

export function buildPayrollPaymentAction(rows, lineId, today = businessTodayYmd()) {
  if (!rows.length || (lineId != null && (rows.length !== 1 || String(rows[0].line_id) !== String(lineId)))) {
    return { error: "No eligible outstanding payments to record." };
  }
  const payments = [];
  for (const row of rows) {
    const payment_method = payrollPaymentMethod(row.payment_method);
    const payment_date = payrollPaymentDate(row.payment_date);
    if (!payment_method) return { error: `Select a payment method for ${row.name}.` };
    if (!payment_date || payment_date > today) {
      return { error: `Enter a completed payment date (ET) for ${row.name}.` };
    }
    const outstandingCents = paymentCents(row.outstanding);
    if (outstandingCents == null) {
      return { error: `There is no outstanding payment to record for ${row.name}.` };
    }
    const amountCents = lineId == null ? outstandingCents : paymentCents(row.amount ?? row.outstanding);
    if (amountCents == null) {
      return { error: `Enter a positive amount with at most two decimal places for ${row.name}.` };
    }
    if (amountCents > outstandingCents) {
      return { error: `The amount for ${row.name} cannot exceed the remaining balance.` };
    }
    const check_number = String(row.check_number ?? "").trim();
    const reference = String(row.reference ?? "").trim();
    if (payment_method === "check" && !check_number) {
      return { error: `Enter the check number for ${row.name}.` };
    }
    if (payment_method === "check" && check_number.length > 64) {
      return { error: `Check number for ${row.name} must be 64 characters or fewer.` };
    }
    if (reference.length > 255) {
      return { error: `Reference for ${row.name} must be 255 characters or fewer.` };
    }
    payments.push({
      line_id: row.line_id,
      ...(lineId != null ? { amount: amountCents / 100 } : {}),
      payment_method,
      payment_date,
      ...(payment_method === "check" && check_number ? { check_number } : {}),
      ...(reference || row.clear_reference ? { reference } : {}),
      expected_outstanding: row.outstanding,
    });
  }
  return {
    payload: lineId == null
      ? { action: "mark_paid", payments }
      : { action: "mark_line_paid", line_id: rows[0].line_id, payments },
  };
}
