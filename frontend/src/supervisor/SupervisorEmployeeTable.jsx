import { useMemo, useState } from "react";
import {
  Box,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TableSortLabel,
  MenuItem,
  TextField,
  Typography,
} from "@mui/material";
import { formatNumber, formatRate } from "./supervisorFormat";
import { filterEmployees, sortEmployees } from "./supervisorPerformanceData";

const COLUMNS = [
  ["employee", "Employee"],
  ["completed_bags", "Completed bags"],
  ["bags", "Approved bags"],
  ["pounds", "Approved lb"],
  ["eligible_hours", "Approved hours"],
  ["reported_rate", "Approved speed"],
  ["pending_bags", "Pending bags"],
  ["pending_pounds", "Pending lb"],
  ["excluded_bags", "Excluded bags"],
  ["outside_session_bags", "Outside session"],
  ["achievement_percent", "Vs target"],
];

function cell(employee, key) {
  if (key === "employee") return employee.employee;
  if (key === "reported_rate") return formatRate(employee.reported_rate);
  if (key === "achievement_percent") return employee.achievement_percent != null ? `${employee.achievement_percent}%` : "—";
  return formatNumber(employee[key]);
}

export default function SupervisorEmployeeTable({ employees, onOpen, statusLabel }) {
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState({ key: "employee", direction: "asc" });
  const rows = useMemo(
    () => sortEmployees(filterEmployees(employees, search), sort.key, sort.direction),
    [employees, search, sort],
  );

  function chooseSort(key) {
    setSort((current) => ({
      key,
      direction: current.key === key ? (current.direction === "asc" ? "desc" : "asc") : key === "employee" ? "asc" : "desc",
    }));
  }

  return (
    <Stack spacing={1}>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1} alignItems={{ sm: "center" }}>
        <TextField size="small" type="search" label="Find employee" value={search} onChange={(event) => setSearch(event.target.value)} />
        <TextField
          select
          size="small"
          label="Sort"
          value={`${sort.key}:${sort.direction}`}
          onChange={(event) => {
            const [key, direction] = event.target.value.split(":");
            setSort({ key, direction });
          }}
          sx={{ display: { xs: "flex", md: "none" }, minWidth: 180 }}
        >
          {COLUMNS.flatMap(([key, label]) => [
            <MenuItem key={`${key}:asc`} value={`${key}:asc`}>{label} · low to high</MenuItem>,
            <MenuItem key={`${key}:desc`} value={`${key}:desc`}>{label} · high to low</MenuItem>,
          ])}
        </TextField>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>{rows.length} of {(employees || []).length} employees</Typography>
      </Stack>
      {!rows.length ? <Typography color="text.secondary">No folding employees in this view.</Typography> : null}
      <Stack spacing={1} sx={{ display: { xs: "flex", md: "none" } }}>
        {rows.map((employee) => (
          <Box
            key={`${employee.user_id}-${employee.employee}`}
            onClick={() => onOpen(employee)}
            sx={{ border: "1px solid #e2e8f0", borderRadius: 1.5, p: 1.25, bgcolor: employee.missing_session ? "#fff7ed" : "#fff", cursor: "pointer" }}
          >
            <Stack direction="row" justifyContent="space-between" spacing={1}>
              <Typography sx={{ fontWeight: 800 }}>{employee.employee}</Typography>
              <Typography sx={{ fontSize: 12, fontWeight: 700, textAlign: "right" }}>{statusLabel(employee)}</Typography>
            </Stack>
            <Typography sx={{ mt: 0.5, fontSize: 14, fontWeight: 700 }}>
              {formatNumber(employee.completed_bags ?? employee.bags)} completed · {formatNumber(employee.bags)} approved · {formatNumber(employee.pending_bags)} pending · {formatNumber(employee.excluded_bags)} excluded
            </Typography>
            <Typography sx={{ fontSize: 12, color: "#64748b" }}>
              {formatRate(employee.reported_rate)} · {formatNumber(employee.outside_session_bags)} outside session
              {employee.internal_rate != null ? ` · internal ${formatRate(employee.internal_rate)}` : ""}
            </Typography>
          </Box>
        ))}
      </Stack>
      <Box sx={{ overflowX: "auto", display: { xs: "none", md: "block" } }}>
        <Table size="small" sx={{ minWidth: 1100 }}>
          <TableHead>
            <TableRow>
              {COLUMNS.map(([key, label]) => (
                <TableCell key={key} sortDirection={sort.key === key ? sort.direction : false} sx={{ fontWeight: 800 }}>
                  <TableSortLabel active={sort.key === key} direction={sort.key === key ? sort.direction : "asc"} onClick={() => chooseSort(key)}>
                    {label}
                  </TableSortLabel>
                </TableCell>
              ))}
              <TableCell sx={{ fontWeight: 800 }}>Status</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((employee) => (
              <TableRow key={`${employee.user_id}-${employee.employee}`} hover onClick={() => onOpen(employee)} sx={{ cursor: "pointer" }}>
                {COLUMNS.map(([key]) => (
                  <TableCell key={key}>
                    {cell(employee, key)}
                    {key === "employee" && employee.missing_session ? (
                      <Typography sx={{ fontSize: 12, color: "#b45309" }}>
                        {formatNumber(employee.review_bags)} completed bags · no work session
                      </Typography>
                    ) : null}
                    {key === "reported_rate" && employee.internal_rate != null ? (
                      <Typography sx={{ fontSize: 12, color: "#64748b" }}>Internal {formatRate(employee.internal_rate)}</Typography>
                    ) : null}
                  </TableCell>
                ))}
                <TableCell>{statusLabel(employee)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Box>
    </Stack>
  );
}
