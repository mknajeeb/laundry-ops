import { useCallback, useEffect, useState } from "react";
import {
  Alert, Box, Button, ButtonBase, LinearProgress, MenuItem, Paper, Stack, Table, TableBody,
  TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { getManagementRecordingEquipment } from "../api";
import ManagementHubNav from "../components/management/ManagementHubNav";
import RecordingEquipmentDetail from "../components/management/RecordingEquipmentDetail";
import RecordingAssignedEmployee from "../components/RecordingAssignedEmployee";
import RecordingPhoneStatus from "../components/RecordingPhoneStatus";
import { canAccessRecordingEquipment } from "../constants/recordingEquipmentAccess";
import { useAuth } from "../context/AuthContext";
import { useI18n } from "../i18n/I18nContext";
import { RECORDING_PHONE_NUMBERS } from "../opsMobile/recordingEquipment";
import { VEEWASH_DASHBOARD } from "../theme/veewashDashboard";
import { formatIsoEtWall } from "../utils/rinseTimeFormat";
import { usesExternalPartnerAccess } from "../utils/platformAccess";
import {
  EMPTY_RECORDING_HISTORY_FILTERS, formatRecordingDuration, RECORDING_EQUIPMENT_HISTORY_STATUSES,
  RECORDING_EQUIPMENT_SUMMARY, recordingAssignedEmployee, recordingAssignmentModeKey,
  recordingHistoryParams, recordingPhones,
} from "../utils/recordingEquipment";

const cardBorders = { available: "success.light", in_use: "warning.light", overdue: "error.light", inactive: "grey.400" };

function HistoryFilters({ draft, setDraft, applied, loading, onSearch, phoneNumbers }) {
  const { t } = useI18n();
  const change = (event) => {
    const { name, value } = event.target;
    setDraft((old) => ({ ...old, [name]: value }));
  };
  const hasFilters = Object.values(draft).some(Boolean) || Object.values(applied).some(Boolean);
  return (
    <Stack component="form" onSubmit={(event) => { event.preventDefault(); onSearch(draft); }} spacing={1}>
      <Box sx={{ display: "grid", gap: 1, gridTemplateColumns: { xs: "repeat(2, minmax(0, 1fr))", sm: "repeat(4, minmax(0, 1fr))" } }}>
        <TextField size="small" name="date" type="date" label={t("recordingEquipment.historyDate")} value={draft.date}
          onChange={change} slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: "1000-01-01", max: "9999-12-30" } }} />
        <TextField size="small" name="employee" label={t("pinMgmt.employee")} value={draft.employee}
          onChange={change} slotProps={{ htmlInput: { maxLength: 255 } }} />
        <TextField size="small" name="phone_number" select label={t("recordingEquipment.phone")} value={draft.phone_number} onChange={change}>
          <MenuItem value="">{t("recordingEquipment.allPhones")}</MenuItem>
          {phoneNumbers.map((number) => <MenuItem key={number} value={number}>{number}</MenuItem>)}
        </TextField>
        <TextField size="small" name="status" select label={t("recordingEquipment.status")} value={draft.status} onChange={change}>
          <MenuItem value="">{t("recordingEquipment.allStatuses")}</MenuItem>
          {RECORDING_EQUIPMENT_HISTORY_STATUSES.map((status) => <MenuItem key={status} value={status}>{t(`recordingEquipment.status.${status}`)}</MenuItem>)}
        </TextField>
      </Box>
      <Stack direction="row" spacing={1}>
        <Button type="submit" variant="contained" disabled={loading}>{t("common.search")}</Button>
        <Button disabled={loading || !hasFilters} onClick={() => {
          setDraft(EMPTY_RECORDING_HISTORY_FILTERS);
          onSearch(EMPTY_RECORDING_HISTORY_FILTERS);
        }}>{t("recordingEquipment.clearFilters")}</Button>
      </Stack>
    </Stack>
  );
}

function HistoryTable({ history, open, partnerReadOnly }) {
  const { t } = useI18n();
  if (!history.length) return <Typography color="text.secondary">{t("recordingEquipment.emptyHistory")}</Typography>;
  return (
    <TableContainer component={Paper} variant="outlined">
      <Table size="small" aria-labelledby="recording-history" sx={{ minWidth: 920, overflowWrap: "anywhere" }}>
        <TableHead>
          <TableRow>
            <TableCell>{t("recordingEquipment.phone")}</TableCell>
            <TableCell>{t("pinMgmt.employee")}</TableCell>
            <TableCell>{t("recordingEquipment.username")}</TableCell>
            {!partnerReadOnly && <TableCell>{t("recordingEquipment.serial")}</TableCell>}
            <TableCell>{t("recordingEquipment.status")}</TableCell>
            <TableCell>{t("recordingEquipment.collectedAt")}</TableCell>
            <TableCell>{t("recordingEquipment.returnedAt")}</TableCell>
            <TableCell>{t("recordingEquipment.duration")}</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {history.map((assignment) => (
            <TableRow key={assignment.id}>
              <TableCell component="th" scope="row">
                <Button size="small" onClick={() => open(assignment)}>{t("recordingEquipment.phone")} {assignment.phone_number}</Button>
              </TableCell>
              <TableCell>{assignment.employee_name || "—"}</TableCell>
              <TableCell>{assignment.recording_username || "—"}</TableCell>
              {!partnerReadOnly && <TableCell>{assignment.serial_number || "—"}</TableCell>}
              <TableCell><RecordingPhoneStatus status={assignment.status} /></TableCell>
              <TableCell>{formatIsoEtWall(assignment.collected_at)}</TableCell>
              <TableCell>{assignment.returned_at ? formatIsoEtWall(assignment.returned_at) : t("recordingEquipment.notReturned")}</TableCell>
              <TableCell>{formatRecordingDuration(assignment.duration_seconds, t)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

export default function ManagementRecordingEquipmentPage({ user }) {
  const { t } = useI18n();
  const { hasPerm } = useAuth();
  const partnerReadOnly = usesExternalPartnerAccess(user);
  const canReturn = !partnerReadOnly && canAccessRecordingEquipment(user, hasPerm, "return");
  const [draft, setDraft] = useState(EMPTY_RECORDING_HISTORY_FILTERS);
  const [query, setQuery] = useState({ filters: EMPTY_RECORDING_HISTORY_FILTERS, cursors: [null], history: false });
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState(null);
  const closeDetails = useCallback(() => setSelected(null), []);
  const [notice, setNotice] = useState(null);
  const cursor = query.cursors.at(-1);

  useEffect(() => {
    const request = new AbortController();
    const params = query.history
      ? recordingHistoryParams(query.filters, query.cursors.at(-1))
      : { summary_only: 1 };
    getManagementRecordingEquipment(params, request.signal)
      .then(({ data: result }) => {
        if (!request.signal.aborted) setData(result);
      })
      .catch((error) => {
        if (request.signal.aborted) return;
        if (partnerReadOnly && [401, 403].includes(error?.response?.status)) {
          setData(null);
          setSelected(null);
          window.dispatchEvent(new Event("external-partner-access-changed"));
        }
        setFailed(true);
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [query, partnerReadOnly]);

  // Keep the small status board current while visible. Do not fetch history
  // in the background or change the assignment during a return dialog.
  useEffect(() => {
    if ((!partnerReadOnly && selected) || loading || failed) return undefined;
    const request = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (document.visibilityState !== "visible" || pending) return;
      pending = true;
      try {
        const { data: { phones, summary, current } } = await getManagementRecordingEquipment({ summary_only: 1 }, request.signal);
        if (!request.signal.aborted) {
          setData((old) => {
            if (!old) return old;
            const shared = new Set(phones?.map((phone) => phone.phone_number));
            const history = partnerReadOnly ? old.history?.filter((row) => shared.has(row.phone_number)) : old.history;
            return { ...old, phones, summary, current, history };
          });
        }
      } catch (error) {
        if (!request.signal.aborted && partnerReadOnly && [401, 403].includes(error?.response?.status)) {
          setData(null);
          setSelected(null);
          setFailed(true);
          window.dispatchEvent(new Event("external-partner-access-changed"));
        }
      } finally {
        pending = false;
      }
    };
    const timer = window.setInterval(refresh, 30000);
    return () => {
      request.abort();
      window.clearInterval(timer);
    };
  }, [selected, loading, failed, partnerReadOnly]);

  const load = (filters = query.filters, cursors = query.cursors, history = query.history) => {
    setLoading(true);
    setFailed(false);
    setQuery({ filters, cursors, history });
  };
  const phones = partnerReadOnly ? (data?.phones ?? [])
    : data ? recordingPhones(data.phones ?? [], data.current ?? []) : [];
  const summaryStatuses = partnerReadOnly
    ? RECORDING_EQUIPMENT_SUMMARY.map((status) => status === "available" ? "unavailable" : status)
    : RECORDING_EQUIPMENT_SUMMARY;
  const next = data?.next_before_id;
  const currentPhone = phones.find((phone) => phone.phone_number === selected?.phoneNumber);
  const currentAssignment = phones.find((phone) => phone.phone_number === selected?.assignment?.phone_number)?.assignment;
  const historyAssignment = currentAssignment && currentAssignment.id === selected?.assignment?.id
    ? currentAssignment : selected?.assignment;
  const selectedInScope = !partnerReadOnly || phones.some((phone) =>
    phone.phone_number === (selected?.phoneNumber ?? selected?.assignment?.phone_number));

  return (
    <Box className="page" sx={{
      width: "100%", maxWidth: 1050, minHeight: "100%", mx: "auto",
      px: { xs: 1.5, sm: 2 }, pb: 3, bgcolor: VEEWASH_DASHBOARD.pageBackground,
    }}>
      {!partnerReadOnly && <ManagementHubNav activeId="recording_equipment" shellUser={user} />}
      <Stack spacing={2.25} sx={{ mt: 2 }}>
        <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1}>
          <Typography component="h1" variant="h5" fontWeight={800}>{t("shell.hub.recording_equipment")}</Typography>
          <Button size="small" disabled={loading} onClick={() => load()}>{t("common.refresh")}</Button>
        </Stack>
        {partnerReadOnly && <Typography color="text.secondary">{t("recordingEquipment.partnerReadOnly")}</Typography>}
        {loading ? <LinearProgress aria-label={t("recordingEquipment.loading")} /> : null}
        {notice ? <Alert severity={notice.severity} onClose={() => setNotice(null)}>{t(notice.key)}</Alert> : null}
        {failed ? (
          <Alert severity="error" action={<Button color="inherit" onClick={() => load()}>{t("recordingEquipment.retry")}</Button>}>
            {t(data ? "recordingEquipment.refreshError" : "recordingEquipment.loadError")}
          </Alert>
        ) : null}
        {data ? (
          <Stack component="section" aria-labelledby="recording-current" spacing={1} aria-busy={loading}>
            <Typography id="recording-current" component="h2" variant="h6">{t("recordingEquipment.current")}</Typography>
            <Box component="ul" sx={{ display: "flex", flexWrap: "wrap", listStyle: "none", p: 0, m: 0, gap: 0.75 }}>
              {summaryStatuses.map((status) => (
                <Paper component="li" key={status} variant="outlined" sx={{ px: 1, py: 0.6 }}>
                  <Stack direction="row" spacing={0.75} alignItems="center">
                    <RecordingPhoneStatus status={status} />
                    <Typography fontWeight={800}>{data.summary?.[status] ?? "—"}</Typography>
                  </Stack>
                </Paper>
              ))}
            </Box>
            <Typography variant="caption" color="text.secondary">
              {t("recordingEquipment.overdueCountHint")}
            </Typography>
            <Box component="ul" sx={{
              display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 142px), 1fr))",
              listStyle: "none", p: 0, m: 0, gap: 1,
            }}>
              {phones.map((phone) => (
                <Paper component="li" key={phone.phone_number} variant="outlined" sx={{
                  borderTop: "3px solid", borderTopColor: cardBorders[phone.status] ?? "divider",
                }}>
                  <ButtonBase onClick={() => setSelected({ phoneNumber: phone.phone_number })}
                    sx={{ display: "block", width: "100%", height: "100%", textAlign: "left", borderRadius: 1, p: 1.1 }}>
                    <Stack component="span" spacing={0.5} alignItems="flex-start">
                      <Typography component="span" fontWeight={800}>{t("recordingEquipment.phone")} {phone.phone_number}</Typography>
                      <RecordingPhoneStatus status={phone.status} />
                      {phone.recording_username ? (
                        <Typography component="span" variant="caption" sx={{ overflowWrap: "anywhere" }}>
                          {phone.recording_username}
                        </Typography>
                      ) : null}
                      {partnerReadOnly && phone.assigned_employee_name && (
                        <Typography component="span" variant="caption" color="text.secondary">
                          {t("recordingEquipment.partnerAssigned")}: {phone.assigned_employee_name}
                        </Typography>
                      )}
                      {!partnerReadOnly && (
                        <>
                          <Typography component="span" variant="caption" color="text.secondary">
                            {t("recordingEquipment.assignedEmployee")} · {t(recordingAssignmentModeKey(phone.fixed_assignment))}
                          </Typography>
                          <Typography component="span" variant="caption">
                            <RecordingAssignedEmployee employee={recordingAssignedEmployee(phone)} />
                          </Typography>
                          <Typography component="span" variant="caption" color="text.secondary">
                            {t("recordingEquipment.currentHolder")}: {phone.assignment
                              ? phone.assignment.employee_name || "—"
                              : t("recordingEquipment.noCurrentHolder")}
                          </Typography>
                        </>
                      )}
                      {phone.assignment ? (
                        <Typography component="span" variant="caption" color="text.secondary">
                          {partnerReadOnly ? `${t("recordingEquipment.partnerHolder")}: ${phone.assignment.employee_name} · ` : ""}
                          {formatIsoEtWall(phone.assignment.collected_at)}
                        </Typography>
                      ) : null}
                    </Stack>
                  </ButtonBase>
                </Paper>
              ))}
            </Box>
          </Stack>
        ) : null}
        <Stack component="section" aria-labelledby="recording-history" spacing={1.25} aria-busy={loading}>
          <Typography id="recording-history" component="h2" variant="h6">{t("recordingEquipment.history")}</Typography>
          {query.history ? (
            <>
              <HistoryFilters draft={draft} setDraft={setDraft} applied={query.filters} loading={loading}
                phoneNumbers={partnerReadOnly ? phones.map((phone) => phone.phone_number) : RECORDING_PHONE_NUMBERS}
                onSearch={(filters) => load(filters, [null])} />
              {!loading && !failed && data ? <HistoryTable history={data.history ?? []} partnerReadOnly={partnerReadOnly}
                open={(assignment) => setSelected({ assignment })} /> : null}
              <Stack direction="row" spacing={1}>
                <Button variant="outlined" disabled={loading || query.cursors.length < 2}
                  onClick={() => load(query.filters, query.cursors.slice(0, -1))}>{t("recordingEquipment.newer")}</Button>
                <Button variant="outlined" disabled={loading || failed || next == null || next === cursor}
                  onClick={() => load(query.filters, [...query.cursors, next])}>{t("recordingEquipment.older")}</Button>
              </Stack>
            </>
          ) : (
            <Button sx={{ alignSelf: "flex-start" }} variant="outlined" disabled={loading}
              onClick={() => load(EMPTY_RECORDING_HISTORY_FILTERS, [null], true)}>{t("recordingEquipment.showHistory")}</Button>
          )}
        </Stack>
      </Stack>
      {selected && selectedInScope && (currentPhone || selected.assignment) ? (
        <RecordingEquipmentDetail
          key={currentPhone ? `phone-${currentPhone.phone_number}` : `assignment-${selected.assignment.id}`}
          phone={currentPhone}
          assignment={currentPhone?.assignment ?? historyAssignment}
          partnerReadOnly={partnerReadOnly}
          canReturn={canReturn && !loading && !failed &&
            (Boolean(currentPhone) || Boolean(currentAssignment && currentAssignment === historyAssignment))}
          onClose={closeDetails}
          onOpenAssignment={(assignment) => setSelected({ assignment })}
          onViewHistory={(phoneNumber) => {
            const filters = { ...EMPTY_RECORDING_HISTORY_FILTERS, phone_number: phoneNumber };
            setSelected(null);
            setDraft(filters);
            load(filters, [null], true);
            window.requestAnimationFrame(() => document.getElementById("recording-history")?.scrollIntoView());
          }}
          onReturn={(notice) => {
            setNotice(notice);
            setSelected(null);
            load();
          }}
        />
      ) : null}
    </Box>
  );
}
