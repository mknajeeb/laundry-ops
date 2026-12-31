import { Box, Button, Chip, Stack, Tooltip, Typography } from "@mui/material";
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import { formatEasternTimeShort, formatHoursDecimal } from "../utils/datetimeFormat";
import { formatDurationSeconds } from "../supervisor/supervisorFormat";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";
import { placeOrdersOnTimeline, referenceForBag } from "../supervisor/timelineOrders";
import { buildShiftTimeline } from "./shiftTimeline";

function scanFlagColor(flag) {
  if (flag === "implausible") return "#fef3c7";
  if (flag === "missing_start" || flag === "missing_completion") return "#e2e8f0";
  if (flag === "overlapping") return "#ffedd5";
  if (flag === "reversed") return "#fee2e2";
  if (flag === "duplicate_start" || flag === "duplicate_completion") return "#ede9fe";
  return "#f1f5f9";
}

function scanFlagHelp(flag, scan) {
  if (flag === "implausible") {
    const violation = scan?.threshold_violation;
    if (violation?.bound === "minimum") {
      return `Actual duration ${Math.round((violation.actual_seconds || 0) / 60)} min is below the ${violation.threshold_minutes} min minimum. Thresholds use absolute start-to-completion time, not bag weight or minutes per pound. The bag can still be completed production. This duration is left out of scan-reference totals.`;
    }
    if (violation?.bound === "maximum" && violation?.basis !== "minutes_per_pound") {
      return `Actual duration ${Math.round((violation.actual_seconds || 0) / 60)} min is above the ${violation.threshold_minutes} min maximum. Thresholds use absolute start-to-completion time, not bag weight or minutes per pound. The bag can still be completed production. This duration is left out of scan-reference totals.`;
    }
    if (violation?.basis === "minutes_per_pound") {
      return `Actual ${violation.actual_minutes_per_pound} min/lb is ${violation.bound === "minimum" ? "below" : "above"} the ${violation.threshold_minutes_per_pound} min/lb ${violation.bound}. Absolute duration safeguards still apply. The bag can still be completed production.`;
    }
    return "Elapsed start-to-completion time is outside the configured folding duration bounds. The bag can still be completed production. This duration is left out of scan-reference totals.";
  }
  if (flag === "missing_start") return "No verified folding start scan was found. Duration is not calculated and the bag is left out of scan-reference totals.";
  if (flag === "missing_completion") return "No verified folding completion scan was found after the start. A production completion timestamp is not a folding completion scan. Duration is not calculated and the bag is left out of scan-reference totals.";
  if (flag === "reversed") return "Completion scans exist, but none occur after the start. Duration is not treated as reliable.";
  if (flag === "overlapping") {
    const others = (scan?.overlap_with || []).map((row) => `${row.bag_id} ${row.start_at || ""}–${row.completion_at || ""} (${Math.round((row.overlap_seconds || 0) / 60)} min)`);
    return others.length
      ? `This interval overlaps ${others.join("; ")}. Adjacent intervals are not overlapping. Individual bag rates stay. Aggregate bag-duration speed sums those durations. Labor scan speed counts the overlapping time once.`
      : "This valid start-to-completion interval overlaps another bag for the same employee. Reference totals still use the recorded interval.";
  }
  if (flag === "duplicate_start") return "More than one start scan of the same purpose was recorded. The chronology start is still used.";
  if (flag === "duplicate_completion") return "More than one completion scan of the same purpose was recorded. The first valid completion after start is still used.";
  return "Scan timing flag. Completed production is not automatically invalidated.";
}

function stamp(raw, open) {
  if (open && (raw == null || raw === "")) return "Open";
  return formatEasternTimeShort(raw);
}

function tone(event) {
  if (event.overlap) return { bg: "#fef2f2", border: "#f87171", label: "#991b1b" };
  if (event.kind === "gap") return { bg: "#fff7ed", border: "#fdba74", label: "#9a3412" };
  if (event.kind === "break") return { bg: event.open ? "#fef2f2" : "#fffbeb", border: event.open ? "#fca5a5" : "#fcd34d", label: "#92400e" };
  if (event.kind === "task") return { bg: "#f5f3ff", border: "#c4b5fd", label: "#5b21b6" };
  if (event.folding) return { bg: "#ecfeff", border: "#22d3ee", label: "#0e7490" };
  if (event.miscellaneous) return { bg: "#f8fafc", border: "#94a3b8", label: "#334155" };
  return { bg: event.open ? "#eff6ff" : "#f8fafc", border: event.open ? "#93c5fd" : "#e2e8f0", label: "#0f172a" };
}

export default function ShiftSessionTimeline({
  record,
  onEditSession,
  onDeleteSession,
  onEditBreak,
  onDeleteBreak,
  onAssignGap,
  onSplitSession,
  orders,
  reference,
  humanDurations = false,
  conflictSegmentIds = [],
}) {
  const timeline = buildShiftTimeline(record);
  const placed = orders ? placeOrdersOnTimeline(timeline.events, orders, record) : { events: timeline.events, loose: [] };
  const conflictIds = new Set((conflictSegmentIds || []).map((id) => String(id)));
  const { events, flags } = {
    events: placed.events.map((event) => (
      event.kind === "session" && conflictIds.has(String(event.source?.id))
        ? { ...event, overlap: true, conflict: true }
        : event
    )),
    flags: timeline.flags,
  };
  if (!events.length && !(placed.loose || []).length) {
    return (
      <Typography sx={{ fontSize: 13, color: "#64748b" }}>
        No role sessions or breaks are recorded on this shift.
      </Typography>
    );
  }
  return (
    <Stack spacing={0.75}>
      <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
        {flags.overlap ? <Chip size="small" color="warning" label="Overlapping sessions" /> : null}
        {flags.unallocated ? <Chip size="small" color="warning" variant="outlined" label="Unallocated time" /> : null}
        {flags.openSession ? <Chip size="small" color="info" variant="outlined" label="Open session" /> : null}
        {flags.openBreak ? <Chip size="small" color="warning" variant="outlined" label="Open break" /> : null}
        {!(record?.role_segments || []).length ? <Chip size="small" color="warning" variant="outlined" label="Missing session" /> : null}
      </Stack>
      {events.map((event) => {
        const colors = tone(event);
        const hours = event.durationKnown === false ? "—" : event.durationSeconds != null ? (humanDurations ? formatDurationSeconds(event.durationSeconds) : formatHoursDecimal(event.durationSeconds / 3600)) : "—";
        const bagRows = event.orders || [];
        return (
          <Box key={event.key}>
          <Box
            key={event.key}
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr", sm: "minmax(120px, 1.2fr) 88px 88px 64px auto" },
              gap: 0.75,
              alignItems: "center",
              px: 1,
              py: 0.75,
              borderRadius: 1.5,
              bgcolor: colors.bg,
              border: `1px solid ${colors.border}`,
            }}
          >
            <Box>
              <Typography sx={{ fontSize: 13, fontWeight: 800, color: colors.label }}>{event.label}</Typography>
              <Typography sx={{ fontSize: 11, color: "#64748b" }}>
                {event.kind === "break"
                  ? event.open
                    ? "Open break — not deducted"
                    : event.deducted
                      ? "Completed break — deducted"
                      : "Break"
                  : event.kind === "gap"
                    ? "On the clock with no role"
                    : event.kind === "task"
                      ? event.durationKnown === false
                        ? `${event.source?.status || "Task"} · actual duration is not recorded`
                        : event.overlapsSession
                        ? `Task · ${event.source?.status || "recorded"} · overlaps a role session, not additional paid time`
                        : `Task · ${event.source?.status || "recorded"}`
                      : event.miscellaneous
                        ? "Paid time, not production productivity"
                        : event.conflict
                          ? "Conflicting session"
                          : event.overlap
                          ? "Overlapping session"
                          : event.folding
                            ? "Folding session"
                            : event.open
                              ? "Open session"
                              : "Role session"}
              </Typography>
            </Box>
            <Typography sx={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>{stamp(event.startRaw)}</Typography>
            <Typography sx={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>
              {event.open ? "Open" : stamp(event.endRaw)}
            </Typography>
            <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{hours}</Typography>
            <Stack direction="row" spacing={0.5} justifyContent={{ xs: "flex-start", sm: "flex-end" }}>
              {event.kind === "gap" && onAssignGap ? (
                <Button size="small" variant="outlined" onClick={() => onAssignGap(event)} sx={{ textTransform: "none", minWidth: 0 }}>
                  Assign role
                </Button>
              ) : null}
              {event.kind === "session" ? (
                <>
                  <Button size="small" onClick={() => onEditSession?.(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                    Edit
                  </Button>
                  {onSplitSession && event.endRaw ? (
                    <Button size="small" onClick={() => onSplitSession(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                      Split
                    </Button>
                  ) : null}
                  <Button size="small" color="error" onClick={() => onDeleteSession?.(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                    Delete
                  </Button>
                </>
              ) : null}
              {event.kind === "break" ? (
                <>
                  <Button size="small" onClick={() => onEditBreak?.(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                    {event.open ? "Close" : "Edit"}
                  </Button>
                  <Button size="small" color="error" onClick={() => onDeleteBreak?.(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                    Delete
                  </Button>
                </>
              ) : null}
            </Stack>
          </Box>
          {bagRows.map((order) => {
            const scan = referenceForBag(reference, order.bag_id);
            const minutes = scan?.duration_seconds != null ? (scan.duration_seconds / 60).toFixed(1) : "—";
            const netMinutes = scan?.net_duration_seconds != null ? (scan.net_duration_seconds / 60).toFixed(1) : minutes;
            const perPound = scan?.duration_seconds != null && Number(order.pounds) > 0
              ? ((scan.duration_seconds / 60) / Number(order.pounds)).toFixed(2)
              : "—";
            const bagSpeed = scan?.valid && scan?.duration_seconds && Number(order.pounds) > 0
              ? (Number(order.pounds) / (scan.duration_seconds / 3600)).toFixed(1)
              : null;
            return (
              <Box
                key={`${event.key}-${order.bag_id}`}
                sx={{
                  ml: 1.5,
                  mt: 0.5,
                  px: 1,
                  py: 0.5,
                  borderRadius: 1,
                  bgcolor: order.exception ? "#fff7ed" : "#fff",
                  border: `1px solid ${order.exception ? "#fdba74" : "#e2e8f0"}`,
                }}
              >
                <Typography sx={{ fontSize: 12, fontWeight: 700 }}>
                  {order.bag_id} · {order.order_instance_id || order.order_id || "No order number"} · {order.pounds ?? "—"} lb
                </Typography>
                <Typography sx={{ fontSize: 11, color: "#64748b" }}>
                  Folding start {scan?.start_at ? formatFriendlyEtWall(scan.start_at) : "not recorded"}
                  {" · "}Folding completion {scan?.completion_at ? formatFriendlyEtWall(scan.completion_at) : "not recorded"}
                  {scan?.completion_at ? "" : ` · Production completed ${formatFriendlyEtWall(order.completion_at)}`}
                  {" · "}{minutes} min raw
                  {scan?.non_folding_deduction_seconds ? ` · ${netMinutes} min net` : ""}
                  {" · "}{perPound} min/lb
                  {bagSpeed ? ` · ${bagSpeed} lb/hr bag rate` : ""}
                  {scan?.valid && !(scan?.flags || []).length ? (
                    <Tooltip title="Valid start-to-completion pair. This duration is included in scan-reference totals and does not change approved productivity.">
                      <Box component="span" sx={{ ml: 0.5, px: 0.5, borderRadius: 0.5, bgcolor: "#dcfce7", color: "#166534" }}>
                        valid
                        <InfoOutlinedIcon sx={{ fontSize: 12, ml: 0.25, verticalAlign: "text-bottom" }} />
                      </Box>
                    </Tooltip>
                  ) : null}
                  {(scan?.flags || []).map((flag) => (
                    <Tooltip key={flag} title={scanFlagHelp(flag, scan)}>
                      <Box component="span" sx={{ ml: 0.5, px: 0.5, borderRadius: 0.5, bgcolor: scanFlagColor(flag), color: "#334155" }}>
                        {flag.replaceAll("_", " ")}
                        <InfoOutlinedIcon sx={{ fontSize: 12, ml: 0.25, verticalAlign: "text-bottom" }} />
                      </Box>
                    </Tooltip>
                  ))}
                </Typography>
                {order.exception ? <Typography sx={{ fontSize: 11, color: "#9a3412" }}>{order.exception}. Correct the role or session time. Scan times stay unchanged.</Typography> : null}
              </Box>
            );
          })}
          </Box>
        );
      })}
      {(placed.loose || []).map((order) => (
        <Box key={`loose-${order.bag_id}`} sx={{ px: 1, py: 0.5, borderRadius: 1, bgcolor: "#fff7ed", border: "1px solid #fdba74" }}>
          <Typography sx={{ fontSize: 12, fontWeight: 700 }}>{order.bag_id} · {formatFriendlyEtWall(order.completion_at)}</Typography>
          <Typography sx={{ fontSize: 11, color: "#9a3412" }}>{order.exception || "Outside a recorded interval"}. Correct the role or session time. Scan times stay unchanged.</Typography>
        </Box>
      ))}
    </Stack>
  );
}
