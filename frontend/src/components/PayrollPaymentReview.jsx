import { useId, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Paper,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import {
  buildPayrollPaymentAction,
  buildPayrollPaymentReview,
  createPayrollPaymentSubmission,
  PAYROLL_PAYMENT_METHODS,
  payrollPaymentReviewTotal,
} from "../payroll/payrollPaymentReview";
import { formatPayrollMoney } from "../payroll/payrollBatchStatus";
import { businessTodayYmd } from "../utils/businessTime";

/** Mount for one review snapshot. onConfirm(payload) rejects on an unsuccessful save. */
export default function PayrollPaymentReview({ batch, lineId = null, onClose, onConfirm }) {
  const [rows, setRows] = useState(() => buildPayrollPaymentReview(batch, lineId));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [submission] = useState(createPayrollPaymentSubmission);
  const titleId = useId();
  const today = businessTodayYmd();
  const all = lineId == null;
  const total = payrollPaymentReviewTotal(rows, lineId);
  const review = buildPayrollPaymentAction(rows, lineId, today);

  const update = (id, field, value) => {
    if (submission.busy) return;
    submission.edited();
    setError("");
    setRows((current) => current.map((row) =>
      row.line_id === id
        ? { ...row, [field]: value, ...(field === "reference" ? { clear_reference: !value.trim() } : {}) }
        : row,
    ));
  };

  const confirm = async (e) => {
    e.preventDefault();
    if (submission.busy || stale) return;
    if (review.error) {
      setError(review.error);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await submission.submit(review.payload, onConfirm);
    } catch (e) {
      const staleReview = e.response?.status === 409;
      const message = e.response?.data?.error || e.message || "Could not record payments.";
      setStale(staleReview);
      setError(staleReview ? `${message} Close and reopen the review to load the latest balance.` : message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      onClose={() => { if (!submission.busy) onClose(); }}
      disableEscapeKeyDown={busy}
      fullWidth
      maxWidth="md"
      aria-labelledby={titleId}
      slotProps={{ paper: { component: "form", onSubmit: confirm } }}
    >
      <DialogTitle id={titleId}>{all ? "Review All Payments" : "Review Payment"}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={1.5}>
          <Typography variant="body2">
            Confirm only payments already completed outside this app.{" "}
            {all ? "This records the full remaining amount for each worker." : "Enter the amount actually paid."}{" "}
            This does not send money or overwrite completed payments.
          </Typography>
          <Typography variant="subtitle2">
            {batch.batch_name ? `${batch.batch_name} · ` : ""}
            {rows.length} {rows.length === 1 ? "worker" : "workers"} ·{" "}
            {formatPayrollMoney(total)} to record
          </Typography>
          {error ? <Alert severity="error">{error}</Alert> : null}
          {!rows.length ? <Alert severity="info">{review.error}</Alert> : null}
          {rows.map((row) => (
            <Paper key={row.line_id} variant="outlined" sx={{ p: 1.5 }}>
              <Box component="fieldset" disabled={busy || stale} sx={{ border: 0, m: 0, p: 0, minWidth: 0 }}>
                <Typography component="legend" variant="subtitle2" sx={{ fontWeight: 700, p: 0 }}>
                  {row.name}
                </Typography>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
                  Net: {formatPayrollMoney(row.net)} · Remaining to record: {formatPayrollMoney(row.outstanding)}
                </Typography>
                <Box sx={{
                  display: "grid",
                  gap: 1,
                  gridTemplateColumns: {
                    xs: "minmax(0, 1fr)",
                    sm: `repeat(${(row.payment_method === "check" ? 4 : 3) + (all ? 0 : 1)}, minmax(0, 1fr))`,
                  },
                }}>
                  {!all ? (
                    <TextField
                      required
                      size="small"
                      label="Payment amount (USD)"
                      value={row.amount}
                      onChange={(e) => update(row.line_id, "amount", e.target.value)}
                      slotProps={{ inputLabel: { shrink: true }, htmlInput: { inputMode: "decimal" } }}
                    />
                  ) : null}
                  <TextField
                    required
                    select
                    size="small"
                    label="Payment method"
                    value={row.payment_method}
                    onChange={(e) => update(row.line_id, "payment_method", e.target.value)}
                    slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}
                  >
                    <option value="">Select a method</option>
                    {PAYROLL_PAYMENT_METHODS.map(({ value, label }) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </TextField>
                  <TextField
                    required
                    size="small"
                    type="date"
                    label="Payment date (ET)"
                    value={row.payment_date}
                    onChange={(e) => update(row.line_id, "payment_date", e.target.value)}
                    slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: today } }}
                  />
                  {row.payment_method === "check" ? (
                    <TextField
                      required
                      size="small"
                      label="Check #"
                      value={row.check_number}
                      onChange={(e) => update(row.line_id, "check_number", e.target.value)}
                      slotProps={{ inputLabel: { shrink: true }, htmlInput: { maxLength: 64 } }}
                    />
                  ) : null}
                  <TextField
                    size="small"
                    label="Reference (optional)"
                    value={row.reference}
                    onChange={(e) => update(row.line_id, "reference", e.target.value)}
                    slotProps={{ inputLabel: { shrink: true }, htmlInput: { maxLength: 255 } }}
                  />
                </Box>
              </Box>
            </Paper>
          ))}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ flexWrap: "wrap" }}>
        <Button onClick={() => { if (!submission.busy) onClose(); }} disabled={busy}>Cancel</Button>
        <Button type="submit" variant="contained" disabled={busy || stale || !rows.length}>
          {busy ? "Recording…" : all ? "Confirm Mark All Paid" : "Confirm Mark Paid"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
