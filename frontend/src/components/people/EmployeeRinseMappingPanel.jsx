import { useCallback, useEffect, useState } from "react";
import { Alert, Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { listFoldingUserMappings, upsertFoldingUserMapping } from "../../api";

export default function EmployeeRinseMappingPanel({ userId }) {
  const [mappings, setMappings] = useState([]);
  const [unmatched, setUnmatched] = useState([]);
  const [rinseName, setRinseName] = useState("");
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    if (!userId) return;
    try {
      const res = await listFoldingUserMappings({ review: 1, days: 14 });
      setMappings((res.data?.mappings || []).filter((row) => Number(row.user_id) === Number(userId)));
      setUnmatched(res.data?.unmatched || []);
    } catch (e) {
      setMessage(e?.response?.data?.error || "Could not load Rinse mappings");
    }
  }, [userId]);

  useEffect(() => {
    if (!userId) return undefined;
    const controller = new AbortController();
    listFoldingUserMappings({ review: 1, days: 14 }, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        setMappings((res.data?.mappings || []).filter((row) => Number(row.user_id) === Number(userId)));
        setUnmatched(res.data?.unmatched || []);
      })
      .catch((e) => {
        if (controller.signal.aborted || e?.code === "ERR_CANCELED") return;
        setMessage(e?.response?.data?.error || "Could not load Rinse mappings");
      });
    return () => controller.abort();
  }, [userId]);

  if (!userId) {
    return (
      <Typography variant="body2" color="text.secondary">
        Save the employee first, then confirm any Rinse scan name that belongs to this person.
      </Typography>
    );
  }

  return (
    <Stack spacing={1}>
      <Typography variant="subtitle2" fontWeight={800}>Rinse scan names</Typography>
      <Typography variant="body2" color="text.secondary">
        Confirm a scan name only when it belongs to this employee. Unmatched names stay unassigned until reviewed.
      </Typography>
      {message ? <Alert severity="error">{message}</Alert> : null}
      {mappings.length === 0 ? (
        <Typography variant="body2">No confirmed Rinse name for this employee.</Typography>
      ) : mappings.map((row) => (
        <Typography key={row.id} variant="body2">{row.rinse_user_name}</Typography>
      ))}
      <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
        <TextField
          select
          size="small"
          label="Unmatched Rinse name"
          value={rinseName}
          onChange={(e) => setRinseName(e.target.value)}
          sx={{ minWidth: 220 }}
        >
          <MenuItem value="">Select…</MenuItem>
          {unmatched.map((row) => (
            <MenuItem key={row.rinse_user_name} value={row.rinse_user_name}>{row.rinse_user_name}</MenuItem>
          ))}
        </TextField>
        <Button
          variant="outlined"
          disabled={!rinseName}
          onClick={async () => {
            try {
              await upsertFoldingUserMapping({ rinse_user_name: rinseName, user_id: Number(userId) });
              setRinseName("");
              setMessage("");
              await load();
            } catch (e) {
              setMessage(e?.response?.data?.error || "Could not confirm mapping");
            }
          }}
        >
          Confirm mapping
        </Button>
      </Stack>
    </Stack>
  );
}
