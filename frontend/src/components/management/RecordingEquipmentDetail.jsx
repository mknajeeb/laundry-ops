import { useEffect, useId, useRef, useState } from "react";
import {
  Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, LinearProgress, Stack, TextField, Typography,
} from "@mui/material";
import { getManagementRecordingEquipment, recordExceptionalEquipmentReturn } from "../../api";
import { useI18n } from "../../i18n/I18nContext";
import { ambiguousRecordingFailure } from "../../opsMobile/recordingEquipment";
import { formatIsoEtWall } from "../../utils/rinseTimeFormat";
import {
  formatRecordingDuration, isOpenEquipmentAssignment, recordingAssignedEmployee, recordingAssignmentModeKey,
} from "../../utils/recordingEquipment";
import RecordingAssignedEmployee from "../RecordingAssignedEmployee";
import RecordingPhoneStatus from "../RecordingPhoneStatus";
import RecordingReservationAudit from "./RecordingReservationAudit";

export default function RecordingEquipmentDetail({
  phone, assignment, canReturn, partnerReadOnly = false, onClose, onReturn, onOpenAssignment, onViewHistory,
}) {
  const { t } = useI18n();
  const titleId = useId();
  const [reason, setReason] = useState("");
  const [recording, setRecording] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const [history, setHistory] = useState(null);
  const [historyFailed, setHistoryFailed] = useState(false);
  const pending = useRef(false);
  const number = phone?.phone_number;
  const phoneNumber = number ?? assignment?.phone_number;
  useEffect(() => {
    if (number == null) return undefined;
    const request = new AbortController();
    getManagementRecordingEquipment({ phone_number: number }, request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setHistory(data.history ?? []);
      })
      .catch((error) => {
        if (request.signal.aborted) return;
        if (partnerReadOnly && [401, 403, 404].includes(error?.response?.status)) {
          onClose();
          window.dispatchEvent(new Event("external-partner-access-changed"));
          return;
        }
        setHistoryFailed(true);
      });
    return () => request.abort();
  }, [number, partnerReadOnly, onClose]);
  const canRecord = !partnerReadOnly && canReturn && isOpenEquipmentAssignment(assignment);
  const status = phone?.status ?? assignment?.status;
  const detail = [
    ["recordingEquipment.username", phone ? phone.recording_username : assignment?.recording_username],
    ...(!partnerReadOnly ? [
      ["recordingEquipment.serial", phone ? phone.serial_number : assignment?.serial_number],
    ] : []),
    ...(phone && !partnerReadOnly ? [
      ["recordingEquipment.assignedEmployee", <RecordingAssignedEmployee employee={recordingAssignedEmployee(phone)} />],
      ["recordingEquipment.assignmentMode", t(recordingAssignmentModeKey(phone.fixed_assignment))],
      ["recordingEquipment.currentHolder", assignment ? assignment.employee_name : t("recordingEquipment.noCurrentHolder")],
    ] : []),
    ...(phone && partnerReadOnly ? [
      ["recordingEquipment.partnerAssigned", phone.assigned_employee_name],
    ] : []),
    ...(assignment ? [
      ...(partnerReadOnly || !phone ? [
        [partnerReadOnly && !assignment.returned_at ? "recordingEquipment.partnerHolder" : "pinMgmt.employee", assignment.employee_name],
      ] : []),
      ["recordingEquipment.collectedAt", formatIsoEtWall(assignment.collected_at)],
      ["recordingEquipment.returnedAt", assignment.returned_at ? formatIsoEtWall(assignment.returned_at) : t("recordingEquipment.notReturned")],
      ["recordingEquipment.duration", formatRecordingDuration(assignment.duration_seconds, t)],
      ...(assignment.returned_at && !partnerReadOnly ? [
        ["recordingEquipment.returnedBy", assignment.returned_by_name],
        ["recordingEquipment.returnReason", assignment.return_reason],
      ] : []),
    ] : []),
  ];

  const submit = async (event) => {
    event.preventDefault();
    if (!canRecord || !reason.trim() || pending.current) return;
    pending.current = true;
    setSaving(true);
    setFailed(false);
    try {
      await recordExceptionalEquipmentReturn(assignment.id, reason.trim());
      onReturn({ severity: "success", key: "recordingEquipment.returned" });
    } catch (error) {
      const code = error?.response?.status;
      if (code === 404 || code === 409 || ambiguousRecordingFailure(error)) {
        onReturn({ severity: "warning", key: "recordingEquipment.returnRecheck" });
      } else {
        setFailed(true);
      }
    } finally {
      pending.current = false;
      setSaving(false);
    }
  };

  return (
    <Dialog open onClose={saving ? undefined : onClose} fullWidth maxWidth="xs" aria-labelledby={titleId}>
      <Box component="form" onSubmit={submit}>
        <DialogTitle id={titleId}>{t("recordingEquipment.phone")} {phoneNumber}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.5} alignItems="flex-start">
            <RecordingPhoneStatus status={status} />
            <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.4fr)", gap: 1, m: 0, width: "100%" }}>
              {detail.map(([key, value]) => (
                <Box key={key} sx={{ display: "contents" }}>
                  <Typography component="dt" variant="body2" color="text.secondary">{t(key)}</Typography>
                  <Typography component="dd" variant="body2" sx={{ m: 0, overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>{value || "—"}</Typography>
                </Box>
              ))}
            </Box>
            {phone && !recording ? (
              <Stack spacing={0.5} width="100%">
                <Typography component="h3" variant="subtitle2">{t("recordingEquipment.history")}</Typography>
                {historyFailed ? <Typography color="error">{t("recordingEquipment.loadError")}</Typography>
                  : history == null ? <LinearProgress aria-label={t("recordingEquipment.loading")} />
                    : history.length === 0 ? <Typography color="text.secondary">{t("recordingEquipment.emptyHistory")}</Typography>
                      : history.slice(0, 3).map((row) => (
                        <Button key={row.id} size="small" sx={{ justifyContent: "flex-start", textAlign: "left", textTransform: "none" }}
                          onClick={() => onOpenAssignment(row)}>
                          {row.employee_name} · {formatIsoEtWall(row.collected_at)}
                        </Button>
                      ))}
                <Button size="small" sx={{ alignSelf: "flex-start" }} onClick={() => onViewHistory(number)}>
                  {t("recordingEquipment.showHistory")}
                </Button>
              </Stack>
            ) : null}
            {!partnerReadOnly && phoneNumber != null && !recording
              ? <RecordingReservationAudit key={phoneNumber} phoneNumber={phoneNumber} /> : null}
            {canRecord && recording ? (
              <>
                <Typography variant="body2">{t("recordingEquipment.returnHint")}</Typography>
                <TextField autoFocus fullWidth multiline required minRows={2} label={t("recordingEquipment.returnReason")}
                  value={reason} onChange={(event) => setReason(event.target.value)} disabled={saving}
                  slotProps={{ htmlInput: { maxLength: 500 } }} />
                {failed ? <Alert severity="error">{t("recordingEquipment.saveError")}</Alert> : null}
              </>
            ) : null}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose} disabled={saving}>{t("recordingEquipment.close")}</Button>
          {canRecord && !recording ? (
            <Button type="button" variant="outlined" onClick={() => setRecording(true)}>{t("recordingEquipment.exceptionalReturn")}</Button>
          ) : null}
          {canRecord && recording ? (
            <Button type="submit" variant="contained" disabled={saving || !reason.trim()}>
              {t(saving ? "recordingEquipment.saving" : "recordingEquipment.confirmReturn")}
            </Button>
          ) : null}
        </DialogActions>
      </Box>
    </Dialog>
  );
}
