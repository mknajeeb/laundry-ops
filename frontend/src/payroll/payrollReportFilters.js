import { payrollPeriodChoicesFromMeta } from "./payPeriodOptions.js";

export const PAYROLL_REPORT_PAYMENT_STATUSES = [
  { value: "all", label: "All payment statuses" },
  { value: "unpaid", label: "Unpaid" },
  { value: "partially_paid", label: "Partially Paid" },
  { value: "paid", label: "Paid" },
];

export const PAYROLL_REPORT_DATE_BASES = [
  { value: "pay_date", label: "Official Pay Date" },
  { value: "period_overlap", label: "Payroll Period Overlap" },
];

const REPORT_TYPES = {
  period: "payroll_period",
  monthly_paid: "monthly_paid",
  date_range: "custom_range",
  all_history: "all_history",
};

export function payrollReportPaymentStatuses(serverOptions) {
  // Use one option per canonical state even if an older server advertises
  // multiple raw workflow aliases for "unpaid".
  return [
    ...PAYROLL_REPORT_PAYMENT_STATUSES,
    ...(serverOptions || []).filter(({ value }) => value === "not_payable"),
  ];
}

export function payrollReportQueryParams(filters) {
  const params = {
    report_type: REPORT_TYPES[filters.rangeMode] || "payroll_period",
  };
  if (filters.rangeMode === "all_history") {
    params.all_history = "1";
  } else if (filters.rangeMode === "monthly_paid") {
    if (filters.month) params.month = filters.month;
    if (filters.year) params.year = filters.year;
  } else if (filters.rangeMode === "date_range") {
    if (filters.dateFrom) params.date_from = filters.dateFrom;
    if (filters.dateTo) params.date_to = filters.dateTo;
    params.date_basis = filters.dateBasis || "pay_date";
  } else if (filters.selectedPeriods?.length) {
    const [chosen] = payrollPeriodChoicesFromMeta(
      filters.selectedPeriods.map((value) => {
        const [start, end] = String(value).split("|");
        return { pay_period_start: start, pay_period_end: end };
      }),
    );
    if (chosen) {
      params.period_start = chosen.start;
      params.period_end = chosen.end;
    }
  }
  if (filters.userId) params.user_id = filters.userId;
  if (filters.workerCategory && filters.workerCategory !== "all") {
    params.worker_category = filters.workerCategory;
  }
  if (filters.payrollStatus && filters.payrollStatus !== "all") {
    params.payroll_status = filters.payrollStatus;
  }
  if (filters.paymentStatus && filters.paymentStatus !== "all") {
    params.payment_status = filters.paymentStatus;
  }
  const trendRange = filters.trendRange || filters.comparisonRange;
  if (trendRange) {
    params.trend_range = trendRange;
    params.comparison_range = trendRange;
  }
  if (filters.compareWith) params.compare_with = filters.compareWith;
  return params;
}

export function changePayrollReportAnalysis(applied, draft, change) {
  return {
    applied: { ...applied, ...change },
    draft: draft.rangeMode === applied.rangeMode ? { ...draft, ...change } : draft,
  };
}
