import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert, Autocomplete, Box, Button, ButtonBase, LinearProgress, MenuItem, Paper, Stack, Table, TableBody,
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
  applyPartnerRecordingResponse, EMPTY_RECORDING_HISTORY_FILTERS, formatRecordingDuration,
  partnerRecordingParams, partnerRecordingPhoneScope, RECORDING_EQUIPMENT_HISTORY_STATUSES, RECORDING_EQUIPMENT_SUMMARY,
  RECORDING_HISTORY_PRESETS, recordingAssignedEmployee, recordingAssignmentModeKey, recordingHistoryParams,
  recordingHistoryRange, recordingPhones,
} from "../utils/recordingEquipment";

const cardBorders = { available: "success.light", in_use: "warning.light", overdue: "error.light", inactive: "grey.400" };

function HistoryFilters({ draft, setDraft, applied, loading, onSearch, phoneNumbers, usernames = [] }) {
  const { t } = useI18n();
  const allUsernames = t("recordingEquipment.allUsernames");
  const selectedUsername = usernames.includes(draft.recording_username) ? draft.recording_username : "";
  const invalidRange = Boolean(draft.from_date && draft.to_date && draft.from_date > draft.to_date);
  const change = (event) => {
    const { name, value } = event.target;
    setDraft((old) => {
      if (name === "preset") {
        return { ...old, preset: value, ...(value === "custom" ? {} : recordingHistoryRange(value)) };
      }
      const preset = name === "from_date" || name === "to_date" ? "custom" : old.preset;
      return { ...old, [name]: value, preset };
    });
  };
  const hasFilters = Object.values(draft).some(Boolean) || Object.values(applied).some(Boolean);
  const selectDefaults = (empty, display = (value) => value) => ({
    inputLabel: { shrink: true },
    select: { displayEmpty: true, renderValue: (value) => value ? display(value) : empty },
  });
  return (
    <Stack component="form" onSubmit={(event) => {
      event.preventDefault();
      if (!invalidRange && !loading) onSearch({ ...draft, recording_username: selectedUsername });
    }} spacing={1.25}>
      <Box sx={{ display: "grid", gap: 1.25, gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 183px), 1fr))" }}>
        <TextField size="small" name="preset" select label={t("recordingEquipment.dateRange")} value={draft.preset} onChange={change}
          slotProps={selectDefaults(t("recordingEquipment.allDates"), (value) => t(`recordingEquipment.range.${value}`))}>
          <MenuItem value="">{t("recordingEquipment.allDates")}</MenuItem>
          {RECORDING_HISTORY_PRESETS.map((preset) => (
            <MenuItem key={preset} value={preset}>{t(`recordingEquipment.range.${preset}`)}</MenuItem>
          ))}
        </TextField>
        {["from_date", "to_date"].map((key) => (
          <TextField key={key} size="small" name={key} type="date" label={t(`recordingEquipment.${key}`)}
            value={draft[key]} onChange={change} error={invalidRange}
            slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: "1000-01-01", max: "9999-12-30" } }} />
        ))}
        <Autocomplete size="small" disableClearable options={["", ...usernames]} value={selectedUsername}
          getOptionLabel={(option) => option || allUsernames}
          getOptionKey={(option) => option}
          onChange={(_, value) => setDraft((old) => ({ ...old, recording_username: value }))}
          renderInput={(params) => <TextField {...params} label={t("recordingEquipment.username")} />} />
        <TextField size="small" name="phone_number" select label={t("recordingEquipment.phone")} value={draft.phone_number}
          onChange={change} slotProps={selectDefaults(t("recordingEquipment.allPhones"))}>
          <MenuItem value="">{t("recordingEquipment.allPhones")}</MenuItem>
          {phoneNumbers.map((number) => <MenuItem key={number} value={number}>{number}</MenuItem>)}
        </TextField>
        <TextField size="small" name="status" select label={t("recordingEquipment.status")} value={draft.status} onChange={change}
          slotProps={selectDefaults(t("recordingEquipment.allStatuses"), (value) => t(`recordingEquipment.status.${value}`))}>
          <MenuItem value="">{t("recordingEquipment.allStatuses")}</MenuItem>
          {RECORDING_EQUIPMENT_HISTORY_STATUSES.map((status) => <MenuItem key={status} value={status}>{t(`recordingEquipment.status.${status}`)}</MenuItem>)}
        </TextField>
      </Box>
      {invalidRange && <Typography role="alert" variant="body2" color="error">{t("recordingEquipment.invalidRange")}</Typography>}
      <Stack direction="row" spacing={1}>
        <Button type="submit" variant="contained" disabled={loading || invalidRange}>{t("common.search")}</Button>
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
                {partnerReadOnly ? `${t("recordingEquipment.phone")} ${assignment.phone_number}`
                  : <Button size="small" onClick={() => open(assignment)}>{t("recordingEquipment.phone")} {assignment.phone_number}</Button>}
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

const partnerSummaryStatuses = ["available", "in_use", "overdue", "inactive"];

export function PartnerRecordingEquipmentBoard({ board, loading }) {
  const { t } = useI18n();
  return (
    <Stack component="section" aria-labelledby="recording-current" spacing={1} aria-busy={loading}>
      <Typography id="recording-current" component="h2" variant="h6">{t("recordingEquipment.current")}</Typography>
      <Box component="ul" sx={{ display: "flex", flexWrap: "wrap", listStyle: "none", p: 0, m: 0, gap: 0.75 }}>
        {partnerSummaryStatuses.map((status) => (
          <Paper component="li" key={status} variant="outlined" sx={{ px: 1, py: 0.6 }}>
            <Stack direction="row" spacing={0.75} alignItems="center">
              <RecordingPhoneStatus status={status} />
              <Typography fontWeight={800}>{board.summary?.[status] ?? "—"}</Typography>
            </Stack>
          </Paper>
        ))}
      </Box>
      <Typography variant="caption" color="text.secondary">{t("recordingEquipment.overdueCountHint")}</Typography>
      <Box component="ul" sx={{
        display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 205px), 1fr))",
        listStyle: "none", p: 0, m: 0, gap: 1,
      }}>
        {board.phones.map(({ phone_number, status, recording_username, assigned_employee_name, assignment }) => {
          const holder = assignment?.employee_name || (
            !assignment && (status === "available" || status === "inactive")
              ? t("recordingEquipment.noCurrentHolder")
              : t("recordingEquipment.partnerHolderNotShared")
          );
          const fields = [
            ["recordingEquipment.username", recording_username],
            ["recordingEquipment.partnerAssigned", assigned_employee_name],
            ["recordingEquipment.partnerHolder", holder],
            ...(assignment ? [
              ["recordingEquipment.collectedAt", formatIsoEtWall(assignment.collected_at)],
              ["recordingEquipment.duration", formatRecordingDuration(assignment.duration_seconds, t)],
            ] : []),
          ];
          return (
            <Paper component="li" key={phone_number} variant="outlined" sx={{
              borderTop: "3px solid", borderTopColor: cardBorders[status] ?? "divider", p: 1.1,
            }}>
              <Stack spacing={0.5} alignItems="flex-start">
                <Typography component="h3" fontWeight={800}>{t("recordingEquipment.phone")} {phone_number}</Typography>
                <RecordingPhoneStatus status={status} />
                <Box component="dl" sx={{ m: 0, width: "100%", overflowWrap: "anywhere" }}>
                  {fields.map(([label, value]) => (
                    <Box key={label} sx={{ display: "flex", columnGap: 0.5, flexWrap: "wrap" }}>
                      <Typography component="dt" variant="body2" color="text.secondary">{t(label)}:</Typography>
                      <Typography component="dd" variant="body2" sx={{ m: 0 }}>{value || "—"}</Typography>
                    </Box>
                  ))}
                </Box>
              </Stack>
            </Paper>
          );
        })}
      </Box>
    </Stack>
  );
}

export function PartnerRecordingEquipmentHistory({ board, history, loading, onLoad }) {
  const { t } = useI18n();
  const [draft, setDraft] = useState(EMPTY_RECORDING_HISTORY_FILTERS);
  if (board?.history_available !== true) return null;
  const cursor = history?.cursors.at(-1);
  return (
    <Stack component="section" aria-labelledby="recording-history" spacing={1.25} aria-busy={loading}>
      <Typography id="recording-history" component="h2" variant="h6">{t("recordingEquipment.history")}</Typography>
      <Typography variant="body2" color="text.secondary">{t("recordingEquipment.partnerHistoryScope")}</Typography>
      {history ? (
        <>
          <HistoryFilters draft={draft} setDraft={setDraft} applied={history.filters} loading={loading}
            phoneNumbers={board.phones.map(({ phone_number }) => phone_number)} usernames={history.usernames}
            onSearch={(filters) => onLoad({ filters, cursors: [null] })} />
          {!loading && <HistoryTable history={history.rows} partnerReadOnly />}
          <Stack direction="row" spacing={1}>
            <Button variant="outlined" disabled={loading || history.cursors.length < 2}
              onClick={() => onLoad({ filters: history.filters, cursors: history.cursors.slice(0, -1) })}>
              {t("recordingEquipment.newer")}
            </Button>
            <Button variant="outlined" disabled={loading || history.next == null || history.next === cursor}
              onClick={() => onLoad({ filters: history.filters, cursors: [...history.cursors, history.next] })}>
              {t("recordingEquipment.older")}
            </Button>
          </Stack>
        </>
      ) : (
        <Button sx={{ alignSelf: "flex-start" }} variant="outlined" disabled={loading}
          onClick={() => onLoad({ filters: EMPTY_RECORDING_HISTORY_FILTERS, cursors: [null] })}>
          {t("recordingEquipment.showHistory")}
        </Button>
      )}
    </Stack>
  );
}

function PartnerRecordingEquipmentDashboard() {
  const { t } = useI18n();
  const [{ board, history }, setView] = useState({ board: null, history: null });
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const activeRequest = useRef(null);

  const load = useCallback(async (historyRequest = null, background = false) => {
    if (background && activeRequest.current) return;
    activeRequest.current?.abort();
    const request = new AbortController();
    activeRequest.current = request;
    if (!background) {
      setLoading(true);
      setFailed(false);
    }

    try {
      const { data } = await getManagementRecordingEquipment(partnerRecordingParams(historyRequest), request.signal);
      if (request.signal.aborted) return;
      setView((previous) => applyPartnerRecordingResponse(previous, data, historyRequest));
      setFailed(false);
    } catch (error) {
      if (request.signal.aborted) return;
      const accessDenied = [401, 403].includes(error?.response?.status);
      setView(({ board: previousBoard }) => ({
        board: previousBoard && !accessDenied ? { ...previousBoard, history_available: false } : null,
        history: null,
      }));
      setFailed(true);
      if (accessDenied) window.dispatchEvent(new Event("external-partner-access-changed"));
    } finally {
      if (activeRequest.current === request) {
        activeRequest.current = null;
        if (!background) setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") load(null, true);
    }, 30000);
    return () => {
      window.clearInterval(timer);
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [load]);

  return (
    <Box className="page" sx={{
      width: "100%", maxWidth: 1600, minWidth: 0, minHeight: "100%", mx: "auto",
      px: { xs: 1.5, sm: 2 }, pb: 3, bgcolor: VEEWASH_DASHBOARD.pageBackground,
    }}>
      <Stack spacing={2.25} sx={{ mt: 2 }}>
        <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1}>
          <Typography component="h1" variant="h5" fontWeight={800}>{t("recordingEquipment.partnerTitle")}</Typography>
          <Button size="small" disabled={loading} onClick={() => load()}>{t("common.refresh")}</Button>
        </Stack>
        <Typography color="text.secondary">{t("recordingEquipment.partnerReadOnly")}</Typography>
        {loading && <LinearProgress aria-label={t("recordingEquipment.loading")} />}
        {failed && (
          <Alert severity="error" action={<Button color="inherit" onClick={() => load()}>{t("recordingEquipment.retry")}</Button>}>
            {t(board ? "recordingEquipment.refreshError" : "recordingEquipment.loadError")}
          </Alert>
        )}
        {board && <PartnerRecordingEquipmentBoard board={board} loading={loading} />}
        {board?.history_available && (
          <PartnerRecordingEquipmentHistory key={board.history_scope ?? partnerRecordingPhoneScope(board.phones)}
            board={board} history={history} loading={loading} onLoad={load} />
        )}
      </Stack>
    </Box>
  );
}

export default function ManagementRecordingEquipmentPage({ user }) {
  return usesExternalPartnerAccess(user)
    ? <PartnerRecordingEquipmentDashboard />
    : <StaffRecordingEquipmentPage user={user} />;
}

function StaffRecordingEquipmentPage({ user }) {
  const { t } = useI18n();
  const { hasPerm } = useAuth();
  const canReturn = canAccessRecordingEquipment(user, hasPerm, "return");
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
      .catch(() => {
        if (!request.signal.aborted) setFailed(true);
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [query]);

  // Keep the small status board current while visible. Do not fetch history
  // in the background or change the assignment during a return dialog.
  useEffect(() => {
    if (selected || loading || failed) return undefined;
    const request = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (document.visibilityState !== "visible" || pending) return;
      pending = true;
      try {
        const { data: { phones, summary, current } } = await getManagementRecordingEquipment({ summary_only: 1 }, request.signal);
        if (!request.signal.aborted) {
          setData((old) => old ? { ...old, phones, summary, current } : old);
        }
      } catch {
        // Keep the last status board if a background refresh fails.
      } finally {
        pending = false;
      }
    };
    const timer = window.setInterval(refresh, 30000);
    return () => {
      request.abort();
      window.clearInterval(timer);
    };
  }, [selected, loading, failed]);

  const load = (filters = query.filters, cursors = query.cursors, history = query.history) => {
    setLoading(true);
    setFailed(false);
    setQuery({ filters, cursors, history });
  };
  const phones = data ? recordingPhones(data.phones ?? [], data.current ?? []) : [];
  const next = data?.next_before_id;
  const currentPhone = phones.find((phone) => phone.phone_number === selected?.phoneNumber);
  const currentAssignment = phones.find((phone) => phone.phone_number === selected?.assignment?.phone_number)?.assignment;
  const historyAssignment = currentAssignment && currentAssignment.id === selected?.assignment?.id
    ? currentAssignment : selected?.assignment;
  return (
    <Box className="page" sx={{
      width: "100%", maxWidth: 1600, minWidth: 0, minHeight: "100%", mx: "auto",
      px: { xs: 1.5, sm: 2 }, pb: 3, bgcolor: VEEWASH_DASHBOARD.pageBackground,
    }}>
      <ManagementHubNav activeId="recording_equipment" shellUser={user} />
      <Stack spacing={2.25} sx={{ mt: 2 }}>
        <Stack direction="row" alignItems="center" justifyContent="space-between" gap={1}>
          <Typography component="h1" variant="h5" fontWeight={800}>{t("shell.hub.recording_equipment")}</Typography>
          <Button size="small" disabled={loading} onClick={() => load()}>{t("common.refresh")}</Button>
        </Stack>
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
              {RECORDING_EQUIPMENT_SUMMARY.map((status) => (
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
                      {phone.assignment ? (
                        <Typography component="span" variant="caption" color="text.secondary">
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
                phoneNumbers={RECORDING_PHONE_NUMBERS} usernames={data?.history_recording_usernames}
                onSearch={(filters) => load(filters, [null])} />
              {!loading && !failed && data ? <HistoryTable history={data.history ?? []}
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
      {selected && (currentPhone || selected.assignment) ? (
        <RecordingEquipmentDetail
          key={currentPhone ? `phone-${currentPhone.phone_number}` : `assignment-${selected.assignment.id}`}
          phone={currentPhone}
          assignment={currentPhone?.assignment ?? historyAssignment}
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
