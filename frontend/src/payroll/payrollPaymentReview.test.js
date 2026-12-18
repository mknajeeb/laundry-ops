import { describe, expect, it, vi } from "vitest";
import {
  buildPayrollDetailsSave,
  buildPayrollPaymentAction,
  buildPayrollPaymentReview,
  canReviewAllPayrollPayments,
  canReviewPayrollLine,
  createPayrollPaymentSubmission,
  payrollLinePaymentLabel,
  payrollPaymentAmounts,
  payrollPaymentDate,
  payrollPaymentHistory,
  payrollPaymentReviewTotal,
} from "./payrollPaymentReview";

const today = "2026-12-16";
const worker = (id, name, settlement, payment = {}, canRecord = true) => ({
  id,
  worker_name_snapshot: name,
  can_record_payment: canRecord,
  payout_settlement: settlement,
  payout_details: { payment, employee_deductions: { fit: 25 }, employer_taxes: { medicare: 10 } },
});
const lines = [
  worker(1, "Nina Santos", { net_payroll: 130, actual_paid: 100, outstanding: 30, payment_status: "partially_paid" },
    { method: "check", check_number: "0041", date: "2026-12-14", reference: "receipt-1" }),
  worker(2, "Ash Taylor", { net_payroll: 189.17, actual_paid: 0, outstanding: 189.17, payment_status: "unpaid" },
    { method: "Cash", date: "2026-12-15" }),
  worker(3, "Jo Wu", { net_payroll: 80, actual_paid: 80, outstanding: 0, payment_status: "paid" }),
  worker(4, "Jules Patel", { net_payroll: 99, actual_paid: 0, outstanding: 99, payment_status: "unpaid" }, {}, false),
];
const actions = ["mark_paid", "mark_line_paid"];
const batch = { available_actions: actions, lines };

describe.each(["w2", "contractor_1099", "temp"])("%s payment review", (worker_category) => {
  it("uses the same single-worker flow and submits only the remaining amount", () => {
    const review = buildPayrollPaymentReview({ ...batch, worker_category }, 1);
    expect(review[0]).toMatchObject({ name: "Nina Santos", net: 130, outstanding: 30 });
    expect(buildPayrollPaymentAction(review, 1).payload).toEqual({
      action: "mark_line_paid",
      line_id: 1,
      payments: [{
        line_id: 1, amount: 30, payment_method: "check", payment_date: "2026-12-14",
        check_number: "0041", reference: "receipt-1", expected_outstanding: 30,
      }],
    });
  });

  it("preserves per-worker differences and excludes paid and ineligible workers from Mark All", () => {
    const review = buildPayrollPaymentReview({ ...batch, worker_category });
    expect(canReviewAllPayrollPayments(batch)).toBe(true);
    expect(payrollPaymentReviewTotal(review)).toBe(219.17);
    expect(payrollLinePaymentLabel(lines[0])).toBe("Partially Paid");
    expect(buildPayrollPaymentAction([{ ...review[0], amount: "12.59" }, review[1]], null).payload).toEqual({
      action: "mark_paid",
      payments: [
        {
          line_id: 1, payment_method: "check", payment_date: "2026-12-14",
          check_number: "0041", reference: "receipt-1", expected_outstanding: 30,
        },
        { line_id: 2, payment_method: "cash", payment_date: "2026-12-15", expected_outstanding: 189.17 },
      ],
    });
  });
});

it("requires server eligibility rather than deriving it from the batch workflow status", () => {
  const legacy = { ...batch, status: "approved_for_payment", available_actions: [] };
  expect(buildPayrollPaymentReview(legacy)).toEqual([]);
  expect(canReviewPayrollLine(legacy, lines[0])).toBe(false);
  expect(canReviewPayrollLine(batch, lines[2])).toBe(false);
  expect(canReviewPayrollLine(batch, lines[3])).toBe(false);
  expect(canReviewAllPayrollPayments({
    available_actions: ["mark_paid"], payment_summary: { outstanding: 0 },
  })).toBe(false);
  expect(canReviewAllPayrollPayments({
    available_actions: ["mark_paid"], payment_summary: { outstanding: 219.17 },
  })).toBe(true);
});

it("keeps W-2 accounting inputs separate from recorded payment data", () => {
  const draft = {
    ...lines[0].payout_details,
    settlement: {
      paid_full_gross_without_withholding: false, withheld_from_payment: 22,
      catch_up_withholding: 3, prior_unpaid_taxes: 16,
      payment_recorded: "paid", amount_paid: 100, outstanding_balance: 30,
      cumulative_amount_paid: 100, payment_history: [{ amount: 100 }],
    },
  };
  const { settlement, ...paidSave } = buildPayrollDetailsSave(draft, lines[0]);
  expect(paidSave).toMatchObject({
    employee_deductions: { fit: 25 }, employer_taxes: { medicare: 10 },
  });
  expect(paidSave).not.toHaveProperty("payment");
  expect(settlement).toEqual({
    paid_full_gross_without_withholding: false, withheld_from_payment: 22,
    catch_up_withholding: 3, prior_unpaid_taxes: 16,
  });
  expect(buildPayrollDetailsSave(draft, lines[1]).payment).toEqual(draft.payment);
});

it("does not mistake a synthesized detail method or a pay-period date for saved payment data", () => {
  const newLine = {
    ...lines[1],
    payout_details_json: null,
    payout_details: { payment: { method: "direct_deposit" } },
    payment_method_settlement: "direct_deposit",
  };
  const [review] = buildPayrollPaymentReview({ ...batch, pay_period_end: today, lines: [newLine] });
  expect(review).toMatchObject({ payment_method: "", payment_date: "" });
  const [saved] = buildPayrollPaymentReview({ ...batch, lines: [{
    ...newLine,
    payout_details_json: JSON.stringify({ payment: { method: "Zelle", date: "2026-12-15", reference: "Z-22" } }),
  }] });
  expect(saved).toMatchObject({ payment_method: "zelle", payment_date: "2026-12-15", reference: "Z-22" });
});

it("converts explicit timestamps to ET and rejects future dates in completed payment reviews", () => {
  expect(payrollPaymentDate("2026-12-16T02:20:00Z")).toBe("2026-12-15");
  expect(payrollPaymentDate("2026-07-04T04:30:00Z")).toBe("2026-07-04");
  expect(payrollPaymentDate("2026-12-15T08:30:00")).toBe("");
  expect(payrollPaymentDate("2026-02-29")).toBe("");
  const [review] = buildPayrollPaymentReview(batch);
  expect(payrollPaymentDate("2099-12-17")).toBe("2099-12-17");
  expect(buildPayrollPaymentAction([{ ...review, payment_date: "2026-12-17" }], 1, today).error)
    .toMatch(/payment date \(ET\).*Nina/);
  expect(buildPayrollPaymentAction([{ ...review, payment_date: "2026-12-32" }], 1, today).error)
    .toMatch(/payment date \(ET\).*Nina/);
  expect(buildPayrollPaymentAction([{ ...review, check_number: " " }], 1).error)
    .toMatch(/check number.*Nina/);
  expect(buildPayrollPaymentAction([{ ...review, payment_method: "" }], 1).error)
    .toMatch(/payment method.*Nina/);
});

it("sends an explicitly cleared reference so the server does not restore a saved value", () => {
  const [review] = buildPayrollPaymentReview(batch);
  expect(buildPayrollPaymentAction([{ ...review, reference: "", clear_reference: true }], 1)
    .payload.payments[0].reference).toBe("");
  expect(buildPayrollPaymentAction([{ ...review, reference: "r".repeat(256) }], 1).error)
    .toMatch(/255 characters/);
  expect(buildPayrollPaymentAction([{ ...review, check_number: "1".repeat(65) }], 1).error)
    .toMatch(/64 characters/);
});

it("recognizes backend no-payment-due and excluded settlements", () => {
  const zero = worker(7, "Zero Due", { net_payroll: 0, outstanding: 0, payment_status: "not_payable" });
  const excluded = worker(8, "Excluded", { net_payroll: 0, outstanding: 0, payment_status: "excluded" });
  expect(payrollLinePaymentLabel(zero)).toBe("No Payment Due");
  expect(payrollLinePaymentLabel(excluded)).toBe("Excluded");
  expect(buildPayrollPaymentReview({ ...batch, lines: [zero, excluded] })).toEqual([]);
});

it("defaults to remaining to record and validates a positive individual amount to the cent", () => {
  const updated = {
    ...lines[0], payout_settlement: {
      ...lines[0].payout_settlement, effective_paid: 100, future_recorded: 10, remaining_to_record: 20,
    },
  };
  const [row] = buildPayrollPaymentReview({ ...batch, lines: [updated] }, 1);
  expect(row.amount).toBe("20.00");
  expect(payrollLinePaymentLabel(updated)).toBe("Future-dated payment recorded");
  expect(payrollPaymentAmounts(updated.payout_settlement)).toMatchObject({ effective: 100, future: 10, remaining: 20 });
  for (const amount of ["", "0", "0.00", "-5", "1.234", "2e1", "+2", "1,23", "$3", "Infinity"]) {
    expect(buildPayrollPaymentAction([{ ...row, amount }], 1).error).toMatch(/positive amount/);
  }
  expect(buildPayrollPaymentAction([{ ...row, amount: "20.01" }], 1).error).toMatch(/remaining balance/);
  const partial = { ...row, amount: ".59" };
  expect(payrollPaymentReviewTotal([partial], 1)).toBe(0.59);
  expect(buildPayrollPaymentAction([partial], 1).payload.payments[0]).toMatchObject({
    amount: 0.59, expected_outstanding: 20,
  });
  expect(canReviewPayrollLine(batch, {
    ...updated, payout_settlement: { ...updated.payout_settlement, remaining_to_record: 0 },
  })).toBe(false);
});

it("blocks overlap, retries with the same operation ID, and rotates the ID after an edit", async () => {
  const submission = createPayrollPaymentSubmission(vi.fn()
    .mockReturnValueOnce("request-1").mockReturnValueOnce("request-2").mockReturnValueOnce("request-3"));
  const payload = { action: "mark_line_paid", payments: [{ line_id: 1, amount: 10 }] };
  let reject;
  const write = vi.fn()
    .mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail; }))
    .mockResolvedValue(undefined);
  const first = submission.submit(payload, write);
  await submission.submit(payload, write);
  expect(write).toHaveBeenCalledTimes(1);
  reject(new Error("network timeout"));
  await expect(first).rejects.toThrow("network timeout");
  await submission.submit(payload, write);
  expect(write).toHaveBeenNthCalledWith(2, { ...payload, request_id: "request-1" });
  submission.edited();
  const edited = { ...payload, payments: [{ line_id: 1, amount: 5 }] };
  await submission.submit(edited, write);
  expect(write).toHaveBeenNthCalledWith(3, { ...edited, request_id: "request-2" });
  submission.edited();
  await submission.submit(payload, write);
  expect(write).toHaveBeenNthCalledWith(4, { ...payload, request_id: "request-3" });
});

it("keeps the original and reversal in history without merging their metadata", () => {
  const events = payrollPaymentHistory({ payments: [
    { event_id: "p1", kind: "original", payment_date: "2026-12-16", payment_method: "check", amount: 20, reference: "A", check_number: "0041" },
    { event_id: "p2", kind: "original", payment_date: "2026-12-17", payment_method: "zelle", amount: 15, reference: "B" },
    { event_id: "r1", kind: "reversal", reverses_event_id: "p1", payment_date: "2026-12-18", amount: -20, reason: "Wrong record" },
  ] });
  expect(events).toMatchObject([
    { id: "p1", date: "2026-12-16", method: "Check", reference: "A", checkNumber: "0041", reversed: true },
    { id: "p2", date: "2026-12-17", method: "Zelle", reference: "B", reversed: false, canReverse: true },
    { id: "r1", date: "2026-12-18", amount: -20, reversal: true, reason: "Wrong record", canReverse: false },
  ]);
});
