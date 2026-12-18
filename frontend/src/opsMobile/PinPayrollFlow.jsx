import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  IconButton,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ChevronLeftIcon from "@mui/icons-material/ChevronLeft";
import ChevronRightIcon from "@mui/icons-material/ChevronRight";
import { getPinPayrollBatch, getPinPayrollBatches, postPinPayrollPayments } from "../api";
import PayrollPaymentReview from "../components/PayrollPaymentReview";
import { useI18n } from "../i18n/I18nContext";
import { canReviewAllPayrollPayments, reviewPayrollLines } from "../payroll/payrollPaymentReview";
import { businessTodayYmd } from "../utils/businessTime";
import MobilePinHeader from "./MobilePinHeader";
import OpsMobileShell from "./OpsMobileShell";
import {
  formatMoney,
  mobilePayrollBatch,
  mobilePayrollReviewBatch,
  payrollAccess,
  payrollListParams,
  payrollPeriodControls,
  payrollSummary,
  samePayrollRange,
  validPayrollRange,
  workerPaymentRows,
} from "./pinPayrollModel";
import { OPS_MOBILE } from "./tokens";

const EMPTY_REQUEST = {};
const CARD = { p: 1.25, borderRadius: 2, border: `1px solid ${OPS_MOBILE.border}`, bgcolor: OPS_MOBILE.surface };
const FIGURES = { display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 1 };

function usePayrollRequest(key, load) {
  const [result, setResult] = useState(EMPTY_REQUEST);
  useEffect(() => {
    if (key == null) return undefined;
    const controller = new AbortController();
    load({ signal: controller.signal }).then(
      ({ data }) => {
        if (!controller.signal.aborted) setResult({ key, data });
      },
      (error) => {
        if (!controller.signal.aborted) setResult({ key, error });
      },
    );
    return () => controller.abort();
  }, [key, load]);
  return key != null && result.key === key ? result : EMPTY_REQUEST;
}

function Figure({ label, value }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary" display="block">{label}</Typography>
      <Typography fontWeight={800}>{value ?? "—"}</Typography>
    </Box>
  );
}

function PaymentFigures({ payment, basis, t }) {
  if (payment.recorded == null) {
    return <Figure label={t("pinMgmt.actualPaid")} value={formatMoney(payment.paid)} />;
  }
  return (
    <>
      <Figure label={t(basis === "paid" ? "pinMgmt.recordedInRange" : "pinMgmt.totalRecorded")} value={formatMoney(payment.recorded)} />
      <Figure label={t("pinMgmt.effectivePaid")} value={formatMoney(payment.effective)} />
      <Figure label={t("pinMgmt.futureRecorded")} value={formatMoney(payment.future)} />
    </>
  );
}

function PayrollFigures({ summary, basis, t, showBatchCount = false }) {
  return (
    <Box sx={FIGURES}>
      {showBatchCount && <Figure label={t("pinMgmt.approvedBatches")} value={summary.batches} />}
      <Figure label={t("pinMgmt.uniqueWorkers")} value={summary.uniqueWorkers} />
      {summary.entries != null && <Figure label={t("pinMgmt.payrollEntries")} value={summary.entries} />}
      {basis === "paid" ? (
        <Figure label={t("pinMgmt.paymentEvents")} value={summary.paymentEvents} />
      ) : (
        <>
          <Figure label={t("pinMgmt.approvedHours")} value={summary.hours} />
          <Figure label={t("pinMgmt.grossWages")} value={formatMoney(summary.gross)} />
          <Figure label={t("pinMgmt.netPayroll")} value={formatMoney(summary.net)} />
          <Figure label={t(summary.recorded == null ? "pinMgmt.remaining" : "pinMgmt.remainingToRecord")} value={formatMoney(summary.outstanding)} />
          {Boolean(summary.adjustments) && <Figure label={t("pinMgmt.adjustments")} value={formatMoney(summary.adjustments)} />}
          {Boolean(summary.overpayment) && <Figure label={t("pinMgmt.overpayment")} value={formatMoney(summary.overpayment)} />}
        </>
      )}
      <PaymentFigures payment={summary} basis={basis} t={t} />
    </Box>
  );
}

function BatchCard({ row, basis, t, onOpen, expanded = false }) {
  return (
    <Stack
      component={onOpen ? "button" : "section"}
      type={onOpen ? "button" : undefined}
      onClick={onOpen}
      spacing={expanded ? 1 : 0.4}
      sx={{ ...CARD, textAlign: "left", width: "100%", color: "text.primary", cursor: onOpen ? "pointer" : undefined }}
    >
      <Typography fontWeight={800}>{row.name}</Typography>
      <Typography variant="body2" color="text.secondary">
        {[row.category, row.statusLabel].filter(Boolean).join(" · ")}
      </Typography>
      <Typography variant="caption" color="text.secondary">
        {t("pinMgmt.payPeriod")}: {row.payPeriodStart} – {row.payPeriodEnd} ET
      </Typography>
      {expanded ? (
        <PayrollFigures summary={row.summary} basis={basis} t={t} />
      ) : (
        <Typography variant="body2">
          {t(row.summary.recorded == null ? "pinMgmt.actualPaid" : basis === "paid" ? "pinMgmt.recordedInRange" : "pinMgmt.totalRecorded")}:{" "}
          {formatMoney(row.summary.recorded ?? row.summary.paid)}
          {basis === "period" && ` · ${t(row.summary.recorded == null ? "pinMgmt.remaining" : "pinMgmt.remainingToRecord")}: ${formatMoney(row.summary.outstanding)}`}
          {Number(row.summary.future) > 0 && ` · ${t("pinMgmt.paymentStatus.future_dated_payment_recorded")}`}
        </Typography>
      )}
    </Stack>
  );
}

function WorkerCard({ worker, basis, t, onReview }) {
  return (
    <Stack spacing={0.75} sx={CARD}>
      <Typography fontWeight={800}>{worker.name || `#${worker.id}`}</Typography>
      {basis === "period" && (
        <>
          <Typography variant="body2">{t(`pinMgmt.paymentStatus.${worker.status}`)}</Typography>
          <Box sx={FIGURES}>
            {worker.approvedHours != null && <Figure label={t("pinMgmt.approvedHours")} value={worker.approvedHours} />}
            {worker.gross != null && <Figure label={t("pinMgmt.grossWages")} value={formatMoney(worker.gross)} />}
            {worker.deductions != null && <Figure label={t("pinMgmt.deductions")} value={formatMoney(worker.deductions)} />}
            <Figure label={t("pinMgmt.netPayroll")} value={formatMoney(worker.net)} />
            <PaymentFigures payment={worker} basis={basis} t={t} />
            <Figure label={t(worker.recorded == null ? "pinMgmt.remaining" : "pinMgmt.remainingToRecord")} value={formatMoney(worker.outstanding)} />
            {Boolean(worker.overpayment) && <Figure label={t("pinMgmt.overpayment")} value={formatMoney(worker.overpayment)} />}
          </Box>
        </>
      )}
      {worker.events.map((event, index) => (
        <Typography variant="body2" key={`${event.date}-${index}`}>
          {[
            event.date ? `${event.date} ET` : t("pinMgmt.undatedPayment"),
            event.method, formatMoney(event.amount),
            event.future ? t("pinMgmt.futureRecorded") : null,
            event.checkNumber ? `${t("pinMgmt.checkNumber")}: ${event.checkNumber}` : null,
            event.reference ? `${t("pinMgmt.paymentReference")}: ${event.reference}` : null,
            event.reversal ? t("pinMgmt.paymentReversal") : null,
            event.reversed ? t("pinMgmt.paymentReversed") : null,
          ]
            .filter(Boolean).join(" · ")}
        </Typography>
      ))}
      {onReview && (
        <Button size="small" sx={{ alignSelf: "start", minHeight: 44 }} onClick={onReview}>
          {t("pinMgmt.recordPayment")}
        </Button>
      )}
    </Stack>
  );
}

function RequestStatus({ request, retry, t }) {
  if (request.error) {
    const { response } = request.error;
    const forbidden = response?.status === 403;
    const message = (response?.data?.code === "clock_in_required" && response.data.error)
      || (forbidden ? t("pinMgmt.payrollForbidden") : response?.data?.error || t("pinMgmt.loadFailed"));
    return <Alert severity={forbidden ? "info" : "error"} action={<Button onClick={retry}>{t("pinMgmt.retry")}</Button>}>{message}</Alert>;
  }
  if (!request.data) {
    return (
      <Stack alignItems="center" sx={{ py: 3 }} role="status">
        <CircularProgress size={28} />
        <Typography variant="body2" sx={{ mt: 1 }}>{t("pinMgmt.loading")}</Typography>
      </Stack>
    );
  }
  return null;
}

export default function PinPayrollFlow({ onBack, onLock, preview = null }) {
  const { t } = useI18n();
  const today = preview?.today || businessTodayYmd();
  const [basis, setBasis] = useState("period");
  const [period, setPeriod] = useState(null);
  const [knownPeriods, setKnownPeriods] = useState([]);
  const [customRange, setCustomRange] = useState(null);
  const [draft, setDraft] = useState(null);
  const [selected, setSelected] = useState(null);
  const [review, setReview] = useState(null);
  const [notice, setNotice] = useState(null);
  const [listRevision, setListRevision] = useState(0);
  const [detailRevision, setDetailRevision] = useState(0);

  const controls = payrollPeriodControls(knownPeriods, today, period);
  const { start, end } = customRange || controls.range;
  const range = { start, end };
  const readList = useMemo(() => (options) => (preview?.list || getPinPayrollBatches)(
    payrollListParams(basis, { start, end }), options,
  ), [basis, end, preview, start]);
  const list = usePayrollRequest(`${basis}/${start}/${end}/${listRevision}`, readList);
  const listAccess = payrollAccess(list.data);
  const selectedId = selected?.id;
  const readDetail = useMemo(() => (options) => (preview?.detail || getPinPayrollBatch)(selectedId, options), [preview, selectedId]);
  const detail = usePayrollRequest(
    selectedId != null && (!list.data || listAccess.details) && !list.error ? `${selectedId}/${detailRevision}` : null,
    readDetail,
  );

  useEffect(() => {
    if (basis === "period" && Array.isArray(list.data?.periods)) setKnownPeriods(list.data.periods);
  }, [basis, list.data]);

  useEffect(() => {
    if (preview || review) return;
    const refreshVisiblePayroll = () => {
      if (document.visibilityState !== "visible") return;
      setListRevision((revision) => revision + 1);
      if (selectedId != null) setDetailRevision((revision) => revision + 1);
    };
    window.addEventListener("focus", refreshVisiblePayroll);
    return () => window.removeEventListener("focus", refreshVisiblePayroll);
  }, [preview, review, selectedId]);

  const detailAccess = payrollAccess(detail.data);
  const showWorkers = listAccess.details && detailAccess.details;
  const workers = showWorkers ? workerPaymentRows(detail.data, basis, range) : [];
  const reviewBatch = basis === "period" ? mobilePayrollReviewBatch(detail.data, listAccess.payments) : null;
  const listedBatch = selected && list.data?.items?.find((item) => item.id === selectedId);
  const selectedRow = basis === "period" && showWorkers ? mobilePayrollBatch(detail.data)
    : listedBatch ? mobilePayrollBatch(listedBatch) : selected;
  const refreshList = () => setListRevision((revision) => revision + 1);
  const refreshDetail = () => setDetailRevision((revision) => revision + 1);

  const changeBasis = (value) => {
    if (basis === value) return;
    setBasis(value);
    setNotice(null);
    refreshList();
  };
  const choosePeriod = (value) => {
    if (!samePayrollRange(range, value || controls.current)) refreshList();
    setPeriod(value);
    setCustomRange(null);
    setDraft(null);
    setNotice(null);
  };
  const openBatch = (row) => {
    setNotice(null);
    setSelected(row);
    refreshDetail();
  };
  const closeBatch = () => {
    setSelected(null);
    setReview(null);
  };
  const confirmPayment = async ({ action, payments, request_id }) => {
    try {
      const { data } = await (preview?.record || postPinPayrollPayments)(selectedId, {
        payments, request_id, mode: action === "mark_paid" ? "bulk" : "individual",
      });
      if (data?.ok !== true) throw new Error(t("pinMgmt.paymentFailed"));
    } catch (error) {
      const { response } = error;
      if (response?.status === 409) refreshDetail();
      if (response?.status === 403) {
        setReview(null);
        setNotice({ severity: "error", message: response.data?.error || t("pinMgmt.paymentFailed") });
        refreshDetail();
        refreshList();
        return;
      }
      throw error;
    }
    setReview(null);
    setNotice({ severity: "success", message: t("pinMgmt.paymentRecorded") });
    refreshDetail();
    refreshList();
  };

  return (
    <OpsMobileShell>
      <MobilePinHeader
        title={selected ? t("pinMgmt.batchDetail") : t("pinMgmt.payroll")}
        backLabel={selected ? t("pinMgmt.payroll") : "PIN"}
        onBack={selected ? closeBatch : onBack}
        onLock={onLock}
      />
      <Box sx={{ flex: 1, minHeight: 0, overflow: "auto", pb: 2 }}>
        <Stack spacing={1.25} sx={{ pt: 1 }}>
          {notice && <Alert severity={notice.severity}>{notice.message}</Alert>}
          {selected ? (
            <>
              {(list.data && (basis === "period" || listedBatch)) &&
                <BatchCard row={selectedRow} basis={basis} t={t} expanded />}
              <RequestStatus request={list} retry={refreshList} t={t} />
              {listAccess.details && <RequestStatus request={detail} retry={refreshDetail} t={t} />}
              {list.data && !listAccess.details && <Alert severity="info">{t("pinMgmt.summaryOnly")}</Alert>}
              {showWorkers && (
                <>
                  <Typography fontWeight={800}>{basis === "paid" ? t("pinMgmt.eventsInRange") : t("pinMgmt.workerPayments")}</Typography>
                  {basis === "paid" && <Typography variant="body2">{start} – {end} ET</Typography>}
                  {canReviewAllPayrollPayments(reviewBatch) && (
                    <Button variant="contained" sx={{ minHeight: 44 }} onClick={() => setReview({ batch: reviewBatch })}>
                      {t("pinMgmt.recordAllPayments")}
                    </Button>
                  )}
                  {workers.length ? workers.map((worker) => (
                    <WorkerCard
                      key={worker.id}
                      worker={worker}
                      basis={basis}
                      t={t}
                      onReview={reviewPayrollLines(reviewBatch, worker.id).length
                        ? () => setReview({ batch: reviewBatch, lineId: worker.id }) : undefined}
                    />
                  )) : <Alert severity="info">{t(basis === "paid" ? "pinMgmt.noPaymentsInRange" : "pinMgmt.noPayrollEntries")}</Alert>}
                </>
              )}
              {review && <PayrollPaymentReview {...review} onClose={() => setReview(null)} onConfirm={confirmPayment} />}
            </>
          ) : (
            <>
              <Stack direction="row" spacing={1}>
                {["period", "paid"].map((value) => (
                  <Button
                    key={value}
                    aria-pressed={basis === value}
                    variant={basis === value ? "contained" : "outlined"}
                    onClick={() => changeBasis(value)}
                    sx={{ minHeight: 44 }}
                  >
                    {t(value === "period" ? "pinMgmt.payPeriod" : "pinMgmt.actualPaidDate")}
                  </Button>
                ))}
              </Stack>
              <Typography variant="body2" color="text.secondary">
                {t(basis === "period" ? "pinMgmt.periodBasisHelp" : "pinMgmt.paidBasisHelp")}
              </Typography>
              <Stack direction="row" alignItems="center" justifyContent="space-between">
                <IconButton
                  aria-label={t("pinMgmt.previousPeriod")}
                  disabled={Boolean(customRange) || !controls.previous}
                  onClick={() => choosePeriod(controls.previous)}
                >
                  <ChevronLeftIcon />
                </IconButton>
                <Box sx={{ textAlign: "center" }}>
                  <Typography fontWeight={800}>{start} – {end}</Typography>
                  <Typography variant="caption" color="text.secondary">ET</Typography>
                </Box>
                <IconButton
                  aria-label={t("pinMgmt.nextPeriod")}
                  disabled={Boolean(customRange) || !controls.next}
                  onClick={() => choosePeriod(controls.next)}
                >
                  <ChevronRightIcon />
                </IconButton>
              </Stack>
              <Stack direction="row" spacing={1}>
                <Button
                  variant={!customRange && samePayrollRange(controls.current, controls.range) ? "contained" : "outlined"}
                  onClick={() => choosePeriod(null)}
                  sx={{ minHeight: 44 }}
                >
                  {t("pinMgmt.currentPeriod")}
                </Button>
                <Button
                  variant={draft || customRange ? "contained" : "outlined"}
                  aria-expanded={Boolean(draft)}
                  onClick={() => setDraft((value) => value ? null : range)}
                  sx={{ minHeight: 44 }}
                >
                  {t("pinMgmt.customRange")}
                </Button>
              </Stack>
              {draft && (
                <Stack component="form" spacing={1} onSubmit={(event) => {
                  event.preventDefault();
                  if (validPayrollRange(draft)) {
                    if (!samePayrollRange(range, draft)) refreshList();
                    setCustomRange(draft);
                    setDraft(null);
                    setNotice(null);
                  }
                }}>
                  <Stack direction="row" spacing={1}>
                    {["start", "end"].map((field) => (
                      <TextField
                        key={field}
                        fullWidth
                        required
                        size="small"
                        type="date"
                        label={`${t(field === "start" ? "pinMgmt.from" : "pinMgmt.to")} (ET)`}
                        value={draft[field]}
                        onChange={(event) => setDraft({ ...draft, [field]: event.target.value })}
                        slotProps={{ inputLabel: { shrink: true } }}
                        sx={{ minWidth: 0 }}
                      />
                    ))}
                  </Stack>
                  {!validPayrollRange(draft) && <Typography color="error" variant="caption">{t("pinMgmt.invalidDateRange")}</Typography>}
                  <Button type="submit" sx={{ alignSelf: "start", minHeight: 44 }} variant="contained" disabled={!validPayrollRange(draft)}>
                    {t("pinMgmt.applyRange")}
                  </Button>
                </Stack>
              )}
              <RequestStatus request={list} retry={refreshList} t={t} />
              {list.data && (
                <>
                  {!listAccess.details && <Alert severity="info">{t("pinMgmt.summaryOnly")}</Alert>}
                  {listAccess.details && !listAccess.payments && <Alert severity="info">{t("pinMgmt.readOnly")}</Alert>}
                  <PayrollFigures summary={payrollSummary(list.data.summary)} basis={basis} t={t} showBatchCount />
                  {list.data.items?.length ? list.data.items.map((item) => {
                    const row = mobilePayrollBatch(item);
                    return <BatchCard key={row.id} row={row} basis={basis} t={t} onOpen={listAccess.details ? () => openBatch(row) : undefined} />;
                  }) : <Alert severity="info">{t(basis === "paid" ? "pinMgmt.noPaymentsInRange" : "pinMgmt.noPayroll")}</Alert>}
                </>
              )}
            </>
          )}
        </Stack>
      </Box>
    </OpsMobileShell>
  );
}
