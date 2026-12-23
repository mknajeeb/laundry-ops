import { Box, Button, Chip, LinearProgress, Paper, Stack, Typography } from "@mui/material";
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import Tooltip from "@mui/material/Tooltip";
import {
  displayStatusColor,
  displayStatusLabel,
  payrollSummary,
  primaryAction,
} from "../payroll/payrollBatchStatus";
import { formatPayrollWeekLabel } from "../payroll/payPeriodOptions";
import { canReviewAllPayrollPayments, payrollPaymentAmounts } from "../payroll/payrollPaymentReview";
import { canonicalInclusiveYmd } from "../utils/businessTime";

export default function PayrollBatchSummaryCard({
  batch,
  onPrimaryAction,
  onMarkAllPaid,
  primaryLoading = false,
  paymentLoading = false,
  compact = false,
  moneyEmpty = "—",
}) {
  if (!batch) return null;
  const summary = payrollSummary(batch);
  const payment = batch.payment_summary;
  const amounts = payrollPaymentAmounts(payment);
  const payableWorkers = payment ? payment.total_workers - (payment.nonpayable_workers || 0) : 0;
  const fmt = (val) => {
    if (val == null || val === "") return moneyEmpty;
    const n = Number(val);
    if (!Number.isFinite(n)) return moneyEmpty;
    return `$${n.toFixed(2)}`;
  };
  const primary = primaryAction(batch);
  const action = primary?.action === "mark_paid"
    ? (!batch.payout_details_finalized_at && !batch.payout_workflow?.payout_details_finalized
        ? { action: "enter_details", label: "Enter Payroll Details" }
        : null)
    : primary;
  const showMarkAllPaid = onMarkAllPaid && canReviewAllPayrollPayments(batch);
  const paymentStatus = batch.payment_status;
  const future = batch.effective_payment_status === "recorded_future" || Number(amounts.future) > 0;
  const statusLabel = future ? "Future-dated payment recorded" : paymentStatus === "partially_paid" ? "Partially Paid" : displayStatusLabel(batch);
  const statusColor = future || paymentStatus === "partially_paid" ? "warning" : displayStatusColor(batch);
  const period =
    batch.pay_period_start && batch.pay_period_end
      ? formatPayrollWeekLabel(batch.pay_period_start, batch.pay_period_end)
      : null;
  const storedPeriod = canonicalInclusiveYmd(batch.pay_period_start, batch.pay_period_end);
  const storedEnd = String(batch.pay_period_end || "").slice(0, 10);
  const legacyEnd = storedEnd && storedPeriod.end && storedEnd !== storedPeriod.end;

  return (
    <Paper variant="outlined" sx={{ p: compact ? 1.25 : 1.5 }}>
      <Stack
        direction={{ xs: "column", md: "row" }}
        justifyContent="space-between"
        alignItems={{ xs: "stretch", md: "center" }}
        spacing={1}
      >
        <Box sx={{ minWidth: 0 }}>
          <Stack direction="row" alignItems="center" spacing={1} flexWrap="wrap" useFlexGap>
            <Typography variant="subtitle1" fontWeight={700} noWrap>
              {batch.batch_name || "Payroll batch"}
            </Typography>
            <Chip
              size="small"
              label={statusLabel}
              color={statusColor}
            />
            {period ? (
              <Typography variant="caption" color="text.secondary">
                {period}
                {batch.worker_category_label ? ` · ${batch.worker_category_label}` : ""}
              </Typography>
            ) : null}
          </Stack>
          <Stack
            direction="row"
            flexWrap="wrap"
            useFlexGap
            spacing={2}
            sx={{ mt: 1, "& > *": { minWidth: 88 } }}
          >
            <Box>
              <Typography variant="caption" color="text.secondary">Employees</Typography>
              <Typography variant="body2" fontWeight={600}>{payment?.total_workers ?? summary.employee_count ?? 0}</Typography>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary">Gross</Typography>
              <Typography variant="body2" fontWeight={600}>
                {fmt(payment ? payment.gross_payroll : summary.gross_payroll)}
              </Typography>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary">{payment ? "Deductions" : "Tax withheld"}</Typography>
              <Typography variant="body2" fontWeight={600}>
                {fmt(payment ? payment.total_deductions : summary.tax_withheld)}
              </Typography>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary">Net payroll</Typography>
              <Typography variant="body2" fontWeight={600}>
                {fmt(payment ? payment.net_payroll : summary.net_payroll)}
              </Typography>
            </Box>
            <Box>
              <Typography variant="caption" color="text.secondary">{amounts.split ? "Total recorded" : "Actual paid"}</Typography>
              <Typography variant="body2" fontWeight={600}>
                {fmt(payment ? amounts.recorded : summary.paid_amount)}
              </Typography>
            </Box>
            {amounts.split ? (
              <>
                <Box>
                  <Typography variant="caption" color="text.secondary">Effective paid</Typography>
                  <Typography variant="body2" fontWeight={600}>{fmt(amounts.effective)}</Typography>
                </Box>
                <Box>
                  <Typography variant="caption" color="text.secondary">Future-dated recorded</Typography>
                  <Typography variant="body2" fontWeight={600}>{fmt(amounts.future)}</Typography>
                </Box>
              </>
            ) : null}
            <Box>
              <Typography variant="caption" color="text.secondary">{amounts.split ? "Remaining to record" : "Outstanding"}</Typography>
              <Typography variant="body2" fontWeight={600}>
                {fmt(payment ? amounts.remaining : summary.outstanding_amount)}
              </Typography>
            </Box>
            {Number(summary.overpayment_amount) > 0 ? (
              <Box>
                <Typography variant="caption" color="text.secondary">Overpayment</Typography>
                <Typography variant="body2" fontWeight={600}>
                  {fmt(summary.overpayment_amount)}
                </Typography>
              </Box>
            ) : null}
          </Stack>
          {payment && payment.total_workers > 0 ? (
            <Stack spacing={0.5} sx={{ mt: 1.25, maxWidth: 420 }}>
              <Typography variant="caption" color="text.secondary">
                {payment.fully_paid_workers} of {payment.total_workers} {amounts.split ? "fully recorded" : "fully paid"} ·{" "}
                {payment.partially_paid_workers} {amounts.split ? "partially recorded" : "partially paid"} · {payment.unpaid_workers} {amounts.split ? "unrecorded" : "unpaid"}
                {payment.nonpayable_workers > 0 ? ` · ${payment.nonpayable_workers} no payment due` : ""}
              </Typography>
              <LinearProgress
                variant="determinate"
                value={payableWorkers > 0 ? (payment.fully_paid_workers / payableWorkers) * 100 : 100}
                aria-label={amounts.split ? "Payment recording progress for workers with a payable amount" : "Payment completion for workers with a payable amount"}
              />
            </Stack>
          ) : null}
          <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
            Stored payout-batch amounts. They are not recalculated when the week label is corrected.
            {legacyEnd
              ? ` Saved end ${storedEnd} is shown as ${storedPeriod.end}.`
              : ""}
          </Typography>
        </Box>
        {(showMarkAllPaid || (action && onPrimaryAction)) ? (
          <Stack direction="row" alignItems="center" spacing={0.5} flexWrap="wrap" useFlexGap>
            {action && onPrimaryAction ? (
              <>
                <Button
                  variant={showMarkAllPaid ? "outlined" : "contained"}
                  size="small"
                  disabled={primaryLoading || Boolean(action.disabled)}
                  onClick={() => onPrimaryAction(action.action, batch)}
                >
                  {action.label}
                </Button>
                {action.action === "approve_hours" ? (
                  <Tooltip title="Locks hours and advances payroll to the next step.">
                    <InfoOutlinedIcon fontSize="small" color="action" sx={{ opacity: 0.6 }} />
                  </Tooltip>
                ) : null}
              </>
            ) : null}
            {(batch.available_actions || []).includes("send_to_accountant") && onPrimaryAction ? (
              <Button
                variant="outlined"
                size="small"
                disabled={primaryLoading}
                onClick={() => onPrimaryAction("send_to_accountant", batch)}
              >
                Send to Accountant
              </Button>
            ) : null}
            {showMarkAllPaid ? (
              <Button
                variant="contained"
                size="small"
                disabled={paymentLoading || primaryLoading}
                onClick={() => onMarkAllPaid(batch)}
              >
                Mark All Paid
              </Button>
            ) : null}
          </Stack>
        ) : null}
      </Stack>
    </Paper>
  );
}
