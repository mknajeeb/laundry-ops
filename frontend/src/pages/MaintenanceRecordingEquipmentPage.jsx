import { useEffect, useId, useRef, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import {
  Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel,
  LinearProgress, Paper, Stack, Switch, Table, TableBody, TableCell, TableContainer, TableHead,
  TableRow, TextField, Typography,
} from "@mui/material";
import { getMaintenanceRecordingEquipment, updateMaintenanceRecordingPhone } from "../api";
import RecordingAssignedEmployee from "../components/RecordingAssignedEmployee";
import RecordingEmployeeAutocomplete from "../components/RecordingEmployeeAutocomplete";
import RecordingPhoneStatus from "../components/RecordingPhoneStatus";
import { recordingEquipmentParentRedirect } from "../constants/tenantNav";
import { useAuth } from "../context/AuthContext";
import { useI18n } from "../i18n/I18nContext";
import { ambiguousRecordingFailure } from "../opsMobile/recordingEquipment";
import { VEEWASH_DASHBOARD } from "../theme/veewashDashboard";
import {
  canEditRecordingPhone, recordingAssignedEmployee, recordingAssignmentModeKey, recordingPhones,
} from "../utils/recordingEquipment";

function EditPhoneDialog({ phone, onClose, onSaved, onRecheck }) {
  const { t } = useI18n();
  const titleId = useId();
  const [active, setActive] = useState(phone.active);
  const [username, setUsername] = useState(phone.recording_username ?? "");
  const [serial, setSerial] = useState(phone.serial_number ?? "");
  const [employee, setEmployee] = useState(() => recordingAssignedEmployee(phone));
  const [fixed, setFixed] = useState(Boolean(phone.fixed_assignment));
  const [saving, setSaving] = useState(false);
  const [errorKey, setErrorKey] = useState("");
  const pending = useRef(false);
  const locked = !canEditRecordingPhone(phone);
  const employeeId = employee?.id ?? null;
  const canSetFixed = employee?.active === true ||
    (employeeId != null && employeeId === phone.assigned_employee_id && phone.fixed_assignment);
  const reservationChanged = employeeId !== (phone.assigned_employee_id ?? null) ||
    fixed !== Boolean(phone.fixed_assignment);
  const dirty = active !== phone.active ||
    username.trim() !== (phone.recording_username ?? "") || serial.trim() !== (phone.serial_number ?? "") ||
    reservationChanged;
  const changeEmployee = (next) => {
    setEmployee(next);
    if (!next) setFixed(false);
  };

  const submit = async (event) => {
    event.preventDefault();
    if (pending.current || locked || !dirty) return;
    pending.current = true;
    setSaving(true);
    setErrorKey("");
    try {
      const { data } = await updateMaintenanceRecordingPhone(phone.phone_number, {
        active,
        recording_username: username.trim(),
        serial_number: serial.trim(),
        // A metadata-only edit must not overwrite a reservation saved since the dialog opened.
        ...(reservationChanged ? { assigned_employee_id: employeeId, fixed_assignment: fixed } : {}),
      });
      onSaved(data.phone);
    } catch (error) {
      const code = error?.response?.status;
      if (error?.response?.data?.code === "mapping_conflict") {
        setErrorKey("recordingEquipment.mappingConflict");
      } else if (error?.response?.data?.code === "invalid_assignee") {
        setErrorKey("recordingEquipment.invalidAssignee");
      } else if (code === 409 || ambiguousRecordingFailure(error)) {
        onRecheck(code === 409 ? "recordingEquipment.registerConflict" : "recordingEquipment.registerRecheck");
      } else {
        setErrorKey("recordingEquipment.saveError");
      }
    } finally {
      pending.current = false;
      setSaving(false);
    }
  };

  return (
    <Dialog open onClose={saving ? undefined : onClose} fullWidth maxWidth="xs" aria-labelledby={titleId}>
      <Box component="form" onSubmit={submit}>
        <DialogTitle id={titleId}>{t("common.edit")} · {t("recordingEquipment.phone")} {phone.phone_number}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.5} sx={{ pt: 0.75 }}>
            {locked ? <Alert severity="warning">{t("recordingEquipment.assignmentLocked")}</Alert> : null}
            {errorKey ? <Alert severity="error">{t(errorKey)}</Alert> : null}
            <TextField autoFocus label={t("recordingEquipment.username")} value={username}
              onChange={(event) => setUsername(event.target.value)} disabled={saving || locked} autoComplete="off"
              slotProps={{ htmlInput: { maxLength: 191 } }} />
            <TextField label={t("recordingEquipment.serial")} value={serial}
              onChange={(event) => setSerial(event.target.value)} disabled={saving || locked} autoComplete="off"
              slotProps={{ htmlInput: { maxLength: 191 } }} />
            <RecordingEmployeeAutocomplete value={employee} onChange={changeEmployee} disabled={saving || locked} />
            <FormControlLabel label={t("recordingEquipment.fixedAssignment")} control={
              <Checkbox checked={fixed} onChange={(event) => setFixed(event.target.checked)}
                disabled={saving || locked || !canSetFixed} />
            } />
            <FormControlLabel label={t("recordingEquipment.status.active")} control={
              <Switch checked={active} onChange={(event) => setActive(event.target.checked)} disabled={saving || locked} />
            } />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button type="button" onClick={onClose} disabled={saving}>{t("common.cancel")}</Button>
          <Button type="submit" variant="contained" disabled={saving || locked || !dirty}>
            {t(saving ? "recordingEquipment.saving" : "common.save")}
          </Button>
        </DialogActions>
      </Box>
    </Dialog>
  );
}

export default function MaintenanceRecordingEquipmentPage({ user }) {
  const { t } = useI18n();
  const { hasPerm } = useAuth();
  const [phones, setPhones] = useState(null);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState(null);
  const [selected, setSelected] = useState(null);
  const phone = phones?.find((row) => row.phone_number === selected);
  const hasMaintenanceParent = !recordingEquipmentParentRedirect("/maintenance", user, hasPerm);

  useEffect(() => {
    const request = new AbortController();
    getMaintenanceRecordingEquipment(request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setPhones(recordingPhones(data.phones ?? []));
      })
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [revision]);

  const reload = () => {
    setLoading(true);
    setFailed(false);
    setRevision((n) => n + 1);
  };

  return (
    <Box className="page" sx={{ width: "100%", maxWidth: 1000, mx: "auto", px: { xs: 1.5, md: 2 }, py: 2, minHeight: "100%" }}>
      <Stack spacing={1.5}>
        {hasMaintenanceParent ? (
          <Button component={RouterLink} to="/maintenance" sx={{ alignSelf: "flex-start" }}>{t("nav.maintenance")}</Button>
        ) : null}
        <Stack direction="row" gap={1} alignItems="center" justifyContent="space-between">
          <Typography component="h1" variant="h5" fontWeight={800}>{t("recordingEquipment.register")}</Typography>
          <Button size="small" disabled={loading} onClick={reload}>{t("common.refresh")}</Button>
        </Stack>
        <Typography color="text.secondary">{t("recordingEquipment.registerDescription")}</Typography>
        {loading ? <LinearProgress aria-label={t("recordingEquipment.loading")} /> : null}
        {notice ? <Alert severity={notice.severity} onClose={() => setNotice(null)}>{t(notice.key)}</Alert> : null}
        {failed ? (
          <Alert severity="error" action={<Button color="inherit" onClick={reload}>{t("recordingEquipment.retry")}</Button>}>
            {t(phones ? "recordingEquipment.refreshError" : "recordingEquipment.loadError")}
          </Alert>
        ) : null}
        {phones ? (
          <TableContainer component={Paper} variant="outlined" aria-busy={loading}>
            <Table size="small" aria-label={t("recordingEquipment.register")} sx={{ minWidth: 860 }}>
              <TableHead>
                <TableRow sx={{ bgcolor: VEEWASH_DASHBOARD.primaryBlue, "& th": { color: "#fff", fontWeight: 700 } }}>
                  <TableCell>{t("recordingEquipment.phone")}</TableCell>
                  <TableCell>{t("recordingEquipment.username")}</TableCell>
                  <TableCell>{t("recordingEquipment.serial")}</TableCell>
                  <TableCell>{t("recordingEquipment.assignedEmployee")}</TableCell>
                  <TableCell>{t("recordingEquipment.fixedAssignment")}</TableCell>
                  <TableCell>{t("recordingEquipment.activeState")}</TableCell>
                  <TableCell>{t("recordingEquipment.status")}</TableCell>
                  <TableCell align="right">{t("common.actions")}</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {phones.map((row) => (
                  <TableRow key={row.phone_number}>
                    <TableCell component="th" scope="row">{row.phone_number}</TableCell>
                    <TableCell sx={{ overflowWrap: "anywhere", maxWidth: 235 }}>{row.recording_username || "—"}</TableCell>
                    <TableCell sx={{ overflowWrap: "anywhere", maxWidth: 190 }}>{row.serial_number || "—"}</TableCell>
                    <TableCell sx={{ minWidth: 130 }}><RecordingAssignedEmployee employee={recordingAssignedEmployee(row)} /></TableCell>
                    <TableCell>{t(recordingAssignmentModeKey(row.fixed_assignment))}</TableCell>
                    <TableCell>{t(`recordingEquipment.status.${row.active ? "active" : "inactive"}`)}</TableCell>
                    <TableCell><RecordingPhoneStatus status={row.status} /></TableCell>
                    <TableCell align="right">
                      {canEditRecordingPhone(row) ? (
                        <Button size="small" onClick={() => setSelected(row.phone_number)} disabled={loading || failed}
                          aria-label={`${t("common.edit")} ${t("recordingEquipment.phone")} ${row.phone_number}`}>{t("common.edit")}</Button>
                      ) : <Typography variant="caption" color="text.secondary">{t("recordingEquipment.assignmentLocked")}</Typography>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        ) : null}
      </Stack>
      {phone ? (
        <EditPhoneDialog
          phone={phone}
          onClose={() => setSelected(null)}
          onSaved={(saved) => {
            setSelected(null);
            setNotice({ severity: "success", key: "recordingEquipment.registerSaved" });
            setPhones((rows) => rows.map((row) => row.phone_number === saved.phone_number ? saved : row));
          }}
          onRecheck={(key) => {
            setSelected(null);
            setNotice({ severity: "warning", key });
            reload();
          }}
        />
      ) : null}
    </Box>
  );
}
