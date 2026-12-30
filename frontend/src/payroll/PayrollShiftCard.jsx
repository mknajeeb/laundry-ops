import {
  Box,
  Button,
  Chip,
  Collapse,
  IconButton,
  MenuItem,
  Select,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import { formatEasternTimeShort, formatHoursDecimal } from "../utils/datetimeFormat";
import {
  CLASSIFICATION_OVERRIDE_OPTIONS,
  OT_WEEK_OPTIONS,
  classificationSelectValue,
  formatRecordClassificationLabel,
  rateOverrideInputValue,
} from "./payrollClassification";
import { formatPayrollMoney, formatPayrollRate } from "./timeRecordPayroll";
import { formatOnClockUnassignedNote } from "./timeRecordGaps";
import { approvalActionForRecord } from "./timeRecordApproval";
import { buildShiftTimeline } from "./shiftTimeline";
import ShiftSessionTimeline from "./ShiftSessionTimeline";

function statusLabel(st) {
  if (st === "pending_approval") return "Pending approval";
  if (st === "approved") return "Approved";
  if (st === "open") return "Open";
  if (st === "completed") return "Awaiting approval";
  return st || "—";
}

function statusColor(st) {
  if (st === "open") return "info";
  if (st === "approved") return "success";
  if (st === "pending_approval" || st === "completed") return "warning";
  return "default";
}

export default function PayrollShiftCard({
  record,
  expanded,
  onToggle,
  canApproveTime,
  otControlShown,
  rateEdit,
  recordCost,
  onApprove,
  onAddSession,
  onAddBreak,
  onEditShift,
  onDeleteShift,
  onEditSession,
  onDeleteSession,
  onEditBreak,
  onDeleteBreak,
  onAssignGap,
  onSplitSession,
  onClassificationChange,
  onRateChange,
  onRateBlur,
  onOtChange,
}) {
  const flags = buildShiftTimeline(record).flags;
  const approval = approvalActionForRecord(record, { canApprove: canApproveTime });
  const hoursColor = record.hours_level === "critical" ? "#b91c1c" : record.hours_level === "warning" ? "#c2410c" : "#0f172a";
  return (
    <Box
      sx={{
        border: "1px solid #e2e8f0",
        borderRadius: 2,
        bgcolor: "#fff",
        overflow: "hidden",
      }}
    >
      <Box
        sx={{
          display: "grid",
          gridTemplateColumns: { xs: "auto 1fr", md: "auto minmax(140px, 1.2fr) 1fr auto auto" },
          gap: 1,
          alignItems: "center",
          px: 1.25,
          py: 1,
        }}
      >
        <IconButton size="small" onClick={onToggle} aria-label={expanded ? "Collapse shift" : "Expand shift"}>
          <ExpandMoreIcon sx={{ transform: expanded ? "rotate(180deg)" : "none", transition: "transform 0.15s" }} />
        </IconButton>
        <Box sx={{ minWidth: 0 }}>
          <Typography sx={{ fontSize: 14, fontWeight: 800, lineHeight: 1.2 }} noWrap>
            {record.worker_name}
          </Typography>
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>
            {record.work_date} · {formatEasternTimeShort(record.clock_in_at)} – {record.clock_out_at ? formatEasternTimeShort(record.clock_out_at) : "Open"}
          </Typography>
        </Box>
        <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap sx={{ gridColumn: { xs: "1 / -1", md: "auto" } }}>
          <Chip size="small" label={statusLabel(record.status)} color={statusColor(record.status)} />
          {flags.openSession ? <Chip size="small" color="info" variant="outlined" label="Open session" /> : null}
          {flags.openBreak || record.has_open_break ? <Chip size="small" color="error" variant="outlined" label="Open break" /> : null}
          {flags.overlap || (record.segment_break_conflicts || []).length ? (
            <Chip size="small" color="warning" variant="outlined" label="Overlap" />
          ) : null}
          {flags.unallocated || formatOnClockUnassignedNote(record) ? (
            <Chip size="small" variant="outlined" label="Unallocated time" />
          ) : null}
        </Stack>
        <Box sx={{ textAlign: { xs: "left", md: "right" } }}>
          <Typography sx={{ fontSize: 16, fontWeight: 800, color: hoursColor, fontVariantNumeric: "tabular-nums" }}>
            {formatHoursDecimal(record.approved_hours)} h
          </Typography>
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>{formatPayrollMoney(record.row_total)}</Typography>
        </Box>
        <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap justifyContent="flex-end">
          {approval.action === "approve" ? (
            <Button size="small" color="success" variant="contained" onClick={onApprove} sx={{ textTransform: "none", fontWeight: 700 }}>
              Approve
            </Button>
          ) : null}
          <Button size="small" variant="outlined" onClick={onAddSession} sx={{ textTransform: "none" }}>
            Add session
          </Button>
          <Button
            size="small"
            variant="outlined"
            onClick={onAddBreak}
            disabled={record.status === "open" || !record.clock_out_at}
            sx={{ textTransform: "none" }}
          >
            Add break
          </Button>
          <Button size="small" onClick={onEditShift} sx={{ textTransform: "none" }}>
            Edit
          </Button>
        </Stack>
      </Box>
      {approval.reason ? (
        <Typography sx={{ px: 1.5, pb: 1, fontSize: 12, color: "#64748b" }}>{approval.reason}</Typography>
      ) : null}
      <Collapse in={expanded} unmountOnExit>
        <Box sx={{ px: 1.25, pb: 1.25, borderTop: "1px solid #f1f5f9" }}>
          <Stack direction={{ xs: "column", md: "row" }} spacing={1.5} sx={{ py: 1 }}>
            <Box sx={{ minWidth: 180 }}>
              <Typography sx={{ fontSize: 11, fontWeight: 700, color: "#64748b" }}>Classification</Typography>
              <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{formatRecordClassificationLabel(record)}</Typography>
              <Select
                size="small"
                variant="standard"
                value={classificationSelectValue(record)}
                onChange={(e) => onClassificationChange?.(e.target.value)}
                sx={{ fontSize: 12, maxWidth: 200 }}
              >
                {CLASSIFICATION_OVERRIDE_OPTIONS.map((opt) => (
                  <MenuItem key={opt.value || "default"} value={opt.value}>
                    {opt.label}
                  </MenuItem>
                ))}
              </Select>
            </Box>
            <Box>
              <Typography sx={{ fontSize: 11, fontWeight: 700, color: "#64748b" }}>Rate override</Typography>
              <Stack direction="row" spacing={0.5} alignItems="center">
                <Typography sx={{ fontSize: 12 }}>$</Typography>
                <TextField
                  size="small"
                  variant="standard"
                  placeholder="profile"
                  value={rateEdit?.row?.id === record.id ? rateEdit.value : rateOverrideInputValue(record)}
                  onChange={(e) => onRateChange?.(e.target.value)}
                  onBlur={onRateBlur}
                  inputProps={{ inputMode: "decimal", style: { width: 56, fontSize: 12 } }}
                />
                <Typography sx={{ fontSize: 12 }}>/ hr · {formatPayrollRate(record.regular_rate)}</Typography>
              </Stack>
            </Box>
            <Box>
              <Typography sx={{ fontSize: 11, fontWeight: 700, color: "#64748b" }}>Overtime</Typography>
              {otControlShown ? (
                <Select
                  size="small"
                  variant="standard"
                  value={record.ot_week_mode === "disable_ot" ? "disable_ot" : "default"}
                  onChange={(e) => onOtChange?.(e.target.value)}
                  sx={{ fontSize: 12, maxWidth: 180 }}
                  disabled={!record.payroll_week_start}
                >
                  {OT_WEEK_OPTIONS.map((opt) => (
                    <MenuItem key={opt.value} value={opt.value}>
                      {opt.label}
                    </MenuItem>
                  ))}
                </Select>
              ) : (
                <Typography sx={{ fontSize: 12 }}>{record.ot_week_mode === "disable_ot" ? "Disabled this week" : "Weekly rule"}</Typography>
              )}
            </Box>
            <Box>
              <Typography sx={{ fontSize: 11, fontWeight: 700, color: "#64748b" }}>Payable</Typography>
              <Typography sx={{ fontSize: 12 }}>
                {record.payable_composition
                  ? `${formatHoursDecimal(record.payable_composition.payable_hours)} = ${formatHoursDecimal(record.payable_composition.elapsed_hours)} − ${formatHoursDecimal(record.payable_composition.break_hours)} breaks`
                  : `${formatHoursDecimal(record.approved_hours)} h`}
              </Typography>
              {recordCost?.total_employer_cost != null ? (
                <Typography sx={{ fontSize: 12, color: "#64748b" }}>
                  Employer {formatPayrollMoney(recordCost.total_employer_cost, { allowZero: true })}
                </Typography>
              ) : null}
            </Box>
            <Button size="small" color="error" onClick={onDeleteShift} sx={{ textTransform: "none", alignSelf: "flex-start" }}>
              Delete shift
            </Button>
          </Stack>
          <ShiftSessionTimeline
            record={record}
            onEditSession={onEditSession}
            onDeleteSession={onDeleteSession}
            onEditBreak={onEditBreak}
            onDeleteBreak={onDeleteBreak}
            onAssignGap={onAssignGap}
            onSplitSession={onSplitSession}
          />
        </Box>
      </Collapse>
    </Box>
  );
}
