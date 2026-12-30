import { useEffect, useState } from "react";
import { Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { getSupervisorAttributionDestinations, postSupervisorAttributionMove } from "../api";

export default function SupervisorBagAttribution({ date, bag, destinations: provided, onAssigned }) {
  const [loaded, setLoaded] = useState([]);
  const [employee, setEmployee] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const destinations = provided || loaded;

  useEffect(() => {
    if (provided) return undefined;
    let cancelled = false;
    getSupervisorAttributionDestinations({ date })
      .then((res) => {
        if (!cancelled) setLoaded(res.data?.destinations || []);
      })
      .catch((err) => {
        if (!cancelled) setError(err?.response?.data?.error || err.message || "Could not load sessions");
      });
    return () => {
      cancelled = true;
    };
  }, [date, provided]);

  const selected = destinations.find((row) => row.employee === employee);
  const sessions = selected?.sessions || [];

  async function assign() {
    if (!employee || !sessionId || saving) return;
    const session = sessions.find((row) => row.session_id === sessionId);
    setSaving(true);
    setError("");
    try {
      await postSupervisorAttributionMove({
        date,
        date_et: date,
        bag_ids: [bag.bag_id],
        to_employee: employee,
        to_session_id: sessionId,
        to_segment_id: session?.segment_id,
        note: "Supervisor exception attribution. Scan times unchanged. Payroll hours not extended.",
      });
      onAssigned?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not assign the bag");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Stack spacing={0.5} sx={{ minWidth: 220 }}>
      <TextField
        select
        size="small"
        label="Employee"
        value={employee}
        onChange={(event) => {
          setEmployee(event.target.value);
          setSessionId("");
        }}
      >
        {destinations.map((row) => (
          <MenuItem key={row.employee} value={row.employee}>{row.employee_label || row.display_name || row.employee}</MenuItem>
        ))}
      </TextField>
      <TextField select size="small" label="Session" value={sessionId} onChange={(event) => setSessionId(event.target.value)} disabled={!employee}>
        {sessions.map((session) => (
          <MenuItem key={session.session_id} value={session.session_id}>
            {session.session_code || "Session"} · {session.time_range_label || session.session_id}
          </MenuItem>
        ))}
      </TextField>
      <Button size="small" variant="outlined" disabled={!employee || !sessionId || saving} onClick={assign} sx={{ textTransform: "none" }}>
        {saving ? "Assigning…" : "Assign to session"}
      </Button>
      <Typography sx={{ fontSize: 11, color: "#64748b" }}>
        Audited attribution only. Scan times stay unchanged. Payroll hours are not extended.
      </Typography>
      {error ? <Typography sx={{ fontSize: 12, color: "#b91c1c" }}>{error}</Typography> : null}
    </Stack>
  );
}
