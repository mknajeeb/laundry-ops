import { useState } from "react";
import { Alert, Box, Button, Collapse, Paper, Stack, TextField, Typography } from "@mui/material";
import {
  approveSupervisorRinseReporting,
  saveSupervisorRinseReportingAdjustment,
} from "../api";
import { formatRate } from "./supervisorFormat";
import { previewFromDay } from "./dayOverlay";

export default function RinseReportingPanel({ date, day, reporting, canAdjust, onAdjusted, onApproved, onOpenException }) {
  const [percent, setPercent] = useState("");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [open, setOpen] = useState(false);
  const status = reporting?.publication_status || "draft";
  const exceptions = reporting?.exceptions || [];

  async function saveBulk() {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await saveSupervisorRinseReportingAdjustment({ date, percent, reason });
      setPercent("");
      setReason("");
      onAdjusted?.({ percent, reason });
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not save the reporting adjustment");
    } finally {
      setSaving(false);
    }
  }

  async function loadPreview() {
    setError("");
    try {
      setPreview(previewFromDay(day));
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not load the publication preview");
    }
  }

  async function approve() {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await approveSupervisorRinseReporting({ date, reason });
      setReason("");
      onApproved?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not approve the reporting preview");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Paper elevation={0} sx={{ border: "1px solid", borderColor: "divider", borderRadius: 2, p: 2, bgcolor: "#fff" }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={1}>
        <Box>
          <Typography variant="subtitle1" sx={{ fontWeight: 800 }}>Rinse reporting</Typography>
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>
            Status {status}. {reporting?.exception_count || 0} outstanding reporting exception(s). Publishing stays disabled.
          </Typography>
        </Box>
        <Button size="small" onClick={() => setOpen((value) => !value)} sx={{ textTransform: "none" }}>
          {open ? "Hide" : "Show"}
        </Button>
      </Stack>
      <Collapse in={open}>
      <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1, mt: 1 }}>
        Outstanding Rinse reporting exceptions are pending folding sessions, outside-session bags, and employees with completed bags but no folding session.
        These counts overlap other Supervisor follow-up lists and are not added to them.
      </Typography>
      {exceptions.length ? (
        <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
          {exceptions.map((item) => (
            <Button
              key={item.kind}
              size="small"
              variant="outlined"
              onClick={() => onOpenException?.(item.kind)}
              sx={{ textTransform: "none" }}
            >
              {item.kind === "pending_sessions" ? "Pending sessions" : item.kind === "outside_session" ? "Outside-session bags" : item.kind === "missing_session" ? "Missing sessions" : item.kind}
              {" "}{item.count}
            </Button>
          ))}
        </Stack>
      ) : null}
      {error ? <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert> : null}
      {canAdjust ? (
        <Stack direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mb: 1 }}>
          <TextField size="small" label="Bulk adjustment %" value={percent} onChange={(event) => setPercent(event.target.value)} />
          <TextField size="small" label="Rationale" value={reason} onChange={(event) => setReason(event.target.value)} sx={{ minWidth: 220 }} />
          <Button size="small" variant="outlined" disabled={saving} onClick={saveBulk} sx={{ textTransform: "none" }}>
            {saving ? "Saving" : "Save bulk adjustment"}
          </Button>
          <Button size="small" variant="outlined" onClick={loadPreview} sx={{ textTransform: "none" }}>Publication preview</Button>
          <Button size="small" variant="contained" disabled={saving} onClick={approve} sx={{ textTransform: "none" }}>
            Approve for Rinse Dashboard
          </Button>
          <Button size="small" variant="outlined" disabled sx={{ textTransform: "none" }}>Publish to Rinse</Button>
        </Stack>
      ) : null}
      {reporting?.bulk_percent ? (
        <Typography sx={{ fontSize: 13 }}>
          Bulk adjustment {reporting.bulk_percent}%{reporting.bulk_reason ? ` · ${reporting.bulk_reason}` : ""}
        </Typography>
      ) : null}
      {preview ? (
        <Stack spacing={0.5} sx={{ mt: 1 }}>
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>{preview.note}</Typography>
          {(preview.employees || []).map((row) => (
            <Typography key={row.user_id || row.employee} sx={{ fontSize: 13 }}>
              {row.employee}: approved {formatRate(row.approved_rate)} · adjustment {row.rinse_adjustment_percent}% · Rinse reporting {formatRate(row.rinse_reporting_rate)}
              {row.adjusted ? " · adjusted" : ""}
            </Typography>
          ))}
        </Stack>
      ) : null}
      </Collapse>
    </Paper>
  );
}
