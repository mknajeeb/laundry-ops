import { describe, expect, it } from "vitest";
import {
  buildPayrollDetailsSave,
  buildPayrollPaymentAction,
  buildPayrollPaymentReview,
  canReviewAllPayrollPayments,
  canReviewPayrollLine,
  payrollLinePaymentLabel,
  payrollPaymentDate,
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
    expect(buildPayrollPaymentAction(review, 1, today).payload).toEqual({
      action: "mark_line_paid",
      line_id: 1,
      payments: [{
        line_id: 1, payment_method: "check", payment_date: "2026-12-14",
        check_number: "0041", reference: "receipt-1", expected_outstanding: 30,
      }],
    });
  });

  it("preserves per-worker differences and excludes paid and ineligible workers from Mark All", () => {
    const review = buildPayrollPaymentReview({ ...batch, worker_category });
    expect(canReviewAllPayrollPayments(batch)).toBe(true);
    expect(payrollPaymentReviewTotal(review)).toBe(219.17);
    expect(payrollLinePaymentLabel(lines[0])).toBe("Partially Paid");
    expect(buildPayrollPaymentAction(review, null, today).payload).toEqual({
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

it("converts explicit timestamps to ET and validates real, non-future calendar dates", () => {
  expect(payrollPaymentDate("2026-12-16T02:20:00Z")).toBe("2026-12-15");
  expect(payrollPaymentDate("2026-07-04T04:30:00Z")).toBe("2026-07-04");
  expect(payrollPaymentDate("2026-12-15T08:30:00")).toBe("");
  expect(payrollPaymentDate("2026-02-29")).toBe("");
  const [review] = buildPayrollPaymentReview(batch);
  expect(buildPayrollPaymentAction([{ ...review, payment_date: "2026-12-17" }], 1, today).error)
    .toMatch(/payment date \(ET\).*Nina/);
  expect(buildPayrollPaymentAction([{ ...review, check_number: " " }], 1, today).error)
    .toMatch(/check number.*Nina/);
  expect(buildPayrollPaymentAction([{ ...review, payment_method: "" }], 1, today).error)
    .toMatch(/payment method.*Nina/);
});

it("sends an explicitly cleared reference so the server does not restore a saved value", () => {
  const [review] = buildPayrollPaymentReview(batch);
  expect(buildPayrollPaymentAction([{ ...review, reference: "", clear_reference: true }], 1, today)
    .payload.payments[0].reference).toBe("");
  expect(buildPayrollPaymentAction([{ ...review, reference: "r".repeat(256) }], 1, today).error)
    .toMatch(/255 characters/);
  expect(buildPayrollPaymentAction([{ ...review, check_number: "1".repeat(65) }], 1, today).error)
    .toMatch(/64 characters/);
});

it("recognizes backend no-payment-due and excluded settlements", () => {
  const zero = worker(7, "Zero Due", { net_payroll: 0, outstanding: 0, payment_status: "not_payable" });
  const excluded = worker(8, "Excluded", { net_payroll: 0, outstanding: 0, payment_status: "excluded" });
  expect(payrollLinePaymentLabel(zero)).toBe("No Payment Due");
  expect(payrollLinePaymentLabel(excluded)).toBe("Excluded");
  expect(buildPayrollPaymentReview({ ...batch, lines: [zero, excluded] })).toEqual([]);
});
