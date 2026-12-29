import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Box,
  Button,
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
import {
  createSupervisorAdjustment,
  getSupervisorEmployee,
  getSupervisorEmployeeQuality,
  reverseSupervisorAdjustment,
  saveSupervisorSessionDecision,
} from "../api";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";
import { CATEGORIES, formatNumber, formatRate } from "./supervisorFormat";
import { filterOrders, referenceRate } from "./supervisorPerformanceData";

const sectionSx = { border: "1px solid #e6e8ef", borderRadius: 2, p: 1.25, mb: 1.25 };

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

function ReasonBar({ label, onSave, onCancel, rate }) {
  const [reason, setReason] = useState("");
  const [value, setValue] = useState(rate ?? "");
  const [error, setError] = useState("");
  return (
    <Stack component="form" spacing={1} sx={{ mt: 1 }} onSubmit={async (event) => {
      event.preventDefault();
      if (!reason.trim()) return;
      setError("");
      try {
        await onSave(reason.trim(), value);
        onCancel();
      } catch (err) {
        setError(err?.response?.data?.error || err?.response?.data?.reason || err?.response?.data?.status || err?.message || "Could not save");
      }
    }}>
      {rate !== undefined ? (
        <TextField size="small" label="Internal rate (lb/hr)" value={value} onChange={(event) => setValue(event.target.value)} />
      ) : null}
      <TextField size="small" label={`${label} reason`} required value={reason} onChange={(event) => setReason(event.target.value)} />
      {error ? <Alert severity="error">{error}</Alert> : null}
      <Stack direction="row" spacing={1}>
        <Button type="submit" size="small" variant="contained">{label}</Button>
        <Button size="small" onClick={onCancel}>Cancel</Button>
      </Stack>
    </Stack>
  );
}

export default function SupervisorEmployeeDrawer({ employee, date, period, canAdjust, onChanged, onClose }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [category, setCategory] = useState("all");
  const [editor, setEditor] = useState(null);
  const [rateOpen, setRateOpen] = useState(false);
  const [qualityHistory, setQualityHistory] = useState({ userId: null, rows: [] });
  const dayOnly = period === "day";

  useEffect(() => {
    if (!dayOnly) return undefined;
    const controller = new AbortController();
    getSupervisorEmployee(
      { date, user_id: employee.user_id, employee: employee.employee },
      { signal: controller.signal },
    )
      .then((res) => {
        if (!controller.signal.aborted) setDetail(res.data);
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.code === "ERR_CANCELED") return;
        setError(err?.response?.data?.error || err?.message || "Could not load this employee");
      });
    return () => controller.abort();
  }, [date, dayOnly, employee.employee, employee.user_id]);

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

  const shown = dayOnly && detail?.employee ? detail.employee : employee;
  const orders = useMemo(() => filterOrders(dayOnly ? detail?.orders || [] : [], category), [detail, category, dayOnly]);
  const first = detail?.first_completion_at || shown.first_completion_at;
  const last = detail?.last_completion_at || shown.last_completion_at;
  const spanRate = referenceRate(detail?.order_pounds ?? shown.completed_pounds, first, last);

  async function refresh() {
    await onChanged();
    if (!dayOnly) return;
    const res = await getSupervisorEmployee({ date, user_id: employee.user_id, employee: employee.employee });
    setDetail(res.data);
    setError("");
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
          ["Approved hours", formatNumber(shown.eligible_hours)],
          ["Approved speed", formatRate(shown.reported_rate)],
          ["Calculated speed", formatRate(shown.calculated_rate)],
        ]} />
      </Box>
      <Box sx={sectionSx}>
        <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Folding completions</Typography>
        <Facts items={[
          ["First verified completion", formatFriendlyEtWall(first)],
          ["Last verified completion", formatFriendlyEtWall(last)],
          ["Reference-only rate", spanRate == null ? "—" : formatRate(spanRate)],
        ]} />
        <Typography sx={{ fontSize: 12, color: "#64748b", mt: 0.75 }}>
          First and last completion times stay visible when no folding session is recorded. The reference rate is not approved hours and is omitted when there is only one completion.
        </Typography>
      </Box>
      {shown.missing_session ? (
        <Alert severity="warning" sx={{ mb: 1.25 }}>
          No work session is recorded. Completed bags stay visible and are not approved hours.
        </Alert>
      ) : null}
      <Box sx={sectionSx}>
        <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Sessions</Typography>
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
                Recorded {formatNumber(row.original_hours)} h · Eligible {formatNumber(row.eligible_hours)} h · {formatNumber(row.orders_completed)} bags · {formatNumber(row.reported_lbs)} lb · {formatRate(row.reported_rate)}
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
                  onSave={(reason) => saveSupervisorSessionDecision(row.session_id, { date, action: editor.action, reason }).then(refresh)}
                />
              ) : null}
              {(row.adjustments || []).filter((adjustment) => !adjustment.reversed_at).map((adjustment) => (
                <Stack key={adjustment.id} direction="row" justifyContent="space-between" alignItems="center" sx={{ mt: 0.5 }}>
                  <Typography sx={{ fontSize: 12 }}>{adjustment.kind}: {adjustment.reason}</Typography>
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
          Calculated {formatRate(shown.calculated_rate)} · Internal {formatRate(shown.internal_rate)}
          {shown.internal_rate_reason ? ` · ${shown.internal_rate_reason}` : ""}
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
      {dayOnly && (detail?.outside_session_orders || []).length ? (
        <Box sx={sectionSx}>
          <Typography sx={{ fontWeight: 800, mb: 0.75 }}>Completed outside a recorded session</Typography>
          <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1 }}>
            These bags are completed work. They stay separate from session totals and are not approved hours.
          </Typography>
          <OrderTable orders={detail.outside_session_orders} />
        </Box>
      ) : null}
      {dayOnly ? (
        <Box sx={sectionSx}>
          <Stack direction={{ xs: "column", sm: "row" }} justifyContent="space-between" spacing={1} sx={{ mb: 1 }}>
            <Typography sx={{ fontWeight: 800 }}>Completed orders</Typography>
            <TextField select size="small" label="Show" value={category} onChange={(event) => setCategory(event.target.value)} sx={{ minWidth: 180 }}>
              <MenuItem value="all">All</MenuItem>
              {CATEGORIES.map(([key, label]) => <MenuItem key={key} value={key}>{label}</MenuItem>)}
            </TextField>
          </Stack>
          {!detail ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>Loading orders…</Typography> : null}
          {detail && !orders.length ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>No orders in this view.</Typography> : null}
          {orders.length ? <OrderTable orders={orders} /> : null}
        </Box>
      ) : null}
      {canAdjust && dayOnly && (shown.sessions || []).length ? (
        <Box component="details" sx={sectionSx}>
          <Typography component="summary" sx={{ cursor: "pointer", fontWeight: 700 }}>Advanced session adjustments</Typography>
          <AdvancedAdjustments employee={shown} date={date} onSaved={refresh} />
        </Box>
      ) : null}
    </Box>
  );
}

function OrderTable({ orders }) {
  return (
    <Box sx={{ overflowX: "auto" }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            {["Bag", "Order", "Completed", "Lb", "Session", "Status"].map((label) => <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>)}
          </TableRow>
        </TableHead>
        <TableBody>
          {orders.map((bag) => (
            <TableRow key={bag.bag_id}>
              <TableCell>{bag.bag_id}</TableCell>
              <TableCell>{bag.order_instance_id || bag.order_id || "—"}</TableCell>
              <TableCell>{formatFriendlyEtWall(bag.completion_at)}</TableCell>
              <TableCell>{formatNumber(bag.pounds)}</TableCell>
              <TableCell>{bag.session_id || "—"}</TableCell>
              <TableCell>{bag.classification_reason || bag.primary_category}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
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
