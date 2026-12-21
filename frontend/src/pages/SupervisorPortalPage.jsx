import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Drawer,
  LinearProgress,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import ManagementHubNav from "../components/management/ManagementHubNav";
import {
  approveManagementTaskDashboard,
  createSupervisorAdjustment,
  createWeeklyScheduleResponsibility,
  excuseManagementParticipant,
  getManagementTaskAssignees,
  getManagementTaskCatalog,
  getManagementTaskDashboard,
  getSupervisorDay,
  getSupervisorOverview,
  getSupervisorQualityTypes,
  getSupervisorRoles,
  getSupervisorQualityWeek,
  getSupervisorQualityWeights,
  getSupervisorTrainingAssignments,
  getSupervisorTrainingTemplates,
  reverseSupervisorAdjustment,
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
import { createLatestRequest, describeRequest, describeResult, isStale } from "../supervisor/performanceRequests";
import { CATEGORIES, etToday, formatBagsRate, formatNumber, formatRate, reconciliationCheck } from "../supervisor/supervisorFormat";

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
  border: "1px solid #e6e8ef",
  borderRadius: 2,
  p: 1.5,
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
      <Typography sx={{ fontSize: 12, color: "#64748b", fontWeight: 700 }}>{label}</Typography>
      <Typography sx={{ fontSize: 22, fontWeight: 800, color: NAVY, lineHeight: 1.2 }}>{value}</Typography>
      {hint ? <Typography sx={{ fontSize: 12, color: "#64748b", mt: 0.25 }}>{hint}</Typography> : null}
    </Box>
  );
}

export default function SupervisorPortalPage() {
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
      <Box sx={{ px: { xs: 1.5, md: 3 }, pt: 2, maxWidth: 1180, mx: "auto" }}>
        <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={1} sx={{ mb: 1.5 }}>
          <Box>
            <Typography sx={{ fontSize: 22, fontWeight: 800, color: NAVY }}>Supervisor</Typography>
            <Typography sx={{ fontSize: 13, color: "#64748b" }}>
              Folding performance, quality, training, and task follow-up. Times are Eastern.
            </Typography>
          </Box>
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
        {view === "performance" ? <PerformanceView date={date} /> : null}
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
        <Kpi label="Completed bags" value={formatNumber(data.volume?.completed_bags)} hint={check.holds ? "Fully accounted" : `${check.unaccounted} unaccounted`} onClick={() => onOpen("performance")} />
        <Kpi label="Approved speed" value={formatRate(data.approved_productivity?.approved_lbs_per_hour)} hint={`${formatNumber(data.approved_productivity?.approved_hours)} approved hours`} onClick={() => onOpen("performance")} />
        <Kpi label="Below target" value={data.below_target?.length || 0} onClick={() => onOpen("performance")} />
        <Kpi
          label="Pending folding"
          value={formatNumber(data.approved_productivity?.pending_pounds)}
          hint={`${formatNumber(data.approved_productivity?.pending_bags)} bags · ${formatNumber(data.approved_productivity?.pending_hours)} hours · not in the approved speed`}
          onClick={() => onOpen("performance")}
        />
        <Kpi label="Quality incidents" value={data.quality?.incident_count ?? "—"} hint={data.quality?.week_start ? `Week of ${data.quality.week_start}` : ""} onClick={() => onOpen("quality")} />
        <Kpi label="Training overdue" value={data.training_due ?? "—"} onClick={() => onOpen("training")} />
        <Kpi label="Tasks to verify" value={data.tasks?.pending_verification ?? "—"} onClick={() => onOpen("tasks")} />
        <Kpi label="People on the floor" value={data.employees_working ?? 0} />
      </Box>
      <Box sx={cardSx}>
        <Typography sx={{ fontWeight: 800, color: NAVY, mb: 1 }}>Follow-up</Typography>
        {(data.follow_ups || []).length === 0 ? (
          <Typography sx={{ color: "#64748b" }}>Nothing is waiting on you for this day.</Typography>
        ) : (
          <Stack spacing={0.75}>
            {data.follow_ups.map((item) => (
              <Button key={item.label} onClick={() => onOpen(item.kind === "approval" ? "performance" : item.kind === "reconciliation" ? "performance" : item.kind)} sx={{ justifyContent: "flex-start", textTransform: "none", color: NAVY }}>
                {item.label}
              </Button>
            ))}
          </Stack>
        )}
        <Typography sx={{ mt: 1.5, fontSize: 12, color: "#64748b" }}>
          Overall scoring is off until management approves the weights. Auto-approval still uses its own threshold
          {data.approved_productivity?.target_lbs_per_hour != null ? ` (${data.approved_productivity.target_lbs_per_hour} lb/hr)` : ""}.
        </Typography>
      </Box>
    </Stack>
  );
}

function PerformanceView({ date }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("all");
  const [period, setPeriod] = useState("day");
  const [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(false);
  // The date and period the data on screen was requested with. It is what the drawer and
  // the target form act on, never the controls, which may already point somewhere else.
  const [shown, setShown] = useState(null);
  const [latest] = useState(createLatestRequest);
  // The last answer stays on screen, dimmed and locked, while a newer one loads. A request
  // that a newer one replaced is cancelled and can never paint over the newer result.
  const load = useCallback(() => {
    setError("");
    setLoading(true);
    return latest.run((signal) => getSupervisorDay({ date, period }, { signal }), {
      onResult: (res) => {
        setData(res.data);
        setShown({ date, period });
      },
      onError: (err) => {
        setData(null);
        setShown(null);
        setError(errorText(err, "Could not load performance"));
      },
      onSettled: () => setLoading(false),
    });
  }, [date, period, latest]);
  useEffect(() => {
    load();
    return () => latest.abort();
  }, [load, latest]);
  const stale = isStale(shown, date, period);
  const dataDate = shown?.date ?? date;
  // An employee opened from one result is only valid for that result. The key ties the
  // selection to the date and period it was opened from, so it cannot show over another.
  const resultKey = shown ? `${shown.date}|${shown.period}` : "";
  const openEmployee = selected && selected.key === resultKey && !stale ? selected.employee : null;
  const bags = useMemo(() => {
    const rows = data?.reconciliation?.bags || [];
    if (category === "all") return rows;
    return rows.filter((bag) => bag.primary_category === category);
  }, [data, category]);
  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading {period === "day" ? "the day" : `the ${period}`}…</Typography>;
  const check = reconciliationCheck(data.reconciliation);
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
        {check.completed} completed bags, {check.accounted} accounted, {check.unaccounted} unaccounted.
        {data.period !== "day" ? " Each business date keeps its own bag count, including a bag that was completed on more than one date." : ""}
        {data.achievement_target_source === "auto_approval_benchmark"
          ? " Achievement is using the auto-approval threshold until a separate scoring target is published."
          : " Achievement uses the published scoring target. Auto-approval is unchanged."}
      </Alert>
      <Alert severity="info">
        {data.measurement_note || "Approved speed uses approved folding only. Pending pounds and hours are listed separately and are not included in that speed."}
      </Alert>
      <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(4, 1fr)" }, gap: 1 }}>
        <Kpi label="Completed" value={check.completed} active={category === "all"} onClick={() => setCategory("all")} />
        {CATEGORIES.map(([key, label]) => (
          <Kpi key={key} label={label} value={counts[key] || 0} active={category === key} onClick={() => setCategory(key)} />
        ))}
        <Kpi label="Approved pounds" value={formatNumber(data.approved_productivity?.approved_pounds)} hint="Approved sessions only" />
        <Kpi label="Approved hours" value={formatNumber(data.approved_productivity?.approved_hours)} hint="Approved sessions only" />
        <Kpi label="Approved team speed" value={formatRate(data.approved_productivity?.approved_lbs_per_hour)} hint={formatBagsRate(data.approved_productivity?.approved_bags_per_hour)} />
        <Kpi label="Pending pounds" value={formatNumber(data.approved_productivity?.pending_pounds)} hint="Not included in approved speed" />
        <Kpi label="Pending hours" value={formatNumber(data.approved_productivity?.pending_hours)} hint="Not included in approved speed" />
        <Kpi label="Team average" value={formatRate(data.team?.average_lbs_per_hour)} hint={data.team?.comparison_reliable ? "Approved pounds ÷ approved hours. Median is separate." : "Too little approved time for a firm median"} />
        <Kpi label="Team median" value={formatRate(data.team?.median_lbs_per_hour)} hint="Median of approved employee rates" />
      </Box>
      <Box sx={cardSx}>
        <Typography sx={{ fontWeight: 800, color: NAVY, mb: 1 }}>
          {category === "all" ? "Employees" : `${CATEGORIES.find(([key]) => key === category)?.[1] || category} bags`}
        </Typography>
        {category === "all" ? (
          <EmployeeTable employees={data.employees || []} onOpen={(employee) => setSelected({ employee, key: resultKey })} />
        ) : bags.length ? (
          <BagTable bags={bags} />
        ) : (
          <Typography color="text.secondary">Bag rows are listed on a single day. This {period} shows the category totals above.</Typography>
        )}
      </Box>
      {(data.trend || []).length > 1 ? (
        <Box sx={cardSx}>
          <Typography sx={{ fontWeight: 800, color: NAVY, mb: 1 }}>Team trend</Typography>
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
        </Box>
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
        {openEmployee ? (
          <EmployeeDrawer employee={openEmployee} date={dataDate} onChanged={load} onClose={() => setSelected(null)} />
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
    <Box sx={cardSx}>
      <Typography sx={{ fontWeight: 800, color: NAVY, mb: 0.5 }}>Roles</Typography>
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
    </Box>
  );
}

function formatReviewPounds(value) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function approvalStatus(employee) {
  const pending = Number(employee.pending_bags || 0) > 0 || Number(employee.pending_hours || 0) > 0 || Number(employee.pending_pounds || 0) > 0;
  if (employee.missing_session || employee.session_status === "missing_session") {
    return employee.excluded
      ? "Excluded · Missing session"
      : "Missing session · Review required";
  }
  if (employee.excluded) return "Excluded";
  if (employee.reported_rate == null) return pending ? "Waiting for approval" : "No approved folding";
  if (employee.below_target) return pending ? "Below target · more pending" : "Below target";
  return pending ? "On track · more pending" : "On track";
}

function EmployeeCards({ employees, onOpen }) {
  return (
    <Stack spacing={1} sx={{ display: { xs: "flex", md: "none" } }}>
      {employees.map((employee) => {
        const missing = Boolean(employee.missing_session || employee.session_status === "missing_session");
        const bags = missing ? employee.review_bags : employee.bags;
        const pounds = missing ? employee.review_pounds : employee.pounds;
        return (
          <Box
            key={`${employee.user_id}-${employee.employee}`}
            onClick={() => onOpen(employee)}
            sx={{
              border: "1px solid",
              borderColor: missing ? "#fdba74" : "#e2e8f0",
              borderRadius: 1.5,
              p: 1.25,
              bgcolor: missing ? "#fff7ed" : "#fff",
              cursor: "pointer",
            }}
          >
            <Stack direction="row" justifyContent="space-between" alignItems="flex-start" spacing={1}>
              <Typography sx={{ fontWeight: 800, color: NAVY, minWidth: 0 }}>{employee.employee}</Typography>
              <Typography sx={{ fontWeight: 800, fontSize: 12, color: missing ? "#b45309" : "#0f172a", textAlign: "right", flexShrink: 0 }}>
                {approvalStatus(employee)}
              </Typography>
            </Stack>
            <Typography sx={{ mt: 0.5, fontSize: 15, fontWeight: 700 }}>
              {formatNumber(bags)} bags · {missing ? formatReviewPounds(pounds) : formatNumber(pounds)} lb
            </Typography>
            {missing ? (
              <Typography sx={{ mt: 0.5, fontSize: 13, fontWeight: 700, color: "#b45309" }}>
                Missing session · review required. These completed folds are not approved hours.
              </Typography>
            ) : (
              <Typography sx={{ mt: 0.5, fontSize: 12, color: "#64748b" }}>
                {formatNumber(employee.eligible_hours)} h · {formatRate(employee.reported_rate)}
                {Number(employee.pending_bags) ? ` · ${formatNumber(employee.pending_bags)} pending` : ""}
              </Typography>
            )}
          </Box>
        );
      })}
    </Stack>
  );
}

function EmployeeTable({ employees, onOpen }) {
  if (!employees.length) return <Typography color="text.secondary">No folding employees in this view.</Typography>;
  return (
    <>
    <EmployeeCards employees={employees} onOpen={onOpen} />
    <Box sx={{ overflowX: "auto", display: { xs: "none", md: "block" } }}>
      <Table size="small" sx={{ minWidth: 980 }}>
        <TableHead>
          <TableRow>
            {["Employee", "Approved bags", "Approved pounds", "Approved hours", "Approved speed", "Pending bags", "Pending pounds", "Pending hours", "Vs target", "Status"].map((label) => (
              <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {employees.map((employee) => (
            <TableRow key={`${employee.user_id}-${employee.employee}`} hover onClick={() => onOpen(employee)} sx={{ cursor: "pointer" }}>
              <TableCell>
                {employee.employee}
                {employee.missing_session ? (
                  <Typography sx={{ fontSize: 12, color: "#b45309" }}>
                    {formatNumber(employee.review_bags)} completed bags · {formatReviewPounds(employee.review_pounds)} lb · no work session
                  </Typography>
                ) : null}
              </TableCell>
              <TableCell>{formatNumber(employee.bags)}</TableCell>
              <TableCell>{formatNumber(employee.pounds)}</TableCell>
              <TableCell>{formatNumber(employee.eligible_hours)}</TableCell>
              <TableCell>{formatRate(employee.reported_rate)}</TableCell>
              <TableCell>{formatNumber(employee.pending_bags)}</TableCell>
              <TableCell>{formatNumber(employee.pending_pounds)}</TableCell>
              <TableCell>{formatNumber(employee.pending_hours)}</TableCell>
              <TableCell>{employee.achievement_percent != null ? `${employee.achievement_percent}%` : "—"}</TableCell>
              <TableCell>{approvalStatus(employee)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Box>
    </>
  );
}

function BagTable({ bags }) {
  if (!bags.length) return <Typography color="text.secondary">No bags in this category.</Typography>;
  return (
    <Table size="small">
      <TableHead>
        <TableRow>
          {["Bag", "Order", "Completed", "Pounds", "Employee", "Session", "Why"].map((label) => (
            <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>
          ))}
        </TableRow>
      </TableHead>
      <TableBody>
        {bags.map((bag) => (
          <TableRow key={bag.bag_id}>
            <TableCell>{bag.bag_id}</TableCell>
            <TableCell>{bag.order_instance_id || bag.order_id || "—"}</TableCell>
            <TableCell>{bag.completion_at || "—"}</TableCell>
            <TableCell>{formatNumber(bag.pounds)}</TableCell>
            <TableCell>{bag.employee || "—"}</TableCell>
            <TableCell>{bag.session_id || "—"}</TableCell>
            <TableCell>{bag.classification_reason}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function EmployeeDrawer({ employee, date, onChanged, onClose }) {
  const [sessionId, setSessionId] = useState(employee.sessions?.[0]?.session_id || "");
  const [kind, setKind] = useState("eligible_duration");
  const [reason, setReason] = useState("");
  const [value, setValue] = useState("");
  const [role, setRole] = useState("SORT");
  const [error, setError] = useState("");
  const session = (employee.sessions || []).find((row) => String(row.session_id) === String(sessionId));
  async function submit(event) {
    event.preventDefault();
    setError("");
    const body = {
      date,
      kind,
      reason,
      session_id: kind === "day_manual_rate" ? undefined : sessionId,
      employee_name: employee.employee,
      employee_user_id: employee.user_id,
    };
    if (kind === "eligible_duration") body.eligible_hours = Number(value);
    if (kind === "eligible_percent") body.eligible_percent = Number(value);
    if (kind === "session_manual_rate" || kind === "day_manual_rate") {
      const rateText = String(value).trim();
      const rate = Number(rateText);
      if (!rateText || !Number.isFinite(rate) || rate < 0) {
        setError("Enter a manager approved rate.");
        return;
      }
      body.manual_rate = rate;
      body.explicit_zero_rate = rate === 0;
    }
    if (kind === "role_reallocation") {
      body.reallocated_hours = Number(value);
      body.reallocated_role_key = role;
    }
    try {
      await createSupervisorAdjustment(body);
      setReason("");
      await onChanged();
      onClose();
    } catch (err) {
      setError(errorText(err, "Could not save the adjustment"));
    }
  }
  return (
    <Box sx={{ width: { xs: "100vw", sm: 440 }, p: 2 }}>
      <Typography sx={{ fontSize: 18, fontWeight: 800, color: NAVY }}>{employee.employee}</Typography>
      <Typography sx={{ color: "#64748b", mb: 1 }}>
        Approved speed {formatRate(employee.reported_rate)} · {formatNumber(employee.bags)} bags · {formatNumber(employee.pounds)} lb · {formatNumber(employee.eligible_hours)} h
      </Typography>
      {employee.missing_session ? (
        <Alert severity="warning" sx={{ mb: 1 }}>
          {formatNumber(employee.review_bags)} completed bags · {formatNumber(employee.review_pounds)} lb. No work session is recorded, so these pounds are not approved hours. Scan duration is not used as working time.
        </Alert>
      ) : null}
      <Typography sx={{ fontSize: 13, mb: 1 }}>
        Pending, not in the approved speed: {formatNumber(employee.pending_bags)} bags · {formatNumber(employee.pending_pounds)} lb · {formatNumber(employee.pending_hours)} h
      </Typography>
      <Typography sx={{ fontSize: 13, mb: 1 }}>
        Score stays {employee.score?.activated ? "on" : "off"}. {employee.score?.reason}
        {employee.score?.components?.productivity?.achievement != null
          ? ` Productivity achievement ${Math.round(employee.score.components.productivity.achievement * 100)}% of target.`
          : ""}
        {employee.score?.components?.quality?.points != null
          ? ` Quality points ${employee.score.components.quality.points}.`
          : ""}
      </Typography>
      {(employee.sessions || []).map((row) => (
        <Box key={row.session_id} sx={{ ...cardSx, mb: 1 }}>
          <Typography sx={{ fontWeight: 800 }}>{row.start_time || "—"} – {row.end_time || "—"}</Typography>
          <Typography sx={{ fontSize: 13, color: "#334155" }}>
            Recorded {formatNumber(row.original_hours)} h · Eligible {formatNumber(row.eligible_hours)} h · {formatNumber(row.reported_lbs)} lb · {formatRate(row.reported_rate)}
          </Typography>
          <Typography sx={{ fontSize: 13 }}>
            {row.counts_toward_approved ? "Approved — included in the speed" : row.publication_status === "EXCLUDED" || row.excluded ? "Excluded — not in the speed" : "Pending — not in the approved speed"}
            {" · "}{row.approval_source || row.reported_basis}
            {row.reallocated_role_key ? ` · ${formatNumber(row.eligible_hours)} h still in folding; ${row.reallocated_role_key} output ${row.destination_output_lbs} lb` : ""}
          </Typography>
          {(row.adjustments || []).map((adjustment) => (
            <Stack key={adjustment.id} direction="row" justifyContent="space-between" alignItems="center">
              <Typography sx={{ fontSize: 12 }}>{adjustment.kind}: {adjustment.reason}</Typography>
              {!adjustment.reversed_at ? (
                <Button size="small" onClick={() => reverseSupervisorAdjustment(adjustment.id, { reason: "Reversed from supervisor portal" }).then(onChanged)}>
                  Reverse
                </Button>
              ) : null}
            </Stack>
          ))}
        </Box>
      ))}
      {employee.missing_session && !(employee.sessions || []).length ? null : (
      <Box component="form" onSubmit={submit} sx={{ display: "grid", gap: 1 }}>
        <TextField select size="small" label="Session" value={sessionId} onChange={(event) => setSessionId(event.target.value)}>
          {(employee.sessions || []).map((row) => (
            <MenuItem key={row.session_id} value={row.session_id}>{row.session_id}</MenuItem>
          ))}
        </TextField>
        <TextField select size="small" label="Adjustment" value={kind} onChange={(event) => setKind(event.target.value)}>
          <MenuItem value="eligible_duration">Eligible hours</MenuItem>
          <MenuItem value="eligible_percent">Eligible percent</MenuItem>
          <MenuItem value="role_reallocation">Move time to another role</MenuItem>
          <MenuItem value="exclude">Exclude session</MenuItem>
          <MenuItem value="session_manual_rate">Approved session rate</MenuItem>
          <MenuItem value="day_manual_rate">Approved day rate</MenuItem>
        </TextField>
        {kind !== "exclude" ? <TextField size="small" label={kind === "role_reallocation" ? "Hours to move" : "Value"} value={value} onChange={(event) => setValue(event.target.value)} /> : null}
        {kind === "role_reallocation" ? (
          <TextField select size="small" label="Destination role" value={role} onChange={(event) => setRole(event.target.value)}>
            {["SORT", "WEIGH", "WASH", "DRY", "HD_OPERATOR", "HD_FOLDER", "GENERAL"].map((key) => (
              <MenuItem key={key} value={key}>{key}</MenuItem>
            ))}
          </TextField>
        ) : null}
        <TextField size="small" label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} />
        {error ? <Alert severity="error">{error}</Alert> : null}
        <Button type="submit" variant="contained" sx={{ bgcolor: NAVY, textTransform: "none" }}>Save adjustment</Button>
        {session ? (
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>
            Original session stays {formatNumber(session.original_hours)} h and {formatNumber(session.original_lbs)} lb. This does not create bags.
          </Typography>
        ) : null}
      </Box>
      )}
    </Box>
  );
}

function TargetForm({ date, onSaved }) {
  const [target, setTarget] = useState("");
  const [message, setMessage] = useState("");
  return (
    <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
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
    </Box>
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
      <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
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
          Week of {data.week_start}. Investigation stays outside the app. One reference is one incident, even when several people are named.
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
      </Box>
      <Box sx={cardSx}>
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
      </Box>
      <WeightForm weights={weights} date={date} onSaved={load} />
    </Stack>
  );
}

function WeightForm({ weights, date, onSaved }) {
  const [text, setText] = useState(JSON.stringify(weights?.illustrative_weights || {}, null, 2));
  const [message, setMessage] = useState("");
  return (
    <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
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
    </Box>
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
      <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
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
      </Box>
      <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1 }} onSubmit={async (event) => {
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
      </Box>
      <Box sx={cardSx}>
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
      </Box>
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
      <Box component="form" sx={{ ...cardSx, display: "grid", gap: 1, gridTemplateColumns: { xs: "1fr", md: "1fr 1fr auto" } }} onSubmit={async (event) => {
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
      </Box>
      <Box sx={cardSx}>
        <Typography sx={{ fontWeight: 800, color: NAVY, mb: 1 }}>Employee responsibility</Typography>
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
      </Box>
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
