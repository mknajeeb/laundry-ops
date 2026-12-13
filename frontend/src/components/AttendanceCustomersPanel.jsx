import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Chip,
  Paper,
  Stack,
  Switch,
  TextField,
  Typography,
} from "@mui/material";
import {
  getAttendanceRoleCustomers,
  patchAttendanceRoleCustomer,
  postAttendanceRoleCustomer,
} from "../api";

/**
 * Customers offered under operational roles. Names, logos, order, and
 * active status are stored for the signed-in organization.
 */
export default function AttendanceCustomersPanel({ roles = [], categories = [] }) {
  const [customers, setCustomers] = useState([]);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const customerRes = await getAttendanceRoleCustomers({ include_inactive: "1" });
      setCustomers(Array.isArray(customerRes.data) ? customerRes.data : []);
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || "Could not load customers");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const save = async () => {
    if (!draft?.name?.trim()) {
      setError("Customer name is required.");
      return;
    }
    setError("");
    const body = {
      name: draft.name.trim(),
      logo_url: draft.logo_url || "",
      active: draft.active !== false,
      display_order: Number(draft.display_order) || 0,
      ...(draft.linksChanged || !draft.id ? { role_links: draft.role_links } : {}),
    };
    try {
      if (draft.id) await patchAttendanceRoleCustomer(draft.id, body);
      else await postAttendanceRoleCustomer(body);
      setDraft(null);
      await load();
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || "Could not save customer");
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2, mt: 2, borderRadius: 2 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1 }}>
        <Typography fontWeight={800}>Customers</Typography>
        <Button size="small" onClick={() => setDraft({ name: "", logo_url: "", active: true, display_order: customers.length, role_links: [] })}>
          Add
        </Button>
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        Customers appear after an employee chooses a linked role, and only while Category & Role Tracking is enabled for this organization. The kiosk uses this organization's logo.
      </Typography>
      {error ? <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert> : null}
      {loading ? <Typography color="text.secondary">Loading…</Typography> : null}
      <Stack spacing={1}>
        {customers.map((customer) => (
          <Stack key={customer.id} direction="row" spacing={1} alignItems="center">
            <Typography sx={{ flex: 1 }} fontWeight={700}>{customer.name}</Typography>
            <Chip size="small" label={customer.active ? "Active" : "Inactive"} color={customer.active ? "success" : "default"} />
            <Button size="small" onClick={() => setDraft({ ...customer, role_links: customer.role_links || [] })}>Edit</Button>
          </Stack>
        ))}
      </Stack>
      {draft ? (
        <Stack spacing={1} sx={{ mt: 2 }}>
          <TextField label="Name" value={draft.name || ""} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
          <TextField label="Logo URL" value={draft.logo_url || ""} onChange={(event) => setDraft({ ...draft, logo_url: event.target.value })} />
          <TextField label="Display order" type="number" value={draft.display_order ?? 0} onChange={(event) => setDraft({ ...draft, display_order: event.target.value })} />
          <Stack direction="row" alignItems="center" spacing={1}>
            <Switch checked={draft.active !== false} onChange={(event) => setDraft({ ...draft, active: event.target.checked })} />
            <Typography>Active</Typography>
          </Stack>
          <Typography variant="caption" color="text.secondary">
            Choose the work types that offer this customer for each role. A role must also be linked to an active category to appear.
          </Typography>
          {roles.map((role) => (
            <Stack key={role.id} spacing={0.5}>
              <Typography variant="body2">{role.picker_label || role.name}{role.active ? "" : " (inactive)"}</Typography>
              <Stack direction="row" useFlexGap flexWrap="wrap" spacing={0.5}>
                {[{ id: null, name: "All work types", active: true }, ...categories].map((category) => {
                  const matches = (link) => Number(link.role_id) === Number(role.id) &&
                    (category.id === null ? link.category_id === null : Number(link.category_id) === Number(category.id));
                  const selected = draft.role_links.some(matches);
                  return <Chip key={category.id ?? "all"}
                    label={`${category.name}${category.active ? "" : " (inactive)"}`}
                    color={selected ? "primary" : "default"}
                    aria-pressed={selected}
                    onClick={() => setDraft((current) => ({
                      ...current, linksChanged: true,
                      role_links: selected ? current.role_links.filter((link) => !matches(link))
                        : [...current.role_links, { role_id: role.id, category_id: category.id }],
                    }))} />;
                })}
              </Stack>
            </Stack>
          ))}
          <Stack direction="row" spacing={1}>
            <Button variant="contained" onClick={save}>Save</Button>
            <Button onClick={() => setDraft(null)}>Cancel</Button>
          </Stack>
        </Stack>
      ) : null}
    </Paper>
  );
}
