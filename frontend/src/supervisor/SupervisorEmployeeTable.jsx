import { useMemo, useState } from "react";
import {
  Box,
  Button,
  Chip,
  Collapse,
  IconButton,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import { formatNumber, formatRate } from "./supervisorFormat";
import { filterEmployees, sortEmployees } from "./supervisorPerformanceData";
import { employeeExceptions } from "./performanceSummary";

const SORTS = [
  ["employee", "Employee"],
  ["completed_bags", "Completed bags"],
  ["pounds", "Approved lb"],
  ["eligible_hours", "Role hours"],
  ["reported_rate", "Approved speed"],
  ["achievement_percent", "Target"],
];

export default function SupervisorEmployeeTable({
  employees,
  statusLabel,
  date,
  canViewSessions,
  canEditSessions,
  onOpenDetails,
  onSessionsChanged,
}) {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [role, setRole] = useState("all");
  const [sort, setSort] = useState({ key: "employee", direction: "asc" });
  const [expanded, setExpanded] = useState(() => new Set());

  const rows = useMemo(() => {
    let next = filterEmployees(employees, search);
    if (status === "pending") next = next.filter((row) => Number(row.pending_bags) > 0 || Number(row.pending_hours) > 0);
    if (status === "missing") next = next.filter((row) => row.missing_session || row.session_status === "missing_session");
    if (status === "below") next = next.filter((row) => row.below_target);
    if (status === "review") next = next.filter((row) => row.review_required || row.missing_session);
    if (status === "unavailable") next = next.filter((row) => row.productivity_status === "metrics_not_available" || row.productivity_status === "no_eligible_production");
    if (role === "folding") next = next.filter((row) => row.productivity_status === "finalized" || row.productivity_status === "pending" || Number(row.bags) > 0 || Number(row.pending_bags) > 0 || Number(row.session_count) > 0);
    return sortEmployees(next, sort.key, sort.direction);
  }, [employees, search, status, sort, role]);

  function toggle(id) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <Stack spacing={1}>
      <Stack direction={{ xs: "column", md: "row" }} spacing={1} alignItems={{ md: "center" }}>
        <TextField size="small" type="search" label="Find employee" value={search} onChange={(event) => setSearch(event.target.value)} />
        <TextField select size="small" label="Role" value={role} onChange={(event) => setRole(event.target.value)} sx={{ minWidth: 140 }}>
          <MenuItem value="folding">Folding</MenuItem>
          <MenuItem value="all">All recorded roles</MenuItem>
        </TextField>
        <TextField select size="small" label="Status" value={status} onChange={(event) => setStatus(event.target.value)} sx={{ minWidth: 160 }}>
          <MenuItem value="all">All statuses</MenuItem>
          <MenuItem value="pending">Pending approval</MenuItem>
          <MenuItem value="missing">Missing session</MenuItem>
          <MenuItem value="below">Below target</MenuItem>
          <MenuItem value="review">Needs review</MenuItem>
          <MenuItem value="unavailable">No finalized rate</MenuItem>
        </TextField>
        <TextField
          select
          size="small"
          label="Sort"
          value={`${sort.key}:${sort.direction}`}
          onChange={(event) => {
            const [key, direction] = event.target.value.split(":");
            setSort({ key, direction });
          }}
          sx={{ minWidth: 180 }}
        >
          {SORTS.flatMap(([key, label]) => [
            <MenuItem key={`${key}:asc`} value={`${key}:asc`}>{label} · low to high</MenuItem>,
            <MenuItem key={`${key}:desc`} value={`${key}:desc`}>{label} · high to low</MenuItem>,
          ])}
        </TextField>
        <Button size="small" variant="outlined" onClick={() => setExpanded(new Set(rows.map((row) => row.user_id || row.employee)))} sx={{ textTransform: "none" }}>
          Expand all
        </Button>
        <Button size="small" variant="outlined" onClick={() => setExpanded(new Set())} disabled={!expanded.size} sx={{ textTransform: "none" }}>
          Collapse all
        </Button>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>{rows.length} of {(employees || []).length} employees</Typography>
      </Stack>
      {role !== "folding" ? (
        <Typography sx={{ fontSize: 12, color: "#64748b" }}>
          Folding is the only role with a finalized productivity rate. Other roles appear on the shift timeline when a session is recorded.
        </Typography>
      ) : null}
      {!rows.length ? <Typography color="text.secondary">No employees match these filters.</Typography> : null}
      {rows.map((employee) => {
        const id = employee.user_id || employee.employee;
        const open = expanded.has(id);
        const flags = employeeExceptions(employee);
        return (
          <Box key={id} sx={{ border: "1px solid #e2e8f0", borderRadius: 2, bgcolor: "#fff" }}>
            <Box
              sx={{
                display: "grid",
                gridTemplateColumns: { xs: "auto 1fr", md: "auto minmax(140px, 1.2fr) repeat(5, minmax(72px, 1fr))" },
                gap: 1,
                alignItems: "center",
                px: 1,
                py: 1,
              }}
            >
              <IconButton size="small" aria-label={open ? "Collapse employee" : "Expand employee"} onClick={() => toggle(id)}>
                <ExpandMoreIcon sx={{ transform: open ? "rotate(180deg)" : "none" }} />
              </IconButton>
              <Box sx={{ minWidth: 0 }}>
                <Typography sx={{ fontWeight: 800 }} noWrap>{employee.payroll_name || employee.employee}</Typography>
                <Typography sx={{ fontSize: 12, color: "#64748b" }}>
                  {employee.payroll_name && employee.employee && employee.payroll_name !== employee.employee ? `${employee.employee} · ` : ""}
                  {employee.role_label || (employee.productivity_status === "metrics_not_available" ? "Attendance or recorded activity" : "Folding")}
                  {employee.scan_count != null ? ` · ${employee.scan_count} scans` : ""}
                  {employee.task_count != null ? ` · ${employee.task_count} tasks` : ""}
                </Typography>
              </Box>
              <Typography sx={{ fontSize: 13 }}>{employee.completed_bags == null && employee.bags == null ? "—" : `${formatNumber(employee.completed_bags ?? employee.bags)} bags · ${formatNumber(employee.completed_pounds ?? employee.pounds)} lb`}</Typography>
              <Typography sx={{ fontSize: 13 }}>{employee.eligible_hours != null ? `${formatNumber(employee.eligible_hours)} h` : employee.recorded_attendance_hours != null ? `${formatNumber(employee.recorded_attendance_hours)} h attendance` : "—"}</Typography>
              <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{employee.reported_rate == null ? "—" : formatRate(employee.reported_rate)}</Typography>
              <Typography sx={{ fontSize: 13 }}>{employee.achievement_percent != null ? `${employee.achievement_percent}%` : "—"}</Typography>
              <Typography sx={{ fontSize: 12, color: "#475569", gridColumn: { md: "2 / -1" } }}>
                Calculated {employee.calculated_rate == null ? "—" : formatRate(employee.calculated_rate)}
                {" · "}Approved {employee.reported_rate == null ? "—" : formatRate(employee.reported_rate)}
                {" · "}Internal {employee.internal_rate == null ? "—" : formatRate(employee.internal_rate)}
                {" · "}Rinse adjustment {employee.rinse_adjustment_percent == null ? "0" : employee.rinse_adjustment_percent}%
                {" · "}Rinse reporting {employee.rinse_reporting_rate == null ? "—" : formatRate(employee.rinse_reporting_rate)}
                {employee.rinse_reporting_adjusted ? " · adjusted" : ""}
                {" · "}{employee.rinse_publication_status || "draft"}
              </Typography>
              <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
                <Chip size="small" label={statusLabel(employee)} />
                {flags.filter((flag) => !String(statusLabel(employee) || "").includes(flag)).slice(0, 2).map((flag) => (
                  <Chip key={flag} size="small" variant="outlined" label={flag} />
                ))}
              </Stack>
            </Box>
            <Collapse in={open} unmountOnExit>
              <Box sx={{ px: 1.25, pb: 1.25, borderTop: "1px solid #f1f5f9" }}>
                <Stack direction="row" spacing={1} sx={{ py: 1 }} flexWrap="wrap" useFlexGap>
                  <Typography sx={{ fontSize: 13 }}>Approved {formatNumber(employee.bags)} bags · {formatNumber(employee.pounds)} lb</Typography>
                  <Typography sx={{ fontSize: 13 }}>Pending {formatNumber(employee.pending_bags)} bags · {formatNumber(employee.pending_pounds)} lb</Typography>
                  <Button size="small" variant="contained" onClick={() => onOpenDetails?.(employee)} sx={{ textTransform: "none" }}>Open shift</Button>
                </Stack>
              </Box>
            </Collapse>
          </Box>
        );
      })}
    </Stack>
  );
}
