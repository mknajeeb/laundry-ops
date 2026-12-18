import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  CircularProgress,
  Tab,
  Tabs,
  Typography,
} from "@mui/material";
import { useAuth } from "../context/AuthContext";
import { useI18n } from "../i18n/I18nContext";
import { getPayoutBatchDetails, getPayoutBatches, patchPayoutBatch, reversePayrollPayment } from "../api";
import AccountantPayrollPanel from "../components/AccountantPayrollPanel";
import AccountantW2DocumentsPanel from "../components/AccountantW2DocumentsPanel";
import PayrollWorkerDocumentsPanel from "../components/PayrollWorkerDocumentsPanel";
import AccountantEmployeePaystubsPanel from "../components/AccountantEmployeePaystubsPanel";
import ContractorManagementPanel from "../components/ContractorManagementPanel";
import W2EmployeeFormsPanel from "../components/W2EmployeeFormsPanel";
import PayoutBatchesPanel from "../components/PayoutBatchesPanel";
import PayoutDetailsPanel from "../components/PayoutDetailsPanel";
import PayrollDashboard from "../components/PayrollDashboard";
import PayrollPaymentReview from "../components/PayrollPaymentReview";
import PayrollPaymentReversal from "../components/PayrollPaymentReversal";
import PayrollWorkerPaymentsPanel from "../components/PayrollWorkerPaymentsPanel";
import PayrollVendorsPanel from "../components/PayrollVendorsPanel";
import PayrollTaxSettingsPanel from "../components/PayrollTaxSettingsPanel";
import PayrollTimeRecordsPanel from "../components/PayrollTimeRecordsPanel";
import CategoryRoleMaintenancePage from "../pages/CategoryRoleMaintenancePage";
import CategoryRoleTrackingSettingsPanel from "../components/CategoryRoleTrackingSettingsPanel";
import ShiftTaskHistoryPanel from "../components/ShiftTaskHistoryPanel";
import PayrollSchedulingPanel from "../components/PayrollSchedulingPanel";
import PayrollPeriodSearchBar from "../components/PayrollPeriodSearchBar";
import PayrollReportPanel from "../components/PayrollReportPanel";
import LaborCostAnalysisPanel from "../components/LaborCostAnalysisPanel";
import { defaultPayPeriodRange } from "../payroll/payPeriodDefaults";
import { reviewPayrollLines } from "../payroll/payrollPaymentReview";

export default function PayrollManagementPage() {
  const { hasPerm, loading: authLoading, user } = useAuth();
  const { t } = useI18n();
  const rolesUpper = useMemo(() => {
    const roles = user?.roles;
    if (Array.isArray(roles) && roles.length) {
      return roles.map((r) => String(r).toUpperCase());
    }
    if (user?.role_code) return [String(user.role_code).toUpperCase()];
    return [];
  }, [user?.roles, user?.role_code]);
  const isAdmin = rolesUpper.includes("ADMIN");
  const isPayrollAdmin = rolesUpper.includes("PAYROLL_ADMIN");
  const isSuperAdmin = rolesUpper.includes("SUPER_ADMIN");
  const isAccountantRole = rolesUpper.includes("ACCOUNTANT");
  const isPayrollAnalyticsRole = rolesUpper.includes("PAYROLL_ANALYTICS");
  const canTime = hasPerm("ta.monitor") || hasPerm("ta.settings") || isAdmin;
  const canPayout = hasPerm("ta.settings") || hasPerm("users.edit") || isAdmin || isPayrollAdmin;
  const canContractors = hasPerm("users.edit") || hasPerm("ta.settings") || isAdmin;
  const canAccountant = hasPerm("users.view") || hasPerm("ta.settings") || isAdmin;
  // Dashboard/Reports require analytics (or payroll admin) — not bare users.view.
  // External ACCOUNTANT is intentionally excluded from these tabs.
  const canAnalytics =
    hasPerm("payroll.analytics.view") ||
    hasPerm("ta.settings") ||
    isAdmin ||
    isPayrollAdmin ||
    isSuperAdmin ||
    isPayrollAnalyticsRole;
  const canPayoutDetails = canPayout || (isAccountantRole && canAccountant);
  const canRecordPayment =
    hasPerm("ta.settings") || isAdmin || isSuperAdmin || rolesUpper.includes("PLATFORM_ADMIN");

  const readOnlyAccountant =
    isAccountantRole && !canPayout && !canTime && !isAdmin && !isPayrollAdmin && !isSuperAdmin;
  const dashboardOnly =
    isPayrollAnalyticsRole &&
    !canPayout &&
    !canTime &&
    !canAccountant &&
    !isAdmin &&
    !isPayrollAdmin &&
    !isSuperAdmin;

  const analyticsTabs = useMemo(
    () => [
      { key: "reports", label: "Dashboard" },
      { key: "reports_detail", label: "Reports" },
      { key: "labor_cost", label: "Labor Cost Analysis" },
    ],
    [],
  );

  const accountantTabs = useMemo(
    () => [
      { key: "accountant_employee", label: "Employee Detail" },
      { key: "accountant_payroll", label: "By Batch" },
      { key: "accountant_documents", label: "Documents" },
    ],
    [],
  );

  const sections = useMemo(() => {
    const out = [];
    if (dashboardOnly) {
      return [
        ...analyticsTabs,
        { key: "accountant_employee", label: "Employee Detail" },
        { key: "batches", label: "By Batch" },
      ];
    }
    if (readOnlyAccountant) return [...accountantTabs];
    if (canAnalytics || canPayout) {
      out.push(...analyticsTabs);
    }
    if (canTime) out.push({ key: "time", label: "Time Records" });
    if (canTime && hasPerm("ta.settings")) {
      out.push({ key: "category_roles", label: "Categories & Roles" });
    }
    if (canTime) out.push({ key: "shift_task_history", label: "Shift Task History" });
    if (canPayout) out.push({ key: "batches", label: "By Batch" });
    if (canPayout || (isAccountantRole && canAccountant)) {
      out.push(...accountantTabs);
    }
    if (canPayoutDetails) {
      out.push({ key: "payout_details", label: canPayout ? "Finalize Payroll" : "Payment & Details" });
    }
    if (canTime) out.push({ key: "schedule", label: "Scheduling" });
    if (canContractors) out.push({ key: "contractors", label: t("payroll.tabContractors") });
    if (canContractors) out.push({ key: "w2forms", label: t("payroll.tabW2Forms") });
    if (canPayout) out.push({ key: "vendors", label: "Vendors" });
    if (canPayout) out.push({ key: "payments", label: "Worker Payments" });
    if (canPayout) out.push({ key: "taxsettings", label: "Tax Settings" });
    return out;
  }, [
    accountantTabs,
    analyticsTabs,
    canTime,
    canPayout,
    canContractors,
    canPayoutDetails,
    canAnalytics,
    readOnlyAccountant,
    dashboardOnly,
    isAccountantRole,
    canAccountant,
    hasPerm,
    t,
  ]);

  const [tab, setTab] = useState(0);
  const [roleTrackingEnabled, setRoleTrackingEnabled] = useState(undefined);
  const [detailsBatchId, setDetailsBatchId] = useState(null);
  const [primaryLoading, setPrimaryLoading] = useState(false);
  const [dashboardError, setDashboardError] = useState("");
  const [paymentNotice, setPaymentNotice] = useState("");
  const [paymentOpening, setPaymentOpening] = useState(false);
  const [paymentReview, setPaymentReview] = useState(null);
  const [paymentReversal, setPaymentReversal] = useState(null);
  const [recordedPaymentBatch, setRecordedPaymentBatch] = useState(null);
  const paymentOpeningRef = useRef(false);

  const [payPeriod, setPayPeriod] = useState(() => {
    const r = defaultPayPeriodRange(0);
    return {
      mode: "pay_period",
      start: r.start,
      end: r.end,
      category: "all",
    };
  });

  const [payoutBatchesForSearch, setPayoutBatchesForSearch] = useState([]);

  const refreshBatches = useCallback(() => {
    if (!canTime && !canPayout) return;
    getPayoutBatches()
      .then((res) => setPayoutBatchesForSearch(res.data?.items || []))
      .catch(() => setPayoutBatchesForSearch([]));
  }, [canTime, canPayout]);

  useEffect(() => {
    refreshBatches();
    window.addEventListener("focus", refreshBatches);
    return () => window.removeEventListener("focus", refreshBatches);
  }, [refreshBatches]);

  const openPaymentReview = useCallback(async (batch, lineId = null) => {
    if (!canRecordPayment || !batch?.id || paymentOpeningRef.current) return;
    paymentOpeningRef.current = true;
    setPaymentOpening(true);
    setDashboardError("");
    setPaymentNotice("");
    try {
      const { data } = await getPayoutBatchDetails(batch.id);
      if (!reviewPayrollLines(data, lineId).length) {
        setRecordedPaymentBatch(data);
        setDashboardError("No outstanding payments are eligible to record for this selection.");
        refreshBatches();
        return;
      }
      setPaymentReview({ batch: data, lineId });
    } catch (e) {
      setDashboardError(e.response?.data?.error || e.message || "Could not load payment review.");
    } finally {
      paymentOpeningRef.current = false;
      setPaymentOpening(false);
    }
  }, [canRecordPayment, refreshBatches]);

  const confirmPaymentReview = async (payload) => {
    const { batch } = paymentReview;
    const { data } = await patchPayoutBatch(batch.id, payload);
    setRecordedPaymentBatch(data);
    setPaymentReview(null);
    setPaymentNotice(payload.payments.length === 1 ? "Payment recorded." : "Payments recorded.");
    refreshBatches();
  };

  const openPaymentReversal = (batch, line, event) => {
    if (batch.payment_reversal_allowed !== true) return;
    setDashboardError("");
    setPaymentNotice("");
    setPaymentReversal({ batch, line, event });
  };

  const confirmPaymentReversal = async (payload) => {
    const { batch } = paymentReversal;
    await reversePayrollPayment(batch.id, payload);
    setPaymentNotice("Payment reversal recorded. No money was moved.");
    refreshBatches();
    try {
      const { data } = await getPayoutBatchDetails(batch.id);
      setRecordedPaymentBatch(data);
    } catch {
      setRecordedPaymentBatch({ ...batch, payment_reversal_allowed: false, available_actions: [] });
      setDashboardError("The reversal was recorded, but the updated batch could not be loaded. Reopen the batch to see the new balance.");
    }
    setPaymentReversal(null);
  };

  useEffect(() => {
    if (tab >= sections.length) setTab(Math.max(0, sections.length - 1));
  }, [sections.length, tab]);

  const tabIndexForKey = useCallback(
    (key) => sections.findIndex((s) => s.key === key),
    [sections],
  );

  const goToTab = useCallback(
    (key, batchId = null) => {
      if (batchId) setDetailsBatchId(batchId);
      const idx = tabIndexForKey(key);
      if (idx >= 0) setTab(idx);
    },
    [tabIndexForKey],
  );

  const handleDashboardPrimaryAction = useCallback(
    async (action, batch) => {
      setDashboardError("");
      if (action === "enter_details") {
        setDetailsBatchId(batch?.id);
        goToTab("payout_details");
        return;
      }
      if (action === "view_documents") {
        if (batch?.id) {
          setDetailsBatchId(batch.id);
        }
        goToTab("accountant_documents");
        return;
      }
      if (action === "await_accountant") return;
      if (action === "approve_hours" || action === "send_to_accountant") {
        if (!batch?.id) return;
        setPrimaryLoading(true);
        try {
          await patchPayoutBatch(batch.id, { action });
          refreshBatches();
          const skipsAccountant =
            batch.payroll_display?.skips_accountant_review === true ||
            batch.payroll_display?.send_to_accountant === false;
          if (action === "approve_hours" && skipsAccountant) {
            setDetailsBatchId(batch.id);
            goToTab("payout_details", batch.id);
          } else if (action === "send_to_accountant") {
            setDetailsBatchId(batch.id);
            goToTab("payout_details", batch.id);
          } else {
            goToTab("batches");
          }
        } catch (e) {
          setDashboardError(e.response?.data?.error || e.message || "Action failed");
        } finally {
          setPrimaryLoading(false);
        }
      }
    },
    [goToTab, refreshBatches],
  );

  if (authLoading) {
    return (
      <Box sx={{ display: "grid", placeItems: "center", minHeight: "40vh" }}>
        <CircularProgress size={28} />
      </Box>
    );
  }

  if (!sections.length) {
    return (
      <Box sx={{ p: 2 }}>
        <Alert severity="info">{t("payroll.needMgmtAccess")}</Alert>
      </Box>
    );
  }

  const active = sections[tab] || sections[0];

  return (
    <Box sx={{ p: { xs: 1, md: 1.5 }, width: "100%", maxWidth: "100%", boxSizing: "border-box" }}>
      <Typography sx={{ fontSize: 24, fontWeight: 700, mb: 1 }}>
        {readOnlyAccountant ? "Payroll" : t("payroll.mgmtTitle")}
      </Typography>

      {dashboardError ? (
        <Alert severity="error" sx={{ mb: 1 }} onClose={() => setDashboardError("")}>
          {dashboardError}
        </Alert>
      ) : null}
      {paymentNotice ? (
        <Alert severity="success" sx={{ mb: 1 }} onClose={() => setPaymentNotice("")}>
          {paymentNotice}
        </Alert>
      ) : null}

      {!readOnlyAccountant && canPayout ? (
        <PayrollDashboard
          payPeriodStart={payPeriod.start}
          payPeriodEnd={payPeriod.end}
          batches={payoutBatchesForSearch}
          onPrimaryAction={handleDashboardPrimaryAction}
          onMarkAllPaid={canRecordPayment ? openPaymentReview : undefined}
          onOpenBatches={() => goToTab("batches")}
          primaryLoading={primaryLoading}
          paymentLoading={paymentOpening}
        />
      ) : null}

      {sections.length > 1 ? (
        <Tabs
          className="no-print"
          value={tab}
          onChange={(_, v) => setTab(v)}
          variant="scrollable"
          scrollButtons="auto"
          sx={{ borderBottom: 1, borderColor: "divider", mb: 0, minHeight: 40 }}
        >
          {sections.map((s) => (
            <Tab key={s.key} label={s.label} sx={{ minHeight: 40, py: 0.5 }} />
          ))}
        </Tabs>
      ) : null}

      {active?.key === "time" || active?.key === "batches" ? (
        <Box sx={{ pt: 1 }}>
          <PayrollPeriodSearchBar
            value={payPeriod}
            onChange={setPayPeriod}
            batches={payoutBatchesForSearch}
          />
        </Box>
      ) : null}

      <Box sx={{ pt: 1 }} role="tabpanel">
        {active?.key === "time" ? (
          <PayrollTimeRecordsPanel
            payPeriodStart={payPeriod.start}
            payPeriodEnd={payPeriod.end}
            linkedCategory={payPeriod.category}
            onPayPeriodChange={setPayPeriod}
          />
        ) : null}
        {active?.key === "category_roles" ? (
          <>
            <CategoryRoleTrackingSettingsPanel
              onChanged={(data) =>
                setRoleTrackingEnabled(!!data?.category_role_tracking_enabled)
              }
            />
            <CategoryRoleMaintenancePage trackingEnabled={roleTrackingEnabled} />
          </>
        ) : null}
        {active?.key === "shift_task_history" ? <ShiftTaskHistoryPanel /> : null}
        {active?.key === "schedule" ? <PayrollSchedulingPanel /> : null}
        {active?.key === "batches" ? (
          dashboardOnly ? (
            <Alert severity="warning">
              {t("payroll.employeeDetailsDenied")}
            </Alert>
          ) : (
            <PayoutBatchesPanel
              payPeriodStart={payPeriod.start}
              payPeriodEnd={payPeriod.end}
              onPayPeriodChange={setPayPeriod}
              onNavigateTab={goToTab}
              onBatchesChange={refreshBatches}
              onReviewPayment={canRecordPayment ? openPaymentReview : undefined}
              onReversePayment={openPaymentReversal}
              paymentLoading={paymentOpening}
              recordedPaymentBatch={recordedPaymentBatch}
            />
          )
        ) : null}
        {active?.key === "payout_details" ? (
          <PayoutDetailsPanel
            initialBatchId={detailsBatchId}
            onReviewPayment={canRecordPayment ? openPaymentReview : undefined}
            onReversePayment={openPaymentReversal}
            paymentLoading={paymentOpening}
            recordedPaymentBatch={recordedPaymentBatch}
            onBatchesChange={refreshBatches}
          />
        ) : null}
        {active?.key === "accountant_payroll" ? (
          <AccountantPayrollPanel
            canProcess={isAccountantRole && hasPerm("users.view")}
            onBatchesChange={refreshBatches}
          />
        ) : null}
        {active?.key === "reports" ? <PayrollReportPanel viewMode="dashboard" /> : null}
        {active?.key === "labor_cost" ? <LaborCostAnalysisPanel /> : null}
        {active?.key === "reports_detail" ? (
          dashboardOnly ? (
            <Alert severity="warning">
              {t("payroll.employeeDetailsDenied")}
            </Alert>
          ) : (
            <PayrollReportPanel viewMode="report" />
          )
        ) : null}
        {active?.key === "accountant_documents" ? (
          readOnlyAccountant ? (
            <AccountantW2DocumentsPanel />
          ) : (
            <PayrollWorkerDocumentsPanel />
          )
        ) : null}
        {active?.key === "accountant_employee" ? (
          dashboardOnly ? (
            <Alert severity="warning">
              {t("payroll.employeeDetailsDenied")}
            </Alert>
          ) : (
            <AccountantEmployeePaystubsPanel w2Only={readOnlyAccountant} />
          )
        ) : null}
        {active?.key === "contractors" ? <ContractorManagementPanel /> : null}
        {active?.key === "w2forms" ? <W2EmployeeFormsPanel /> : null}
        {active?.key === "vendors" ? <PayrollVendorsPanel /> : null}
        {active?.key === "payments" ? <PayrollWorkerPaymentsPanel /> : null}
        {active?.key === "taxsettings" ? <PayrollTaxSettingsPanel /> : null}
      </Box>
      {paymentReview ? (
        <PayrollPaymentReview
          batch={paymentReview.batch}
          lineId={paymentReview.lineId}
          onClose={() => setPaymentReview(null)}
          onConfirm={confirmPaymentReview}
        />
      ) : null}
      {paymentReversal ? (
        <PayrollPaymentReversal
          line={paymentReversal.line}
          event={paymentReversal.event}
          onClose={() => setPaymentReversal(null)}
          onConfirm={confirmPaymentReversal}
        />
      ) : null}
    </Box>
  );
}
