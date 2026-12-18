import { useId, useState } from "react";
import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { formatPayrollMoney } from "../payroll/payrollBatchStatus";
import { createPayrollPaymentSubmission, payrollPaymentDate } from "../payroll/payrollPaymentReview";
import { businessTodayYmd } from "../utils/businessTime";

export default function PayrollPaymentReversal({ line, event, onClose, onConfirm }) {
  const today = businessTodayYmd();
  const maxDate = event.date && event.date > today ? event.date : today;
  const [effectiveDate, setEffectiveDate] = useState(() => maxDate);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [submission] = useState(createPayrollPaymentSubmission);
  const titleId = useId();
  const close = () => { if (!submission.busy) onClose(); };
  const update = (setter) => (e) => {
    if (submission.busy) return;
    setter(e.target.value);
    setError("");
    submission.edited();
  };
  const confirm = async (e) => {
    e.preventDefault();
    if (submission.busy || stale) return;
    if (!reason.trim() || !payrollPaymentDate(effectiveDate)) {
      setError("Enter an effective date (ET) and a reason for the reversal.");
      return;
    }

    setError("");
    setBusy(true);
    try {
      await submission.submit({
        line_id: line.id,
        event_id: event.id,
        effective_date: effectiveDate,
        reason: reason.trim(),
      }, onConfirm);
    } catch (e) {
      const conflict = e.response?.status === 409;
      const message = e.response?.data?.error || e.message || "Could not reverse payment.";
      setStale(conflict);
      setError(conflict ? `${message} Close the dialog and refresh the batch before trying again.` : message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      onClose={close}
      disableEscapeKeyDown={busy}
      aria-labelledby={titleId}
      fullWidth
      maxWidth="sm"
      slotProps={{ paper: { component: "form", onSubmit: confirm } }}
    >
      <DialogTitle id={titleId}>Reverse recorded payment</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Typography>
            {line.worker_name_snapshot || line.worker_name || `Worker #${line.id}`}{" · "}
            {formatPayrollMoney(event.amount)}{" · "}{event.date ? `${event.date} ET` : "Undated"}
            {event.method ? ` · ${event.method}` : ""}
          </Typography>
          <Alert severity="warning">
            This adds an audited reversal and preserves the original payment. It does not recall or move money.
          </Alert>
          {error ? <Alert severity="error">{error}</Alert> : null}
          <TextField
            required
            disabled={busy || stale}
            label="Reversal effective date (ET)"
            type="date"
            value={effectiveDate}
            onChange={update(setEffectiveDate)}
            slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: event.date || undefined, max: maxDate } }}
          />
          <TextField
            required
            disabled={busy || stale}
            label="Reason for reversal"
            value={reason}
            onChange={update(setReason)}
            multiline
            minRows={2}
            slotProps={{ htmlInput: { maxLength: 1000 } }}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={close} disabled={busy}>Cancel</Button>
        <Button type="submit" variant="contained" color="error" disabled={busy || stale || !reason.trim()}>
          {busy ? "Reversing…" : "Confirm reversal"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
