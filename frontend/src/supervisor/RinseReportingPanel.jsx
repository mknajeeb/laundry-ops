import { useState } from "react";
import { Alert, Box, Button, Stack, TextField, Typography } from "@mui/material";
import {
  approveSupervisorRinseReporting,
  getSupervisorRinseReportingPreview,
  saveSupervisorRinseReportingAdjustment,
} from "../api";
import { formatRate } from "./supervisorFormat";

export default function RinseReportingPanel({ date, reporting, canAdjust, onChanged }) {
  const [percent, setPercent] = useState("");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const status = reporting?.publication_status || "draft";

  async function saveBulk() {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await saveSupervisorRinseReportingAdjustment({ date, percent, reason });
      setPercent("");
      setReason("");
      onChanged?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not save the reporting adjustment");
    } finally {
      setSaving(false);
    }
  }

  async function loadPreview() {
    setError("");
    try {
      const res = await getSupervisorRinseReportingPreview({ date });
      setPreview(res.data);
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
      onChanged?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not approve the reporting preview");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Box sx={{ border: "1px solid #e6e8ef", borderRadius: 2, p: 1.5, bgcolor: "#fff" }}>
      <Typography sx={{ fontWeight: 800 }}>Rinse reporting</Typography>
      <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1 }}>
        Status {status}. Adjusted reporting rates stay separate from approved productivity, internal rates, and payroll.
        External Rinse access and publishing stay disabled pending approval.
      </Typography>
      {reporting?.exception_count ? (
        <Alert severity="warning" sx={{ mb: 1 }}>
          {reporting.exception_count} outstanding exception(s) remain visible on this preview.
        </Alert>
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
    </Box>
  );
}
