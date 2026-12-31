import { useEffect, useState } from "react";
import { Alert, Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { getTaUsers, reviewSupervisorIdentity } from "../api";

export default function SupervisorUnmappedMapping({ names, bagUnmapped, onSaved }) {
  const [people, setPeople] = useState([]);
  const [choice, setChoice] = useState({});
  const [action, setAction] = useState({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState("");

  useEffect(() => {
    getTaUsers()
      .then((res) => setPeople(Array.isArray(res.data) ? res.data : res.data?.users || []))
      .catch(() => setPeople([]));
  }, []);

  async function save(rinseName) {
    const kind = action[rinseName] || "map";
    const userId = choice[rinseName];
    if (kind === "map" && !userId) {
      setError("Choose an existing employee, or classify the name as external or unresolved.");
      return;
    }
    setSaving(rinseName);
    setError("");
    try {
      await reviewSupervisorIdentity({
        rinse_user_name: rinseName,
        action: kind,
        user_id: kind === "map" ? Number(userId) : undefined,
      });
      onSaved?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not save the mapping");
    } finally {
      setSaving("");
    }
  }

  return (
    <Paper elevation={0} sx={{ border: "1px solid", borderColor: "divider", borderRadius: 2, p: 1.5, bgcolor: "#fff" }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.5 }}>Unmapped scan names</Typography>
      <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1 }}>
        Completed-bag unmapped count is {bagUnmapped || 0}. Classify a name only after review. External identities stay in scan chronology and leave this exception list.
      </Typography>
      {error ? <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert> : null}
      {(names || []).map((row) => (
        <Stack key={row.rinse_name} direction={{ xs: "column", md: "row" }} spacing={1} sx={{ mb: 1 }} alignItems={{ md: "center" }}>
          <Typography sx={{ minWidth: 220, fontSize: 13, fontWeight: 700 }}>
            {row.rinse_name} · {row.scan_count} scans
          </Typography>
          <TextField
            select
            size="small"
            label="Classification"
            value={action[row.rinse_name] || "map"}
            onChange={(event) => setAction((current) => ({ ...current, [row.rinse_name]: event.target.value }))}
            sx={{ minWidth: 200 }}
          >
            <MenuItem value="map">Map to existing employee</MenuItem>
            <MenuItem value="external">External / Non-employee</MenuItem>
            <MenuItem value="unresolved">Unresolved</MenuItem>
          </TextField>
          {(action[row.rinse_name] || "map") === "map" ? (
            <TextField
              select
              size="small"
              label="Existing employee"
              value={choice[row.rinse_name] || ""}
              onChange={(event) => setChoice((current) => ({ ...current, [row.rinse_name]: event.target.value }))}
              sx={{ minWidth: 220 }}
            >
              {people.map((person) => {
                const id = person.washpro_user_id || person.user_id || person.id;
                const label = person.display_name || person.name || person.username || id;
                return <MenuItem key={id} value={String(id)}>{label}</MenuItem>;
              })}
            </TextField>
          ) : null}
          <Button size="small" variant="outlined" disabled={saving === row.rinse_name} onClick={() => save(row.rinse_name)} sx={{ textTransform: "none" }}>
            {saving === row.rinse_name ? "Saving" : "Save"}
          </Button>
        </Stack>
      ))}
    </Paper>
  );
}
