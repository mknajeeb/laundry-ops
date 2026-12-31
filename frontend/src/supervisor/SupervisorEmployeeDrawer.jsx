import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Box,
  Button,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import {
  createSupervisorAdjustment,
  getSupervisorEmployeeQuality,
  getSupervisorFoldingReference,
  reverseSupervisorAdjustment,
  saveSupervisorRinseReportingAdjustment,
  saveSupervisorSessionDecision,
} from "../api";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";
import { formatDurationHours, formatNumber, formatRate } from "./supervisorFormat";
import { employeeDetailFromDay } from "./supervisorPerformanceData";
import EmployeeShiftSessions from "./EmployeeShiftSessions";
import { employeeReferenceFromTeam } from "./exceptionViews";

const sectionSx = { border: "1px solid", borderColor: "divider", borderRadius: 2, p: 1.5, mb: 1.25, bgcolor: "#fff" };

function Facts({ items }) {
  return (
    <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", sm: "repeat(3, 1fr)" }, gap: 1 }}>
      {items.map(([label, value]) => (
        <Box key={label}>
          <Typography sx={{ fontSize: 11, color: "#64748b" }}>{label}</Typography>
          <Typography sx={{ fontSize: 14, fontWeight: 700 }}>{value}</Typography>
        </Box>
      ))}
    </Box>
  );
}

function RinseEmployeeAdjustment({ date, employee, onSaved, onAdjusted }) {
  const [percent, setPercent] = useState("");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function save() {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await saveSupervisorRinseReportingAdjustment({
        date,
        employee_user_id: employee.user_id,
        percent,
        reason,
      });
      setPercent("");
      setReason("");
      if (onAdjusted) onAdjusted({ employeeUserId: employee.user_id, percent, reason });
      else onSaved?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not save the Rinse adjustment");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Stack spacing={0.75} sx={{ mt: 0.75 }}>
      {error ? <Alert severity="error">{error}</Alert> : null}
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
        <TextField size="small" label="Employee adjustment %" value={percent} onChange={(event) => setPercent(event.target.value)} />
        <TextField size="small" label="Rationale" value={reason} onChange={(event) => setReason(event.target.value)} />
        <Button size="small" variant="outlined" disabled={saving || !employee.user_id} onClick={save} sx={{ textTransform: "none" }}>
          {saving ? "Saving" : "Save employee adjustment"}
        </Button>
      </Stack>
    </Stack>
  );
}

function remarksText(value) {
  const text = String(value ?? "").trim();
  if (!text || text === "null") return "";
  return text;
}

function ReasonBar({ label, onSave, onCancel, rate }) {
  const [reason, setReason] = useState("");
  const [value, setValue] = useState(rate ?? "");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  return (
    <Stack component="form" spacing={1} sx={{ mt: 1 }} onSubmit={async (event) => {
      event.preventDefault();
      if (saving) return;
      setSaving(true);
      setError("");
      try {
        await onSave(reason.trim(), value);
        onCancel();
      } catch (err) {
        setError(err?.response?.data?.error || err?.response?.data?.reason || err?.response?.data?.status || err?.message || "Could not save");
        setSaving(false);
      }
    }}>
      {rate !== undefined ? (
        <TextField size="small" label="Internal rate (lb/hr)" value={value} onChange={(event) => setValue(event.target.value)} />
      ) : null}
      <TextField size="small" label="Remarks" value={reason} onChange={(event) => setReason(event.target.value)} />
      {error ? <Alert severity="error">{error}</Alert> : null}
      <Stack direction="row" spacing={1}>
        <Button type="submit" size="small" variant="contained" disabled={saving}>{saving ? "Saving" : label}</Button>
        <Button size="small" onClick={onCancel} disabled={saving}>Cancel</Button>
      </Stack>
    </Stack>
  );
}

export default function SupervisorEmployeeDrawer({ employee, day, date, period, canAdjust, canEditSessions, onChanged, onDecision, onReportingAdjusted, teamReference, onClose }) {
  const [error, setError] = useState("");
  const [editor, setEditor] = useState(null);
  const [rateOpen, setRateOpen] = useState(false);
  const [qualityHistory, setQualityHistory] = useState({ userId: null, rows: [] });
  const [reference, setReference] = useState(null);
  const dayOnly = period === "day";
  const detail = useMemo(
    () => (dayOnly ? employeeDetailFromDay(day, employee) : null),
    [day, dayOnly, employee],
  );

  useEffect(() => {
    if (!dayOnly || !employee.user_id) {
      return undefined;
    }
    const controller = new AbortController();
    getSupervisorEmployeeQuality(
      { date, user_id: employee.user_id },
      { signal: controller.signal },
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setQualityHistory({ userId: employee.user_id, rows: res.data?.quality_history || [] });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setQualityHistory({ userId: employee.user_id, rows: [] });
      });
    return () => controller.abort();
  }, [date, dayOnly, employee.user_id]);

  useEffect(() => {
    if (!dayOnly || !employee.user_id) {
      setReference(null);
      return undefined;
    }
    if (teamReference) {
      setReference(employeeReferenceFromTeam(teamReference, employee));
      return undefined;
    }
    const controller = new AbortController();
    getSupervisorFoldingReference({ date, user_id: employee.user_id }, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setReference(res.data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setReference(null);
      });
    return () => controller.abort();
  }, [date, dayOnly, employee, teamReference]);

  const shown = dayOnly && detail?.employee ? detail.employee : employee;
  const first = detail?.first_completion_at || shown.first_completion_at;
  const last = detail?.last_completion_at || shown.last_completion_at;
  const metrics = reference?.metrics || {};
  const recordedFoldingHours = (shown.sessions || []).reduce((total, row) => total + (Number(row.original_hours) || 0), 0);
  const eligibleFoldingHours = shown.eligible_hours;
  const foldingDeduction = recordedFoldingHours && eligibleFoldingHours != null
    ? Math.max(0, recordedFoldingHours - Number(eligibleFoldingHours))
    : null;

  async function refresh() {
    setError("");
    onChanged();
  }

  return (
    <Box sx={{ width: { xs: "100vw", sm: 720 }, maxWidth: "100vw", p: { xs: 1.5, sm: 2 } }}>
      <Stack direction="row" justifyContent="space-between" alignItems="flex-start" spacing={1}>
        <Box>
          <Typography sx={{ fontSize: 20, fontWeight: 800 }}>{shown.employee}</Typography>
          <Typography sx={{ fontSize: 13, color: "#64748b" }}>{date} · Eastern</Typography>
        </Box>
        <Button onClick={onClose}>Close</Button>
      </Stack>
      {error ? <Alert severity="error" sx={{ my: 1 }}>{error}</Alert> : null}
      {!dayOnly ? (
        <Alert severity="info" sx={{ my: 1 }}>
          Order detail and session decisions are on the Day view. This {period} keeps the period totals.
        </Alert>
      ) : null}
      {dayOnly ? (
        <Box sx={sectionSx}>
          <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Confirmed quality history</Typography>
          {!employee.user_id || qualityHistory.userId !== employee.user_id || qualityHistory.rows.length === 0 ? (
            <Typography sx={{ fontSize: 13, color: "#64748b" }}>No confirmed incidents for this employee.</Typography>
          ) : qualityHistory.rows.map((row) => (
            <Typography key={row.incident_key} sx={{ fontSize: 13 }}>
              {row.business_date || "—"} · {row.category || "Incident"} · {row.reference || row.incident_key}
            </Typography>
          ))}
        </Box>
      ) : null}
      <Box sx={sectionSx}>
        <Facts items={[
          ["Completed bags", formatNumber(shown.completed_bags ?? detail?.order_count)],
          ["Completed lb", formatNumber(shown.completed_pounds ?? detail?.order_pounds)],
          ["Approved", `${formatNumber(shown.bags)} bags · ${formatNumber(shown.pounds)} lb`],
          ["Pending", `${formatNumber(shown.pending_bags)} bags · ${formatNumber(shown.pending_pounds)} lb`],
          ["Excluded", `${formatNumber(shown.excluded_bags)} bags · ${formatNumber(shown.excluded_pounds)} lb`],
          ["Outside session", `${formatNumber(shown.outside_session_bags)} bags · ${formatNumber(shown.outside_session_pounds)} lb`],
          ["Recorded folding hours", recordedFoldingHours ? formatDurationHours(recordedFoldingHours) : "—"],
          ["Folding-hour deductions", foldingDeduction == null ? "—" : formatDurationHours(foldingDeduction)],
          ["Eligible folding hours", formatDurationHours(eligibleFoldingHours)],
          ["Recorded attendance", shown.recorded_attendance_hours != null ? `${formatDurationHours(shown.recorded_attendance_hours)}${shown.attendance_open ? " · open" : ""}` : "—"],
          ["Approved Productivity", formatRate(shown.reported_rate)],
          ["Calculated speed", formatRate(shown.calculated_rate)],
          ["Pending calculated speed", shown.pending_lbs_per_hour == null ? "—" : `${formatRate(shown.pending_lbs_per_hour)} before approval`],
        ]} />
      </Box>
      <Box sx={sectionSx}>
        <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Folding activity summary</Typography>
        <Facts items={[
          ["Average Bag Speed", metrics.average_bag_speed == null ? "—" : formatRate(metrics.average_bag_speed)],
        ]} />
        <Box component="details" sx={{ mt: 1 }}>
          <Typography component="summary" sx={{ cursor: "pointer", fontSize: 12, fontWeight: 700 }}>Other scan-reference metrics</Typography>
          <Box sx={{ mt: 0.75 }}>
            <Facts items={[
              ["First verified folding start", formatFriendlyEtWall(metrics.first_start_at)],
              ["First verified folding completion", formatFriendlyEtWall(metrics.first_completion_at)],
              ["Last verified folding start", formatFriendlyEtWall(metrics.last_start_at)],
              ["Last verified folding completion", formatFriendlyEtWall(metrics.last_completion_at)],
              ["Valid / excluded / flagged", `${formatNumber(metrics.valid_bags)} / ${formatNumber(metrics.excluded_bags)} / ${formatNumber(metrics.flagged_bags)}`],
              ["Aggregate bag-duration speed", (metrics.aggregate_bag_duration_speed ?? metrics.aggregate_scan_speed) == null ? "—" : formatRate(metrics.aggregate_bag_duration_speed ?? metrics.aggregate_scan_speed)],
              ["Labor scan speed", metrics.labor_scan_speed == null ? "—" : formatRate(metrics.labor_scan_speed)],
              ["Raw / net minutes", `${metrics.raw_elapsed_minutes ?? metrics.elapsed_minutes ?? "—"} / ${metrics.net_elapsed_minutes ?? "—"}`],
              ["Average min/bag", metrics.average_minutes_per_bag ?? "—"],
              ["Average min/lb", metrics.average_minutes_per_pound ?? metrics.weighted_minutes_per_pound ?? "—"],
            ]} />
          </Box>
        </Box>
      </Box>
      {shown.missing_session ? (
        <Alert severity="warning" sx={{ mb: 1.25 }}>
          No work session is recorded. Completed bags stay visible and are not approved hours.
        </Alert>
      ) : null}
      {dayOnly ? (
        <Box sx={sectionSx}>
          <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Shift timeline</Typography>
          <EmployeeShiftSessions
            userId={shown.user_id}
            employee={shown.employee}
            date={date}
            canView
            canEdit={Boolean(canEditSessions)}
            onChanged={refresh}
            orders={detail?.orders || []}
            reference={reference}
          />
          {reference?.metrics ? (
            <Typography sx={{ fontSize: 12, color: "#64748b", mt: 0.75 }}>
              Raw scan duration stays the recorded start-to-completion time. Net folding duration deducts overlapping breaks, timed tasks, and non-folding sessions once. Labor scan speed counts overlapping bag intervals once. Approved productivity remains eligible pounds divided by eligible folding hours.
            </Typography>
          ) : null}
        </Box>
      ) : null}
      <Box sx={sectionSx}>
        <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Productivity approvals</Typography>
        {(shown.sessions || []).length === 0 ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>No recorded folding session.</Typography> : null}
        {(shown.sessions || []).map((row) => {
          const excluded = row.excluded || row.publication_status === "EXCLUDED";
          const approved = row.counts_toward_approved;
          const source = row.approval_source || (approved || excluded ? "Manual" : "Pending");
          return (
            <Box key={row.session_id} sx={{ borderTop: "1px solid #e6e8ef", py: 1 }}>
              <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={0.5}>
                <Typography sx={{ fontWeight: 800 }}>{formatFriendlyEtWall(row.start_time)} – {formatFriendlyEtWall(row.end_time)}</Typography>
                <Typography sx={{ fontSize: 13 }}>{excluded ? "Excluded" : approved ? "Approved" : "Pending"} · {source}</Typography>
              </Stack>
              <Typography sx={{ fontSize: 13 }}>
                Recorded {formatDurationHours(row.original_hours)} · Eligible {formatDurationHours(row.eligible_hours)} · {formatNumber(row.orders_completed)} bags · {formatNumber(row.reported_lbs)} lb · {formatRate(row.reported_rate)}
              </Typography>
              {canAdjust && dayOnly && editor?.id !== row.session_id ? (
                <Stack direction="row" spacing={0.75} sx={{ mt: 0.75, flexWrap: "wrap" }}>
                  {!approved && !excluded ? <Button size="small" variant="contained" onClick={() => setEditor({ id: row.session_id, action: "approve" })}>Approve</Button> : null}
                  {!excluded ? <Button size="small" color="warning" variant="outlined" onClick={() => setEditor({ id: row.session_id, action: "exclude" })}>Exclude</Button> : null}
                  {approved || excluded ? <Button size="small" onClick={() => setEditor({ id: row.session_id, action: "return" })}>Return to pending</Button> : null}
                </Stack>
              ) : null}
              {editor?.id === row.session_id ? (
                <ReasonBar
                  label={editor.action === "approve" ? "Approve" : editor.action === "exclude" ? "Exclude" : "Return"}
                  onCancel={() => setEditor(null)}
                  onSave={(reason) => saveSupervisorSessionDecision(row.session_id, { date, action: editor.action, remarks: reason, reason }).then((res) => {
                    setEditor(null);
                    if (onDecision) onDecision(res.data || { session_id: row.session_id, action: editor.action });
                    else refresh();
                  })}
                />
              ) : null}
              {(row.adjustments || []).filter((adjustment) => !adjustment.reversed_at).map((adjustment) => (
                <Stack key={adjustment.id} direction="row" justifyContent="space-between" alignItems="center" sx={{ mt: 0.5 }}>
                  <Typography sx={{ fontSize: 12 }}>{adjustment.kind === "exclude" ? "Excluded" : adjustment.kind}{remarksText(adjustment.reason) ? ` · ${remarksText(adjustment.reason)}` : ""}</Typography>
                  {canAdjust && dayOnly ? (
                    <Button size="small" onClick={() => reverseSupervisorAdjustment(adjustment.id, { reason: "Reversed from supervisor portal" }).then(refresh)}>
                      Reverse
                    </Button>
                  ) : null}
                </Stack>
              ))}
            </Box>
          );
        })}
      </Box>
      <Box sx={sectionSx}>
        <Typography sx={{ fontWeight: 800 }}>Internal daily rate</Typography>
        <Typography sx={{ fontSize: 13 }}>
          Calculated {formatRate(shown.calculated_rate)} · Pending calculated {shown.pending_lbs_per_hour == null ? "—" : formatRate(shown.pending_lbs_per_hour)} · Approved {formatRate(shown.reported_rate)} · Internal {formatRate(shown.internal_rate)}
          {shown.internal_rate_reason ? ` · ${shown.internal_rate_reason}` : ""}
        </Typography>
        <Typography sx={{ fontSize: 13 }}>
          Rinse adjustment {shown.rinse_adjustment_percent == null ? "0" : shown.rinse_adjustment_percent}%
          {" · "}Rinse reporting {formatRate(shown.rinse_reporting_rate)}
          {shown.rinse_reporting_adjusted ? " · adjusted" : ""}
          {" · "}{shown.rinse_publication_status || "draft"}
        </Typography>
        <Typography sx={{ fontSize: 12, color: "#64748b" }}>
          A Rinse reporting adjustment does not change approved productivity, the internal rate, or payroll.
        </Typography>
        <Typography sx={{ fontSize: 12, color: "#64748b" }}>
          An internal rate is for Supervisor reporting only. It does not change approved speed, Rinse, or payroll.
        </Typography>
        {canAdjust && dayOnly && !rateOpen ? (
          <Stack direction="row" spacing={1} sx={{ mt: 0.75 }}>
            <Button size="small" variant="outlined" onClick={() => setRateOpen(true)}>{shown.internal_rate != null ? "Change internal rate" : "Set internal rate"}</Button>
            {shown.internal_rate_adjustment_id ? (
              <Button size="small" onClick={() => reverseSupervisorAdjustment(shown.internal_rate_adjustment_id, { reason: "Reversed from supervisor portal" }).then(refresh)}>
                Reverse internal rate
              </Button>
            ) : null}
          </Stack>
        ) : null}
        {canAdjust && dayOnly ? (
          <RinseEmployeeAdjustment date={date} employee={shown} onSaved={refresh} onAdjusted={onReportingAdjusted} />
        ) : null}
        {rateOpen ? (
          <ReasonBar
            label="Save internal rate"
            rate={shown.internal_rate ?? ""}
            onCancel={() => setRateOpen(false)}
            onSave={(reason, value) => {
              const rate = Number(value);
              if (!String(value).trim() || !Number.isFinite(rate) || rate < 0) return Promise.reject(new Error("Enter a rate."));
              return createSupervisorAdjustment({
                date,
                kind: "internal_day_rate",
                reason,
                manual_rate: rate,
                explicit_zero_rate: rate === 0,
                employee_name: shown.employee,
                employee_user_id: shown.user_id,
              }).then(refresh);
            }}
          />
        ) : null}
      </Box>
      {canAdjust && dayOnly && (shown.sessions || []).length ? (
        <Box component="details" sx={sectionSx}>
          <Typography component="summary" sx={{ cursor: "pointer", fontWeight: 700 }}>Advanced session adjustments</Typography>
          <AdvancedAdjustments employee={shown} date={date} onSaved={refresh} />
        </Box>
      ) : null}
    </Box>
  );
}

function AdvancedAdjustments({ employee, date, onSaved }) {
  const [sessionId, setSessionId] = useState(employee.sessions?.[0]?.session_id || "");
  const [kind, setKind] = useState("eligible_duration");
  const [value, setValue] = useState("");
  const [role, setRole] = useState("SORT");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  return (
    <Stack component="form" spacing={1} sx={{ mt: 1 }} onSubmit={async (event) => {
      event.preventDefault();
      setError("");
      try {
        const body = { date, kind, reason, session_id: sessionId, employee_name: employee.employee, employee_user_id: employee.user_id };
        if (kind === "eligible_duration") body.eligible_hours = Number(value);
        if (kind === "eligible_percent") body.eligible_percent = Number(value);
        if (kind === "session_manual_rate") {
          body.manual_rate = Number(value);
          body.explicit_zero_rate = Number(value) === 0;
        }
        if (kind === "role_reallocation") {
          body.reallocated_hours = Number(value);
          body.reallocated_role_key = role;
        }
        await createSupervisorAdjustment(body);
        setReason("");
        await onSaved();
      } catch (err) {
        setError(err?.response?.data?.error || err?.message || "Could not save the adjustment");
      }
    }}>
      <TextField select size="small" label="Session" value={sessionId} onChange={(event) => setSessionId(event.target.value)}>
        {(employee.sessions || []).map((row) => <MenuItem key={row.session_id} value={row.session_id}>{row.session_id}</MenuItem>)}
      </TextField>
      <TextField select size="small" label="Adjustment" value={kind} onChange={(event) => setKind(event.target.value)}>
        <MenuItem value="eligible_duration">Eligible hours</MenuItem>
        <MenuItem value="eligible_percent">Eligible percent</MenuItem>
        <MenuItem value="role_reallocation">Move time to another role</MenuItem>
        <MenuItem value="session_manual_rate">Approved session rate</MenuItem>
      </TextField>
      <TextField size="small" label={kind === "role_reallocation" ? "Hours to move" : "Value"} value={value} onChange={(event) => setValue(event.target.value)} />
      {kind === "role_reallocation" ? (
        <TextField select size="small" label="Destination role" value={role} onChange={(event) => setRole(event.target.value)}>
          {["SORT", "WEIGH", "WASH", "DRY", "HD_OPERATOR", "HD_FOLDER", "GENERAL"].map((key) => (
            <MenuItem key={key} value={key}>{key}</MenuItem>
          ))}
        </TextField>
      ) : null}
      <TextField size="small" label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} />
      {error ? <Alert severity="error">{error}</Alert> : null}
      <Button type="submit" variant="outlined">Save advanced adjustment</Button>
    </Stack>
  );
}
