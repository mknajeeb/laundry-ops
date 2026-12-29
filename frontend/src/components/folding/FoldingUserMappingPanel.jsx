import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import {
  deleteFoldingUserMapping,
  getTaUsers,
  listFoldingUserMappings,
  reviewRinseIdentity,
  upsertFoldingUserMapping,
} from "../../api";

const CLASSIFICATION_LABELS = {
  unresolved: "Unresolved",
  employee_candidate: "Possible employee",
  external_rinse: "External Rinse personnel",
  test_account: "Test account",
  other_non_employee: "Other non-employee",
};

export default function FoldingUserMappingPanel() {
  const [mappings, setMappings] = useState([]);
  const [unmatched, setUnmatched] = useState([]);
  const [audit, setAudit] = useState([]);
  const [taUsers, setTaUsers] = useState([]);
  const [rinseName, setRinseName] = useState("");
  const [userId, setUserId] = useState("");
  const [notes, setNotes] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const [reviewReady, setReviewReady] = useState(true);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const [mapRes, taRes] = await Promise.all([
        listFoldingUserMappings({ review: 1, days: 14 }),
        getTaUsers(),
      ]);
      setMappings(mapRes.data?.mappings || []);
      setUnmatched(mapRes.data?.unmatched || []);
      setAudit(mapRes.data?.audit || []);
      setReviewReady(mapRes.data?.review_table_ready !== false);
      setTaUsers(taRes.data || []);
    } catch (e) {
      setMessage(e?.response?.data?.error || e?.message || "Failed to load mappings");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const employeeOptions = useMemo(
    () => (taUsers || []).map((u) => ({
      id: u.washpro_user_id || u.user_id || u.id,
      label: `${u.display_name || `${u.first_name || ""} ${u.last_name || ""}`.trim() || u.username || u.email || "Employee"} (#${u.washpro_user_id || u.user_id || u.id})`,
    })),
    [taUsers],
  );

  const save = async () => {
    if (!rinseName || !userId) return;
    try {
      await upsertFoldingUserMapping({
        rinse_user_name: rinseName,
        user_id: Number(userId),
        notes: notes || undefined,
      });
      setRinseName("");
      setUserId("");
      setNotes("");
      setMessage("");
      await load();
    } catch (e) {
      setMessage(e?.response?.data?.error || "Could not save mapping");
    }
  };

  const classify = async (row, classification) => {
    try {
      await reviewRinseIdentity({
        rinse_user_name: row.rinse_user_name,
        classification,
        notes: row.notes || undefined,
      });
      await load();
    } catch (e) {
      setMessage(e?.response?.data?.error || "Could not save the review");
    }
  };

  const remove = async (row) => {
    try {
      await deleteFoldingUserMapping(row.id);
      await load();
    } catch (e) {
      setMessage(e?.response?.data?.error || "Could not delete mapping");
    }
  };

  return (
    <Paper id="folding-user-mapping" sx={{ p: 2, mb: 3, border: "1px solid", borderColor: "divider" }}>
      <Typography variant="subtitle1" fontWeight={800} gutterBottom>
        Rinse identity mapping
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Scan names are reviewed before they are linked to an employee. A name is not treated as one of our employees until a manager confirms the mapping to that employee’s record.
      </Typography>
      {message ? <Alert severity="error" sx={{ mb: 2 }} onClose={() => setMessage("")}>{message}</Alert> : null}
      {!reviewReady ? (
        <Alert severity="warning" sx={{ mb: 2 }}>Identity review storage is not installed yet. Confirmed mappings can still be saved.</Alert>
      ) : null}
      <Typography variant="subtitle2" fontWeight={800} sx={{ mb: 1 }}>Unmatched scan names</Typography>
      <Table size="small" sx={{ mb: 2 }}>
        <TableHead>
          <TableRow>
            <TableCell>Rinse name</TableCell>
            <TableCell>Scans</TableCell>
            <TableCell>Days</TableCell>
            <TableCell>Review</TableCell>
            <TableCell>Map to employee</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {unmatched.length === 0 ? (
            <TableRow><TableCell colSpan={5} align="center">No unmatched scan names in the last 14 days.</TableCell></TableRow>
          ) : unmatched.map((row) => (
            <TableRow key={row.rinse_user_name}>
              <TableCell>{row.rinse_user_name}</TableCell>
              <TableCell>{row.scan_count}</TableCell>
              <TableCell>{row.scan_days}</TableCell>
              <TableCell>
                <Select
                  size="small"
                  value={row.classification || "unresolved"}
                  onChange={(e) => classify(row, e.target.value)}
                  sx={{ minWidth: 180 }}
                >
                  {Object.entries(CLASSIFICATION_LABELS).map(([value, label]) => (
                    <MenuItem key={value} value={value}>{label}</MenuItem>
                  ))}
                </Select>
              </TableCell>
              <TableCell>
                <Button size="small" onClick={() => setRinseName(row.rinse_user_name)} disabled={["external_rinse", "test_account", "other_non_employee"].includes(row.classification)}>
                  Use this name
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2} alignItems="flex-end" flexWrap="wrap" mb={2}>
        <TextField
          size="small"
          label="Rinse user name"
          value={rinseName}
          onChange={(e) => setRinseName(e.target.value)}
          sx={{ minWidth: 220 }}
        />
        <FormControl size="small" sx={{ minWidth: 260 }} disabled={loading}>
          <InputLabel>Employee</InputLabel>
          <Select label="Employee" value={userId} onChange={(e) => setUserId(e.target.value)}>
            <MenuItem value=""><em>Select…</em></MenuItem>
            {employeeOptions.map((u) => (
              <MenuItem key={u.id} value={String(u.id)}>{u.label}</MenuItem>
            ))}
          </Select>
        </FormControl>
        <TextField
          size="small"
          label="Notes"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          sx={{ minWidth: 160 }}
        />
        <Button variant="contained" onClick={save} disabled={!rinseName || !userId || loading}>
          Confirm mapping
        </Button>
      </Stack>
      <Typography variant="subtitle2" fontWeight={800} sx={{ mb: 1 }}>Confirmed mappings</Typography>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Rinse name</TableCell>
            <TableCell>Employee</TableCell>
            <TableCell>Active</TableCell>
            <TableCell>Notes</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {mappings.length === 0 ? (
            <TableRow><TableCell colSpan={5} align="center">No mappings yet.</TableCell></TableRow>
          ) : mappings.map((row) => (
            <TableRow key={row.id}>
              <TableCell>{row.rinse_user_name}</TableCell>
              <TableCell>{row.display_name || row.username || row.user_id}</TableCell>
              <TableCell>{row.active ? "Yes" : "No"}</TableCell>
              <TableCell>{row.notes || "—"}</TableCell>
              <TableCell align="right">
                <Button size="small" color="error" onClick={() => remove(row)}>Remove</Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Typography variant="subtitle2" fontWeight={800} sx={{ mt: 2, mb: 1 }}>Audit history</Typography>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>When</TableCell>
            <TableCell>Action</TableCell>
            <TableCell>Record</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {audit.length === 0 ? (
            <TableRow><TableCell colSpan={3} align="center">No mapping changes recorded yet.</TableCell></TableRow>
          ) : audit.map((row) => (
            <TableRow key={row.id}>
              <TableCell>{String(row.created_at || "").replace("T", " ").slice(0, 19)}</TableCell>
              <TableCell>{row.action}</TableCell>
              <TableCell>{row.entity_id}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Paper>
  );
}
