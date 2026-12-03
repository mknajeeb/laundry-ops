import { useCallback, useEffect, useMemo, useState } from "react";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Stack,
  Switch,
  TextField,
  Typography,
} from "@mui/material";
import {
  allowNotificationDeviceReconnect,
  getNotificationDevices,
  getNotificationManagement,
  getNotificationManagementUsers,
  putNotificationManagementCategory,
  putNotificationManagementRouting,
} from "../api";

function compactName(value) {
  return String(value || "").replace(/\s+/g, " ").trim();
}

export function personLabel(person) {
  const account = person.username || `user ${person.id}`;
  const display = compactName(person.display_name);
  const employee = compactName(person.employee_name);
  const primary = employee || display || "Unnamed user";
  const same = display.localeCompare(primary, undefined, { sensitivity: "accent" }) === 0;
  return same || !display ? `${primary} · ${account}` : `${primary} · ${display} · ${account}`;
}

export function routingConfirmation(missing) {
  const people = Array.isArray(missing) ? missing : [];
  if (people.length === 0) return "All assigned recipients have an eligible device.";
  const names = people.map((person) => person.employee_name || "Employee").join(", ");
  return `These assigned recipients have no eligible device and will stop receiving pushes: ${names}`;
}

export function deviceEmployeeLabel(employee) {
  const count = Number(employee.active_devices) || 0;
  const platforms = (employee.platforms || []).filter(Boolean).join(", ") || "none";
  const verified = employee.last_verified_at || "Never";
  const group = employee.group || (employee.eligible ? "eligible" : "attention");
  const status = group === "eligible" ? "active" : group === "revoked" ? "revoked" : "needs attention";
  const eligibility = group === "eligible"
    ? "Eligible"
    : group === "revoked"
      ? "Revoked"
      : "No eligible push subscription";
  return `${employee.employee_name} · ${count} ${count === 1 ? "device" : "devices"} · ${platforms} · ${verified} · ${status} · ${eligibility}`;
}

export function recipientReadiness(employee) {
  if (!employee) return "No registered phone";
  if (employee.eligible && employee.verification_pending) return "Phone registered · verification pending";
  if (employee.eligible) return "Phone ready";
  if (employee.group === "attention") return "Phone needs attention";
  if (employee.group === "revoked") return "Phone unlinked";
  return "No registered phone";
}

export function addRecipient(selected, person) {
  if (selected.some((row) => row.id === person.id)) return selected;
  return [...selected, { ...person, active: true }];
}

function CategoryEditor({ category, onSaved, readinessFor }) {
  const [enabled, setEnabled] = useState(category.enabled !== false);
  const [selected, setSelected] = useState(category.recipients || []);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const signature = `${category.event_key}|${category.enabled}|${(category.recipients || []).map((person) => person.id).join(",")}`;
  useEffect(() => {
    setEnabled(category.enabled !== false);
    setSelected(category.recipients || []);
    setQuery("");
    setError("");
  }, [signature]);

  useEffect(() => {
    let cancel = false;
    const handle = window.setTimeout(() => {
      getNotificationManagementUsers(query)
        .then((res) => {
          if (!cancel) setMatches(res.data?.users || []);
        })
        .catch(() => {
          if (!cancel) setMatches([]);
        });
    }, 200);
    return () => {
      cancel = true;
      window.clearTimeout(handle);
    };
  }, [query]);

  const selectedIds = useMemo(() => new Set(selected.map((person) => person.id)), [selected]);

  const cancel = () => {
    setEnabled(category.enabled !== false);
    setSelected(category.recipients || []);
    setQuery("");
    setError("");
  };

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      await putNotificationManagementCategory(category.event_key, {
        enabled,
        user_ids: selected.map((person) => person.id),
      });
      await onSaved();
    } catch (err) {
      const code = err?.response?.data?.error;
      setError(
        code === "inactive_user"
          ? "Inactive users cannot be assigned."
          : code === "outside_organization"
            ? "That account is not in this organization."
            : code || err?.message || "Could not save recipients.",
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <Stack spacing={1.5} sx={{ py: 1 }}>
      <Typography variant="body2" color="text.secondary">
        {category.description}
      </Typography>
      <FormControlLabel
        control={<Switch checked={enabled} onChange={(_, value) => setEnabled(value)} />}
        label={enabled ? "Category enabled" : "Category disabled"}
      />
      <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
        {selected.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No recipients. Saving this sends the alert to nobody.
          </Typography>
        ) : (
          selected.map((person) => (
            <Chip
              key={person.id}
              label={`${personLabel(person)} — ${readinessFor ? readinessFor(person.id) : "Phone not checked"}`}
              color={person.active === false ? "warning" : "default"}
              onDelete={() => setSelected((rows) => rows.filter((row) => row.id !== person.id))}
            />
          ))
        )}
      </Stack>
      <TextField
        size="small"
        label="Search active users"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Name, payroll name, or username"
      />
      <Stack
        spacing={0.5}
        data-testid="assignment-user-results"
        sx={{ maxHeight: { xs: "40vh", sm: 320 }, overflowY: "auto" }}
      >
        {matches
          .filter((person) => !selectedIds.has(person.id))
          .map((person) => (
            <Button
              key={person.id}
              variant="text"
              sx={{ justifyContent: "flex-start", textAlign: "left" }}
              onClick={() => setSelected((rows) => addRecipient(rows, person))}
            >
              {personLabel(person)}
            </Button>
          ))}
        {query.trim() && matches.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No matching users
          </Typography>
        ) : null}
      </Stack>
      {error ? <Alert severity="error">{error}</Alert> : null}
      <Stack direction="row" spacing={1}>
        <Button variant="contained" onClick={save} disabled={saving}>
          {saving ? "Saving…" : "Save"}
        </Button>
        <Button variant="outlined" onClick={cancel} disabled={saving}>
          Cancel
        </Button>
      </Stack>
    </Stack>
  );
}

function categoryTitle(module, category) {
  return `${module.label} — ${category.label}`;
}

function activeRecipientCount(category) {
  return (category.recipients || []).filter((person) => person.active !== false).length;
}

export default function NotificationAssignments({ embedded = false }) {
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");
  const [routingIntent, setRoutingIntent] = useState("");
  const [routingError, setRoutingError] = useState("");
  const [routingBusy, setRoutingBusy] = useState(false);
  const [deviceReport, setDeviceReport] = useState(null);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);

  const load = useCallback(async () => {
    const res = await getNotificationManagement();
    setData(res.data);
  }, []);

  useEffect(() => {
    let cancel = false;
    getNotificationManagement()
      .then((res) => {
        if (!cancel) setData(res.data);
      })
      .catch((err) => {
        if (!cancel) setError(err?.response?.data?.error || err?.message || "Could not load notifications.");
      });
    getNotificationDevices()
      .then((res) => {
        if (!cancel) setDeviceReport(res.data || null);
      })
      .catch(() => {
        if (!cancel) setDeviceReport(null);
      });
    return () => {
      cancel = true;
    };
  }, []);

  const readinessByUser = useMemo(() => {
    const map = new Map();
    for (const employee of deviceReport?.employees || []) map.set(employee.user_id, employee);
    return map;
  }, [deviceReport]);
  const readinessFor = (userId) => recipientReadiness(readinessByUser.get(userId));

  const needle = filter.trim().toLowerCase();
  const modules = (data?.modules || [])
    .map((module) => ({
      ...module,
      categories: (module.categories || []).filter((category) => {
        if (!needle) return true;
        return (
          module.label.toLowerCase().includes(needle) ||
          category.label.toLowerCase().includes(needle) ||
          category.event_key.toLowerCase().includes(needle)
        );
      }),
    }))
    .filter((module) => module.categories.length > 0);

  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <CircularProgress size={28} />;

  const categories = (data.modules || []).flatMap((module) =>
    (module.categories || []).map((category) => ({ module, category }))
  );
  const emptyCategories = data.empty_categories || [];
  const routingActive = Boolean(data.management_routing_active);

  const confirmRouting = async () => {
    setRoutingBusy(true);
    setRoutingError("");
    try {
      await putNotificationManagementRouting({
        active: routingIntent === "activate",
        confirm_incomplete: routingIntent === "activate" && emptyCategories.length > 0,
      });
      setRoutingIntent("");
      await load();
    } catch (err) {
      const names = (err?.response?.data?.empty_categories || []).map((row) => row.label).filter(Boolean);
      setRoutingError(
        names.length
          ? `These categories have no recipients: ${names.join(", ")}.`
          : err?.response?.data?.error || err?.message || "Could not change routing.",
      );
    } finally {
      setRoutingBusy(false);
    }
  };

  const routingPanel = (
    <>
      <Box
        sx={{
          border: 1,
          borderColor: "divider",
          borderRadius: 1,
          p: 2,
          display: "grid",
          gap: 1,
        }}
      >
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1} sx={{ alignItems: { sm: "center" } }}>
          <Chip
            data-testid="routing-status"
            label={routingActive ? "Assignment routing on" : "Assignment routing off"}
            color={routingActive ? "success" : "default"}
          />
          <Typography variant="body2">
            {data.category_count || categories.length} notification categories
          </Typography>
        </Stack>
        {categories.map(({ module, category }) => (
          <Typography key={category.event_key} variant="body2" color="text.secondary">
            {categoryTitle(module, category)} —{" "}
            {category.enabled === false
              ? "Disabled"
              : activeRecipientCount(category) === 0
                ? "No recipients"
                : `${activeRecipientCount(category)} recipient${activeRecipientCount(category) === 1 ? "" : "s"}`}
          </Typography>
        ))}
        <Typography variant="body2">
          Categories with no recipients:{" "}
          {emptyCategories.length ? emptyCategories.map((row) => row.label).join(", ") : "None"}
        </Typography>
        <Alert severity="warning">
          Activating routing replaces legacy role-based notification distribution. A role such as
          Finance, Supervisor, or Admin does not receive a management alert unless that person is
          assigned below.
        </Alert>
        <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
          <Button
            data-testid="activate-routing"
            variant="contained"
            disabled={routingActive}
            onClick={() => {
              setRoutingError("");
              setRoutingIntent("activate");
            }}
          >
            Turn assignment routing on
          </Button>
          <Button
            data-testid="deactivate-routing"
            variant="outlined"
            disabled={!routingActive}
            onClick={() => {
              setRoutingError("");
              setRoutingIntent("deactivate");
            }}
          >
            Turn assignment routing off
          </Button>
        </Stack>
      </Box>
      <Dialog open={Boolean(routingIntent)} onClose={() => (routingBusy ? null : setRoutingIntent(""))} fullWidth>
        <DialogTitle>
          {routingIntent === "activate" ? "Turn assignment routing on?" : "Turn assignment routing off?"}
        </DialogTitle>
        <DialogContent>
          <Stack spacing={1.5} sx={{ pt: 1 }}>
            {routingIntent === "activate" ? (
              <>
                <Typography variant="body2">
                  Management alerts will go only to the people assigned here. Role access will no longer add recipients.
                </Typography>
                {emptyCategories.length ? (
                  <Alert severity="warning">
                    These categories have no recipients and will send nothing:{" "}
                    {emptyCategories.map((row) => row.label).join(", ")}.
                  </Alert>
                ) : null}
              </>
            ) : (
              <Typography variant="body2">
                Management alerts return to the previous role and audience rules. Saved recipients stay in place.
              </Typography>
            )}
            {routingError ? <Alert severity="error">{routingError}</Alert> : null}
          </Stack>
        </DialogContent>
        <DialogActions sx={{ flexDirection: { xs: "column", sm: "row" }, alignItems: "stretch" }}>
          <Button onClick={() => setRoutingIntent("")} disabled={routingBusy}>
            Cancel
          </Button>
          <Button data-testid="confirm-routing" variant="contained" onClick={confirmRouting} disabled={routingBusy}>
            {routingBusy ? "Saving…" : routingIntent === "activate" ? "Turn assignment routing on" : "Turn assignment routing off"}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );

  return (
    <Stack spacing={2}>
      {embedded ? (
        <Accordion disableGutters expanded={diagnosticsOpen} onChange={(_, open) => setDiagnosticsOpen(open)}>
          <AccordionSummary expandIcon={<ExpandMoreIcon />}>
            <Typography sx={{ fontWeight: 700 }}>View details</Typography>
          </AccordionSummary>
          <AccordionDetails>
            {routingPanel}
            {diagnosticsOpen ? <RegisteredDevices /> : null}
          </AccordionDetails>
        </Accordion>
      ) : (
        <>
          {routingPanel}
          <RegisteredDevices />
        </>
      )}
      <Typography sx={{ fontWeight: 700 }}>Notification assignments</Typography>
      <Typography variant="body2" color="text.secondary">
        These are the people management selected. A registered phone does not add someone to a category.
      </Typography>
      <TextField
        size="small"
        label="Search modules or categories"
        value={filter}
        onChange={(event) => setFilter(event.target.value)}
      />
      {modules.map((module) => (
        <Accordion key={module.module_key} defaultExpanded disableGutters>
          <AccordionSummary expandIcon={<ExpandMoreIcon />}>
            <Typography sx={{ fontWeight: 700 }}>{module.label}</Typography>
          </AccordionSummary>
          <AccordionDetails>
            {module.categories.map((category) => {
              const count = activeRecipientCount(category);
              const expanded = open === category.event_key;
              return (
                <Box key={category.event_key} sx={{ borderTop: 1, borderColor: "divider", py: 0.5 }}>
                  <Button
                    fullWidth
                    data-testid={`category-${category.event_key}`}
                    sx={{
                      justifyContent: "space-between",
                      textTransform: "none",
                      color: "text.primary",
                      flexWrap: "wrap",
                      gap: 0.5,
                    }}
                    onClick={() => setOpen(expanded ? "" : category.event_key)}
                  >
                    <span>{categoryTitle(module, category)}</span>
                    <Typography variant="body2" color="text.secondary">
                      {category.enabled === false
                        ? "Disabled"
                        : count === 0
                          ? "No recipients"
                          : `${count} recipient${count === 1 ? "" : "s"}`}
                    </Typography>
                  </Button>
                  {expanded ? (
                    <CategoryEditor category={category} onSaved={load} readinessFor={readinessFor} />
                  ) : null}
                </Box>
              );
            })}
          </AccordionDetails>
        </Accordion>
      ))}
      <Accordion disableGutters>
        <AccordionSummary expandIcon={<ExpandMoreIcon />}>
          <Typography sx={{ fontWeight: 700 }}>Automatic notifications</Typography>
        </AccordionSummary>
        <AccordionDetails>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            These go to the employee the event is about. They are not assigned on this page.
          </Typography>
          {(data.automatic || []).map((item) => (
            <Box key={item.event_key} sx={{ py: 1, borderTop: 1, borderColor: "divider" }}>
              <Typography sx={{ fontWeight: 600 }}>
                {item.module_label} — {item.label}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {item.kind === "system" ? "System" : "Personal"}: {item.targeting}
              </Typography>
            </Box>
          ))}
          <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
            {(data.unsupported_modules || []).join(", ")} do not send notifications yet.
          </Typography>
        </AccordionDetails>
      </Accordion>
      <RegisteredDevices />
    </Stack>
  );
}

function RegisteredDevices() {
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [deviceFilter, setDeviceFilter] = useState("open");

  const load = useCallback(() => {
    setLoading(true);
    getNotificationDevices()
      .then((res) => {
        setReport(res.data || null);
        setError("");
      })
      .catch((err) => {
        setReport(null);
        setError(err?.response?.data?.error || err?.message || "Registered devices are unavailable.");
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const allowReconnect = async (registrationId) => {
    setError("");
    try {
      await allowNotificationDeviceReconnect(registrationId);
      load();
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || "Could not allow reconnect.");
    }
  };

  const employees = report?.employees || [];
  const missing = report?.missing_recipients || [];
  const routingOn = report?.persistent_device_routing_active === true;
  const visible = employees.filter((employee) => {
    const group = employee.group || (employee.eligible ? "eligible" : "attention");
    if (deviceFilter === "revoked") return group === "revoked";
    if (deviceFilter === "attention") return group === "attention";
    if (deviceFilter === "eligible") return group === "eligible";
    return group !== "revoked";
  });

  const actionLabel = {
    reconnect: "Employee can reconnect",
    grant_permission: "Allow notification permission",
    allow_reconnect: "Allow reconnect",
    employee_reconnect: "Employee can reconnect",
    none: "None",
  };

  return (
    <Stack spacing={2}>
      <Box data-testid="registered-devices" sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
        <Typography sx={{ fontWeight: 700, mb: 0.5 }}>Registered devices</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          A registered phone is not an assignment. Device routing is {routingOn ? "on" : "off"} and stays off until a separate approval.
        </Typography>
        <Typography variant="body2" data-testid="device-routing-status" sx={{ mb: 1 }}>
          {report?.eligible_employee_count || 0} can receive a push.{" "}
          {report?.attention_employee_count || 0} need attention.{" "}
          {report?.revoked_employee_count || 0} revoked.{" "}
          {report?.registered_employee_count || 0} in the registry.
        </Typography>
        {missing.length ? (
          <Alert severity="info" sx={{ mb: 1 }}>
            Assigned people with no ready phone: {routingConfirmation(missing).replace(
              "These assigned recipients have no eligible device and will stop receiving pushes: ",
              "",
            )}
          </Alert>
        ) : null}
        <Stack direction="row" spacing={1} sx={{ mb: 1, flexWrap: "wrap" }} useFlexGap>
          {[
            ["open", "Open"],
            ["eligible", "Ready"],
            ["attention", "Needs attention"],
            ["revoked", "Revoked"],
          ].map(([id, label]) => (
            <Button
              key={id}
              size="small"
              variant={deviceFilter === id ? "contained" : "outlined"}
              onClick={() => setDeviceFilter(id)}
              sx={{ textTransform: "none", px: 1.5 }}
            >
              {label}
            </Button>
          ))}
        </Stack>
        {loading ? <CircularProgress size={22} /> : null}
        {error ? <Alert severity="warning">{error}</Alert> : null}
        {!loading && visible.length === 0 ? (
          <Typography variant="body2">Nothing in this view.</Typography>
        ) : null}
        {visible.map((employee) => (
          <Box key={employee.user_id} sx={{ py: 1, borderTop: 1, borderColor: "divider" }}>
            <Typography sx={{ fontWeight: 600 }}>{deviceEmployeeLabel(employee)}</Typography>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mt: 0.5 }}>
              {(employee.devices || []).map((device) => (
                <Stack key={device.id} direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Typography variant="body2" color="text.secondary">
                    {device.platform} · {actionLabel[device.action] || "Review"}
                    {device.reason === "verification_pending" ? " · verification pending" : ""}
                  </Typography>
                  {device.group === "revoked" && device.action === "allow_reconnect" ? (
                    <Button size="small" sx={{ textTransform: "none", px: 1.5 }} onClick={() => allowReconnect(device.id)}>
                      Allow reconnect
                    </Button>
                  ) : null}
                </Stack>
              ))}
            </Stack>
          </Box>
        ))}
      </Box>
      <Box data-testid="delivery-health" sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
        <Typography sx={{ fontWeight: 700, mb: 0.5 }}>Delivery health</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          Accepted by the provider does not mean the phone displayed it.
        </Typography>
        {(report?.deliveries || []).length === 0 ? (
          <Typography variant="body2">No recent push deliveries.</Typography>
        ) : (
          (report.deliveries || []).map((row, index) => (
            <Typography key={`${row.user_id}-${row.created_at}-${index}`} variant="body2" sx={{ py: 0.4 }}>
              {row.created_at || "—"} · {row.employee_name} · {row.event_key} ·{" "}
              {row.outcome === "accepted" ? "Provider accepted" : row.outcome === "no_device" ? "No subscribed device" : "Provider failed"}
            </Typography>
          ))
        )}
      </Box>
    </Stack>
  );
}
