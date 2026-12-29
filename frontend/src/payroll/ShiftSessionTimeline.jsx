import { Box, Button, Chip, Stack, Typography } from "@mui/material";
import { formatEasternTimeShort, formatHoursDecimal } from "../utils/datetimeFormat";
import { buildShiftTimeline } from "./shiftTimeline";

function stamp(raw, open) {
  if (open && (raw == null || raw === "")) return "Open";
  return formatEasternTimeShort(raw);
}

function tone(kind, open) {
  if (kind === "gap") return { bg: "#fff7ed", border: "#fdba74", label: "#9a3412" };
  if (kind === "break") return { bg: open ? "#fef2f2" : "#fffbeb", border: open ? "#fca5a5" : "#fcd34d", label: "#92400e" };
  if (kind === "task") return { bg: "#f5f3ff", border: "#c4b5fd", label: "#5b21b6" };
  return { bg: open ? "#eff6ff" : "#f8fafc", border: open ? "#93c5fd" : "#e2e8f0", label: "#0f172a" };
}

export default function ShiftSessionTimeline({
  record,
  onEditSession,
  onDeleteSession,
  onEditBreak,
  onDeleteBreak,
}) {
  const { events, flags } = buildShiftTimeline(record);
  if (!events.length) {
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
        const colors = tone(event.kind, event.open);
        const hours = event.durationSeconds != null ? formatHoursDecimal(event.durationSeconds / 3600) : "—";
        return (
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
                      ? "Task with recorded start and end"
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
              {event.kind === "session" ? (
                <>
                  <Button size="small" onClick={() => onEditSession?.(event.source)} sx={{ textTransform: "none", minWidth: 0 }}>
                    Edit
                  </Button>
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
        );
      })}
    </Stack>
  );
}
