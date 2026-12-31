import { useMemo, useState } from "react";
import {
  Button,
  MenuItem,
  Stack,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import { formatDurationHours, formatNumber, formatRate } from "./supervisorFormat";
import { filterEmployees, sortEmployees } from "./supervisorPerformanceData";
import { employeeExceptions } from "./performanceSummary";

const SORTS = [
  ["employee", "Employee"],
  ["completed_bags", "Completed bags"],
  ["pounds", "Approved lb"],
  ["eligible_hours", "Eligible hours"],
  ["reported_rate", "Approved Productivity"],
  ["achievement_percent", "Target"],
];

const headSx = { fontWeight: 800, fontSize: 12, whiteSpace: "nowrap", bgcolor: "#f8fafc" };
const numSx = { fontSize: 13, textAlign: "right", fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" };

export default function SupervisorEmployeeTable({
  employees,
  statusLabel,
  onOpenDetails,
}) {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [role, setRole] = useState("all");
  const [sort, setSort] = useState({ key: "employee", direction: "asc" });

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
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>{rows.length} of {(employees || []).length} employees</Typography>
      </Stack>
      {role !== "folding" ? (
        <Typography sx={{ fontSize: 12, color: "#64748b" }}>
          Folding is the only role with a finalized productivity rate. Other roles appear on the shift timeline when a session is recorded.
        </Typography>
      ) : null}
      {!rows.length ? <Typography color="text.secondary">No employees match these filters.</Typography> : (
        <TableContainer component={Paper} elevation={0} sx={{ border: "1px solid", borderColor: "divider", borderRadius: 2 }}>
          <Table size="small" stickyHeader sx={{ minWidth: 980 }}>
            <TableHead>
              <TableRow>
                <TableCell sx={headSx}>Employee</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Completed</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Approved</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Pending</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Eligible hours</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Approved Productivity</TableCell>
                <TableCell sx={{ ...headSx, textAlign: "right" }}>Target</TableCell>
                <TableCell sx={headSx}>Status</TableCell>
                <TableCell sx={headSx}>Shift</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((employee) => {
                const flags = employeeExceptions(employee);
                const hours = employee.eligible_hours != null ? employee.eligible_hours : employee.recorded_attendance_hours;
                const openSession = (employee.sessions || []).some((session) => String(session.role_status || "").toLowerCase() === "open");
                return (
                  <TableRow
                    key={employee.user_id || employee.employee}
                    hover
                    sx={{ cursor: "pointer" }}
                    onClick={() => onOpenDetails?.(employee)}
                  >
                    <TableCell>
                      <Typography sx={{ fontWeight: 800, fontSize: 13 }}>{employee.payroll_name || employee.employee}</Typography>
                      <Typography sx={{ fontSize: 11, color: "#64748b" }}>
                        {employee.payroll_name && employee.employee && employee.payroll_name !== employee.employee ? `${employee.employee} · ` : ""}
                        {employee.role_label || (employee.productivity_status === "metrics_not_available" ? "Attendance or recorded activity" : "Folding")}
                      </Typography>
                    </TableCell>
                    <TableCell sx={numSx}>
                      {employee.completed_bags == null && employee.bags == null ? "—" : `${formatNumber(employee.completed_bags ?? employee.bags)} · ${formatNumber(employee.completed_pounds ?? employee.pounds)} lb`}
                    </TableCell>
                    <TableCell sx={numSx}>{`${formatNumber(employee.bags)} · ${formatNumber(employee.pounds)} lb`}</TableCell>
                    <TableCell sx={numSx}>{`${formatNumber(employee.pending_bags)} · ${formatNumber(employee.pending_pounds)} lb`}</TableCell>
                    <TableCell sx={numSx}>
                      {employee.eligible_hours != null
                        ? formatDurationHours(employee.eligible_hours)
                        : hours != null
                          ? `${formatDurationHours(hours)} attendance${employee.attendance_open ? " · open" : ""}`
                          : "—"}
                    </TableCell>
                    <TableCell sx={{ ...numSx, fontWeight: 700 }}>
                      {employee.reported_rate == null
                        ? (employee.pending_lbs_per_hour == null ? "—" : `${formatRate(employee.pending_lbs_per_hour)} pending`)
                        : formatRate(employee.reported_rate)}
                    </TableCell>
                    <TableCell sx={numSx}>{employee.achievement_percent != null ? `${employee.achievement_percent}%` : "—"}</TableCell>
                    <TableCell sx={{ fontSize: 12 }}>
                      {statusLabel(employee)}
                      {openSession ? " · Open session" : ""}
                      {flags.length ? ` · ${flags[0]}` : ""}
                    </TableCell>
                    <TableCell>
                      <Button
                        size="small"
                        variant="outlined"
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpenDetails?.(employee);
                        }}
                        sx={{ textTransform: "none" }}
                      >
                        Open shift
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Stack>
  );
}
