import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Drawer,
  LinearProgress,
  MenuItem,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import ManagementHubNav from "../components/management/ManagementHubNav";
import TenantLogo from "../components/TenantLogo";
import { useAuth } from "../context/AuthContext";
import {
  approveManagementTaskDashboard,
  createWeeklyScheduleResponsibility,
  excuseManagementParticipant,
  getManagementTaskAssignees,
  getManagementTaskCatalog,
  getManagementTaskDashboard,
  getSupervisorDay,
  getSupervisorAttributionDestinations,
  getSupervisorFoldingReference,
  getSupervisorOverview,
  getSupervisorQualityTypes,
  getSupervisorRoles,
  getSupervisorQualityWeek,
  getSupervisorQualityWeights,
  getSupervisorTrainingAssignments,
  getSupervisorTrainingTemplates,
  rejectManagementTaskDashboard,
  reverseSupervisorQualityAssignment,
  saveSupervisorQualityAssignment,
  saveSupervisorQualityType,
  saveSupervisorQualityWeights,
  saveSupervisorTarget,
  saveSupervisorTrainingAssignments,
  saveSupervisorTrainingTemplate,
  updateSupervisorTrainingProgress,
} from "../api";
import InvestigationBoard from "../supervisor/InvestigationBoard";
import SupervisorEmployeeDrawer from "../supervisor/SupervisorEmployeeDrawer";
import RinseReportingPanel from "../supervisor/RinseReportingPanel";
import { applyReportingAdjustment, applySessionDecision } from "../supervisor/dayOverlay";
import SupervisorEmployeeTable from "../supervisor/SupervisorEmployeeTable";
import SupervisorUnmappedMapping from "../supervisor/SupervisorUnmappedMapping";
import SupervisorBagAttribution from "../supervisor/SupervisorBagAttribution";
import {
  bagsOutsideAttendance,
  bagsWithScanFlag,
  incorrectRoleEmployees,
  openFolderSessions,
  overlappingFolderSessions,
  unresolvedBags,
} from "../supervisor/exceptionViews";
import { createLatestRequest, describeRequest, describeResult, isStale } from "../supervisor/performanceRequests";
import { CATEGORIES, etToday, formatDurationHours, formatNumber, formatRate, reconciliationCheck } from "../supervisor/supervisorFormat";
import { performanceSummary } from "../supervisor/performanceSummary";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";

const NAVY = "#16192b";
const VIEWS = [
  ["overview", "Overview"],
  ["performance", "Performance"],
  ["quality", "Quality"],
  ["training", "Training"],
  ["tasks", "Tasks"],
];

const cardSx = {
  bgcolor: "#fff",
  border: "1px solid",
  borderColor: "divider",
  borderRadius: 2,
  p: 2,
  textAlign: "left",
};

function errorText(err, fallback) {
  return err?.response?.data?.error || err?.message || fallback;
}

// A request that was replaced by a newer one is not an error and must not paint over it.
function wasCancelled(err) {
  return err?.code === "ERR_CANCELED" || err?.name === "CanceledError" || err?.name === "AbortError";
}

function configuredWeight(weights, issueType, date) {
  const published = (weights?.versions || []).filter((row) => row.status === "published" && String(row.effective_from || "") <= date);
  const current = published[published.length - 1];
  if (!current) return "Not published yet";
  const value = current.weights?.[issueType];
  return value == null ? "This type has no weight in the published version" : String(value);
}

function scheduleSlot(iso) {
  const [year, month, day] = String(iso).split("-").map(Number);
  const stamp = new Date(Date.UTC(year, month - 1, day));
  const dow = stamp.getUTCDay();
  const monday = new Date(stamp);
  monday.setUTCDate(stamp.getUTCDate() - ((dow + 6) % 7));
  return { week_start: monday.toISOString().slice(0, 10), day_of_week: dow };
}

function activityIds(row) {
  const ids = [];
  for (const contribution of row.contributions || []) {
    const id = contribution.activity?.id || contribution.activity_id;
    if (id) ids.push(id);
  }
  return [...new Set(ids)];
}

function Kpi({ label, value, hint, onClick, active }) {
  return (
    <Box
      component={onClick ? "button" : "div"}
      type={onClick ? "button" : undefined}
      onClick={onClick}
      sx={{
        ...cardSx,
        cursor: onClick ? "pointer" : "default",
        minWidth: 0,
        outline: active ? `2px solid ${NAVY}` : "none",
      }}
    >
      <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700 }}>{label}</Typography>
      <Typography variant="h6" sx={{ fontWeight: 800, color: NAVY, lineHeight: 1.2 }}>{value}</Typography>
      {hint ? <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.25 }}>{hint}</Typography> : null}
    </Box>
  );
}

export default function SupervisorPortalPage() {
  const { hasPerm, user } = useAuth();
  const canViewSessions = true;
  const canEditSessions = hasPerm("ta.settings") || hasPerm("ta.override") || hasPerm("users.edit") || hasPerm("ta.correct_sessions");
  const [params, setParams] = useSearchParams();
  const view = VIEWS.some(([id]) => id === params.get("view")) ? params.get("view") : "overview";
  const date = params.get("date") || etToday();

  const setView = (next) => {
    const copy = new URLSearchParams(params);
    copy.set("view", next);
    if (!copy.get("date")) copy.set("date", date);
    setParams(copy, { replace: true });
  };
  const setDate = (next) => {
    const copy = new URLSearchParams(params);
    copy.set("date", next);
    copy.set("view", view);
    setParams(copy, { replace: true });
  };

  return (
    <Box sx={{ minHeight: "100dvh", bgcolor: "#f4f6fb", pb: 4 }}>
      <ManagementHubNav activeId="supervisor" />
        <Box sx={{ px: { xs: 1.5, md: 3 }, pt: 2, maxWidth: 1440, mx: "auto" }}>
        <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={1} sx={{ mb: 1.5 }}>
          <Stack direction="row" spacing={1} alignItems="center">
            <TenantLogo logoUrl={user?.organization_logo_url} size={36} />
            <Box>
              <Typography variant="subtitle1" sx={{ fontWeight: 800, lineHeight: 1.1 }}>Supervisor</Typography>
              <Typography variant="caption" color="text.secondary">
                {user?.organization_name || "Operations"} · Eastern time
              </Typography>
            </Box>
          </Stack>
          <TextField
            size="small"
            type="date"
            label="Business date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            InputLabelProps={{ shrink: true }}
            sx={{ width: { xs: "100%", sm: 180 }, bgcolor: "#fff" }}
          />
        </Stack>
        <Stack direction="row" spacing={0.75} sx={{ mb: 2, flexWrap: "wrap" }} role="tablist">
          {VIEWS.map(([id, label]) => (
            <Button
              key={id}
              role="tab"
              aria-selected={view === id}
              onClick={() => setView(id)}
              variant={view === id ? "contained" : "text"}
              sx={{
                textTransform: "none",
                fontWeight: 700,
                bgcolor: view === id ? NAVY : "transparent",
                color: view === id ? "#fff" : NAVY,
              }}
            >
              {label}
            </Button>
          ))}
        </Stack>
        {view === "overview" ? <OverviewView date={date} onOpen={setView} /> : null}
        {view === "performance" ? <PerformanceView date={date} canViewSessions={canViewSessions} canEditSessions={canEditSessions} /> : null}
        {view === "quality" ? <QualityView date={date} /> : null}
        {view === "training" ? <TrainingView date={date} /> : null}
        {view === "tasks" ? <TasksView date={date} /> : null}
      </Box>
    </Box>
  );
}

function OverviewView({ date, onOpen }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    getSupervisorOverview({ date }, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setData(res.data);
      })
      .catch((err) => {
        if (controller.signal.aborted || wasCancelled(err)) return;
        setError(errorText(err, "Could not load the overview"));
      });
    return () => controller.abort();
  }, [date]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading today’s picture…</Typography>;
  const check = reconciliationCheck(data.reconciliation);
  return (
    <Stack spacing={1.5}>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(4, 1fr)" }, gap: 1 }}>
        <Kpi label="Completed bags" value={formatNumber(data.volume?.completed_bags)} hint={check.holds ? "Completed WF bags classified" : `${check.unaccounted} unaccounted`} onClick={() => onOpen("performance")} />
        <Kpi label="Approved speed" value={formatRate(data.approved_productivity?.approved_lbs_per_hour)} hint={`${formatDurationHours(data.approved_productivity?.approved_hours)} approved`} onClick={() => onOpen("performance")} />
        <Kpi label="Below target" value={data.below_target?.length || 0} onClick={() => onOpen("performance")} />
        <Kpi
          label="Pending folding"
          value={formatNumber(data.approved_productivity?.pending_pounds)}
          hint={`${formatNumber(data.approved_productivity?.pending_bags)} bags · ${formatDurationHours(data.approved_productivity?.pending_hours)} · not in the approved speed`}
          onClick={() => onOpen("performance")}
        />
        <Kpi label="Quality incidents" value={data.quality?.incident_count ?? "—"} hint={data.quality?.week_start ? `Week of ${data.quality.week_start}` : ""} onClick={() => onOpen("quality")} />
        <Kpi label="Training overdue" value={data.training_due ?? "—"} onClick={() => onOpen("training")} />
        <Kpi label="Tasks to verify" value={data.tasks?.pending_verification ?? "—"} onClick={() => onOpen("tasks")} />
        <Kpi label="People on the floor" value={data.employees_working ?? 0} />
        <Kpi label="Incomplete production" value={data.incomplete_production?.count ?? "—"} hint="Not counted as completed" onClick={() => onOpen("performance")} />
      </Box>
      <Paper elevation={0} sx={cardSx}>
        <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 1 }}>Follow-up</Typography>
        {(data.follow_ups || []).length === 0 ? (
          <Typography sx={{ color: "#64748b" }}>Nothing is waiting on you for this day.</Typography>
        ) : (
          <Stack spacing={0.75}>
            {data.follow_ups.map((item) => (
              <Button key={item.label} onClick={() => onOpen(item.kind === "approval" || item.kind === "reconciliation" ? "performance" : item.kind === "scrape" ? "overview" : item.kind)} sx={{ justifyContent: "flex-start", textTransform: "none", color: NAVY }}>
                {item.label}
              </Button>
            ))}
          </Stack>
        )}
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1.5 }}>
          Overall scoring is off until management approves the weights. Auto-approval still uses its own threshold
          {data.approved_productivity?.target_lbs_per_hour != null ? ` (${data.approved_productivity.target_lbs_per_hour} lb/hr)` : ""}.
        </Typography>
      </Paper>
    </Stack>
  );
}

function PerformanceView({ date, canViewSessions, canEditSessions }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("all");
  const [period, setPeriod] = useState("day");
  const [selected, setSelected] = useState(null);
  const [exceptionView, setExceptionView] = useState("");
  const [loading, setLoading] = useState(false);
  const [teamReference, setTeamReference] = useState(null);
  // The date and period the data on screen was requested with. It is what the drawer and
  // the target form act on, never the controls, which may already point somewhere else.
  const [shown, setShown] = useState(null);
  const [latest] = useState(createLatestRequest);
  // The last answer stays on screen, dimmed and locked, while a newer one loads. A request
  // that a newer one replaced is cancelled and can never paint over the newer result.
  const load = useCallback((options) => {
    const quiet = Boolean(options && options.quiet);
    setError("");
    if (!quiet) setLoading(true);
    return latest.run((signal) => getSupervisorDay({ date, period }, { signal }), {
      onResult: (res) => {
        setData(res.data);
        setShown({ date, period });
      },
      onError: (err) => {
        if (!quiet) {
          setData(null);
          setShown(null);
        }
        setError(errorText(err, "Could not load performance"));
      },
      onSettled: () => setLoading(false),
    });
  }, [date, period, latest]);
  useEffect(() => {
    load();
    return () => latest.abort();
  }, [load, latest]);
  useEffect(() => {
    if (period !== "day") {
      setTeamReference(null);
      return undefined;
    }
    const controller = new AbortController();
    getSupervisorFoldingReference({ date }, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setTeamReference(res.data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setTeamReference(null);
      });
    return () => controller.abort();
  }, [date, period]);
  const stale = isStale(shown, date, period);
  const dataDate = shown?.date ?? date;
  // An employee opened from one result is only valid for that result. The key ties the
  // selection to the date and period it was opened from, so it cannot show over another.
  const resultKey = shown ? `${shown.date}|${shown.period}` : "";
  const openEmployee = selected && selected.key === resultKey && !stale ? selected.employee : null;
  const liveEmployee = useMemo(() => {
    if (!openEmployee) return null;
    return (data?.employees || []).find((row) => (
      openEmployee.user_id != null && row.user_id != null
        ? Number(row.user_id) === Number(openEmployee.user_id)
        : row.employee === openEmployee.employee
    )) || openEmployee;
  }, [data, openEmployee]);
  const bags = useMemo(() => {
    const rows = data?.reconciliation?.bags || [];
    if (category === "all") return rows;
    return rows.filter((bag) => bag.primary_category === category);
  }, [data, category]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading {period === "day" ? "the day" : `the ${period}`}…</Typography>;
  const check = reconciliationCheck(data.reconciliation);
  const summary = performanceSummary(data);
  const counts = data.reconciliation.categories || {};
  const resultLabel = describeResult(data);
  return (
    <Stack spacing={1.5}>
      {loading ? <LinearProgress aria-label="Loading performance" /> : null}
      <Stack direction="row" spacing={0.75}>
        {[["day", "Day"], ["week", "Week"], ["month", "Month"]].map(([id, label]) => (
          <Button key={id} size="small" variant={period === id ? "contained" : "outlined"} onClick={() => setPeriod(id)} sx={{ textTransform: "none", bgcolor: period === id ? NAVY : "#fff", color: period === id ? "#fff" : NAVY }}>
            {label}
          </Button>
        ))}
        <Typography data-testid="result-label" sx={{ alignSelf: "center", fontSize: 13, fontWeight: 700, color: "#334155" }}>{resultLabel} · Eastern</Typography>
      </Stack>
      {stale ? (
        <Alert severity="warning" role="status">
          Showing {resultLabel}. Loading {describeRequest(date, period)}…
        </Alert>
      ) : null}
      <Stack
        spacing={1.5}
        aria-busy={stale}
        inert={stale}
        sx={stale ? { opacity: 0.4, pointerEvents: "none", userSelect: "none" } : undefined}
      >
      <Alert severity={check.holds ? "success" : "warning"}>
        {check.completed} completed Wash & Fold bags are classified into approved, pending, excluded, outside session, unmapped, or unresolved.
        {" "}{check.accounted} classified, {check.unaccounted} unaccounted.
        This count does not include incomplete production, Hang Dry, or Scan Chronology local sessions.
        {summary.substantialPending ? " Approved speed covers only the approved share of this work." : ""}
      </Alert>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(5, 1fr)" }, gap: 1 }}>
        <Kpi label="Completed production" value={`${formatNumber(summary.completedBags)} bags`} hint="All completed folding" />
        <Kpi label="Approved productivity" value={formatRate(summary.approvedRate)} hint={`${formatNumber(summary.approvedPounds)} lb · ${formatDurationHours(summary.approvedHours)}`} />
        <Kpi label="Pending production" value={`${formatNumber(summary.pendingBags)} bags`} hint={`${summary.pendingSessions} pending sessions · ${formatDurationHours(summary.pendingHours)}`} onClick={() => { setCategory("pending"); setExceptionView("pending"); }} />
        <Kpi
          label="Provisional productivity"
          value={summary.provisionalRate == null ? "—" : formatRate(summary.provisionalRate)}
          hint={summary.approvedHourCoverage == null ? "Needs approved or pending hours" : `${Math.round(summary.approvedHourCoverage * 100)}% approved hours · ${Math.round(summary.pendingHourCoverage * 100)}% pending`}
        />
        <Kpi label="Missing sessions" value={summary.missingSessions} hint="Employee-level · completed bags and no folding session" onClick={() => setExceptionView("missing")} />
        <Kpi label="Outside-session bags" value={summary.outsideSessionBags} hint="Bag-level · completed outside a folding session" onClick={() => { setCategory("outside_session"); setExceptionView("outside"); }} />
        <Kpi label="Outside-attendance bags" value={bagsOutsideAttendance(data.reconciliation?.bags, data.employees).length} hint="Bag-level · completed outside recorded attendance" onClick={() => setExceptionView("outside_attendance")} />
        <Kpi label="Unmapped scan names" value={summary.unmatchedScanNames} hint="Scan-level · names with no employee id" onClick={() => setExceptionView("unmapped")} />
        <Kpi label="Incomplete production" value={summary.incompleteBags} hint="Bag-level · not counted as completed" onClick={() => setExceptionView("incomplete")} />
        <Kpi label="Missing start scans" value={bagsWithScanFlag(teamReference?.bags, "missing_start").length || (teamReference ? 0 : "—")} hint="Scan-level · duration reliability only" onClick={() => setExceptionView("missing_start")} />
        <Kpi label="Missing completion scans" value={bagsWithScanFlag(teamReference?.bags, "missing_completion").length || (teamReference ? 0 : "—")} hint="Scan-level · duration reliability only" onClick={() => setExceptionView("missing_completion")} />
        <Kpi label="Implausible scan durations" value={bagsWithScanFlag(teamReference?.bags, "implausible").length || (teamReference ? 0 : "—")} hint="Scan-level · completed bags stay in production" onClick={() => setExceptionView("implausible")} />
        <Kpi label="Open folding sessions" value={openFolderSessions(data.employees).length} hint="Session-level · still open" onClick={() => setExceptionView("open_sessions")} />
        <Kpi label="Overlapping sessions" value={overlappingFolderSessions(data.employees).length} hint="Session-level · overlapping folding intervals" onClick={() => setExceptionView("overlap")} />
        <Kpi label="Incorrect role sessions" value={incorrectRoleEmployees(data.employees).length} hint="Employee-level · production without a folding role" onClick={() => setExceptionView("role")} />
        <Kpi label="Unresolved production" value={unresolvedBags(data.reconciliation?.bags).length} hint="Bag-level · unresolved or no qualifying scan" onClick={() => setExceptionView("unresolved")} />
      </Box>
      {period === "day" ? (
        <Typography sx={{ fontSize: 12, color: "#64748b" }}>
          Scan reference only{teamReference?.metrics ? `: ${teamReference.metrics.valid_bags} valid bags · ${teamReference.metrics.excluded_bags ?? "—"} excluded · ${teamReference.metrics.valid_pounds} lb · ${formatDurationHours((teamReference.metrics.elapsed_minutes || 0) / 60)} · ${teamReference.metrics.average_minutes_per_bag ?? "—"} min/bag · ${teamReference.metrics.weighted_minutes_per_pound ?? "—"} min/lb · aggregate ${teamReference.metrics.reference_lbs_per_hour ?? "—"} lb/hr · Average Bag Speed (Reference) ${teamReference.metrics.average_bag_speed ?? "—"} lb/hr · ${teamReference.metrics.flagged_bags} flagged` : " folding duration is loading"}.
          These scan durations do not change approved productivity, payroll, or Rinse reporting.
        </Typography>
      ) : null}
      {exceptionView === "missing" ? (
        <Alert severity="warning" onClose={() => setExceptionView("")}>
          Missing session: {(data.employees || []).filter((row) => row.missing_session).map((row) => (
            <Button key={row.user_id || row.employee} size="small" onClick={() => setSelected({ employee: row, key: resultKey })} sx={{ textTransform: "none" }}>
              Add folding session for {row.payroll_name || row.employee}
            </Button>
          ))}
          Assign a folding session on the employee timeline. Scan times stay unchanged.
        </Alert>
      ) : null}
      {exceptionView === "unmapped" ? (
        <SupervisorUnmappedMapping
          names={data.identity?.unmatched_names || []}
          bagUnmapped={data.reconciliation?.categories?.unmapped || 0}
          onSaved={() => load({ quiet: true })}
        />
      ) : null}
      {exceptionView === "incomplete" ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>Incomplete production</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>{data.incomplete_production?.note}</Typography>
          {(data.incomplete_production?.bags || []).length ? (
            <BagTable
              incomplete
              bags={(data.incomplete_production.bags || []).map((bag) => ({ ...bag, primary_category: bag.status || "incomplete", pounds: null, classification_reason: bag.status || "Incomplete" }))}
            />
          ) : <Typography color="text.secondary">No incomplete Wash & Fold bags on this day snapshot.</Typography>}
        </Paper>
      ) : null}
      {["missing_start", "missing_completion", "implausible"].includes(exceptionView) ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>
            {exceptionView === "missing_start" ? "Missing folding start scans" : exceptionView === "missing_completion" ? "Missing completion scans" : "Implausible scan durations"}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            These flags describe start-to-completion reliability. A flagged duration does not remove a completed bag from production.
          </Typography>
          <BagTable
            bags={bagsWithScanFlag(teamReference?.bags, exceptionView)}
            onOpenEmployee={(bag) => {
              const employee = (data.employees || []).find((row) => String(row.employee || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase());
              if (employee) setSelected({ employee, key: resultKey });
            }}
          />
        </Paper>
      ) : null}
      {exceptionView === "outside_attendance" ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>Outside-attendance bags</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            These completed bags fall outside recorded clock-in and clock-out. A late scan does not extend payroll hours. Assign the bag to a session only through an audited correction.
          </Typography>
          <BagTable
            bags={bagsOutsideAttendance(data.reconciliation?.bags, data.employees)}
            canAssign={Boolean(data.access?.adjust) && period === "day"}
            date={dataDate}
            onAssigned={() => load({ quiet: true })}
            onOpenEmployee={(bag) => {
              const employee = (data.employees || []).find((row) => String(row.employee || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase() || String(row.payroll_name || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase());
              if (employee) setSelected({ employee, key: resultKey });
            }}
          />
        </Paper>
      ) : null}
      {exceptionView === "outside" ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>Outside-session bags</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Assign a bag to an existing eligible session, or open the employee shift to correct the role session. Payroll hours are not extended automatically.
          </Typography>
          <BagTable
            bags={(data.reconciliation?.bags || []).filter((bag) => bag.primary_category === "outside_session")}
            canAssign={Boolean(data.access?.adjust) && period === "day"}
            date={dataDate}
            onAssigned={() => load({ quiet: true })}
            onOpenEmployee={(bag) => {
              const employee = (data.employees || []).find((row) => String(row.employee || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase());
              if (employee) setSelected({ employee, key: resultKey });
            }}
          />
        </Paper>
      ) : null}
      {exceptionView === "open_sessions" || exceptionView === "overlap" || exceptionView === "role" ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>
            {exceptionView === "open_sessions" ? "Open folding sessions" : exceptionView === "overlap" ? "Overlapping folding sessions" : "Incorrect or missing role sessions"}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Open the employee shift to add, split, or correct a role session on the same payroll records. Scan times stay unchanged.
          </Typography>
          {(exceptionView === "open_sessions" ? openFolderSessions(data.employees) : exceptionView === "overlap" ? overlappingFolderSessions(data.employees) : incorrectRoleEmployees(data.employees)).map((row) => (
            <Button
              key={`${row.user_id || row.employee}-${row.session_id || "role"}`}
              size="small"
              onClick={() => {
                const employee = (data.employees || []).find((item) => (
                  row.user_id != null && item.user_id != null ? Number(item.user_id) === Number(row.user_id) : item.employee === row.employee || item.payroll_name === row.employee
                ));
                if (employee) setSelected({ employee, key: resultKey });
              }}
              sx={{ textTransform: "none", justifyContent: "flex-start" }}
            >
              {exceptionView === "role" ? "Add folding session for" : "Open"} {row.payroll_name || row.employee}{row.session_id ? ` · ${row.session_id}` : ""}
            </Button>
          ))}
        </Paper>
      ) : null}
      {exceptionView === "unresolved" ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.75 }}>Unresolved production</Typography>
          <BagTable
            bags={unresolvedBags(data.reconciliation?.bags)}
            onOpenEmployee={(bag) => {
              const employee = (data.employees || []).find((row) => String(row.employee || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase());
              if (employee) setSelected({ employee, key: resultKey });
            }}
          />
        </Paper>
      ) : null}
      {period === "day" ? (
        <RinseReportingPanel
          date={dataDate}
          day={data}
          reporting={data.rinse_reporting}
          canAdjust={Boolean(data.access?.adjust)}
          onOpenException={(kind) => {
            if (kind === "outside_session") { setCategory("outside_session"); setExceptionView("outside"); }
            else if (kind === "missing_session") setExceptionView("missing");
            else if (kind === "pending_sessions") { setCategory("pending"); setExceptionView("pending"); }
          }}
          onAdjusted={(patch) => setData((current) => applyReportingAdjustment(current, patch))}
          onApproved={() => setData((current) => current ? { ...current, rinse_reporting: { ...(current.rinse_reporting || {}), publication_status: "approved" } } : current)}
        />
      ) : null}
      <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap>
        <Button size="small" variant={category === "all" ? "contained" : "outlined"} onClick={() => setCategory("all")} sx={{ textTransform: "none", bgcolor: category === "all" ? NAVY : "#fff", color: category === "all" ? "#fff" : NAVY }}>All bags</Button>
        {CATEGORIES.map(([key, label]) => (
          <Button key={key} size="small" variant={category === key ? "contained" : "outlined"} onClick={() => setCategory(key)} sx={{ textTransform: "none", bgcolor: category === key ? NAVY : "#fff", color: category === key ? "#fff" : NAVY }}>
            {label} {counts[key] || 0}
          </Button>
        ))}
      </Stack>
      <Paper elevation={0} sx={cardSx}>
        <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 1 }}>
          {category === "all" ? "Employees" : `${CATEGORIES.find(([key]) => key === category)?.[1] || category} bags`}
        </Typography>
        {category === "all" ? (
          <SupervisorEmployeeTable
            employees={data.employees || []}
            statusLabel={approvalStatus}
            date={dataDate}
            canViewSessions={canViewSessions}
            canEditSessions={canEditSessions && period === "day"}
            onOpenDetails={(employee) => setSelected({ employee, key: resultKey })}
            onSessionsChanged={load}
          />
        ) : bags.length ? (
          <BagTable
            bags={bags}
            canAssign={Boolean(data.access?.adjust) && period === "day" && (category === "outside_session" || category === "unmapped" || category === "unresolved")}
            date={dataDate}
            onAssigned={() => load({ quiet: true })}
            onOpenEmployee={(bag) => {
              const employee = (data.employees || []).find((row) => String(row.employee || "").toLocaleLowerCase() === String(bag.employee || "").toLocaleLowerCase());
              if (employee) setSelected({ employee, key: resultKey });
            }}
          />
        ) : (
          <Typography color="text.secondary">Bag rows are listed on a single day. This {period} shows the category totals above.</Typography>
        )}
      </Paper>
      {(data.trend || []).length > 1 ? (
        <Paper elevation={0} sx={cardSx}>
          <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 1 }}>Team trend</Typography>
          <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1 }}>Each point is that day’s approved pounds divided by that day’s approved hours. Pending work is beside it and is not in the rate. The employee rate above is the period total, not an average of these daily rates.</Typography>
          <Box sx={{ overflowX: "auto" }}>
          <Table size="small" sx={{ minWidth: 640 }}>
            <TableHead>
              <TableRow>
                {["Date", "Approved pounds", "Approved hours", "Approved rate", "Pending pounds", "Pending hours"].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
              </TableRow>
            </TableHead>
            <TableBody>
              {data.trend.map((row) => (
                <TableRow key={row.date}>
                  <TableCell>{row.date}</TableCell>
                  <TableCell>{formatNumber(row.pounds)}</TableCell>
                  <TableCell>{formatNumber(row.hours)}</TableCell>
                  <TableCell>{formatRate(row.rate)}</TableCell>
                  <TableCell>{formatNumber(row.pending_pounds)}</TableCell>
                  <TableCell>{formatNumber(row.pending_hours)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </Box>
        </Paper>
      ) : null}
      {(data.day_errors || []).length ? (
        <Alert severity="warning">{data.day_errors.length} day(s) could not be loaded and were left out of the totals.</Alert>
      ) : null}
      <RoleReadiness />
      <Typography sx={{ fontSize: 13 }}>
        <a href="/management/performance">Hang Dry performance and bag moves stay on the existing performance screen.</a>
      </Typography>
      {data.access?.configure ? <TargetForm date={dataDate} onSaved={load} /> : null}
      <Drawer anchor="right" open={Boolean(openEmployee)} onClose={() => setSelected(null)}>
        {liveEmployee ? (
          <SupervisorEmployeeDrawer
            key={`${liveEmployee.user_id || ""}:${liveEmployee.employee}:${dataDate}:${shown?.period || period}`}
            employee={liveEmployee}
            day={data}
            date={dataDate}
            period={shown?.period || period}
            canAdjust={Boolean(data.access?.adjust)}
            canEditSessions={canEditSessions && (shown?.period || period) === "day"}
            onChanged={() => load({ quiet: true })}
            onDecision={(result) => setData((current) => applySessionDecision(current, result.session_id, result.action))}
            onReportingAdjusted={(patch) => setData((current) => applyReportingAdjustment(current, patch))}
            teamReference={teamReference}
            onClose={() => setSelected(null)}
          />
        ) : null}
      </Drawer>
      </Stack>
    </Stack>
  );
}

function RoleReadiness() {
  const [roles, setRoles] = useState([]);
  useEffect(() => {
    getSupervisorRoles().then((res) => setRoles(res.data.roles || [])).catch(() => setRoles([]));
  }, []);
  if (!roles.length) return null;
  return (
    <Paper elevation={0} sx={cardSx}>
      <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.5 }}>Roles</Typography>
      <Typography sx={{ fontSize: 13, color: "#64748b", mb: 1 }}>
        Folding is the only role scored against a target. Other roles stay visible and wait for an eligible interval plus an output count.
      </Typography>
      <Table size="small">
        <TableHead>
          <TableRow>
            {["Role", "Unit", "Target", "Scoring", "Still needed"].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
          </TableRow>
        </TableHead>
        <TableBody>
          {roles.map((role) => (
            <TableRow key={role.role_key}>
              <TableCell>{role.label}</TableCell>
              <TableCell>{role.unit || "—"}</TableCell>
              <TableCell>{role.target != null ? role.target : "—"}</TableCell>
              <TableCell>{role.scoring_ready ? "Ready" : "Not scored"}</TableCell>
              <TableCell>{role.missing || "Approved publisher is in use"}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Paper>
  );
}

function approvalStatus(employee) {
  const pending = Number(employee.pending_bags || 0) > 0 || Number(employee.pending_hours || 0) > 0 || Number(employee.pending_pounds || 0) > 0;
  if (employee.missing_session || employee.session_status === "missing_session") {
    return employee.excluded
      ? "Excluded · Missing session"
      : "Missing session · Review required";
  }
  if (employee.excluded) return "Excluded";
  if (employee.productivity_status === "metrics_not_available") return "Metrics not yet available";
  if (employee.productivity_status === "no_eligible_production") return "No eligible production";
  if (employee.reported_rate == null) return pending ? "Waiting for approval" : "No approved folding";
  if (employee.below_target) return pending ? "Below target · more pending" : "Below target";
  return pending ? "On track · more pending" : "On track";
}

function BagTable({ bags, incomplete = false, onOpenEmployee, canAssign = false, date, onAssigned }) {
  const [destinations, setDestinations] = useState([]);
  useEffect(() => {
    if (!canAssign || !date) {
      setDestinations([]);
      return undefined;
    }
    let cancelled = false;
    getSupervisorAttributionDestinations({ date })
      .then((res) => {
        if (!cancelled) setDestinations(res.data?.destinations || []);
      })
      .catch(() => {
        if (!cancelled) setDestinations([]);
      });
    return () => {
      cancelled = true;
    };
  }, [canAssign, date]);
  if (!bags.length) return <Typography color="text.secondary">No bags in this category.</Typography>;
  const headings = incomplete
    ? ["Bag", "Status", "Employee", "Why"]
    : ["Bag", "Order", "Completed", "Pounds", "Employee", "Session", "Why", ""];
  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            {headings.map((label) => (
              <TableCell key={label || "open"} sx={{ fontWeight: 800 }}>{label}</TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {bags.map((bag) => (
            <TableRow key={bag.bag_id}>
              <TableCell>{bag.bag_id}</TableCell>
              {incomplete ? (
                <>
                  <TableCell>{bag.status || bag.primary_category || "incomplete"}</TableCell>
                  <TableCell>{bag.employee || "—"}</TableCell>
                  <TableCell>{bag.classification_reason || "Incomplete production"}</TableCell>
                </>
              ) : (
                <>
                  <TableCell>{bag.order_instance_id || bag.order_id || "—"}</TableCell>
                  <TableCell>{formatFriendlyEtWall(bag.completion_at)}</TableCell>
                  <TableCell>{formatNumber(bag.pounds)}</TableCell>
                  <TableCell>{bag.employee || "—"}</TableCell>
                  <TableCell>{bag.session_id || "—"}</TableCell>
                  <TableCell>{bag.classification_reason}</TableCell>
                  <TableCell>
                    <Stack spacing={0.75}>
                      {onOpenEmployee && bag.employee ? (
                        <Button size="small" onClick={() => onOpenEmployee(bag)} sx={{ textTransform: "none" }}>Open shift</Button>
                      ) : null}
                      {canAssign && date ? (
                        <SupervisorBagAttribution date={date} bag={bag} destinations={destinations} onAssigned={onAssigned} />
                      ) : null}
                    </Stack>
                  </TableCell>
                </>
              )}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function TargetForm({ date, onSaved }) {
  const [target, setTarget] = useState("");
  const [message, setMessage] = useState("");
  return (
    <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
      event.preventDefault();
      try {
        await saveSupervisorTarget({ role_key: "FOLDER", unit: "lb/hr", target_value: Number(target), effective_from: date, above_target_policy: "uncapped" });
        setMessage("Scoring target saved. Auto-approval threshold was not changed.");
        onSaved();
      } catch (err) {
        setMessage(errorText(err, "Could not save the target"));
      }
    }}>
      <Typography sx={{ fontWeight: 800, color: NAVY }}>Scoring target</Typography>
      <Typography sx={{ fontSize: 13, color: "#64748b" }}>Separate from the  auto-approval threshold. Historical days keep the target that was effective then.</Typography>
      <TextField size="small" label="Folding target lb/hr" value={target} onChange={(event) => setTarget(event.target.value)} />
      <Button type="submit" variant="outlined" sx={{ textTransform: "none", justifySelf: "start" }}>Publish scoring target</Button>
      {message ? <Typography sx={{ fontSize: 13 }}>{message}</Typography> : null}
    </Paper>
  );
}

function QualityView({ date }) {
  const [data, setData] = useState(null);
  const [types, setTypes] = useState([]);
  const [weights, setWeights] = useState(null);
  const [error, setError] = useState("");
  const [people, setPeople] = useState([]);
  const [modules, setModules] = useState([]);
  const [form, setForm] = useState({
    employee_ids: [],
    role_key: "FOLDER",
    issue_type: "missing_item",
    quantity: 1,
    reference: "",
    notes: "",
    severity: "",
    training_version_id: "",
    assign_training: false,
  });
  const load = useCallback(() => {
    return Promise.all([
      getSupervisorQualityWeek({ date }),
      getSupervisorQualityTypes(),
      getSupervisorQualityWeights(),
      getManagementTaskAssignees(),
      getSupervisorTrainingTemplates(),
    ])
      .then(([week, typeRes, weightRes, peopleRes, templateRes]) => {
        setData(week.data);
        setTypes(typeRes.data.types || []);
        setWeights(weightRes.data);
        setPeople(peopleRes.data.assignees || []);
        setModules(templateRes.data.templates || []);
      })
      .catch((err) => setError(errorText(err, "Could not load quality")));
  }, [date]);
  useEffect(() => { load(); }, [load]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading quality…</Typography>;
  return (
    <Stack spacing={1.5}>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", md: "1fr 1fr 1fr" }, gap: 1 }}>
        <Kpi label="Incidents this week" value={data.totals?.incident_count ?? 0} hint={`Week of ${data.week_start}`} />
        <Kpi label="Issue types" value={types.filter((row) => row.active !== 0).length} />
        <Kpi label="Published weights" value={(weights?.versions || []).filter((row) => row.status === "published").length} />
      </Box>
      <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
        event.preventDefault();
        try {
          const employees = form.employee_ids.map((id) => {
            const person = people.find((row) => String(row.id) === String(id));
            return { user_id: Number(id), employee_name: person?.name || "", role_key: form.role_key };
          });
          await saveSupervisorQualityAssignment({
            week: date,
            issue_type: form.issue_type,
            quantity: Number(form.quantity),
            reference: form.reference,
            notes: form.notes,
            severity: form.severity || null,
            role_key: form.role_key,
            employees,
          });
          if (form.assign_training && form.training_version_id) {
            await Promise.all(form.employee_ids.map((id) => saveSupervisorTrainingAssignments({
              version_id: Number(form.training_version_id),
              trainee_user_id: Number(id),
              reason: "corrective",
              assigned_on: date,
              due_on: date,
            })));
          }
          setForm({ ...form, employee_ids: [], reference: "", notes: "", assign_training: false });
          load();
        } catch (err) {
          setError(errorText(err, "Could not assign the issue"));
        }
      }}>
        <Typography sx={{ fontWeight: 800, color: NAVY }}>Assign a confirmed issue</Typography>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>
          Week of {data.week_start}. Confirm responsibility only after investigation. One reference is one incident, even when several people are named.
        </Typography>
        {types.length === 0 ? (
          <Button onClick={() => saveSupervisorQualityType({ install_starter: true }).then(load)} sx={{ textTransform: "none", justifySelf: "start" }}>
            Install starter categories
          </Button>
        ) : null}
        <TextField select size="small" label="Employees" value={form.employee_ids} required SelectProps={{ multiple: true }} onChange={(event) => setForm({ ...form, employee_ids: event.target.value })}>
          {people.map((person) => <MenuItem key={person.id} value={person.id}>{person.name}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Role" value={form.role_key} onChange={(event) => setForm({ ...form, role_key: event.target.value })}>
          {["FOLDER", "SORT", "WEIGH", "WASH", "DRY", "HD_OPERATOR", "HD_FOLDER", "GENERAL"].map((role) => (
            <MenuItem key={role} value={role}>{role}</MenuItem>
          ))}
        </TextField>
        <TextField select size="small" label="Issue type" value={form.issue_type} onChange={(event) => setForm({ ...form, issue_type: event.target.value })}>
          {(types.length ? types : [{ code: "missing_item", label: "Missing item" }]).map((row) => (
            <MenuItem key={row.code} value={row.code}>{row.label}</MenuItem>
          ))}
        </TextField>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>Configured weight: {configuredWeight(weights, form.issue_type, date)}</Typography>
        <TextField size="small" label="Quantity" type="number" value={form.quantity} onChange={(event) => setForm({ ...form, quantity: event.target.value })} />
        <TextField size="small" label="Severity (optional)" value={form.severity} onChange={(event) => setForm({ ...form, severity: event.target.value })} />
        <TextField size="small" label="Order or Rinse issue reference" value={form.reference} onChange={(event) => setForm({ ...form, reference: event.target.value })} required />
        <TextField size="small" label="Notes" value={form.notes} onChange={(event) => setForm({ ...form, notes: event.target.value })} />
        <TextField select size="small" label="Corrective training" value={form.training_version_id} onChange={(event) => setForm({ ...form, training_version_id: event.target.value, assign_training: Boolean(event.target.value) })}>
          <MenuItem value="">No training</MenuItem>
          {modules.map((row) => <MenuItem key={row.version_id} value={String(row.version_id)}>{row.title} v{row.version_number}</MenuItem>)}
        </TextField>
        <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none", justifySelf: "start" }}>Save assignment</Button>
      </Paper>
      <Paper elevation={0} sx={cardSx}>
        {(data.incidents || []).length === 0 ? <Typography color="text.secondary">No assignments this week.</Typography> : (
          <Table size="small">
            <TableHead>
              <TableRow>
                {["Reference", "Type", "Qty", "People", "Points", ""].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
              </TableRow>
            </TableHead>
            <TableBody>
              {data.incidents.map((row) => (
                <TableRow key={row.id} sx={{ opacity: row.voided_at ? 0.45 : 1 }}>
                  <TableCell>{row.reference || row.incident_key}</TableCell>
                  <TableCell>{row.issue_type}</TableCell>
                  <TableCell>{row.quantity}</TableCell>
                  <TableCell>{(row.employees || []).map((employee) => employee.employee_name).filter(Boolean).join(", ") || "—"}</TableCell>
                  <TableCell>{row.points ?? "—"}</TableCell>
                  <TableCell>
                    {!row.voided_at ? (
                      <Button size="small" onClick={() => reverseSupervisorQualityAssignment(row.id, { reason: "Reversed from supervisor portal" }).then(load)}>Reverse</Button>
                    ) : "Reversed"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Paper>
      <InvestigationBoard date={date} />
      <WeightForm weights={weights} date={date} onSaved={load} />
    </Stack>
  );
}

function WeightForm({ weights, date, onSaved }) {
  const [text, setText] = useState(JSON.stringify(weights?.illustrative_weights || {}, null, 2));
  const [message, setMessage] = useState("");
  return (
    <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
      event.preventDefault();
      try {
        await saveSupervisorQualityWeights({ effective_from: date, status: "published", weights: JSON.parse(text), severity: weights?.illustrative_severity || {} });
        setMessage("Weight version published. Older incidents keep the version they were saved with.");
        onSaved();
      } catch (err) {
        setMessage(errorText(err, "Could not publish weights"));
      }
    }}>
      <Typography sx={{ fontWeight: 800, color: NAVY }}>Issue weights</Typography>
      <Typography sx={{ fontSize: 13, color: "#64748b" }}>Illustrative numbers are filled in. Publishing them is a management action and does not turn on the overall score.</Typography>
      <TextField size="small" multiline minRows={4} value={text} onChange={(event) => setText(event.target.value)} />
      <Button type="submit" variant="outlined" sx={{ textTransform: "none", justifySelf: "start" }}>Publish weight version</Button>
      {message ? <Typography sx={{ fontSize: 13 }}>{message}</Typography> : null}
    </Paper>
  );
}

function TrainingView({ date }) {
  const [templates, setTemplates] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [items, setItems] = useState("Orientation\nPractical fold");
  const [people, setPeople] = useState([]);
  const [trainee, setTrainee] = useState("");
  const [versionId, setVersionId] = useState("");
  const load = useCallback(() => {
    return Promise.all([getSupervisorTrainingTemplates(), getSupervisorTrainingAssignments(), getManagementTaskAssignees()])
      .then(([templateRes, assignmentRes, peopleRes]) => {
        setTemplates(templateRes.data.templates || []);
        setAssignments(assignmentRes.data.assignments || []);
        setPeople(peopleRes.data.assignees || []);
        setVersionId((current) => current || String(templateRes.data.templates?.[0]?.version_id || ""));
      })
      .catch((err) => setError(errorText(err, "Could not load training")));
  }, []);
  useEffect(() => { load(); }, [load]);
  if (error) return <Alert severity="error">{error}</Alert>;
  return (
    <Stack spacing={1.5}>
      <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
        event.preventDefault();
        try {
          await saveSupervisorTrainingTemplate({
            title,
            category: "onboarding",
            role_key: "FOLDER",
            practical_required: true,
            items: items.split("\n").map((label) => label.trim()).filter(Boolean),
          });
          setTitle("");
          load();
        } catch (err) {
          setError(errorText(err, "Could not save the template"));
        }
      }}>
        <Typography sx={{ fontWeight: 800, color: NAVY }}>Training template</Typography>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>A new version keeps old completions. Checklist completion does not by itself prove competency.</Typography>
        <TextField size="small" label="Title" value={title} onChange={(event) => setTitle(event.target.value)} />
        <TextField size="small" multiline minRows={3} label="Checklist, one step per line" value={items} onChange={(event) => setItems(event.target.value)} />
        <Button type="submit" variant="outlined" sx={{ textTransform: "none", justifySelf: "start" }}>Save new version</Button>
      </Paper>
      <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
        event.preventDefault();
        try {
          await saveSupervisorTrainingAssignments({
            version_id: Number(versionId),
            trainee_user_id: Number(trainee),
            reason: "onboarding",
            assigned_on: date,
            due_on: date,
          });
          load();
        } catch (err) {
          setError(errorText(err, "Could not assign training"));
        }
      }}>
        <Typography sx={{ fontWeight: 800, color: NAVY }}>Assign training</Typography>
        <TextField select size="small" label="Module" value={versionId} onChange={(event) => setVersionId(event.target.value)}>
          {templates.map((row) => (
            <MenuItem key={row.version_id} value={String(row.version_id)}>{row.title} v{row.version_number}</MenuItem>
          ))}
        </TextField>
        <TextField select size="small" label="Employee" value={trainee} onChange={(event) => setTrainee(event.target.value)} required>
          {people.map((person) => <MenuItem key={person.id} value={String(person.id)}>{person.name}</MenuItem>)}
        </TextField>
        <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none", justifySelf: "start" }}>Assign</Button>
      </Paper>
      <Paper elevation={0} sx={cardSx}>
        {assignments.length === 0 ? <Typography color="text.secondary">No assignments yet.</Typography> : (
          <Table size="small">
            <TableHead>
              <TableRow>
                {["Module", "Trainee", "Reason", "Due", "Status", ""].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
              </TableRow>
            </TableHead>
            <TableBody>
              {assignments.map((row) => (
                <TableRow key={row.id}>
                  <TableCell>{row.title} v{row.version_number}</TableCell>
                  <TableCell>{people.find((person) => person.id === row.trainee_user_id)?.name || row.trainee_user_id}</TableCell>
                  <TableCell>{row.reason}</TableCell>
                  <TableCell>{row.due_on || "—"}</TableCell>
                  <TableCell>{row.status}{row.competency_result ? ` · ${row.competency_result}` : ""}</TableCell>
                  <TableCell>
                    {row.status === "awaiting_verification" ? (
                      <Stack direction="row" spacing={0.5}>
                        <Button size="small" onClick={() => updateSupervisorTrainingProgress(row.id, { status: "completed", competency_result: "pass" }).then(load)}>Approve</Button>
                        <Button size="small" color="warning" onClick={() => updateSupervisorTrainingProgress(row.id, { status: "failed", competency_result: "retrain" }).then(load)}>Retrain</Button>
                      </Stack>
                    ) : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </Paper>
    </Stack>
  );
}

function TasksView({ date }) {
  const [data, setData] = useState(null);
  const [catalog, setCatalog] = useState([]);
  const [people, setPeople] = useState([]);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("outstanding");
  const [assign, setAssign] = useState({ user_id: "", role: "" });
  const [rejecting, setRejecting] = useState(null);
  const [reason, setReason] = useState("");
  const [reassign, setReassign] = useState(null);
  const [replacement, setReplacement] = useState("");
  const load = useCallback(() => {
    setError("");
    return Promise.all([getManagementTaskDashboard({ date }), getManagementTaskCatalog(), getManagementTaskAssignees()])
      .then(([dash, cat, assignees]) => {
        setData(dash.data);
        setCatalog((cat.data.tasks || []).filter((task) => task.active !== 0 && task.active !== false));
        setPeople(assignees.data.assignees || []);
      })
      .catch((err) => setError(errorText(err, "Could not load tasks")));
  }, [date]);
  useEffect(() => { load(); }, [load]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading tasks…</Typography>;
  const metrics = data.metrics || {};
  const assignments = data.shared_assignments || [];
  const outstandingCount = assignments.filter((row) => !["approved", "completed"].includes(String(row.status || ""))).length;
  const verificationCount = assignments.filter((row) => row.verification_status === "waiting" || row.status === "pending_approval" || row.status_label === "Waiting for Verification").length;
  const rows = assignments.filter((row) => {
    const status = String(row.status || "");
    if (filter === "overdue") return status === "overdue" || row.status_label === "Overdue";
    if (filter === "verify") return row.verification_status === "waiting" || status === "pending_approval";
    if (filter === "outstanding") return !["approved", "completed"].includes(status);
    return true;
  });
  return (
    <Stack spacing={1.5}>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(4, 1fr)" }, gap: 1 }}>
        <Kpi label="Assigned" value={metrics.total_assigned ?? "—"} active={filter === "all"} onClick={() => setFilter("all")} />
        <Kpi label="Outstanding" value={outstandingCount} active={filter === "outstanding"} onClick={() => setFilter("outstanding")} />
        <Kpi label="Awaiting verification" value={verificationCount} active={filter === "verify"} onClick={() => setFilter("verify")} />
        <Kpi label="Overdue" value={metrics.overdue ?? "—"} active={filter === "overdue"} onClick={() => setFilter("overdue")} />
      </Box>
      <Paper component="form" elevation={0} sx={{ ...cardSx, display: "grid", gap: 1, gridTemplateColumns: { xs: "1fr", md: "1fr 1fr auto" } }} onSubmit={async (event) => {
        event.preventDefault();
        const slot = scheduleSlot(date);
        try {
          await createWeeklyScheduleResponsibility({
            week_start: slot.week_start,
            day_of_week: slot.day_of_week,
            user_ids: [Number(assign.user_id)],
            role: assign.role,
            timing_mode: "anytime",
          });
          setAssign({ user_id: "", role: "" });
          load();
        } catch (err) {
          setError(errorText(err, "Could not assign the task"));
        }
      }}>
        <TextField select size="small" label="Employee" value={assign.user_id} onChange={(event) => setAssign({ ...assign, user_id: event.target.value })} required>
          {people.map((person) => <MenuItem key={person.id} value={person.id}>{person.name}</MenuItem>)}
        </TextField>
        <TextField select size="small" label="Task" value={assign.role} onChange={(event) => setAssign({ ...assign, role: event.target.value })} required>
          {catalog.map((task) => <MenuItem key={task.code} value={task.code}>{task.name || task.code}</MenuItem>)}
        </TextField>
        <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none" }}>Assign</Button>
      </Paper>
      <Paper elevation={0} sx={cardSx}>
        <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 1 }}>Employee responsibility</Typography>
        {rows.length === 0 ? <Typography color="text.secondary">Nothing in this list.</Typography> : (
          <Table size="small">
            <TableHead>
              <TableRow>
                {["Task", "People", "Status", ""].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((row) => {
                const ids = activityIds(row);
                return (
                  <TableRow key={row.assignment_key || row.role}>
                    <TableCell>
                      <Typography sx={{ fontWeight: 700 }}>{row.role_label || row.role}</Typography>
                      <Typography sx={{ fontSize: 12, color: "#64748b" }}>{row.shared ? "Shared" : "Individual"}{row.timing_label ? ` · ${row.timing_label}` : ""}</Typography>
                    </TableCell>
                    <TableCell>{(row.assigned_employees || []).join(", ") || "—"}</TableCell>
                    <TableCell>{row.status_label || row.status}</TableCell>
                    <TableCell>
                      <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap" }}>
                        {ids.length ? (
                          <Button size="small" onClick={() => approveManagementTaskDashboard({ activity_ids: ids }).then(load).catch((err) => setError(errorText(err, "Could not verify")))}>Verify</Button>
                        ) : null}
                        {ids.length ? (
                          <Button size="small" onClick={() => { setRejecting(row); setReason(""); }}>Reject</Button>
                        ) : null}
                        <Button size="small" onClick={() => { setReassign(row); setReplacement(""); }}>Reassign</Button>
                      </Stack>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Paper>
      <Drawer anchor="right" open={Boolean(rejecting)} onClose={() => setRejecting(null)}>
        {rejecting ? (
          <Box component="form" sx={{ width: { xs: "100vw", sm: 380 }, p: 2, display: "grid", gap: 1 }} onSubmit={async (event) => {
            event.preventDefault();
            const id = activityIds(rejecting)[0];
            try {
              await rejectManagementTaskDashboard({ activity_id: id, reason });
              setRejecting(null);
              load();
            } catch (err) {
              setError(errorText(err, "Could not reject the task"));
            }
          }}>
            <Typography sx={{ fontWeight: 800, color: NAVY }}>Reject {rejecting.role_label || rejecting.role}</Typography>
            <TextField size="small" label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} required />
            <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none" }}>Reject</Button>
          </Box>
        ) : null}
      </Drawer>
      <Drawer anchor="right" open={Boolean(reassign)} onClose={() => setReassign(null)}>
        {reassign ? (
          <Box component="form" sx={{ width: { xs: "100vw", sm: 380 }, p: 2, display: "grid", gap: 1 }} onSubmit={async (event) => {
            event.preventDefault();
            const member = (reassign.contributions || [])[0] || {};
            try {
              await excuseManagementParticipant({
                action: "reassign",
                reason,
                replacement_user_id: Number(replacement),
                employee_user_id: member.employee_id,
                shared_session_id: reassign.shared_session_id,
                assignment_group_id: reassign.assignment_group_id,
                role: reassign.role,
                business_date: date,
                assigned_user_ids: [
                  ...new Set([
                    ...(reassign.members || []).map((person) => person.employee_id),
                    Number(replacement),
                  ]),
                ],
              });
              setReassign(null);
              load();
            } catch (err) {
              setError(errorText(err, "Could not reassign the task"));
            }
          }}>
            <Typography sx={{ fontWeight: 800, color: NAVY }}>Reassign {reassign.role_label || reassign.role}</Typography>
            <TextField select size="small" label="Replacement" value={replacement} onChange={(event) => setReplacement(event.target.value)} required>
              {people.map((person) => <MenuItem key={person.id} value={person.id}>{person.name}</MenuItem>)}
            </TextField>
            <TextField size="small" label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} required />
            <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none" }}>Reassign</Button>
          </Box>
        ) : null}
      </Drawer>
    </Stack>
  );
}
