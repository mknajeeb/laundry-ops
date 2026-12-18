import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import PayrollBatchSummaryCard from "./PayrollBatchSummaryCard";
import PayrollPaymentHistory from "./PayrollPaymentHistory";
import PayrollPaymentReview from "./PayrollPaymentReview";
import PayrollPaymentReversal from "./PayrollPaymentReversal";
import PayrollReportPaymentFigures from "./PayrollReportPaymentFigures";

vi.mock("@mui/material", async (importOriginal) => ({
  ...await importOriginal(),
  // The dialog portal mounts in the browser; render its form inline for these markup checks.
  Dialog: ({ children, slotProps }) => <form onSubmit={slotProps.paper.onSubmit}>{children}</form>,
}));

const batch = {
  id: 21,
  batch_name: "December payroll",
  worker_category: "w2",
  payment_status: "partially_paid",
  available_actions: ["mark_paid", "mark_line_paid"],
  payout_details_finalized_at: "2026-12-15T17:00:00Z",
  payroll_display: {
    display_status_label: "Ready To Pay",
    primary_action: { action: "mark_paid", label: "Pay All" },
    payroll_summary: { paid_amount: 999 },
  },
  payment_summary: {
    total_workers: 3,
    fully_paid_workers: 1,
    partially_paid_workers: 1,
    unpaid_workers: 1,
    gross_payroll: 280,
    total_deductions: 20,
    net_payroll: 260,
    actual_paid: 105,
    outstanding: 155,
  },
  lines: [
    {
      id: 1, worker_name_snapshot: "Gwen Bond", can_record_payment: true,
      payout_settlement: { net_payroll: 125, actual_paid: 40, outstanding: 85, payment_status: "partially_paid" },
      payout_details: { payment: { method: "check", date: "2026-12-15", check_number: "C-447" } },
    },
    {
      id: 2, worker_name_snapshot: "Frank Vega", can_record_payment: true,
      payout_settlement: { net_payroll: 70, actual_paid: 0, outstanding: 70, payment_status: "unpaid" },
      payout_details: { payment: { method: "cash", date: "2026-12-16", reference: "receipt-55" } },
    },
    {
      id: 3, worker_name_snapshot: "Finn Roberts", can_record_payment: false,
      payout_settlement: { net_payroll: 65, actual_paid: 65, outstanding: 0, payment_status: "paid" },
    },
  ],
};

describe("desktop payment controls", () => {
  it("uses the authoritative totals and exposes distinct payment progress", () => {
    const markup = renderToStaticMarkup(<PayrollBatchSummaryCard
      batch={batch}
      onPrimaryAction={vi.fn()}
      onMarkAllPaid={vi.fn()}
    />);
    expect(markup).toContain("1 of 3 fully paid");
    expect(markup).toContain("1 partially paid");
    expect(markup).toContain("1 unpaid");
    expect(markup).toContain(">Partially Paid<");
    for (const amount of ["$280.00", "$20.00", "$260.00", "$105.00", "$155.00"]) {
      expect(markup).toContain(amount);
    }
    expect(markup).toContain("Mark All Paid");
    expect(markup).not.toContain("$999.00");
    expect(markup).not.toContain(">Pay All<");
  });

  it("does not expose a status-only payment action without permissions or eligibility", () => {
    const readOnly = renderToStaticMarkup(<PayrollBatchSummaryCard
      batch={batch}
      onPrimaryAction={vi.fn()}
    />);
    expect(readOnly).not.toContain("Mark All Paid");
    const ineligible = renderToStaticMarkup(<PayrollBatchSummaryCard
      batch={{ ...batch, available_actions: [] }}
      onPrimaryAction={vi.fn()}
      onMarkAllPaid={vi.fn()}
    />);
    expect(ineligible).not.toContain("Mark All Paid");
  });

  it("shows each eligible worker's saved metadata and the amount that will be recorded", () => {
    const markup = renderToStaticMarkup(<PayrollPaymentReview batch={batch} onClose={vi.fn()} onConfirm={vi.fn()} />);
    for (const value of [
      "Gwen Bond", "Frank Vega", "C-447", "receipt-55", "$125.00", "$85.00", "$155.00",
      "Payment date (ET)", "2026-12-15", "2026-12-16", "Confirm Mark All Paid",
    ]) {
      expect(markup).toContain(value);
    }
    expect(markup).toContain("does not send money");
    expect(markup).not.toContain("Payment amount (USD)");
    expect(markup).not.toContain("Finn Roberts");
  });

  it("reviews only the selected worker when marking one worker paid", () => {
    const markup = renderToStaticMarkup(<PayrollPaymentReview
      batch={batch} lineId={2} onClose={vi.fn()} onConfirm={vi.fn()}
    />);
    expect(markup).toContain("Frank Vega");
    expect(markup).toContain("Confirm Mark Paid");
    expect(markup).toContain("Payment amount (USD)");
    expect(markup).toContain('value="70.00"');
    expect(markup).not.toContain("Gwen Bond");
  });

  it("shows future-dated recordings without labeling them effective cash", () => {
    const markup = renderToStaticMarkup(<PayrollBatchSummaryCard
      batch={{ ...batch, payment_summary: {
        ...batch.payment_summary, effective_paid: 40, future_recorded: 65, remaining_to_record: 155,
      } }}
    />);
    for (const text of [
      "Future-dated payment recorded", "Total recorded", "Effective paid", "Future-dated recorded",
      "Remaining to record", "$105.00", "$40.00", "$65.00", "$155.00",
    ]) expect(markup).toContain(text);
  });

  it("shows reversal only for an unreversed original on a server-authorized desktop batch", () => {
    const line = { ...batch.lines[0], payments: [
      { event_id: "p1", kind: "original", payment_date: "2026-12-15", amount: 40, payment_method: "check", check_number: "0041", reference: "check-memo" },
      { event_id: "p2", kind: "original", payment_date: "2026-12-16", amount: 16, payment_method: "zelle", reference: "Z-22" },
      { event_id: "r1", kind: "reversal", reverses_event_id: "p2", payment_date: "2026-12-17", amount: -16, reason: "Duplicate" },
    ] };
    const renderHistory = (permission, callback = vi.fn()) => renderToStaticMarkup(
      <PayrollPaymentHistory batch={{ ...batch, payment_reversal_allowed: permission }} line={line} onReverse={callback} />,
    );
    expect(renderHistory(false)).not.toContain("Reverse payment");
    expect(renderHistory(true, null)).not.toContain("Reverse payment");
    const markup = renderHistory(true);
    expect(markup.match(/>Reverse payment</g)).toHaveLength(1);
    for (const text of ["2026-12-15 ET", "2026-12-16 ET", "Check #0041", "check-memo", "Z-22", "Reversed", "Duplicate"]) {
      expect(markup).toContain(text);
    }

    const dialog = renderToStaticMarkup(
      <PayrollPaymentReversal line={line} event={{ id: "p1", date: "2099-12-20", amount: 40 }}
        onClose={vi.fn()} onConfirm={vi.fn()} />,
    );
    for (const text of ["2099-12-20", "Reversal effective date (ET)", "Reason for reversal", "Confirm reversal", "audited reversal"]) {
      expect(dialog).toContain(text);
    }

    const overpaid = renderToStaticMarkup(
      <PayrollPaymentHistory
        batch={{ ...batch, payment_reversal_allowed: true }}
        line={{
          ...line,
          payout_settlement: {
            net_payroll: 60, actual_paid: 80, effective_paid: 80, future_recorded: 0,
            remaining_to_record: 0, overpayment: 20, payment_status: "paid",
          },
        }}
        onReverse={vi.fn()}
      />,
    );
    expect(overpaid).toContain("Overpayment reconciliation");
    expect(overpaid).toContain("$20.00");
  });

  it("labels recorded-in-range figures separately from cash at the ET cutoff", () => {
    const data = { amount_paid: 25, effective_paid: 25, future_recorded: 45, recorded_in_range: 70, outstanding_balance: 200 };
    const markup = renderToStaticMarkup(
      <PayrollReportPaymentFigures data={data} paidDateRange cutoff="2026-12-17" />,
    );
    expect(markup).toContain("Recorded in range: $70.00");
    expect(markup).toContain("Effective paid through 2026-12-17 ET (in range): $25.00");
    expect(markup).toContain("Future-dated recorded in range: $45.00");
    expect(markup).not.toContain("Outstanding");

    const legacy = renderToStaticMarkup(<PayrollReportPaymentFigures data={{ amount_paid: 25, outstanding_balance: 200 }} />);
    expect(legacy).toContain("Amount paid: $25.00");
    expect(legacy).toContain("Outstanding balance: $200.00");
    expect(legacy).not.toContain("cutoff");
  });
});
