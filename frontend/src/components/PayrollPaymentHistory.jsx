import { Alert, Button, Stack, Typography } from "@mui/material";
import { businessTodayYmd } from "../utils/businessTime";
import { formatPayrollMoney } from "../payroll/payrollBatchStatus";
import {
  payrollPaymentAmounts,
  payrollPaymentHistory,
} from "../payroll/payrollPaymentReview";

export default function PayrollPaymentHistory({ batch, line, onReverse }) {
  const amounts = payrollPaymentAmounts(line.payout_settlement);
  const overpayment = Number(amounts.overpayment) > 0 ? Number(amounts.overpayment) : 0;
  const events = payrollPaymentHistory(line);
  if (!amounts.split && !events.length && !overpayment) return null;
  const today = businessTodayYmd();
  const canReverse = onReverse && batch?.payment_reversal_allowed === true;
  return (
    <Stack spacing={0.75} sx={{ mt: 1.5 }}>
      {overpayment > 0 ? (
        <Alert severity="warning" variant="outlined">
          Overpayment reconciliation: Recorded payments exceed corrected net pay by{" "}
          <strong>{formatPayrollMoney(overpayment)}</strong>. Existing payment records are preserved.
        </Alert>
      ) : null}
      {amounts.split ? (
        <Typography variant="body2">
          Total recorded: {formatPayrollMoney(amounts.recorded)}
          {" · "}Effective paid: {formatPayrollMoney(amounts.effective)}
          {" · "}Future-dated recorded: {formatPayrollMoney(amounts.future)}
          {" · "}Remaining to record: {formatPayrollMoney(amounts.remaining)}
          {overpayment > 0 ? ` · Overpayment: ${formatPayrollMoney(overpayment)}` : ""}
        </Typography>
      ) : null}
      {events.length ? (
        <>
          <Typography variant="subtitle2">Payment history</Typography>
          {events.map((event, index) => (
            <Stack key={event.id ?? index} direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <Typography variant="body2">
                {[
                  event.reversal ? "Reversal" : event.date > today ? "Future-dated" : null,
                  event.date ? `${event.date} ET` : "Undated",
                  event.method,
                  formatPayrollMoney(event.amount),
                  event.checkNumber ? `Check #${event.checkNumber}` : null,
                  event.reference ? `Reference: ${event.reference}` : null,
                  event.reversed ? "Reversed" : null,
                  event.reason ? `Reason: ${event.reason}` : null,
                ].filter(Boolean).join(" · ")}
              </Typography>
              {canReverse && event.canReverse && event.id != null && !event.reversal && !event.reversed ? (
                <Button size="small" color="error" onClick={() => onReverse(batch, line, event)}>
                  Reverse payment
                </Button>
              ) : null}
            </Stack>
          ))}
        </>
      ) : null}
    </Stack>
  );
}
