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
  getTaskTrackingCategories,
  getTaskTrackingRoles,
  patchAttendanceRoleCustomer,
  postAttendanceRoleCustomer,
} from "../api";

/**
 * Customers offered under operational roles. Names, logos, order, and
 * active status are stored for the signed-in organization.
 */
export default function AttendanceCustomersPanel() {
  const [customers, setCustomers] = useState([]);
  const [roles, setRoles] = useState([]);
  const [categories, setCategories] = useState([]);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [customerRes, roleRes, categoryRes] = await Promise.all([
        getAttendanceRoleCustomers({ include_inactive: "1" }),
        getTaskTrackingRoles({ include_inactive: "1" }),
        getTaskTrackingCategories({ include_inactive: "1" }),
      ]);
      setCustomers(Array.isArray(customerRes.data) ? customerRes.data : []);
      setRoles(Array.isArray(roleRes.data) ? roleRes.data : []);
      setCategories(Array.isArray(categoryRes.data) ? categoryRes.data : []);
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
      role_ids: draft.role_ids || [],
      category_ids: draft.category_ids || [],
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
        <Button size="small" onClick={() => setDraft({ name: "", logo_url: "", active: true, display_order: customers.length, role_ids: [], category_ids: [] })}>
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
            <Button size="small" onClick={() => setDraft({ ...customer, role_ids: customer.role_ids || [], category_ids: customer.category_ids || [] })}>Edit</Button>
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
            Work types. Leave none selected to offer this customer under the linked roles in every work type.
          </Typography>
          <Stack direction="row" useFlexGap flexWrap="wrap" spacing={0.5}>
            {categories.filter((category) => category.active !== false).map((category) => {
              const selected = (draft.category_ids || []).some((id) => Number(id) === Number(category.id));
              return (
                <Chip
                  key={category.id}
                  label={category.name}
                  color={selected ? "primary" : "default"}
                  onClick={() => {
                    const ids = draft.category_ids || [];
                    setDraft({
                      ...draft,
                      category_ids: selected
                        ? ids.filter((id) => Number(id) !== Number(category.id))
                        : [...ids, category.id],
                    });
                  }}
                />
              );
            })}
          </Stack>
          <Typography variant="caption" color="text.secondary">Roles that offer this customer</Typography>
          <Stack direction="row" useFlexGap flexWrap="wrap" spacing={0.5}>
            {roles.filter((role) => role.active !== false).map((role) => {
              const selected = (draft.role_ids || []).some((id) => Number(id) === Number(role.id));
              return (
                <Chip
                  key={role.id}
                  label={role.name}
                  color={selected ? "primary" : "default"}
                  onClick={() => {
                    const ids = draft.role_ids || [];
                    setDraft({
                      ...draft,
                      role_ids: selected ? ids.filter((id) => Number(id) !== Number(role.id)) : [...ids, role.id],
                    });
                  }}
                />
              );
            })}
          </Stack>
          <Stack direction="row" spacing={1}>
            <Button variant="contained" onClick={save}>Save</Button>
            <Button onClick={() => setDraft(null)}>Cancel</Button>
          </Stack>
        </Stack>
      ) : null}
    </Paper>
  );
}
