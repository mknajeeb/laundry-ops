import { Fragment, memo, useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  List,
  ListItemButton,
  ListItemText,
  Menu,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import { Link as RouterLink } from "react-router-dom";
import AddIcon from "@mui/icons-material/Add";
import DeleteIcon from "@mui/icons-material/Delete";
import EditIcon from "@mui/icons-material/Edit";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import MoreVertIcon from "@mui/icons-material/MoreVert";
import PrintIcon from "@mui/icons-material/Print";
import {
  deletePayoutBatch,
  unfinalizeAndDeletePayoutBatch,
  getPayoutBatch,
  getPayoutBatches,
  getPayrollAnalysisWeekAvailability,
  postPayrollAnalysisWeekAvailability,
  patchPayoutBatch,
  postPayoutBatch,
} from "../api";
import ContractorPrintPreviewDialog from "../contractorForms/ContractorPrintPreviewDialog";
import { ContractorPrintLetterhead } from "../contractorForms/ContractorPrintShell";
import { openPrintWindow } from "../contractorForms/contractorPrint";
import { WORKER_CATEGORY_OPTIONS } from "../payroll/payrollDocumentChecklists";
import { computeEarningsBreakdown, lineGrossAmount } from "../payroll/payrollOtDisplay";
import {
  DISCRETIONARY_CONFIRMATION_LABEL,
  otherEarningsDraftFromLine,
  otherEarningsSaveError,
} from "../payroll/otherEarningsDraft";
import { formatPayrollWeekLabel, samePayrollWeek } from "../payroll/payPeriodOptions";
import { canonicalInclusiveYmd, inclusivePeriodText } from "../utils/businessTime";
import {
  displayStatusColor,
  displayStatusLabel,
  formatPayrollMoney,
} from "../payroll/payrollBatchStatus";
import {
  formatTaxWithheldDisplay,
  hasTaxWithheldBreakdown,
  isPaymentRecordedPaid,
  isPaymentRecordedUnpaid,
  isPayoutDetailsFinalized,
} from "../payroll/payoutSettlementDisplay";
import {
  canReviewPayrollLine,
  payrollLinePaymentLabel,
  payrollLinePaymentStatus,
  payrollPaymentAmounts,
} from "../payroll/payrollPaymentReview";
import { isVendorReceiptCategory, paymentVendorDisplayName } from "../payroll/employmentCategory";
import PayrollBatchSummaryCard from "./PayrollBatchSummaryCard";
import PayrollPaymentHistory from "./PayrollPaymentHistory";
import TaxWithheldBreakdownDialog from "./TaxWithheldBreakdownDialog";

const CATEGORY_BATCH = WORKER_CATEGORY_OPTIONS.filter((o) => o.value !== "all");

function PayoutBatchSummaryPrint({ batch }) {
  const b = batch || {};
  const lines = b.lines || [];
  return (
    <div className="contractor-print-root">
      <ContractorPrintLetterhead
        prefill={{ company_name: "VeeWash / Washpro" }}
        documentTitle="Payroll / Contractor Payout Summary"
      />
      <p className="cform-p">
        <strong>Pay period:</strong> {inclusivePeriodText(b.pay_period_start, b.pay_period_end)}
        <br />
        <strong>Category:</strong> {b.worker_category_label || b.worker_category}
        <br />
        <strong>Status:</strong> {displayStatusLabel(b)}
      </p>
      <table className="contractor-payment-table">
        <thead>
          <tr>
            <th style={{ textAlign: "left" }}>Worker</th>
            <th>Hours</th>
            <th>Rate</th>
            <th>Total</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((ln) => (
            <tr key={ln.id}>
              <td style={{ textAlign: "left" }}>{ln.worker_name_snapshot}</td>
              <td>{Number(ln.approved_hours || 0).toFixed(2)}</td>
              <td>${Number(ln.rate || 0).toFixed(2)}</td>
              <td>
                <strong>${Number(ln.total_amount || 0).toFixed(2)}</strong>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const BatchWorkerTable = memo(function BatchWorkerTable({
  lines,
  isEditable,
  batch,
  showSettlementColumns,
  onEditLine,
  onRemoveLine,
  onMarkPaid,
  onReversePayment,
  paymentLoading,
  onTaxWithheldClick,
}) {
  const [expanded, setExpanded] = useState({});

  const toggle = (id) => setExpanded((p) => ({ ...p, [id]: !p[id] }));

  const lineGross = (ln) => lineGrossAmount(ln);

  const linePaidFullGross = (ln) => {
    const settlement = ln.payout_details?.settlement || {};
    return Boolean(settlement.paid_full_gross_without_withholding);
  };

  const lineTaxAmount = (ln) => {
    if (isPayoutDetailsFinalized(ln)) {
      if (linePaidFullGross(ln)) return 0;
      if (ln.tax_withheld != null) return Number(ln.tax_withheld);
    }
    const settlement = ln.payout_details?.settlement || {};
    if (linePaidFullGross(ln)) return 0;
    const ded = ln.payout_details?.employee_deductions;
    const catchUp = Number(settlement.catch_up_withholding || 0);
    if (ded) {
      const emp = Object.values(ded).reduce((s, v) => s + Number(v || 0), 0);
      return emp + catchUp;
    }
    return null;
  };

  const lineNetAmount = (ln) => {
    if (isPayoutDetailsFinalized(ln) && ln.net_paid != null) {
      return Number(ln.net_paid);
    }
    const gross = lineGross(ln);
    if (linePaidFullGross(ln)) return gross;
    const tax = lineTaxAmount(ln);
    return tax != null ? gross - tax : null;
  };

  const linePaidAmount = (ln) => {
    if (isPaymentRecordedUnpaid(ln)) return 0;
    const settlement = ln.payout_details?.settlement || {};
    const gross = lineGross(ln);
    const paid = Number(settlement.amount_paid || 0);
    if (paid > 0) return paid;
    if (linePaidFullGross(ln) && gross > 0) return gross;
    if (isPaymentRecordedPaid(ln) || ln.payment_status === "paid") return lineNetAmount(ln) || 0;
    return 0;
  };

  const lineOutstandingAmount = (ln) => {
    if (isPaymentRecordedUnpaid(ln)) {
      const net = lineNetAmount(ln);
      return net == null ? lineGross(ln) : net;
    }
    const settlement = ln.payout_details?.settlement || {};
    if (linePaidFullGross(ln) && linePaidAmount(ln) >= lineGross(ln)) return 0;
    const out = Number(settlement.outstanding_balance || 0);
    if (out > 0) return out;
    const net = lineNetAmount(ln);
    if (net == null) return null;
    return Math.max(0, net - linePaidAmount(ln));
  };

  const linePaymentHint = (ln) => {
    if (isPaymentRecordedUnpaid(ln)) return "UNPAID — not included in paid totals.";
    if (isPaymentRecordedPaid(ln) || ln.payment_status === "paid" || (linePaidFullGross(ln) && linePaidAmount(ln) >= lineGross(ln))) {
      return "Payment completed for this employee.";
    }
    if (ln.payment_status === "approved_unpaid") return "Not yet paid.";
    return "Payment not yet recorded.";
  };

  const formatAmt = formatPayrollMoney;
  const split = payrollPaymentAmounts(batch?.payment_summary).split;

  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell width={36} />
            <TableCell>Worker</TableCell>
            <TableCell align="right">Gross</TableCell>
            <TableCell align="right">Withholding</TableCell>
            <TableCell align="right">Net</TableCell>
            <TableCell align="right">{split ? "Total recorded" : "Paid"}</TableCell>
            <TableCell align="right">{split ? "Remaining to record" : "Outstanding"}</TableCell>
            <TableCell align="right">Payment</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {lines.map((ln) => {
            const isOpen = expanded[ln.id];
            const gross = lineGross(ln);
            const tax = lineTaxAmount(ln);
            const settlement = ln.payout_settlement;
            const amounts = payrollPaymentAmounts(settlement);
            const net = settlement ? (settlement.net_payroll ?? settlement.net) : lineNetAmount(ln);
            const paid = settlement ? amounts.recorded : linePaidAmount(ln);
            const outstanding = settlement ? amounts.remaining : lineOutstandingAmount(ln);
            const paymentStatus = payrollLinePaymentStatus(ln);
            const paymentLabel = settlement ? payrollLinePaymentLabel(ln) : linePaymentHint(ln);
            const taxDisplay = showSettlementColumns
              ? (() => {
                  const label = formatTaxWithheldDisplay(ln);
                  const clickable =
                    isPayoutDetailsFinalized(ln) &&
                    (hasTaxWithheldBreakdown(ln) || label !== "Pending");
                  if (!clickable) return formatAmt(tax);
                  return (
                    <Button
                      size="small"
                      variant="text"
                      sx={{ minWidth: 0, p: 0 }}
                      onClick={() => onTaxWithheldClick?.(ln)}
                    >
                      {formatAmt(tax)}
                    </Button>
                  );
                })()
              : formatAmt(tax);

            return (
              <Fragment key={ln.id}>
                <TableRow hover sx={{ "& td": { py: 0.5 } }}>
                  <TableCell>
                    <IconButton size="small" onClick={() => toggle(ln.id)}>
                      <ExpandMoreIcon
                        fontSize="small"
                        sx={{ transform: isOpen ? "rotate(180deg)" : "none" }}
                      />
                    </IconButton>
                  </TableCell>
                  <TableCell>
                    <Tooltip title={paymentLabel}>
                      <Stack direction="row" spacing={0.75} alignItems="center">
                        <span>{ln.worker_name_snapshot}</span>
                        {settlement && paymentStatus !== "unpaid" ? (
                          <Chip size="small" color={paymentStatus === "paid" ? "success" : "warning"} label={paymentLabel} />
                        ) : null}
                      </Stack>
                    </Tooltip>
                  </TableCell>
                  <TableCell align="right">${gross.toFixed(2)}</TableCell>
                  <TableCell align="right">{taxDisplay}</TableCell>
                  <TableCell align="right">{formatAmt(net)}</TableCell>
                  <TableCell align="right">{formatAmt(paid)}</TableCell>
                  <TableCell align="right">{formatAmt(outstanding)}</TableCell>
                  <TableCell align="right">
                    {onMarkPaid && canReviewPayrollLine(batch, ln) ? (
                      <Button size="small" disabled={paymentLoading} onClick={() => onMarkPaid(ln.id)}
                        aria-label={`Mark ${ln.worker_name_snapshot || "worker"} paid`}>
                        Mark Paid
                      </Button>
                    ) : null}
                  </TableCell>
                </TableRow>
                <TableRow key={`${ln.id}-exp`}>
                  <TableCell colSpan={8} sx={{ py: 0, borderBottom: isOpen ? undefined : "none" }}>
                    <Collapse in={isOpen}>
                      <Stack
                        direction="row"
                        spacing={2}
                        flexWrap="wrap"
                        useFlexGap
                        sx={{ py: 1, pl: 1 }}
                        alignItems="center"
                      >
                        <Typography variant="caption" color="text.secondary">
                          {Number(ln.approved_hours || 0).toFixed(2)} reg hrs
                          {Number(ln.ot_hours || 0) > 0
                            ? (() => {
                                const earn = computeEarningsBreakdown(ln);
                                return ` · ${earn.ot_hours.toFixed(2)} OT hrs · OT premium $${earn.ot_premium.toFixed(2)}`;
                              })()
                            : ""}
                          · ${Number(ln.rate || 0).toFixed(2)}/hr
                        </Typography>
                        {ln.ot_week_override_snapshot === "disable_ot" ? (
                          <Chip
                            size="small"
                            color="warning"
                            label="OT disabled for this payroll week"
                            sx={{ height: 22, fontSize: 11 }}
                          />
                        ) : null}
                        <Typography variant="caption" color="text.secondary">
                          {paymentLabel}
                        </Typography>
                        {paymentVendorDisplayName(ln.vendor?.name || ln.payout_details?.vendor?.name) ? (
                          <Typography variant="caption" color="text.secondary">
                            Vendor: {paymentVendorDisplayName(ln.vendor?.name || ln.payout_details?.vendor?.name)}
                          </Typography>
                        ) : null}
                        <IconButton size="small" onClick={() => onEditLine(ln)} disabled={!isEditable}>
                          <EditIcon fontSize="small" />
                        </IconButton>
                        <IconButton
                          size="small"
                          color="error"
                          onClick={() => onRemoveLine(ln.id)}
                          disabled={!isEditable}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Stack>
                      {isOpen ? <PayrollPaymentHistory batch={batch} line={ln} onReverse={onReversePayment} /> : null}
                    </Collapse>
                  </TableCell>
                </TableRow>
              </Fragment>
            );
          })}
          {!lines.length ? (
            <TableRow>
              <TableCell colSpan={8}>
                <Typography variant="body2" color="text.secondary">
                  No workers yet. Approve time on Time Records, then refresh from time records.
                </Typography>
              </TableCell>
            </TableRow>
          ) : null}
        </TableBody>
      </Table>
    </TableContainer>
  );
});

export default function PayoutBatchesPanel({
  payPeriodStart = "",
  payPeriodEnd = "",
  onPayPeriodChange,
  onNavigateTab,
  onBatchesChange,
  onReviewPayment,
  onReversePayment,
  paymentLoading = false,
  recordedPaymentBatch,
}) {
  const printRef = useRef(null);
  const autoPickRef = useRef(false);
  const lastRecordedBatchRef = useRef(recordedPaymentBatch);
  const [filterCat, setFilterCat] = useState("all");
  const [batches, setBatches] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [lineEdit, setLineEdit] = useState(null);
  const [draft, setDraft] = useState({
    batch_name: "",
    worker_category: "w2",
    send_to_accountant: true,
    pay_period_start: payPeriodStart || "",
    pay_period_end: payPeriodEnd || "",
    payout_frequency: "biweekly",
    notes: "",
    supplemental: false,
    supplemental_for_user_id: "",
    supplemental_reason: "",
  });
  const [printPreviewOpen, setPrintPreviewOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [moreAnchor, setMoreAnchor] = useState(null);
  const [taxDialog, setTaxDialog] = useState({ open: false, line: null, workerName: "" });
  const [weekAnalysisAvail, setWeekAnalysisAvail] = useState(null);
  const [weekAnalysisBusy, setWeekAnalysisBusy] = useState(false);

  const weekPeriodStart = detail?.pay_period_start || payPeriodStart || "";
  const weekPeriodEnd = detail?.pay_period_end || payPeriodEnd || "";
  const weekLabel =
    weekPeriodStart && weekPeriodEnd
      ? formatPayrollWeekLabel(weekPeriodStart, weekPeriodEnd)
      : "";

  const loadWeekAnalysisAvailability = useCallback(async (ps, pe) => {
    if (!ps || !pe) {
      setWeekAnalysisAvail(null);
      return;
    }
    try {
      const res = await getPayrollAnalysisWeekAvailability({
        pay_period_start: ps,
        pay_period_end: pe,
      });
      setWeekAnalysisAvail(res.data || null);
    } catch {
      setWeekAnalysisAvail(null);
    }
  }, []);

  useEffect(() => {
    loadWeekAnalysisAvailability(weekPeriodStart, weekPeriodEnd);
  }, [weekPeriodStart, weekPeriodEnd, loadWeekAnalysisAvailability]);

  const makeWeekAvailableInAnalysis = async () => {
    if (!weekPeriodStart || !weekPeriodEnd) return;
    if (
      !window.confirm(
        `Make ${weekLabel} available in Payroll Analysis?\n\n` +
          "This only controls week visibility. Incomplete batches stay incomplete — " +
          "Analysis will use currently eligible batch data only.",
      )
    ) {
      return;
    }
    setWeekAnalysisBusy(true);
    setError("");
    try {
      const res = await postPayrollAnalysisWeekAvailability({
        pay_period_start: weekPeriodStart,
        pay_period_end: weekPeriodEnd,
        analysis_available: true,
      });
      setWeekAnalysisAvail(res.data);
      setInfo(`${weekLabel} is now available in Payroll Analysis.`);
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Could not make week available");
    } finally {
      setWeekAnalysisBusy(false);
    }
  };

  const removeWeekFromAnalysis = async () => {
    if (!weekPeriodStart || !weekPeriodEnd) return;
    if (
      !window.confirm(
        `Remove ${weekLabel} from Payroll Analysis?\n\n` +
          "This only hides the week. Batches, payments, and approvals are not changed.",
      )
    ) {
      return;
    }
    setWeekAnalysisBusy(true);
    setError("");
    try {
      const res = await postPayrollAnalysisWeekAvailability({
        pay_period_start: weekPeriodStart,
        pay_period_end: weekPeriodEnd,
        analysis_available: false,
      });
      setWeekAnalysisAvail(res.data);
      setInfo(`${weekLabel} was removed from Payroll Analysis.`);
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Could not remove week from Analysis");
    } finally {
      setWeekAnalysisBusy(false);
    }
  };

  const loadList = useCallback(async () => {
    setError("");
    try {
      const params = filterCat !== "all" ? { worker_category: filterCat } : {};
      const res = await getPayoutBatches(params);
      setBatches(res.data?.items || []);
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Load failed");
    }
  }, [filterCat]);

  const loadDetail = useCallback(
    async (id, { quiet = false, sync = false } = {}) => {
      if (!id) return;
      setDetailLoading(true);
      try {
        const res = await getPayoutBatch(id, sync ? { sync: 1 } : {});
        const batch = res.data;
        setDetail(batch);
        setSelectedId(id);
        if (batch?.pay_period_start && batch?.pay_period_end) {
          const period = canonicalInclusiveYmd(batch.pay_period_start, batch.pay_period_end);
          onPayPeriodChange?.({
            start: period.start,
            end: period.end,
            category: batch.worker_category,
          });
        }
        if (!quiet && sync && batch?.status === "draft") {
          const n = batch?.lines?.length || 0;
          if (n) {
            setInfo(`Synced ${n} worker line(s) from approved time records.`);
          } else {
            setInfo("No approved time in this period yet — approve rows on Time Records first.");
          }
        }
      } catch (e) {
        setError(e.response?.data?.error || "Load batch failed");
      } finally {
        setDetailLoading(false);
      }
    },
    [onPayPeriodChange],
  );

  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    if (!recordedPaymentBatch || lastRecordedBatchRef.current === recordedPaymentBatch) return;
    lastRecordedBatchRef.current = recordedPaymentBatch;
    setDetail((current) => current?.id === recordedPaymentBatch.id ? recordedPaymentBatch : current);
    loadList();
  }, [recordedPaymentBatch, loadList]);

  useEffect(() => {
    if (!payPeriodStart || !payPeriodEnd || !batches.length || autoPickRef.current) return;
    const match = batches.find((b) =>
      samePayrollWeek(b.pay_period_start, b.pay_period_end, payPeriodStart, payPeriodEnd),
    );
    if (match && selectedId !== match.id) {
      autoPickRef.current = true;
      loadDetail(match.id, { quiet: true });
    }
  }, [payPeriodStart, payPeriodEnd, batches, selectedId, loadDetail]);

  const openCreateBatch = () => {
    setDraft({
      batch_name: "",
      worker_category: "w2",
      send_to_accountant: true,
      pay_period_start: payPeriodStart || "",
      pay_period_end: payPeriodEnd || "",
      payout_frequency: "biweekly",
      notes: "",
      supplemental: false,
      supplemental_for_user_id: "",
      supplemental_reason: "",
    });
    setCreateOpen(true);
  };

  const createBatch = async () => {
    try {
      const payload = { ...draft };
      const period = canonicalInclusiveYmd(draft.pay_period_start, draft.pay_period_end);
      payload.pay_period_start = period.start;
      payload.pay_period_end = period.end;
      if (!payload.supplemental) {
        delete payload.supplemental_for_user_id;
        delete payload.supplemental_reason;
      } else if (!String(payload.supplemental_for_user_id || "").trim()) {
        setError("Enter the employee user ID for this supplemental payout.");
        return;
      }
      delete payload.supplemental;
      const res = await postPayoutBatch(payload);
      setCreateOpen(false);
      onPayPeriodChange?.({
        start: period.start,
        end: period.end,
        category: draft.worker_category,
      });
      const n = res.data?.lines?.length || 0;
      setInfo(
        n
          ? `Batch created with ${n} worker line(s).`
          : "Batch created. Approve time on Time Records for this period.",
      );
      await loadList();
      setDetail(res.data);
      setSelectedId(res.data.id);
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Create failed");
    }
  };

  const saveBatchEdit = async () => {
    try {
      const res = await patchPayoutBatch(selectedId, {
        action: "update_batch",
        batch_name: draft.batch_name,
        pay_period_start: draft.pay_period_start,
        pay_period_end: draft.pay_period_end,
        payout_frequency: draft.payout_frequency,
        notes: draft.notes,
        send_to_accountant: draft.send_to_accountant,
      });
      setDetail(res.data);
      setEditOpen(false);
      onPayPeriodChange?.({
        ...canonicalInclusiveYmd(draft.pay_period_start, draft.pay_period_end),
        category: detail?.worker_category || draft.worker_category,
      });
      await loadList();
      const n = res.data?.lines?.length || 0;
      setInfo(n ? `Pay period updated — ${n} worker line(s) synced.` : "Pay period updated.");
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Save failed");
    }
  };

  const confirmDeleteBatch = async (batchId = selectedId) => {
    if (!batchId) return;
    try {
      const st = detail?.status || "";
      if (["approved_for_payment", "paid", "closed"].includes(st)) {
        await unfinalizeAndDeletePayoutBatch(batchId);
      } else {
        await deletePayoutBatch(batchId);
      }
      setDeleteOpen(false);
      if (selectedId === batchId) {
        setDetail(null);
        setSelectedId(null);
      }
      await loadList();
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Delete failed");
    }
  };

  const promptDeleteBatch = (batch) => {
    setSelectedId(batch.id);
    if (detail?.id !== batch.id) {
      setDetail({ batch_name: batch.batch_name, status: batch.status });
    }
    setDeleteOpen(true);
  };

  const refreshHours = async () => {
    if (!selectedId) return;
    setInfo("");
    setError("");
    await loadDetail(selectedId, { sync: true });
    await loadList();
  };

  const runWorkflowAction = async (action, extra = {}) => {
    if (!selectedId) return;
    setError("");
    setInfo("");
    try {
      const res = await patchPayoutBatch(selectedId, { action, ...extra });
      setDetail(res.data);
      await loadList();
      const labels = {
        approve_hours: "Hours approved — ready for payroll.",
        hours_reviewed: "Hours approved.",
        send_to_accountant: "Released for accountant review.",
        refresh_rates: "Scheduling rates applied.",
      };
      setInfo(labels[action] || "Updated.");
      onBatchesChange?.();
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Action failed");
    }
  };

  const handlePrimaryAction = async (actionKey) => {
    if (!selectedId && actionKey !== "enter_details" && actionKey !== "view_documents") return;
    if (actionKey === "await_accountant") return;
    if (actionKey === "enter_details") {
      onNavigateTab?.("payout_details", selectedId);
      return;
    }
    if (actionKey === "view_documents") {
      onNavigateTab?.("payout_details", selectedId);
      return;
    }
    setActionLoading(true);
    try {
      await runWorkflowAction(actionKey);
      if (actionKey === "enter_details") onNavigateTab?.("payout_details", selectedId);
    } finally {
      setActionLoading(false);
    }
  };

  const saveLineEdit = async () => {
    if (!lineEdit?.id) return;
    const otherError = otherEarningsSaveError(
      lineEdit.other_earnings_amount,
      lineEdit.other_earnings_discretionary_confirmed,
    );
    if (otherError) {
      setError(otherError);
      return;
    }
    try {
      await patchPayoutBatch(selectedId, {
        action: "update_line",
        line_id: lineEdit.id,
        approved_hours: lineEdit.approved_hours,
        ot_hours: lineEdit.ot_hours,
        rate: lineEdit.rate,
        adjustments: lineEdit.adjustments,
        sick_hours_used: lineEdit.sick_hours_used,
        allow_sick_over_balance: lineEdit.allow_sick_over_balance,
        sick_override_note: lineEdit.sick_override_note,
        health_credit_amount: lineEdit.health_credit_amount,
        health_credit_note: lineEdit.health_credit_note,
        other_earnings_amount: lineEdit.other_earnings_amount,
        other_earnings_description: lineEdit.other_earnings_description || "",
        other_earnings_discretionary_confirmed: Boolean(
          lineEdit.other_earnings_discretionary_confirmed,
        ),
      });
      setLineEdit(null);
      setError("");
      const refreshed = await getPayoutBatch(selectedId);
      setDetail(refreshed.data);
      await loadList();
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Line save failed");
    }
  };

  const removeLine = async (lineId) => {
    if (!window.confirm("Remove this worker from the batch?")) return;
    try {
      const res = await patchPayoutBatch(selectedId, { action: "delete_line", line_id: lineId });
      setDetail(res.data);
      await loadList();
    } catch (e) {
      setError(e.response?.data?.error || e.message || "Delete line failed");
    }
  };

  const downloadCsv = () => {
    if (!detail?.lines?.length) return;
    const header = [
      "Worker",
      "Reg Hours",
      "OT Hours",
      "Regular/Base Earnings",
      "OT Premium",
      "Other Earnings",
      "Gross Pay",
      "Adjustments",
      "Total",
    ];
    const lines = detail.lines.map((ln) => {
      const earn = computeEarningsBreakdown(ln);
      return [
        ln.worker_name_snapshot,
        earn.regular_hours,
        earn.ot_hours,
        earn.base_earnings.toFixed(2),
        earn.ot_premium.toFixed(2),
        earn.other_earnings.toFixed(2),
        earn.gross_pay.toFixed(2),
        ln.adjustments,
        ln.total_amount,
      ].join(",");
    });
    const blob = new Blob([[header.join(","), ...lines].join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `payout-batch-${detail.id}.csv`;
    a.click();
  };

  const batchHasPaymentHistory = (batch) =>
    Boolean(
      batch?.payment_summary?.has_payment_history ||
      Number(batch?.payment_summary?.actual_paid || 0) > 0 ||
      batch?.payment_status === "paid" ||
      batch?.payment_status === "partially_paid" ||
      ["paid", "closed"].includes(batch?.status),
    );
  const isEditable = detail?.status === "draft" || detail?.status === "hours_reviewed";
  const canRefreshFromTimeRecords =
    !batchHasPaymentHistory(detail) &&
    (isEditable ||
      (detail?.status === "approved_for_payment" && Boolean(detail?.correction_reopened_at)));
  const canDeleteBatch =
    !batchHasPaymentHistory(detail) &&
    (isEditable || detail?.status === "approved_for_payment");
  const canRevertToDraft =
    !batchHasPaymentHistory(detail) &&
    ["hours_reviewed", "sent_to_accountant", "accountant_reviewed"].includes(detail?.status) &&
    !detail?.payout_details_finalized_at &&
    !["paid", "closed", "approved_for_payment"].includes(detail?.status);
  const isW2 = detail?.worker_category === "w2";
  const isGrossOnly = isVendorReceiptCategory(detail?.worker_category);
  const showSettlementColumns = Boolean(detail?.payout_details_finalized_at);
  const batchWarnings = detail?.warnings || [];
  const workerLines = detail?.lines || [];

  const openEditBatch = () => {
    const sendFlag =
      detail?.payroll_display?.send_to_accountant ??
      detail?.send_to_accountant ??
      detail?.worker_category === "w2";
    setDraft({
      batch_name: detail.batch_name || "",
      worker_category: detail.worker_category || "temp",
      send_to_accountant: Boolean(sendFlag),
      pay_period_start: detail.pay_period_start || "",
      pay_period_end: detail.pay_period_end || "",
      payout_frequency: detail.payout_frequency || "biweekly",
      notes: detail.notes || "",
    });
    setEditOpen(true);
  };

  const confirmRevertToDraft = async () => {
    if (
      !window.confirm(
        "Revert this batch to draft? You can edit hours, rename, or delete it again. Accountant review will need to be resent.",
      )
    ) {
      return false;
    }
    setActionLoading(true);
    try {
      await runWorkflowAction("revert_to_draft");
      setInfo("Batch reverted to draft — edit and delete are available again.");
      return true;
    } catch {
      return false;
    } finally {
      setActionLoading(false);
    }
  };

  const handleEditBatchClick = async () => {
    if (isEditable) {
      openEditBatch();
      return;
    }
    if (canRevertToDraft) {
      const ok = await confirmRevertToDraft();
      if (ok) openEditBatch();
      return;
    }
    setError("This batch cannot be edited after it is ready to pay or paid.");
  };

  const handleDeleteBatchClick = async () => {
    if (batchHasPaymentHistory(detail)) {
      setError("This batch has recorded payment history and cannot be deleted.");
      return;
    }
    if (isEditable || canDeleteBatch) {
      setDeleteOpen(true);
      return;
    }
    if (canRevertToDraft) {
      const ok = await confirmRevertToDraft();
      if (ok) setDeleteOpen(true);
      return;
    }
    setError("This batch cannot be deleted in its current status.");
  };

  const renderBatchFormFields = ({
    lockCategory = false,
    showCategoryPicker = false,
    showSupplemental = false,
  } = {}) => (
    <Stack spacing={2} sx={{ pt: 1 }}>
      <TextField
        label="Batch name"
        size="small"
        value={draft.batch_name}
        onChange={(e) => setDraft({ ...draft, batch_name: e.target.value })}
      />
      {showCategoryPicker ? (
        <Box>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.75 }}>
            Worker category
          </Typography>
          <ToggleButtonGroup
            exclusive
            fullWidth
            size="small"
            value={draft.worker_category}
            onChange={(_, value) => {
              if (value) {
                setDraft({
                  ...draft,
                  worker_category: value,
                  send_to_accountant: value === "w2",
                });
              }
            }}
          >
            {CATEGORY_BATCH.map((o) => (
              <ToggleButton key={o.value} value={o.value} sx={{ flex: 1, py: 1, lineHeight: 1.2 }}>
                {o.label}
              </ToggleButton>
            ))}
          </ToggleButtonGroup>
        </Box>
      ) : (
        <FormControl fullWidth size="small" disabled={lockCategory}>
          <InputLabel>Worker category</InputLabel>
          <Select
            label="Worker category"
            value={draft.worker_category}
            onChange={(e) =>
              setDraft({
                ...draft,
                worker_category: e.target.value,
                send_to_accountant: e.target.value === "w2",
              })
            }
          >
            {CATEGORY_BATCH.map((o) => (
              <MenuItem key={o.value} value={o.value}>
                {o.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      )}
      <Box>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.75 }}>
          Send to Accountant (this batch only)
        </Typography>
        <ToggleButtonGroup
          exclusive
          fullWidth
          size="small"
          value={draft.send_to_accountant ? "yes" : "no"}
          onChange={(_, value) => {
            if (value == null) return;
            setDraft({ ...draft, send_to_accountant: value === "yes" });
          }}
        >
          <ToggleButton value="yes" sx={{ flex: 1, py: 1 }}>
            Yes
          </ToggleButton>
          <ToggleButton value="no" sx={{ flex: 1, py: 1 }}>
            No
          </ToggleButton>
        </ToggleButtonGroup>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.75 }}>
          Applies only to this payout batch. If selected, the accountant must mark payroll
          processed before Finance can finalize the details.
        </Typography>
      </Box>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
        <TextField
          fullWidth
          size="small"
          type="date"
          label="Period start"
          InputLabelProps={{ shrink: true }}
          value={draft.pay_period_start}
          onChange={(e) => setDraft({ ...draft, pay_period_start: e.target.value })}
        />
        <TextField
          fullWidth
          size="small"
          type="date"
          label="Period end"
          InputLabelProps={{ shrink: true }}
          value={draft.pay_period_end}
          onChange={(e) => setDraft({ ...draft, pay_period_end: e.target.value })}
        />
      </Stack>
      <FormControl fullWidth size="small">
        <InputLabel>Frequency</InputLabel>
        <Select
          label="Frequency"
          value={draft.payout_frequency}
          onChange={(e) => setDraft({ ...draft, payout_frequency: e.target.value })}
        >
          <MenuItem value="weekly">Weekly</MenuItem>
          <MenuItem value="biweekly">Biweekly</MenuItem>
        </Select>
      </FormControl>
      <TextField
        label="Notes"
        size="small"
        multiline
        minRows={2}
        value={draft.notes}
        onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
      />
      {showSupplemental ? (
        <Box>
          <FormControlLabel
            control={
              <Checkbox
                checked={Boolean(draft.supplemental)}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    supplemental: e.target.checked,
                    supplemental_for_user_id: e.target.checked ? draft.supplemental_for_user_id : "",
                  })
                }
              />
            }
            label="Supplemental payout for one employee"
          />
          {draft.supplemental ? (
            <Stack spacing={1.5} sx={{ mt: 1 }}>
              <TextField
                label="Employee user ID"
                size="small"
                value={draft.supplemental_for_user_id || ""}
                onChange={(e) => setDraft({ ...draft, supplemental_for_user_id: e.target.value })}
                helperText="Only this employee's approved hours that are not already on a payout batch are included. The batch stays a draft and is not marked Paid."
              />
              <TextField
                label="Reason"
                size="small"
                value={draft.supplemental_reason || ""}
                onChange={(e) => setDraft({ ...draft, supplemental_reason: e.target.value })}
              />
            </Stack>
          ) : null}
        </Box>
      ) : null}
    </Stack>
  );

  return (
    <Stack spacing={2} sx={{ width: "100%", minWidth: 0 }}>
      {error ? (
        <Alert severity="error" onClose={() => setError("")}>
          {error}
        </Alert>
      ) : null}
      {info ? (
        <Alert severity="info" onClose={() => setInfo("")}>
          {info}
        </Alert>
      ) : null}

      <Paper sx={{ p: 1.5 }}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          justifyContent="space-between"
          alignItems={{ xs: "stretch", sm: "center" }}
          spacing={1}
        >
          <Typography variant="subtitle1">Payout batches</Typography>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <Button
              size="small"
              variant="text"
              component={RouterLink}
              to="/performance/user-mapping"
              sx={{ fontWeight: 700 }}
            >
              User mapping
            </Button>
            <FormControl size="small" sx={{ minWidth: 140 }}>
              <InputLabel>Filter</InputLabel>
              <Select label="Filter" value={filterCat} onChange={(e) => setFilterCat(e.target.value)}>
                {WORKER_CATEGORY_OPTIONS.map((o) => (
                  <MenuItem key={o.value} value={o.value}>
                    {o.label}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <Button variant="contained" size="small" startIcon={<AddIcon />} onClick={openCreateBatch}>
              New batch
            </Button>
          </Stack>
        </Stack>
      </Paper>

      <Stack direction={{ xs: "column", lg: "row" }} spacing={2} alignItems="stretch">
        <Paper sx={{ width: { xs: "100%", lg: 260 }, flexShrink: 0 }}>
          <List dense sx={{ maxHeight: 520, overflow: "auto" }}>
            {batches.map((b) => (
              <ListItemButton
                key={b.id}
                selected={selectedId === b.id}
                onClick={() => loadDetail(b.id, { quiet: true })}
                sx={{ pr: 0.5 }}
              >
                <ListItemText
                  primary={b.batch_name}
                  secondary={`${inclusivePeriodText(b.pay_period_start, b.pay_period_end)}${
                    b.supplemental_for_user_id ? " · Supplemental" : ""
                  }`}
                  primaryTypographyProps={{ noWrap: true, variant: "body2" }}
                  secondaryTypographyProps={{ variant: "caption" }}
                />
                <Chip
                  size="small"
                  label={displayStatusLabel(b)}
                  color={displayStatusColor(b)}
                  sx={{ ml: 0.5, flexShrink: 0 }}
                />
                {!batchHasPaymentHistory(b) &&
                (b.status === "draft" ||
                  b.status === "hours_reviewed" ||
                  b.status === "sent_to_accountant" ||
                  b.status === "accountant_reviewed" ||
                  b.status === "approved_for_payment") ? (
                  <Tooltip title="Delete batch">
                    <IconButton
                      size="small"
                      color="error"
                      onClick={(e) => {
                        e.stopPropagation();
                        promptDeleteBatch(b);
                      }}
                      sx={{ ml: 0.5, flexShrink: 0 }}
                    >
                      <DeleteIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                ) : null}
              </ListItemButton>
            ))}
            {!batches.length ? (
              <Typography sx={{ p: 2 }} variant="body2" color="text.secondary">
                No batches yet.
              </Typography>
            ) : null}
          </List>
        </Paper>

        <Paper sx={{ flex: 1, p: 2, minWidth: 0 }}>
          {detailLoading ? (
            <Typography color="text.secondary">Loading batch…</Typography>
          ) : !detail ? (
            <Typography color="text.secondary">Select a batch from the list.</Typography>
          ) : (
            <>
              <Box sx={{ mb: 1 }}>
                <PayrollBatchSummaryCard
                  batch={detail}
                  onPrimaryAction={(actionKey) => handlePrimaryAction(actionKey)}
                  onMarkAllPaid={onReviewPayment}
                  primaryLoading={actionLoading}
                  paymentLoading={paymentLoading}
                />
                <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.75 }}>
                  Send to accountant:{" "}
                  {detail?.payroll_display?.send_to_accountant || detail?.send_to_accountant
                    ? "Optional"
                    : "Not sending"}{" "}
                  (this batch)
                </Typography>
              </Box>

              {weekPeriodStart && weekPeriodEnd ? (
                <Paper
                  variant="outlined"
                  sx={{ p: 1.5, mb: 1.5, bgcolor: "action.hover" }}
                >
                  <Stack
                    direction={{ xs: "column", sm: "row" }}
                    spacing={1}
                    alignItems={{ xs: "stretch", sm: "center" }}
                    justifyContent="space-between"
                  >
                    <Box>
                      <Typography variant="subtitle2">Payroll Analysis week</Typography>
                      <Typography variant="body2" color="text.secondary">
                        {weekLabel}
                        {weekAnalysisAvail?.analysis_available
                          ? " · Available in Analysis"
                          : " · Not in Analysis"}
                      </Typography>
                    </Box>
                    <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                      {weekAnalysisAvail?.analysis_available ? (
                        <>
                          <Chip size="small" color="success" label="Available in Analysis" />
                          <Button
                            size="small"
                            variant="outlined"
                            color="warning"
                            disabled={weekAnalysisBusy}
                            onClick={removeWeekFromAnalysis}
                          >
                            Remove Week from Analysis
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="small"
                          variant="contained"
                          disabled={weekAnalysisBusy}
                          onClick={makeWeekAvailableInAnalysis}
                        >
                          Make Week Available in Analysis
                        </Button>
                      )}
                    </Stack>
                  </Stack>
                </Paper>
              ) : null}

              {batchWarnings.length ? (
                <Stack spacing={0.5} sx={{ mb: 1.5 }}>
                  {batchWarnings.map((w) => (
                    <Alert key={w} severity="warning" sx={{ py: 0 }}>
                      {w}
                    </Alert>
                  ))}
                </Stack>
              ) : null}

              {!isEditable && canRevertToDraft ? (
                <Alert severity="info" sx={{ mb: 1.5 }}>
                  This batch is locked while awaiting accountant review. Use <strong>Revert to draft</strong> below
                  to unlock edit and delete.
                </Alert>
              ) : null}

              {!isEditable && !canRevertToDraft && detail?.status !== "paid" && detail?.status !== "closed" ? (
                <Alert severity="info" sx={{ mb: 1.5 }}>
                  Edit and delete are only available for draft batches, or after reverting a batch that has not been
                  paid or finalized.
                </Alert>
              ) : null}

              <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1.5 }}>
                {canRevertToDraft ? (
                  <Button
                    size="small"
                    variant="contained"
                    color="warning"
                    onClick={confirmRevertToDraft}
                    disabled={actionLoading}
                  >
                    Revert to draft
                  </Button>
                ) : null}
                {(detail?.available_actions || []).includes("send_to_accountant") ? (
                  <Button
                    size="small"
                    variant="outlined"
                    onClick={() => runWorkflowAction("send_to_accountant")}
                    disabled={actionLoading}
                  >
                    Send to Accountant
                  </Button>
                ) : null}
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={<EditIcon />}
                  onClick={handleEditBatchClick}
                  disabled={actionLoading}
                >
                  Edit batch
                </Button>
                <Button
                  size="small"
                  color="error"
                  variant="outlined"
                  startIcon={<DeleteIcon />}
                  onClick={handleDeleteBatchClick}
                  disabled={actionLoading || (!canDeleteBatch && !canRevertToDraft)}
                >
                  Delete
                </Button>
                <Button size="small" variant="outlined" startIcon={<PrintIcon />} onClick={() => setPrintPreviewOpen(true)}>
                  Print preview
                </Button>
                <Button size="small" variant="outlined" onClick={() => openPrintWindow(printRef.current)}>
                  Print
                </Button>
                <Button size="small" variant="outlined" onClick={downloadCsv} disabled={!workerLines.length}>
                  CSV
                </Button>
              </Stack>

              <Stack direction="row" spacing={0.5} sx={{ mb: 1 }}>
                <IconButton
                  size="small"
                  onClick={(e) => setMoreAnchor(e.currentTarget)}
                  aria-label="More actions"
                >
                  <MoreVertIcon fontSize="small" />
                </IconButton>
                <Button
                  size="small"
                  variant="text"
                  endIcon={
                    <ExpandMoreIcon
                      fontSize="small"
                      sx={{
                        transform: advancedOpen ? "rotate(180deg)" : "rotate(0deg)",
                        transition: "transform 0.2s",
                      }}
                    />
                  }
                  onClick={() => setAdvancedOpen((v) => !v)}
                >
                  More
                </Button>
              </Stack>

              <Collapse in={advancedOpen}>
                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1.5 }}>
                  <Button size="small" variant="outlined" onClick={refreshHours} disabled={!canRefreshFromTimeRecords}>
                    Refresh from time records
                  </Button>
                  {isEditable ? (
                    <Button size="small" variant="outlined" onClick={() => runWorkflowAction("refresh_rates")}>
                      Apply scheduling rates
                    </Button>
                  ) : null}
                </Stack>
              </Collapse>

              <Menu anchorEl={moreAnchor} open={Boolean(moreAnchor)} onClose={() => setMoreAnchor(null)}>
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    handleEditBatchClick();
                  }}
                >
                  Edit batch
                </MenuItem>
                <MenuItem
                  disabled={!canDeleteBatch && !canRevertToDraft}
                  onClick={() => {
                    setMoreAnchor(null);
                    handleDeleteBatchClick();
                  }}
                >
                  Delete batch
                </MenuItem>
                {canRevertToDraft ? (
                  <MenuItem
                    onClick={() => {
                      setMoreAnchor(null);
                      confirmRevertToDraft();
                    }}
                  >
                    Revert to draft
                  </MenuItem>
                ) : null}
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    refreshHours();
                  }}
                  disabled={!canRefreshFromTimeRecords}
                >
                  Refresh from time records
                </MenuItem>
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    runWorkflowAction("refresh_rates");
                  }}
                  disabled={!isEditable}
                >
                  Apply scheduling rates
                </MenuItem>
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    setPrintPreviewOpen(true);
                  }}
                >
                  Print preview
                </MenuItem>
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    openPrintWindow(printRef.current);
                  }}
                >
                  Print
                </MenuItem>
                <MenuItem
                  onClick={() => {
                    setMoreAnchor(null);
                    downloadCsv();
                  }}
                  disabled={!workerLines.length}
                >
                  Download CSV
                </MenuItem>
              </Menu>

              <BatchWorkerTable
                lines={workerLines}
                isEditable={isEditable}
                batch={detail}
                showSettlementColumns={showSettlementColumns}
                onEditLine={(ln) => setLineEdit({ ...ln, ...otherEarningsDraftFromLine(ln) })}
                onRemoveLine={removeLine}
                onMarkPaid={onReviewPayment ? (lineId) => onReviewPayment(detail, lineId) : undefined}
                onReversePayment={onReversePayment}
                paymentLoading={paymentLoading}
                onTaxWithheldClick={(ln) =>
                  setTaxDialog({
                    open: true,
                    line: ln,
                    workerName: ln.worker_name_snapshot || "",
                  })
                }
              />
            </>
          )}
        </Paper>
      </Stack>

      <ContractorPrintPreviewDialog
        open={printPreviewOpen}
        onClose={() => setPrintPreviewOpen(false)}
        title="Payout summary"
        printRef={printRef}
      />
      {detail ? (
        <Box ref={printRef} sx={{ position: "absolute", left: -9999, visibility: "hidden", width: "7.5in" }}>
          <PayoutBatchSummaryPrint batch={detail} />
        </Box>
      ) : null}

      <TaxWithheldBreakdownDialog
        open={taxDialog.open}
        onClose={() => setTaxDialog({ open: false, line: null, workerName: "" })}
        line={taxDialog.line}
        workerName={taxDialog.workerName}
      />

      <Dialog open={createOpen} onClose={() => setCreateOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>New payout batch</DialogTitle>
        <DialogContent>
          {renderBatchFormFields({ showCategoryPicker: true, showSupplemental: true })}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCreateOpen(false)}>Cancel</Button>
          <Button variant="contained" onClick={createBatch}>
            Create
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={editOpen} onClose={() => setEditOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Edit batch</DialogTitle>
        <DialogContent>{renderBatchFormFields({ lockCategory: true })}</DialogContent>
        <DialogActions>
          <Button onClick={() => setEditOpen(false)}>Cancel</Button>
          <Button variant="contained" onClick={saveBatchEdit}>
            Save
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={deleteOpen} onClose={() => setDeleteOpen(false)}>
        <DialogTitle>
          {detail?.payout_details_finalized_at &&
          ["approved_for_payment", "paid", "closed"].includes(detail?.status)
            ? "Unfinalize & delete batch?"
            : "Delete batch?"}
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            Permanently delete <strong>{detail?.batch_name}</strong>? This cannot be undone.
            {detail?.payout_details_finalized_at &&
            ["approved_for_payment", "paid", "closed"].includes(detail?.status)
              ? " The batch will be unlocked and deleted in one step."
              : ""}
            {canRevertToDraft && !canDeleteBatch
              ? " Revert to draft first if this batch is awaiting accountant review."
              : ""}
          </Typography>
          {detail?.status === "paid" || detail?.status === "closed" ? (
            <Typography variant="body2" color="error.main" sx={{ mt: 1 }}>
              This batch is marked paid — confirm money was not issued, or that payment records are
              handled outside this batch.
            </Typography>
          ) : null}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteOpen(false)}>Cancel</Button>
          <Button color="error" variant="contained" onClick={() => confirmDeleteBatch(selectedId)}>
            {detail?.payout_details_finalized_at &&
            ["approved_for_payment", "paid", "closed"].includes(detail?.status)
              ? "Unfinalize & delete"
              : "Delete"}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={!!lineEdit} onClose={() => setLineEdit(null)} maxWidth="sm" fullWidth>
        <DialogTitle>Edit line</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <Typography variant="body2">{lineEdit?.worker_name_snapshot}</Typography>
            <TextField
              size="small"
              type="number"
              label="Regular hours"
              value={lineEdit?.approved_hours ?? ""}
              onChange={(e) => setLineEdit({ ...lineEdit, approved_hours: e.target.value })}
            />
            <TextField
              size="small"
              type="number"
              label="OT hours"
              value={lineEdit?.ot_hours ?? ""}
              onChange={(e) => setLineEdit({ ...lineEdit, ot_hours: e.target.value })}
            />
            {isW2 ? (
              <>
                <TextField
                  size="small"
                  type="number"
                  label="Sick hours used"
                  value={lineEdit?.sick_hours_used ?? ""}
                  onChange={(e) => setLineEdit({ ...lineEdit, sick_hours_used: e.target.value })}
                />
                <TextField
                  size="small"
                  label="Sick override note (if over balance)"
                  value={lineEdit?.sick_override_note ?? ""}
                  onChange={(e) => setLineEdit({ ...lineEdit, sick_override_note: e.target.value })}
                />
              </>
            ) : null}
            {isGrossOnly ? (
              <>
                <TextField
                  size="small"
                  type="number"
                  label="Health credit $"
                  value={lineEdit?.health_credit_amount ?? ""}
                  onChange={(e) => setLineEdit({ ...lineEdit, health_credit_amount: e.target.value })}
                />
                <TextField
                  size="small"
                  label="Health credit note"
                  value={lineEdit?.health_credit_note ?? ""}
                  onChange={(e) => setLineEdit({ ...lineEdit, health_credit_note: e.target.value })}
                />
              </>
            ) : null}
            <TextField
              size="small"
              type="number"
              label="Rate"
              value={lineEdit?.rate ?? ""}
              onChange={(e) => setLineEdit({ ...lineEdit, rate: e.target.value })}
            />
            <TextField
              size="small"
              type="number"
              label="Adjustments"
              value={lineEdit?.adjustments ?? ""}
              onChange={(e) => setLineEdit({ ...lineEdit, adjustments: e.target.value })}
            />
            <TextField
              size="small"
              type="number"
              label="Other Earnings ($)"
              value={lineEdit?.other_earnings_amount ?? ""}
              onChange={(e) => setLineEdit({ ...lineEdit, other_earnings_amount: e.target.value })}
              inputProps={{ min: 0, step: "0.01" }}
            />
            <TextField
              size="small"
              label="Internal description (optional)"
              value={lineEdit?.other_earnings_description ?? ""}
              onChange={(e) =>
                setLineEdit({ ...lineEdit, other_earnings_description: e.target.value })
              }
            />
            <FormControlLabel
              sx={{ alignItems: "flex-start" }}
              control={
                <Checkbox
                  size="small"
                  checked={Boolean(lineEdit?.other_earnings_discretionary_confirmed)}
                  onChange={(e) =>
                    setLineEdit({
                      ...lineEdit,
                      other_earnings_discretionary_confirmed: e.target.checked,
                    })
                  }
                />
              }
              label={DISCRETIONARY_CONFIRMATION_LABEL}
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setLineEdit(null)}>Cancel</Button>
          <Button variant="contained" onClick={saveLineEdit}>
            Save
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
