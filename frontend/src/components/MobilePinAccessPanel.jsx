import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  FormControl,
  FormHelperText,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import { getTaUserMobilePinAccess, putTaUserMobilePinAccess } from "../api";

/** Configurable Mobile PIN apps — Clock In/Out is org hub policy, not listed here. */
export const MOBILE_PIN_ACCESS_MODULES = [
  { key: "switch_role", label: "Role" },
  { key: "take_break", label: "Take a Break" },
  { key: "cleaning_tasks", label: "Tasks" },
  { key: "cleaning_task_review", label: "Task Review (supervisor)" },
  { key: "checklist", label: "End-of-Day Checklist" },
  { key: "inventory", label: "Inventory" },
  { key: "revenue_cost", label: "Revenue / Cash" },
  { key: "team_status", label: "Team Status" },
  { key: "checkout", label: "Checkout" },
  { key: "rush_checkout", label: "Rush Checkout" },
  { key: "scan_chronology", label: "Scan Chronology" },
  { key: "machines", label: "Machines" },
  { key: "report_issue", label: "Report Issue" },
  { key: "recording_equipment", label: "Recording Equipment" },
  { key: "ops_dashboard", label: "Dashboard" },
  { key: "payroll", label: "Payroll Summary" },
  { key: "payroll_details", label: "Payroll Details" },
  { key: "payroll_payment", label: "Payroll Payment" },
  { key: "issues", label: "Issues", access: "choice" },
];

const CLOCK_ALWAYS = new Set(["take_break"]);

export function clockInRequiredFromPayload(data = {}) {
  const raw = data.clock_in_required && typeof data.clock_in_required === "object"
    ? data.clock_in_required
    : {};
  const out = {};
  for (const module of MOBILE_PIN_ACCESS_MODULES) {
    if (CLOCK_ALWAYS.has(module.key)) out[module.key] = true;
    else if (raw[module.key] === true || raw[module.key] === false || raw[module.key] === 0 || raw[module.key] === 1) {
      out[module.key] = !!raw[module.key];
    } else out[module.key] = module.key === "switch_role";
  }
  return out;
}

export const ISSUES_ACCESS_CHOICES = [
  { value: "inherited", label: "Inherited — management role" },
  { value: "allow", label: "Allow" },
  { value: "deny", label: "Deny" },
];

export function issuesAccessFromPayload(data = {}) {
  const mode = data.issues_access;
  if (mode === "inherited" || mode === "allow" || mode === "deny") return mode;
  return "inherited";
}

export function issuesAccessHelp(mode, effective) {
  if (mode === "allow") return "Explicit allow. This employee can open Issues.";
  if (mode === "deny") return "Explicit deny. The Issues tile stays hidden.";
  if (effective === true) {
    return "Inherited. A management role currently allows Issues. Saving other tiles keeps this inherited.";
  }
  if (effective === false) {
    return "Inherited. A management role is not assigned, so Issues stays hidden. Saving other tiles keeps this inherited.";
  }
  return "Inherited until an administrator chooses Allow or Deny.";
}

export function normalizeMobilePinAccess(data = {}) {
  return {
    switch_role: !!data.switch_role,
    take_break: !!data.take_break,
    cleaning_tasks: !!data.cleaning_tasks,
    cleaning_task_review: !!data.cleaning_task_review,
    checklist: !!data.checklist,
    inventory: !!data.inventory,
    revenue_cost: !!data.revenue_cost,
    team_status: !!data.team_status,
    checkout: !!data.checkout,
    rush_checkout: !!data.rush_checkout,
    scan_chronology: !!data.scan_chronology,
    machines: !!data.machines,
    report_issue: !!data.report_issue,
    recording_equipment: !!data.recording_equipment,
    ops_dashboard: !!data.ops_dashboard,
    payroll: !!data.payroll,
    payroll_details: !!data.payroll_details,
    payroll_payment: !!data.payroll_payment,
    issues_access: issuesAccessFromPayload(data),
    clock_in_required: clockInRequiredFromPayload(data),
    issues_effective:
      data.issues_effective === undefined || data.issues_effective === null
        ? null
        : !!data.issues_effective,
  };
}

export function mobilePinAccessSaveBody(values = {}) {
  const body = {
    switch_role: !!values.switch_role,
    take_break: !!values.take_break,
    cleaning_tasks: !!values.cleaning_tasks,
    cleaning_task_review: !!values.cleaning_task_review,
    checklist: !!values.checklist,
    inventory: !!values.inventory,
    revenue_cost: !!values.revenue_cost,
    team_status: !!values.team_status,
    checkout: !!values.checkout,
    rush_checkout: !!values.rush_checkout,
    scan_chronology: !!values.scan_chronology,
    machines: !!values.machines,
    report_issue: !!values.report_issue,
    recording_equipment: !!values.recording_equipment,
    ops_dashboard: !!values.ops_dashboard,
    payroll: !!values.payroll,
    payroll_details: !!values.payroll_details,
    payroll_payment: !!values.payroll_payment,
    clock_in_required: clockInRequiredFromPayload(values),
  };
  if (values.issues_access === "allow") body.issues = true;
  else if (values.issues_access === "deny") body.issues = false;
  else if (values.issues_access === "inherited") body.issues = null;
  return body;
}

const EMPTY = normalizeMobilePinAccess({});

/**
 * People → Employee → Mobile PIN Access
 * Module checkboxes only. Separate from Allowed Work Assignments.
 * Defaults: Role + Take a Break ON; other apps OFF.
 */
export default function MobilePinAccessPanel({ userId, canEdit = false }) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [values, setValues] = useState({ ...EMPTY });
  const [saved, setSaved] = useState({ ...EMPTY });
  const [dirty, setDirty] = useState(false);

  const load = useCallback(async () => {
    if (!userId) return;
    setLoading(true);
    setError("");
    setMessage("");
    try {
      const res = await getTaUserMobilePinAccess(userId);
      const next = normalizeMobilePinAccess(res.data || {});
      setValues(next);
      setSaved(next);
      setDirty(false);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to load Mobile PIN Access");
    } finally {
      setLoading(false);
    }
  }, [userId]);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = (key, checked) => {
    setDirty(true);
    setMessage("");
    setValues((prev) => ({ ...prev, [key]: checked }));
  };

  const discard = () => {
    setValues({ ...saved });
    setDirty(false);
    setError("");
    setMessage("");
  };

  const save = async () => {
    if (!canEdit || !userId) return;
    setSaving(true);
    setError("");
    setMessage("");
    const body = mobilePinAccessSaveBody(values);
    try {
      const res = await putTaUserMobilePinAccess(userId, body);
      const next = normalizeMobilePinAccess(res.data || body);
      setValues(next);
      setSaved(next);
      setDirty(false);
      setMessage("Mobile PIN Access saved.");
    } catch (e) {
      // Keep local selections on failure.
      setError(e?.response?.data?.error || "Failed to save Mobile PIN Access");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box sx={{ mt: 2, pt: 2, borderTop: "1px solid", borderColor: "divider" }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
        Mobile PIN Access
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        Controls which apps appear on the mobile PIN launcher. Separate from Allowed Work
        Assignments and from Notifications → Assignments. Issues Module Access is its own
        choice: Inherited, Allow, or Deny. Saving the other tiles does not turn an inherited
        setting into an explicit denial. Clock In/Out follows shared attendance settings, not
        this list.
      </Typography>

      {error ? (
        <Alert severity="error" sx={{ mb: 1.5 }}>
          {error}
        </Alert>
      ) : null}
      {message ? (
        <Alert severity="success" sx={{ mb: 1.5 }}>
          {message}
        </Alert>
      ) : null}

      {loading ? (
        <Typography variant="body2" color="text.secondary">
          Loading…
        </Typography>
      ) : (
        <Stack spacing={0.25}>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Permission</TableCell>
                <TableCell>Allow Access</TableCell>
                <TableCell>Clock-In Required</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {MOBILE_PIN_ACCESS_MODULES.map((module) => (
                <TableRow key={module.key}>
                  <TableCell>{module.label}</TableCell>
                  <TableCell>
                    {module.access === "choice" ? (
                      <FormControl size="small" fullWidth disabled={!canEdit || saving}>
                        <InputLabel id={`${module.key}-access-label`}>Access</InputLabel>
                        <Select
                          labelId={`${module.key}-access-label`}
                          label="Access"
                          value={values.issues_access || "inherited"}
                          onChange={(e) => toggle("issues_access", e.target.value)}
                        >
                          {ISSUES_ACCESS_CHOICES.map((choice) => (
                            <MenuItem key={choice.value} value={choice.value}>
                              {choice.label}
                            </MenuItem>
                          ))}
                        </Select>
                      </FormControl>
                    ) : (
                      <Checkbox
                        checked={!!values[module.key]}
                        onChange={(e) => toggle(module.key, e.target.checked)}
                        disabled={!canEdit || saving}
                        inputProps={{ "aria-label": `${module.label} allow access` }}
                      />
                    )}
                  </TableCell>
                  <TableCell>
                    <Checkbox
                      checked={CLOCK_ALWAYS.has(module.key) || !!values.clock_in_required?.[module.key]}
                      onChange={(e) =>
                        toggle("clock_in_required", {
                          ...(values.clock_in_required || {}),
                          [module.key]: e.target.checked,
                        })
                      }
                      disabled={!canEdit || saving || CLOCK_ALWAYS.has(module.key)}
                      inputProps={{ "aria-label": `${module.label} clock-in required` }}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <FormHelperText>
            {issuesAccessHelp(values.issues_access, values.issues_effective)} Role appears only
            when this company has category-role tracking turned on. Take a Break always requires
            an open shift. An open break still counts as clocked in.
          </FormHelperText>
          <FormHelperText>
            Payroll Details also requires Payroll Summary. Recording payments requires all three
            payroll permissions. Each checked Clock-In Required setting applies to its permission.
          </FormHelperText>
        </Stack>
      )}

      {canEdit ? (
        <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
          <Button
            variant="contained"
            size="small"
            onClick={save}
            disabled={!dirty || saving || loading}
          >
            {saving ? "Saving…" : "Save"}
          </Button>
          <Button
            variant="outlined"
            size="small"
            onClick={discard}
            disabled={!dirty || saving || loading}
          >
            Cancel
          </Button>
        </Stack>
      ) : null}
    </Box>
  );
}
