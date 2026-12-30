import { useState } from "react";
import { Alert, Box, Button, Chip, Stack, Typography } from "@mui/material";
import { getSupervisorEmployeeActivity } from "../api";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";
import { scanOutsideSessions } from "./scanSessionMatch";

export default function EmployeeDayActivity({ employee, userId, date, records, onTasks }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function load() {
    setOpen(true);
    if (data || loading) return;
    setLoading(true);
    try {
      const res = await getSupervisorEmployeeActivity({ date, employee, user_id: userId });
      setData(res.data);
      setError(
        res.data?.identity_status === "unmatched" || res.data?.identity_status === "mapped_without_rinse_name"
          ? "This employee has no mapped production scan name. Scans were not matched by a guessed name."
          : "",
      );
      onTasks?.(res.data?.tasks || []);
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || "Could not load scans and tasks");
    } finally {
      setLoading(false);
    }
  }

  if (!open) {
    return (
      <Button size="small" onClick={load} sx={{ textTransform: "none", alignSelf: "flex-start" }}>
        Scan chronology and tasks
      </Button>
    );
  }

  function collapse() {
    setOpen(false);
  }

  const scans = data?.scans || [];
  const tasks = data?.tasks || [];
  const outside = scans.filter((scan) => scanOutsideSessions(scan, records)).length;

  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      <Button size="small" onClick={collapse} sx={{ textTransform: "none", alignSelf: "flex-start" }}>
        Hide scan chronology and tasks
      </Button>
      {loading ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>Loading scans and tasks…</Typography> : null}
      {error ? <Alert severity="error">{error}</Alert> : null}
      {data ? (
        <>
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>{data.task_duration_note}</Typography>
          {outside ? <Chip size="small" color="warning" label={`${outside} scans outside recorded role sessions`} sx={{ alignSelf: "flex-start" }} /> : null}
          <Typography sx={{ fontSize: 12, color: "#64748b" }}>
            Captured scans: weighing {data.stage_counts?.weighing || 0}, sorting {data.stage_counts?.sorting || 0}, washing {data.stage_counts?.washing || 0}, drying {data.stage_counts?.drying || 0}, folding {data.stage_counts?.folder || 0}. These counts are not productivity rates.
          </Typography>
          <Typography sx={{ fontWeight: 800, fontSize: 13 }}>Scan chronology</Typography>
          {!scans.length ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>No production scans for this employee on {date}.</Typography> : null}
          {scans.map((scan, index) => (
            <Box key={`${scan.bag_id || "scan"}-${index}`} sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "140px 1fr auto" }, gap: 0.5, fontSize: 12 }}>
              <Typography sx={{ fontSize: 12 }}>{formatFriendlyEtWall(scan.time_et)}</Typography>
              <Typography sx={{ fontSize: 12 }}>{scan.stage_label || scan.stage} · {scan.bag_id || "No bag"} · {scan.employee}</Typography>
              {scanOutsideSessions(scan, records) ? <Chip size="small" color="warning" variant="outlined" label="Outside session" /> : <span />}
            </Box>
          ))}
          <Typography sx={{ fontWeight: 800, fontSize: 13 }}>Tasks</Typography>
          {!tasks.length ? <Typography sx={{ fontSize: 13, color: "#64748b" }}>No tasks assigned for this employee on {date}.</Typography> : null}
          {tasks.map((task) => (
            <Box key={task.assignment_key || task.task} sx={{ fontSize: 12 }}>
              <Typography sx={{ fontSize: 13, fontWeight: 700 }}>{task.task}</Typography>
              <Typography sx={{ fontSize: 12, color: "#64748b" }}>
                {task.status || "—"}
                {task.duration_known
                  ? ` · ${formatFriendlyEtWall(task.started_at)} – ${formatFriendlyEtWall(task.ended_at)}`
                  : " · Actual duration is not recorded"}
              </Typography>
            </Box>
          ))}
        </>
      ) : null}
    </Stack>
  );
}
