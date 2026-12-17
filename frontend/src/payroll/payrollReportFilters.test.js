import { describe, expect, test } from "vitest";
import {
  changePayrollReportAnalysis,
  payrollReportPaymentStatuses,
  payrollReportQueryParams,
} from "./payrollReportFilters";

describe("payroll report and dashboard filter parity", () => {
  test("offers one canonical option per worker payment state", () => {
    const options = payrollReportPaymentStatuses([
      { value: "pending", label: "Pending" },
      { value: "approved_unpaid", label: "Approved unpaid" },
      { value: "partial", label: "Partial" },
      { value: "paid", label: "Paid" },
    ]);
    expect(options.map(({ value }) => value)).toEqual(["all", "unpaid", "partially_paid", "paid"]);
  });

  test("round trips payment independently of effective batch status", () => {
    expect(payrollReportQueryParams({
      rangeMode: "period",
      selectedPeriods: ["2026-06-08|2026-06-15"],
      workerCategory: "temp",
      payrollStatus: "partially_paid",
      paymentStatus: "unpaid",
    })).toEqual({
      report_type: "payroll_period",
      period_start: "2026-06-08",
      period_end: "2026-06-14",
      worker_category: "temp",
      payroll_status: "partially_paid",
      payment_status: "unpaid",
    });
  });

  test("actual pay date is scoped to the explicit custom range", () => {
    const filters = {
      rangeMode: "date_range",
      dateFrom: "2026-06-01",
      dateTo: "2026-06-30",
      dateBasis: "actual_paid_date",
      month: 6,
      year: 2026,
      paymentStatus: "partially_paid",
    };
    expect(payrollReportQueryParams(filters)).toEqual({
      report_type: "custom_range",
      date_from: "2026-06-01",
      date_to: "2026-06-30",
      date_basis: "actual_paid_date",
      payment_status: "partially_paid",
    });
    expect(payrollReportQueryParams({ ...filters, rangeMode: "monthly_paid" })).toEqual({
      report_type: "monthly_paid", month: 6, year: 2026, payment_status: "partially_paid",
    });
  });

  test("dashboard compare and trend change only the applied report filters", () => {
    const initial = { rangeMode: "period", paymentStatus: "paid", payrollStatus: "all" };
    const draft = { ...initial, paymentStatus: "unpaid", payrollStatus: "ready_to_pay" };
    const result = changePayrollReportAnalysis(initial, draft, {
      compareWith: "same_period_4_weeks_earlier", trendRange: 5, comparisonRange: 5,
    });
    expect(payrollReportQueryParams(result.applied)).toMatchObject({
      payment_status: "paid", compare_with: "same_period_4_weeks_earlier", trend_range: 5,
    });
    expect(payrollReportQueryParams(result.applied)).not.toHaveProperty("payroll_status");
    expect(result.draft).toMatchObject({ paymentStatus: "unpaid", payrollStatus: "ready_to_pay", trendRange: 5 });
  });
});
