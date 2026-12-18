import { describe, expect, it } from "vitest";
import { buildPayrollPaymentReview } from "../payroll/payrollPaymentReview";
import { ymdInBusinessTz } from "../utils/businessTime";
import {
  approvedPublicBatches,
  mobilePayrollBatch,
  mobilePayrollReviewBatch,
  payrollAccess,
  payrollListParams,
  payrollPeriodControls,
  payrollSummary,
  publicBatch,
  validPayrollRange,
  workerPaymentRows,
} from "./pinPayrollModel";

const approved = {
  id: 9,
  batch_name: "W-2 Nov 10",
  worker_category: "w2",
  pay_period_start: "2026-11-10",
  pay_period_end: "2026-11-16",
  worker_count: 4,
  total_approved_hours: 80,
  total_gross_amount: 1600,
  total_payout_amount: 1400,
  total_adjustments: 25,
  paid_at: "2026-11-18 15:00:00",
  payroll_display: { display_status: "paid", display_status_label: "Paid" },
  lines: [{ worker_name_snapshot: "Ana", gross_amount: 400, hourly_rate: 20 }],
};

describe("payroll mobile model", () => {
  it("drops employee compensation and keeps gross wages separate from payout", () => {
    const row = publicBatch(approved);
    expect(row.lines).toBeUndefined();
    expect(row.grossWages).toBe(1600);
    expect(row.payoutAmount).toBe(1400);
    expect(row.approvedHours).toBe(80);
    expect(JSON.stringify(row)).not.toContain("hourly_rate");
    expect(JSON.stringify(row)).not.toContain("Ana");
  });

  it("keeps drafts out of the legacy dashboard lookup", () => {
    const rows = approvedPublicBatches([
      approved,
      {
        id: 3,
        batch_name: "Draft",
        pay_period_start: "2026-11-10",
        pay_period_end: "2026-11-16",
        total_gross_amount: 9999,
        payroll_display: { display_status: "draft", display_status_label: "Draft" },
      },
    ]);
    expect(rows).toHaveLength(1);
  });

  it("uses server-supplied unique workers, entries, and payment facts independently", () => {
    const summary = payrollSummary({
      batch_count: 3, worker_count: 2, payroll_entry_count: 4, payment_count: 5,
      approved_hours: 80, gross_amount: 1600, payout_amount: 1400, obligation_amount: 1450,
      paid_amount: 900, outstanding_amount: 550,
    });
    expect(summary).toMatchObject({
      batches: 3, uniqueWorkers: 2, entries: 4, paymentEvents: 5, hours: 80,
      gross: 1600, net: 1450, paid: 900, outstanding: 550,
    });
    expect(payrollSummary({ worker_count: 2, payment_count: 3, paid_amount: 0 }))
      .toMatchObject({ entries: null, net: null, outstanding: null, paid: 0 });
    expect(mobilePayrollBatch({ ...approved, payment_summary: { paid_amount: 12.34 } }))
      .toMatchObject({ categoryKey: "w2", summary: { entries: 1, paid: 12.34, outstanding: null } });
    expect(mobilePayrollBatch({ ...approved, lines: undefined }).summary.entries).toBeNull();
  });

  it("uses the current ET day, prefers an actual current period, and doesn't default to an old batch", () => {
    const today = ymdInBusinessTz(new Date("2026-11-16T02:30:00Z"));
    expect(today).toBe("2026-11-15");
    const previous = { start: "2026-10-25", end: "2026-11-07" };
    const current = { start: "2026-11-08", end: "2026-11-21" };
    expect(payrollPeriodControls([previous, current], today, null)).toMatchObject({
      current, range: current, previous, next: undefined,
    });
    expect(payrollPeriodControls([current, previous], today, previous).next).toEqual(current);
    expect(payrollPeriodControls([current], "2026-12-16", null)).toMatchObject({
      current: { start: "2026-12-14", end: "2026-12-20" }, previous: current,
    });
    expect(payrollListParams("paid", current)).toEqual({ basis: "paid", from_date: current.start, to_date: current.end });
    expect(validPayrollRange({ start: "2026-11-15", end: "2026-11-15" })).toBe(true);
    expect(validPayrollRange({ start: "2026-11-16", end: "2026-11-15" })).toBe(false);
    expect(validPayrollRange({ start: "2026-11-15", end: "2026-11-31" })).toBe(false);
  });

  it("clips paid-date breakdown to actual events, not whole worker balances or batch dates", () => {
    const range = { start: "2026-11-15", end: "2026-11-16" };
    const batch = {
      lines: [
        {
          id: 1, worker_name: "Ana", payment_status: "partial", paid_amount: 120, outstanding_amount: 80,
          obligation_amount: 200, total_deductions: 20, gross_amount: 220, approved_hours: 11,
          hourly_rate: 20, payments: [
            { amount: 40, payment_date: "2026-11-14", payment_method: "cash" },
            { amount: 30, payment_date: "2026-11-15", payment_method: "check" },
            { amount: 50, payment_date: "2026-11-16", payment_method: "zelle" },
          ],
        },
        { id: 2, worker_name: "Sam", payments: [{ amount: 25, payment_date: null }] },
        { id: 3, worker_name: "Alex", payment_date: "2026-11-15" },
      ],
    };
    const workers = workerPaymentRows(batch, "paid", range);
    expect(workers).toHaveLength(1);
    expect(workers[0].events).toEqual([
      { amount: 30, date: "2026-11-15", method: "Check" },
      { amount: 50, date: "2026-11-16", method: "Zelle" },
    ]);
    expect(workers[0]).not.toHaveProperty("outstanding");
    expect(workerPaymentRows(batch, "period", range)[0]).toMatchObject({
      name: "Ana", status: "partially_paid", net: 200, paid: 120, outstanding: 80, gross: 220, deductions: 20, approvedHours: 11,
    });
    expect(JSON.stringify(workers)).not.toContain("hourly_rate");
  });

  it.each([1, 3])("requires both grants and an eligible server line for company %s", (org) => {
    const batch = {
      details_allowed: true,
      payment_actions_allowed: true,
      lines: [
        {
          id: org, worker_name: "Ana", can_record_payment: true, payment_status: "partial",
          payout_settlement: { net_payroll: 200, outstanding: 80 },
          payout_details: { payment: { method: "check", date: "2026-11-16", check_number: "42", reference: "memo" } },
          payment_date: "2026-11-15",
        },
        { id: 4, can_record_payment: false, payout_settlement: { outstanding: 40 } },
        { id: 5, can_record_payment: true, payment_status: "paid", payout_settlement: { outstanding: 80 } },
      ],
    };
    expect(payrollAccess({ details_allowed: false, payment_actions_allowed: true }))
      .toEqual({ details: false, payments: false });
    expect(payrollAccess({ details_allowed: true })).toEqual({ details: true, payments: false });
    expect(mobilePayrollReviewBatch(batch, false)).toBeNull();
    expect(mobilePayrollReviewBatch({ ...batch, payment_actions_allowed: false }, true)).toBeNull();
    expect(buildPayrollPaymentReview(mobilePayrollReviewBatch(batch, true))).toEqual([
      { line_id: org, name: "Ana", net: 200, outstanding: 80, payment_method: "check", payment_date: "2026-11-16", check_number: "42", reference: "memo" },
    ]);
    const serverDisallowed = { ...batch, available_actions: [] };
    expect(buildPayrollPaymentReview(mobilePayrollReviewBatch(serverDisallowed, true))).toEqual([]);
    const noPendingDetails = { ...batch, lines: [{ ...batch.lines[0], payout_details: undefined }] };
    expect(buildPayrollPaymentReview(mobilePayrollReviewBatch(noPendingDetails, true), org)[0].payment_date).toBe("");
  });

  it("does not tag reversed future-dated payments or their reversals as active future records", () => {
    const batch = {
      payment_cutoff_et: "2026-12-17",
      lines: [
        {
          id: 9, worker_name: "Ana", payment_status: "unpaid", paid_amount: 0, effective_paid: 0,
          future_recorded: 0, remaining_to_record: 100, obligation_amount: 100,
          payments: [
            { event_id: "f1", kind: "original", amount: 100, payment_date: "2026-12-19", payment_method: "check" },
            { event_id: "r1", kind: "reversal", reverses_event_id: "f1", amount: -100, payment_date: "2026-12-19", payment_method: "check" },
          ],
        },
      ],
    };
    const rows = workerPaymentRows(batch, "period", { start: "2026-12-01", end: "2026-12-31" });
    expect(rows[0].status).toBe("unpaid");
    expect(rows[0].events.every((event) => !event.future)).toBe(true);
    expect(rows[0].events[0].reversed).toBe(true);
    expect(rows[0].events[1].reversal).toBe(true);
  });
});
