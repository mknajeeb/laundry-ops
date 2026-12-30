import { useEffect, useState } from "react";
import { Alert, Button, MenuItem, Paper, Stack, TextField, Typography } from "@mui/material";
import { getTaUsers, upsertFoldingUserMapping } from "../api";

export default function SupervisorUnmappedMapping({ names, bagUnmapped, onSaved }) {
  const [people, setPeople] = useState([]);
  const [choice, setChoice] = useState({});
  const [error, setError] = useState("");
  const [saving, setSaving] = useState("");

  useEffect(() => {
    getTaUsers()
      .then((res) => setPeople(Array.isArray(res.data) ? res.data : res.data?.users || []))
      .catch(() => setPeople([]));
  }, []);

  async function save(rinseName) {
    const userId = choice[rinseName];
    if (!userId) {
      setError("Choose an existing employee. A new employee record is not created here.");
      return;
    }
    setSaving(rinseName);
    setError("");
    try {
      await upsertFoldingUserMapping({ rinse_user_name: rinseName, user_id: Number(userId) });
      onSaved?.();
    } catch (err) {
      setError(err?.response?.data?.error || err.message || "Could not save the mapping");
    } finally {
      setSaving("");
    }
  }

  return (
    <Paper elevation={0} sx={{ border: "1px solid", borderColor: "divider", borderRadius: 2, p: 2, bgcolor: "#fff" }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 800, mb: 0.5 }}>Unmapped production scan names</Typography>
      <Typography sx={{ fontSize: 12, color: "#64748b", mb: 1 }}>
        These scan names have no employee id. Completed-bag unmapped count is {bagUnmapped || 0} because a completed bag can still be attributed by the folding employee name.
        Map a name only to an existing employee. Uncertain identities are not merged automatically.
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
            label="Existing employee"
            value={choice[row.rinse_name] || ""}
            onChange={(event) => setChoice((current) => ({ ...current, [row.rinse_name]: event.target.value }))}
            sx={{ minWidth: 240 }}
          >
            {people.map((person) => {
              const id = person.washpro_user_id || person.user_id || person.id;
              const label = person.display_name || person.name || person.username || id;
              return <MenuItem key={id} value={String(id)}>{label}</MenuItem>;
            })}
          </TextField>
          <Button size="small" variant="outlined" disabled={saving === row.rinse_name} onClick={() => save(row.rinse_name)} sx={{ textTransform: "none" }}>
            {saving === row.rinse_name ? "Saving" : "Save mapping"}
          </Button>
        </Stack>
      ))}
      <Typography sx={{ fontSize: 12 }}>
        <a href="/performance/user-mapping">Open the full employee mapping page</a>
      </Typography>
    </Paper>
  );
}
