import { Typography } from "@mui/material";
import { formatPayrollMoney } from "../payroll/payrollBatchStatus";
import { payrollPaymentDate } from "../payroll/payrollPaymentReview";

export default function PayrollReportPaymentFigures({ data, paidDateRange = false, cutoff, breakdownOnly = false }) {
  if (!data) return null;
  const date = payrollPaymentDate(cutoff ?? data.payment_cutoff_et);
  const effective = data.effective_paid;
  const future = data.future_recorded;
  const recorded = paidDateRange ? data.recorded_in_range : data.recorded_paid;
  const remaining = paidDateRange ? null : data.remaining_to_record ?? data.outstanding_balance;
  const figures = [
    !breakdownOnly && [recorded != null ? (paidDateRange ? "Recorded in range" : "Total recorded") :
      paidDateRange ? "Paid in range" : "Amount paid", recorded ?? data.amount_paid],
    [date ? `Effective paid through ${date} ET${paidDateRange ? " (in range)" : ""}` :
      paidDateRange ? "Effective paid in range" : "Effective paid through cutoff", effective],
    [paidDateRange ? "Future-dated recorded in range" : "Future-dated recorded", future],
    !paidDateRange && !breakdownOnly && [data.remaining_to_record != null ? "Remaining to record" : "Outstanding balance", remaining],
    !paidDateRange && Number(data.unknown_date_recorded) !== 0 && ["Recorded without date", data.unknown_date_recorded],
  ].filter((figure) => figure && figure[1] != null);
  if (!figures.length) return null;
  return (
    <Typography variant="caption" color="text.secondary" display="block">
      {figures.map(([label, amount]) => `${label}: ${formatPayrollMoney(amount)}`).join(" · ")}
    </Typography>
  );
}
