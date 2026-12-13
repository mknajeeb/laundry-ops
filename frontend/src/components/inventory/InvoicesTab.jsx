import { useCallback, useEffect, useState } from "react";
import { Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, MenuItem, Stack, TextField, Typography } from "@mui/material";
import {
  downloadInventoryInvoiceFile,
  getInventoryInvoices,
  getRinseSharedInvoices,
  recordRinsePayment,
  setInventoryClaim,
  shareInventoryInvoice,
  submitRinseInvoices,
  uploadInventoryInvoiceFile,
} from "../../api";
import { LoadingBlock, SectionCard } from "./InventoryShared";
import ReportsTab from "./ReportsTab";
import { formatCurrency, formatDate } from "../../utils/inventoryHelpers";
import { businessTodayYmd } from "../../utils/businessTime";
import { useI18n } from "../../i18n/I18nContext";
import { fill, invCopy, shownError, statusLabel } from "./inventoryCopy";

function money(value) {
  return formatCurrency(value || 0);
}

async function downloadSharedFile(orderId, file) {
  const res = await downloadInventoryInvoiceFile(orderId, file.id);
  const url = URL.createObjectURL(res.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = file.name || "invoice";
  link.click();
  URL.revokeObjectURL(url);
}

export function RinseSharedView() {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(null);
  const [shown, setShown] = useState(null);
  const [fileError, setFileError] = useState("");
  useEffect(() => {
    getRinseSharedInvoices()
      .then((res) => setRows(res?.data?.invoices || []))
      .catch(() => setRows([]))
      .finally(() => setLoading(false));
  }, []);
  if (loading) return <LoadingBlock />;
  return (
    <SectionCard title={copy.sharedTitle} subtitle={copy.sharedNote}>
      {rows.length === 0 ? <Typography variant="body2" color="text.secondary">{copy.noShared}</Typography> : rows.map((row) => (
        <Stack key={row.id} direction={{ xs: "column", sm: "row" }} spacing={1} justifyContent="space-between" alignItems={{ sm: "center" }} sx={{ py: 1, borderBottom: "1px solid", borderColor: "divider" }}>
          <Box sx={{ minWidth: 0 }}>
            <Typography variant="body2" fontWeight={700}>{row.vendor || copy.vendorWord} · {row.vendor_invoice_number || row.internal_number}</Typography>
            <Typography variant="body2" color="text.secondary">{formatDate(row.invoice_date)} · {money(row.claimed_amount)} · {statusLabel(locale, row.reimbursement_status)}</Typography>
          </Box>
          <Button size="small" variant="outlined" onClick={() => { setFileError(""); setShown(row); setOpen(row); }}>{copy.openInvoice}</Button>
        </Stack>
      ))}
      <Dialog open={Boolean(open)} onClose={() => setOpen(null)} TransitionProps={{ onExited: () => setShown(null) }} fullWidth maxWidth="sm">
        <DialogTitle>{shown?.vendor || copy.vendorWord} · {shown?.vendor_invoice_number || shown?.internal_number}</DialogTitle>
        <DialogContent>
          <Stack spacing={0.75} sx={{ pt: 0.5 }}>
            <Typography variant="body2">{copy.saleDate}: {formatDate(shown?.invoice_date)}</Typography>
            <Typography variant="body2">{copy.claimed}: {money(shown?.claimed_amount)}</Typography>
            <Typography variant="body2">{copy.reimbursed}: {money(shown?.amount_reimbursed)}</Typography>
            <Typography variant="body2">{copy.outstandingLabel}: {money(shown?.outstanding_amount)}</Typography>
            <Typography variant="body2">{copy.status}: {statusLabel(locale, shown?.reimbursement_status)}</Typography>
            {(shown?.attachments || []).length === 0 ? <Typography variant="body2" color="text.secondary">{copy.noAttachment}</Typography> : (shown.attachments || []).map((file) => (
              <Button key={file.id} variant="outlined" onClick={async () => {
                try {
                  setFileError("");
                  await downloadSharedFile(shown.id, file);
                } catch (e) {
                  setFileError(shownError(locale, e, copy.errFileMissing));
                }
              }}>{copy.downloadFile} · {file.name}</Button>
            ))}
            {fileError ? <Typography variant="body2" color="error">{fileError}</Typography> : null}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setOpen(null)}>{copy.close || copy.done}</Button>
        </DialogActions>
      </Dialog>
    </SectionCard>
  );
}

export default function InvoicesTab({ onMessage, canShare = false, shareNote = "" }) {
  const { locale } = useI18n();
  const copy = invCopy(locale);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [picked, setPicked] = useState({});
  const [payAmount, setPayAmount] = useState("");
  const [payRef, setPayRef] = useState("");
  const [payDate, setPayDate] = useState(businessTodayYmd());
  const [payMethod, setPayMethod] = useState("BANK_TRANSFER");

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const res = await getInventoryInvoices();
      setData(res?.data || { invoices: [], summary: {} });
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.invoicesFailed) });
    } finally {
      setLoading(false);
    }
  }, [onMessage]);

  useEffect(() => { load(); }, [load]);

  const invoices = data?.invoices || [];
  const summary = data?.summary || {};
  const selected = invoices.filter((row) => picked[row.id]);

  const submit = async () => {
    if (!canShare) return;
    try {
      await submitRinseInvoices({ invoice_ids: selected.map((row) => row.id) });
      onMessage?.({ type: "success", text: copy.submittedOk });
      setPicked({});
      await load();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.submitClaimFailed) });
    }
  };

  const pay = async () => {
    if (!canShare) return;
    try {
      const amount = Number(payAmount || 0);
      const cents = Math.round(amount * 100);
      const base = selected.length ? Math.floor(cents / selected.length) : 0;
      let remainder = selected.length ? cents - base * selected.length : 0;
      await recordRinsePayment({
        amount,
        payment_date: payDate,
        reference: payRef,
        method: payMethod,
        allocations: selected.map((row) => {
          const extra = remainder > 0 ? 1 : 0;
          remainder -= extra;
          return { order_id: row.id, amount: (base + extra) / 100 };
        }),
      });
      onMessage?.({ type: "success", text: copy.paidOk });
      setPayAmount("");
      await load();
    } catch (e) {
      onMessage?.({ type: "error", text: shownError(locale, e, copy.payFailed) });
    }
  };

  if (loading && !data) return <LoadingBlock />;

  return (
    <Stack spacing={2}>
      <SectionCard title={copy.rinseTitle}>
        <Typography variant="body2">{fill(copy.rinseLine, { eligible: money(summary.eligible), notSubmitted: money(summary.not_submitted), submitted: money(summary.submitted), reimbursed: money(summary.reimbursed), outstanding: money(summary.outstanding) })}</Typography>
      </SectionCard>
      <SectionCard title={copy.invoicesTitle} subtitle={copy.invoicesNote}>
        {invoices.length === 0 ? <Typography variant="body2" color="text.secondary">{copy.noInvoices}</Typography> : null}
        {invoices.map((row) => (
          <Stack key={row.id} direction={{ xs: "column", md: "row" }} spacing={1} justifyContent="space-between" sx={{ py: 1.25, borderBottom: "1px solid", borderColor: "divider" }}>
            <Stack direction="row" spacing={1} alignItems="flex-start">
              <Checkbox checked={Boolean(picked[row.id])} onChange={(e) => setPicked((prev) => ({ ...prev, [row.id]: e.target.checked }))} />
              <Box>
                <Typography fontWeight={700}>{row.internal_number || `INV-${row.id}`} · {row.vendor || copy.vendorWord}</Typography>
                <Typography variant="body2" color="text.secondary">
                  {row.vendor_invoice_number || copy.noVendorNumber} · {formatDate(row.invoice_date || row.order_date)} · {money(row.grand_total)}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {fill(copy.receiptMeta, { receipt: statusLabel(locale, row.receipt_status || row.status), rinse: statusLabel(locale, row.rinse_status || "NOT_ELIGIBLE"), claimed: money(row.rinse_claim_amount), outstanding: money(row.outstanding_amount) })}
                </Typography>
              </Box>
            </Stack>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
              <Button size="small" component="label">
                {copy.upload}
                <input hidden type="file" accept="application/pdf,image/*" onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  try {
                    await uploadInventoryInvoiceFile(row.id, file, false);
                    onMessage?.({ type: "success", text: copy.fileSaved });
                    await load();
                  } catch (err) {
                    onMessage?.({ type: "error", text: shownError(locale, err, copy.uploadFailed) });
                  }
                }} />
              </Button>
              <Button size="small" disabled={!canShare} onClick={async () => {
                if (!canShare) return;
                const amount = window.prompt(copy.claimPrompt, String(row.rinse_claim_amount || row.grand_total || 0));
                if (amount == null) return;
                try {
                  await setInventoryClaim(row.id, { amount: Number(amount), eligible: Number(amount) > 0 });
                  await load();
                } catch (err) {
                  onMessage?.({ type: "error", text: shownError(locale, err, copy.claimFailed) });
                }
              }}>{copy.setClaim}</Button>
              <Button size="small" disabled={!canShare} aria-label={canShare ? copy.shareRinse : shareNote || copy.shareClosed} onClick={async () => {
                if (!canShare) return;
                try {
                  await shareInventoryInvoice(row.id, {});
                  onMessage?.({ type: "success", text: copy.sharedOk });
                  await load();
                } catch (err) {
                  onMessage?.({ type: "error", text: shownError(locale, err, copy.shareFailed) });
                }
              }}>{copy.shareRinse}</Button>
            </Stack>
          </Stack>
        ))}
        {!canShare ? <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>{shareNote || copy.shareClosed}</Typography> : null}
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ mt: 2 }}>
          <Button variant="contained" disabled={!canShare || !selected.length} onClick={submit}>{copy.markSubmitted}</Button>
          <TextField size="small" label={copy.paymentAmount} value={payAmount} onChange={(e) => setPayAmount(e.target.value)} />
          <TextField size="small" label={copy.paymentDate} type="date" value={payDate} onChange={(e) => setPayDate(e.target.value)} InputLabelProps={{ shrink: true }} />
          <TextField size="small" select label={copy.method} value={payMethod} onChange={(e) => setPayMethod(e.target.value)} sx={{ minWidth: 180 }}>
            <MenuItem value="BANK_TRANSFER">{copy.bankTransfer}</MenuItem>
            <MenuItem value="CHECK">{copy.payCheck}</MenuItem>
            <MenuItem value="SETTLEMENT_CREDIT">{copy.settlementCredit}</MenuItem>
            <MenuItem value="OTHER">{copy.other}</MenuItem>
          </TextField>
          <TextField size="small" label={copy.rinseReference} value={payRef} onChange={(e) => setPayRef(e.target.value)} />
          <Button variant="outlined" disabled={!canShare || !selected.length || !payAmount} onClick={pay}>{copy.recordReimbursement}</Button>
        </Stack>
      </SectionCard>
      <ReportsTab />
    </Stack>
  );
}
