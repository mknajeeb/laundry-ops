import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import {
  allowNotificationDeviceReconnect,
  getNotificationCenter,
  getNotificationEmployeeDevices,
  getNotificationOutbox,
  retryNotificationOutbox,
  getNotificationManagementUsers,
  previewNotificationBroadcast,
  revokeNotificationDevice,
  saveNotificationBroadcastExclusions,
  sendNotificationBroadcast,
} from "../api";
import { OPS_MOBILE } from "../opsMobile/tokens";
import {
  bulkExclusion,
  clearEmployees,
  employeeId,
  formatDeliveryWhen,
  issuesRecipientGaps,
  matchesReadinessFilter,
  overviewMetrics,
  pageOf,
  resultLabel,
  selectEmployees,
  setExclusion,
  toggleEmployee,
  unreachableAssignees,
} from "../notificationCenter";
import NotificationAssignments from "./NotificationAssignments";

const cardSx = {
  border: `1px solid ${OPS_MOBILE.border}`,
  borderRadius: `${OPS_MOBILE.radius.card}px`,
  bgcolor: OPS_MOBILE.surface,
  p: 1.5,
};

const buttonSx = { textTransform: "none", px: 1.5, py: 0.75, fontWeight: 700, borderRadius: `${OPS_MOBILE.radius.button}px` };

function Stat({ label, value, tone, onClick }) {
  return (
    <Box
      component="button"
      type="button"
      onClick={onClick}
      aria-label={`${label}: ${value}`}
      sx={{
        ...cardSx,
        minWidth: 0,
        width: "100%",
        textAlign: "left",
        cursor: "pointer",
        font: "inherit",
        color: "inherit",
        "&:hover": { borderColor: OPS_MOBILE.navy, bgcolor: OPS_MOBILE.mist },
        "&:focus-visible": { outline: `2px solid ${OPS_MOBILE.navy}`, outlineOffset: 2 },
      }}
    >
      <Typography sx={{ fontSize: "1.5rem", fontWeight: 800, color: tone || OPS_MOBILE.navy, lineHeight: 1.1 }}>
        {value}
      </Typography>
      <Typography variant="body2" color="text.secondary">{label}</Typography>
    </Box>
  );
}

function AffectedAccounts({ title, people }) {
  return (
    <Box sx={cardSx} data-testid="affected-accounts">
      <Typography sx={{ fontWeight: 800, mb: 1 }}>{title}</Typography>
      {(people || []).map((person) => (
        <Box key={person.user_id} sx={{ py: 1, borderTop: `1px solid ${OPS_MOBILE.border}` }}>
          <Typography sx={{ fontWeight: 700 }}>{person.employee_name} · {person.username}</Typography>
          <Typography variant="body2">Category: {(person.categories || []).join(", ") || "Assigned notification"}</Typography>
          <Typography variant="body2">Status: {person.readiness_label}</Typography>
          <Typography variant="body2" color="text.secondary">{person.action}</Typography>
        </Box>
      ))}
      {(people || []).length === 0 ? <Typography variant="body2">No accounts in this view.</Typography> : null}
    </Box>
  );
}

function personLine(person) {
  const account = person.username ? ` · ${person.username}` : "";
  return `${person.employee_name || "Employee"}${account}`;
}

function platformLabel(platform) {
  if (platform === "ios") return "iPhone";
  if (platform === "android") return "Android";
  return "Web";
}

function subscriptionLabel(device) {
  if (device?.relink_blocked) return "Blocked";
  if (device?.status === "revoked") return "Unlinked";
  if (device?.opted_in) return "Opted in";
  return "Turned off";
}

function statusTone(code) {
  if (code === "ready" || code === "verification_pending") return OPS_MOBILE.success;
  if (code === "not_registered") return OPS_MOBILE.muted;
  return "#b45309";
}

export default function NotificationCenter({ advanced = null }) {
  const [view, setView] = useState("home");
  const [center, setCenter] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("attention");
  const [readinessQuery, setReadinessQuery] = useState("");
  const [readinessPage, setReadinessPage] = useState(1);
  const [openEmployee, setOpenEmployee] = useState(null);
  const [deviceDetail, setDeviceDetail] = useState(null);
  const [deviceError, setDeviceError] = useState("");
  const [deviceLoading, setDeviceLoading] = useState(false);
  const [deviceBusy, setDeviceBusy] = useState(false);
  const [deviceConfirm, setDeviceConfirm] = useState(null);
  const [audience, setAudience] = useState("all");
  const [selected, setSelected] = useState([]);
  const [groupId, setGroupId] = useState(null);
  const [directory, setDirectory] = useState([]);
  const [announceQuery, setAnnounceQuery] = useState("");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [preview, setPreview] = useState(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [sendNote, setSendNote] = useState("");
  const [showExcluded, setShowExcluded] = useState(false);
  const [historyQuery, setHistoryQuery] = useState("");
  const [openEvent, setOpenEvent] = useState("");
  const [excluded, setExcluded] = useState([]);
  const [audienceQuery, setAudienceQuery] = useState("");
  const [audienceFilter, setAudienceFilter] = useState("all");
  const [audienceChecked, setAudienceChecked] = useState([]);
  const [audiencePage, setAudiencePage] = useState(1);
  const [savingAudience, setSavingAudience] = useState(false);
  const [audienceNote, setAudienceNote] = useState("");
  const [recipientFilter, setRecipientFilter] = useState("");
  const [outbox, setOutbox] = useState([]);
  const [outboxHealth, setOutboxHealth] = useState({});

  const load = useCallback(() => {
    setLoading(true);
    return getNotificationCenter()
      .then((res) => {
        setCenter(res.data || null);
        setExcluded((res.data?.excluded_user_ids || []).map(Number));
        setError("");
      })
      .catch((err) => {
        setCenter(null);
        setError(err?.response?.data?.error || err?.message || "Notifications are unavailable.");
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (view !== "history") return undefined;
    let cancelled = false;
    getNotificationOutbox()
      .then((res) => {
        if (!cancelled) {
          setOutbox(res.data?.events || []);
          setOutboxHealth(res.data?.health || {});
        }
      })
      .catch(() => {
        if (!cancelled) setOutbox([]);
      });
    return () => {
      cancelled = true;
    };
  }, [view]);

  useEffect(() => {
    if (view !== "announce" || audience !== "selected") return undefined;
    const handle = setTimeout(() => {
      getNotificationManagementUsers(announceQuery)
        .then((res) => setDirectory(res.data?.users || []))
        .catch(() => setDirectory([]));
    }, 200);
    return () => clearTimeout(handle);
  }, [announceQuery, audience, view]);

  const employees = center?.employees || [];
  const metrics = overviewMetrics(employees);
  const assignedGaps = unreachableAssignees(center?.critical_assignees || []);
  const issueGaps = issuesRecipientGaps(center?.critical_assignees || []);
  const excludedIds = useMemo(() => new Set(excluded.map(Number)), [excluded]);
  const visibleEmployees = employees.filter((person) => {
    const text = `${person.employee_name} ${person.username}`.toLowerCase();
    if (readinessQuery && !text.includes(readinessQuery.toLowerCase())) return false;
    return matchesReadinessFilter(person, filter);
  });
  const readinessSlice = pageOf(visibleEmployees, readinessPage, 20);
  const audienceRows = employees.filter((person) => {
    const text = `${person.employee_name} ${person.username}`.toLowerCase();
    if (audienceQuery && !text.includes(audienceQuery.toLowerCase())) return false;
    if (audienceFilter === "excluded") return excludedIds.has(Number(person.user_id));
    return true;
  });
  const audienceSlice = pageOf(audienceRows, audiencePage, 20);
  const history = useMemo(() => {
    const needle = historyQuery.trim().toLowerCase();
    return (center?.deliveries || []).filter((event) => {
      if (!needle) return true;
      const people = (event.recipients || []).map((row) => row.employee_name).join(" ");
      return `${event.title} ${people}`.toLowerCase().includes(needle);
    });
  }, [center, historyQuery]);

  const showEmployeeDevices = async (person) => {
    if (openEmployee === person.user_id) {
      setOpenEmployee(null);
      setDeviceDetail(null);
      setDeviceConfirm(null);
      return;
    }
    setOpenEmployee(person.user_id);
    setDeviceDetail(null);
    setDeviceError("");
    setDeviceLoading(true);
    try {
      const res = await getNotificationEmployeeDevices(person.user_id);
      setDeviceDetail(res.data || null);
    } catch (err) {
      setDeviceError(err?.response?.data?.error || "Devices could not be loaded.");
    } finally {
      setDeviceLoading(false);
    }
  };

  const confirmDeviceAction = async () => {
    const target = deviceConfirm;
    if (!target?.id || deviceBusy) return;
    setDeviceBusy(true);
    setDeviceError("");
    try {
      if (target.action === "reconnect") {
        await allowNotificationDeviceReconnect(target.id);
      } else {
        await revokeNotificationDevice(
          target.id,
          target.action === "unlink" ? "unlinked" : "admin_revoked",
          target.action === "unlink" ? "unlink" : "revoke",
        );
      }
      const res = await getNotificationEmployeeDevices(target.user_id);
      setDeviceDetail(res.data || null);
      setDeviceConfirm(null);
      await load();
    } catch (err) {
      setDeviceError(err?.response?.data?.error || "The device could not be updated.");
    } finally {
      setDeviceBusy(false);
    }
  };

  const openSummary = (next) => {
    if (next === "unreachable" || next === "issues") {
      setRecipientFilter(next);
      setView("recipients");
      return;
    }
    setFilter(next);
    setReadinessQuery("");
    setReadinessPage(1);
    setView("readiness");
  };

  const review = async () => {
    setSendNote("");
    setPreview(null);
    try {
      const res = await previewNotificationBroadcast({
        audience,
        user_ids: selected,
        group_id: groupId,
        title,
        message,
      });
      setPreview(res.data);
      if (res.data?.ok) setConfirmOpen(true);
      else setSendNote(res.data?.error || "That audience cannot be used.");
    } catch (err) {
      setSendNote(err?.response?.data?.error || err?.message || "The preview could not be built.");
    }
  };

  const confirmSend = async () => {
    setConfirmOpen(false);
    try {
      const res = await sendNotificationBroadcast({
        audience,
        user_ids: selected,
        group_id: groupId,
        title,
        message,
        idempotency_key: preview?.idempotency_key,
      });
      setSendNote(
        res.data?.error === "dispatch_disabled"
          ? "Sending is not enabled. No announcement was sent."
          : (res.data?.error || "No announcement was sent."),
      );
    } catch (err) {
      setSendNote(err?.response?.data?.error || "No announcement was sent.");
    }
  };

  const saveAudience = async () => {
    setSavingAudience(true);
    setAudienceNote("");
    try {
      await saveNotificationBroadcastExclusions(excluded);
      await load();
      setAudienceNote("Saved.");
    } catch (err) {
      setAudienceNote(err?.response?.data?.error || err?.message || "The audience could not be saved.");
    } finally {
      setSavingAudience(false);
    }
  };

  if (loading && !center) return <CircularProgress size={22} />;
  if (error && !center) return <Alert severity="warning">{error}</Alert>;

  return (
    <Stack spacing={1.5} data-testid="notification-center">
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {[
          ["home", "Overview"],
          ["announce", "Send Announcement"],
          ["recipients", "Manage Recipients"],
          ["readiness", "Device Readiness"],
        ].map(([id, label]) => (
          <Button
            key={id}
            size="small"
            variant={view === id ? "contained" : "outlined"}
            onClick={() => {
              if (id === "recipients") setRecipientFilter("");
              setView(id);
            }}
            sx={{ ...buttonSx, bgcolor: view === id ? OPS_MOBILE.navy : undefined }}
          >
            {label}
          </Button>
        ))}
      </Stack>

      {view === "home" ? (
        <Stack spacing={1.5}>
          <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", sm: "repeat(4, 1fr)" }, gap: 1 }}>
            <Stat label="Ready" value={metrics.ready} tone={OPS_MOBILE.success} onClick={() => openSummary("ready")} />
            <Stat label="Need attention" value={metrics.attention} tone="#b45309" onClick={() => openSummary("attention")} />
            <Stat label="No phone" value={metrics.missing} onClick={() => openSummary("missing")} />
            <Stat label="Assigned, unreachable" value={assignedGaps.length} tone={OPS_MOBILE.danger} onClick={() => openSummary("unreachable")} />
          </Box>
          {issueGaps.length ? (
            <Box sx={cardSx} data-testid="issues-setup-warning">
              <Typography sx={{ fontWeight: 800 }}>
                {issueGaps.length} Issues {issueGaps.length === 1 ? "recipient needs" : "recipients need"} notification setup
              </Typography>
              <Typography variant="body2" color="text.secondary">
                These assigned accounts don't have a reachable phone.
              </Typography>
              <Button size="small" variant="outlined" sx={{ ...buttonSx, mt: 1 }} onClick={() => openSummary("issues")}>
                View affected accounts
              </Button>
            </Box>
          ) : null}
          <Box sx={cardSx}>
            <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", mb: 0.5 }}>
              <Typography sx={{ fontWeight: 800 }}>Recent deliveries</Typography>
              <Button size="small" sx={buttonSx} onClick={() => setView("history")}>View</Button>
            </Stack>
            {(center?.deliveries || []).slice(0, 4).map((event) => (
              <Typography key={`${event.event_key}-${event.when}`} variant="body2" sx={{ py: 0.4 }}>
                {event.title} · {formatDeliveryWhen(event.when)} · {event.accepted || 0} reached the provider · {event.unavailable || 0} had no phone
              </Typography>
            ))}
            {(center?.deliveries || []).length === 0 ? <Typography variant="body2">No recent deliveries.</Typography> : null}
          </Box>
          {advanced ? (
            <Button size="small" sx={{ ...buttonSx, alignSelf: "flex-start" }} onClick={() => setView("advanced")}>
              Advanced
            </Button>
          ) : null}
        </Stack>
      ) : null}

      {view === "announce" ? (
        <Stack spacing={1.5} sx={cardSx}>
          <Typography sx={{ fontWeight: 800 }}>Send announcement</Typography>
          <Typography variant="body2" color="text.secondary">
            Push only. Sending stays off until a separate approval.
          </Typography>
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            {[
              ["all", "All Employees"],
              ["selected", "Selected employees"],
              ["group", "Saved group"],
            ].map(([id, label]) => (
              <Button key={id} size="small" variant={audience === id ? "contained" : "outlined"} sx={buttonSx} onClick={() => { setAudience(id); setPreview(null); }}>
                {label}
              </Button>
            ))}
          </Stack>
          {audience === "all" ? (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between" }}>
              <Typography variant="body2">{center?.excluded_count || 0} accounts are excluded from All Employees.</Typography>
              <Button size="small" sx={buttonSx} onClick={() => setView("audience")}>Manage audience</Button>
            </Stack>
          ) : null}
          {audience === "selected" ? (
            <Stack spacing={1}>
              <TextField size="small" label="Search employees" value={announceQuery} onChange={(event) => setAnnounceQuery(event.target.value)} />
              <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap", alignItems: "center" }}>
                <Button size="small" sx={buttonSx} onClick={() => setSelected(selectEmployees(directory))}>Select all</Button>
                <Button size="small" sx={buttonSx} onClick={() => setSelected(clearEmployees())}>Clear</Button>
                <Typography variant="body2">{selected.length} selected</Typography>
              </Stack>
              {directory.map((person) => {
                const id = employeeId(person);
                const heldOut = (center?.excluded_user_ids || []).map(Number).includes(id);
                return (
                  <Stack key={person.id} direction="row" spacing={1} sx={{ alignItems: "center" }}>
                    <Checkbox
                      size="small"
                      checked={selected.includes(id)}
                      onChange={() => setSelected((current) => toggleEmployee(current, person.id))}
                    />
                    <Typography variant="body2">
                      {person.employee_name || person.display_name || person.username} · {person.username}
                      {heldOut ? " · excluded from All Employees" : ""}
                    </Typography>
                  </Stack>
                );
              })}
            </Stack>
          ) : null}
          {audience === "group" ? (
            <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
              {(center?.groups || []).length === 0 ? <Typography variant="body2">No groups with active members.</Typography> : null}
              {(center?.groups || []).map((group) => (
                <Button key={group.id} size="small" variant={groupId === group.id ? "contained" : "outlined"} sx={buttonSx} onClick={() => setGroupId(group.id)}>
                  {group.name} · {group.member_count}
                </Button>
              ))}
            </Stack>
          ) : null}
          <TextField size="small" label="Title" value={title} onChange={(event) => setTitle(event.target.value)} />
          <TextField size="small" label="Message" value={message} multiline minRows={3} onChange={(event) => setMessage(event.target.value)} />
          <Box sx={{ ...cardSx, bgcolor: OPS_MOBILE.mist }}>
            <Typography sx={{ fontWeight: 700 }}>{title || "Title"}</Typography>
            <Typography variant="body2">{message || "Message preview"}</Typography>
            <Typography variant="body2" color="text.secondary">Channel: Push</Typography>
          </Box>
          {sendNote ? <Alert severity="info">{sendNote}</Alert> : null}
          <Button variant="contained" sx={{ ...buttonSx, alignSelf: "flex-start", bgcolor: OPS_MOBILE.navy }} disabled={!title.trim() || !message.trim()} onClick={review}>
            Review and confirm
          </Button>
          <Dialog open={confirmOpen} onClose={() => setConfirmOpen(false)} fullWidth>
            <DialogTitle>Send this announcement?</DialogTitle>
            <DialogContent>
              <Stack spacing={0.6}>
                <Typography variant="body2">Employees in the organization: {preview?.organization_employee_count || 0}</Typography>
                <Typography variant="body2">Permanently excluded: {preview?.excluded_count || 0}</Typography>
                <Typography variant="body2">Selected audience: {preview?.recipient_count || 0}</Typography>
                <Typography variant="body2">Can receive a push: {preview?.reachable_count || 0}</Typography>
                <Typography variant="body2">No reachable phone: {preview?.unreachable_count || 0}</Typography>
                {(preview?.override_count || 0) > 0 ? (
                  <Alert severity="warning">
                    Explicitly included despite All Employees exclusion: {(preview.overrides || []).map(personLine).join(", ")}
                  </Alert>
                ) : null}
                <Button size="small" sx={{ ...buttonSx, alignSelf: "flex-start" }} onClick={() => setShowExcluded((open) => !open)}>
                  {showExcluded ? "Hide excluded accounts" : "Excluded accounts"}
                </Button>
                {showExcluded ? (
                  <Typography variant="body2" color="text.secondary">
                    {(preview?.excluded || []).map(personLine).join(", ") || "No accounts are excluded."}
                  </Typography>
                ) : null}
                {preview?.audience === "selected" ? (
                  <Typography variant="body2">
                    Included: {(preview.included || []).map(personLine).join(", ") || "Nobody"}
                  </Typography>
                ) : null}
              </Stack>
            </DialogContent>
            <DialogActions>
              <Button onClick={() => setConfirmOpen(false)} sx={buttonSx}>Cancel</Button>
              <Button variant="contained" onClick={confirmSend} sx={{ ...buttonSx, bgcolor: OPS_MOBILE.navy }}>Confirm send</Button>
            </DialogActions>
          </Dialog>
        </Stack>
      ) : null}

      {view === "audience" ? (
        <Stack spacing={1.5} sx={cardSx}>
          <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
            <Typography sx={{ fontWeight: 800 }}>All Employees audience</Typography>
            <Typography variant="body2">{excluded.length} excluded</Typography>
          </Stack>
          <Typography variant="body2" color="text.secondary">
            Exclusions apply only to All Employees announcements. Issues assignments stay as they are.
          </Typography>
          <TextField size="small" label="Search employees" value={audienceQuery} onChange={(event) => { setAudienceQuery(event.target.value); setAudiencePage(1); }} />
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            <Button size="small" variant={audienceFilter === "all" ? "contained" : "outlined"} sx={buttonSx} onClick={() => { setAudienceFilter("all"); setAudiencePage(1); }}>All</Button>
            <Button size="small" variant={audienceFilter === "excluded" ? "contained" : "outlined"} sx={buttonSx} onClick={() => { setAudienceFilter("excluded"); setAudiencePage(1); }}>Excluded</Button>
            <Button size="small" sx={buttonSx} onClick={() => setExcluded((current) => bulkExclusion(current, audienceChecked, true))}>Bulk exclude</Button>
            <Button size="small" sx={buttonSx} onClick={() => setExcluded((current) => bulkExclusion(current, audienceChecked, false))}>Bulk include</Button>
          </Stack>
          {audienceSlice.rows.map((person) => {
            const heldOut = excludedIds.has(Number(person.user_id));
            return (
              <Stack key={person.user_id} direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between" }}>
                <Stack direction="row" spacing={1} sx={{ alignItems: "center", minWidth: 0 }}>
                  <Checkbox
                    size="small"
                    checked={audienceChecked.includes(person.user_id)}
                    onChange={() => setAudienceChecked((current) => toggleEmployee(current, person.user_id))}
                  />
                  <Box sx={{ minWidth: 0 }}>
                    <Typography sx={{ fontWeight: 700 }} noWrap>{person.employee_name}</Typography>
                    <Typography variant="body2" color="text.secondary" noWrap>{person.username}</Typography>
                  </Box>
                </Stack>
                <Button
                  size="small"
                  variant={heldOut ? "contained" : "outlined"}
                  sx={buttonSx}
                  onClick={() => setExcluded((current) => setExclusion(current, person.user_id, !heldOut))}
                >
                  {heldOut ? "Excluded" : "Included"}
                </Button>
              </Stack>
            );
          })}
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Button size="small" sx={buttonSx} disabled={audienceSlice.page <= 1} onClick={() => setAudiencePage((page) => page - 1)}>Previous</Button>
            <Typography variant="body2">{audienceSlice.page} / {audienceSlice.pages}</Typography>
            <Button size="small" sx={buttonSx} disabled={audienceSlice.page >= audienceSlice.pages} onClick={() => setAudiencePage((page) => page + 1)}>Next</Button>
          </Stack>
          {audienceNote ? <Alert severity="info">{audienceNote}</Alert> : null}
          <Button variant="contained" sx={{ ...buttonSx, alignSelf: "flex-start", bgcolor: OPS_MOBILE.navy }} disabled={savingAudience} onClick={saveAudience}>
            {savingAudience ? "Saving…" : "Save"}
          </Button>
        </Stack>
      ) : null}

      {view === "recipients" ? (
        <Stack spacing={1.5}>
          {recipientFilter ? (
            <AffectedAccounts
              title={recipientFilter === "issues" ? "Issues recipients" : "Assigned accounts without a reachable phone"}
              people={recipientFilter === "issues" ? issueGaps : assignedGaps}
            />
          ) : null}
          <NotificationAssignments embedded />
        </Stack>
      ) : null}

      {view === "readiness" ? (
        <Stack spacing={1.5}>
          <TextField size="small" label="Search employees" value={readinessQuery} onChange={(event) => { setReadinessQuery(event.target.value); setReadinessPage(1); }} />
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            {[
              ["attention", "Needs attention"],
              ["missing", "Not registered"],
              ["ready", "Ready"],
              ["pending", "Verification pending"],
              ["blocked", "Blocked"],
              ["all", "All"],
            ].map(([id, label]) => (
              <Button key={id} size="small" variant={filter === id ? "contained" : "outlined"} sx={buttonSx} onClick={() => { setFilter(id); setReadinessPage(1); }}>
                {label}
              </Button>
            ))}
          </Stack>
          <Accordion disableGutters>
            <AccordionSummary expandIcon={<ExpandMoreIcon />}>
              <Typography sx={{ fontWeight: 700 }}>How an employee registers a phone</Typography>
            </AccordionSummary>
            <AccordionDetails>
              {(center?.checklist || []).map((step) => (
                <Typography key={step} variant="body2" color="text.secondary">{step}</Typography>
              ))}
            </AccordionDetails>
          </Accordion>
          <Box sx={{ ...cardSx, p: 0, overflow: "hidden" }}>
            <Box sx={{ display: { xs: "none", md: "grid" }, gridTemplateColumns: "1.4fr 1fr 1.1fr 0.6fr 1fr auto", gap: 1, px: 1.5, py: 1, bgcolor: OPS_MOBILE.mist }}>
              {["Employee", "Username", "Status", "Phones", "Last registration", ""].map((label) => (
                <Typography key={label} variant="body2" sx={{ fontWeight: 700 }}>{label}</Typography>
              ))}
            </Box>
            {readinessSlice.rows.map((person) => (
              <Box key={person.user_id} sx={{ px: 1.5, py: 1, borderTop: `1px solid ${OPS_MOBILE.border}` }}>
                <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr auto", md: "1.4fr 1fr 1.1fr 0.6fr 1fr auto" }, gap: 1, alignItems: "center" }}>
                  <Typography sx={{ fontWeight: 700 }}>{person.employee_name}</Typography>
                  <Typography variant="body2" sx={{ display: { xs: "none", md: "block" } }}>{person.username}</Typography>
                  <Typography variant="body2" sx={{ color: statusTone(person.readiness), fontWeight: 700 }}>{person.readiness_label}</Typography>
                  <Typography variant="body2" sx={{ display: { xs: "none", md: "block" } }}>{person.device_count}</Typography>
                  <Typography variant="body2" sx={{ display: { xs: "none", md: "block" } }}>{person.last_registration ? formatDeliveryWhen(person.last_registration) : "—"}</Typography>
                  <Button size="small" sx={buttonSx} onClick={() => showEmployeeDevices(person)}>
                    {openEmployee === person.user_id ? "Hide" : "View details"}
                  </Button>
                </Box>
                <Typography variant="body2" color="text.secondary" sx={{ display: { md: "none" } }}>{person.username}</Typography>
                {openEmployee === person.user_id ? (
                  <Box sx={{ mt: 0.75 }} data-testid="employee-device-details">
                    <Typography variant="body2" color="text.secondary">{person.action}</Typography>
                    <Typography variant="body2" color="text.secondary">A provider check is not a confirmed delivery.</Typography>
                    {deviceError ? <Alert severity="warning" sx={{ mt: 0.75 }}>{deviceError}</Alert> : null}
                    {deviceLoading ? <Typography variant="body2">Loading phones…</Typography> : null}
                    {deviceDetail && !deviceDetail.devices?.length ? (
                      <Typography variant="body2">No phone is registered for this employee.</Typography>
                    ) : null}
                    {(deviceDetail?.devices || []).map((device) => (
                      <Box key={device.id} sx={{ mt: 1, p: 1, border: `1px solid ${OPS_MOBILE.border}`, borderRadius: `${OPS_MOBILE.radius.button}px` }}>
                        <Typography sx={{ fontWeight: 700 }}>{platformLabel(device.platform)}</Typography>
                        <Typography variant="body2">Permission: {device.permission_state || "Unknown"}</Typography>
                        <Typography variant="body2">Subscription: {subscriptionLabel(device)}</Typography>
                        <Typography variant="body2">Provider check: {device.provider_sync || "missing"}</Typography>
                        <Typography variant="body2">Registered: {device.registered_at || "—"}</Typography>
                        <Typography variant="body2">Last verification: {device.last_verified_at || "—"}</Typography>
                        <Typography variant="body2">Registration {device.registration_ref}</Typography>
                        <Stack direction="row" spacing={1} useFlexGap sx={{ mt: 0.75, flexWrap: "wrap" }}>
                          <Button
                            size="small"
                            sx={buttonSx}
                            disabled={deviceBusy}
                            onClick={() => setDeviceConfirm({
                              ...device,
                              action: "unlink",
                              employee_name: deviceDetail.employee_name,
                              username: deviceDetail.username,
                              user_id: person.user_id,
                            })}
                          >
                            Unlink
                          </Button>
                          <Button
                            size="small"
                            color="warning"
                            sx={buttonSx}
                            disabled={deviceBusy}
                            onClick={() => setDeviceConfirm({
                              ...device,
                              action: "revoke",
                              employee_name: deviceDetail.employee_name,
                              username: deviceDetail.username,
                              user_id: person.user_id,
                            })}
                          >
                            Revoke
                          </Button>
                          {device.can_reconnect ? (
                            <Button
                              size="small"
                              sx={buttonSx}
                              disabled={deviceBusy}
                              onClick={() => setDeviceConfirm({
                                ...device,
                                action: "reconnect",
                                employee_name: deviceDetail.employee_name,
                                username: deviceDetail.username,
                                user_id: person.user_id,
                              })}
                            >
                              Allow reconnect
                            </Button>
                          ) : null}
                        </Stack>
                      </Box>
                    ))}
                  </Box>
                ) : null}
              </Box>
            ))}
            {readinessSlice.rows.length === 0 ? <Typography variant="body2" sx={{ p: 1.5 }}>No employees in this view.</Typography> : null}
          </Box>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Button size="small" sx={buttonSx} disabled={readinessSlice.page <= 1} onClick={() => setReadinessPage((page) => page - 1)}>Previous</Button>
            <Typography variant="body2">{readinessSlice.page} / {readinessSlice.pages}</Typography>
            <Button size="small" sx={buttonSx} disabled={readinessSlice.page >= readinessSlice.pages} onClick={() => setReadinessPage((page) => page + 1)}>Next</Button>
          </Stack>
          <Dialog open={Boolean(deviceConfirm)} onClose={() => { if (!deviceBusy) setDeviceConfirm(null); }} fullWidth maxWidth="xs">
            <DialogTitle sx={{ fontWeight: 800 }}>
              {deviceConfirm?.action === "reconnect"
                ? "Allow this phone to reconnect?"
                : deviceConfirm?.action === "unlink"
                  ? "Unlink this phone?"
                  : "Revoke this phone?"}
            </DialogTitle>
            <DialogContent>
              <Typography sx={{ fontWeight: 700 }}>
                {deviceConfirm?.employee_name || "Employee"} · {deviceConfirm?.username || "account"}
              </Typography>
              <Typography>
                {platformLabel(deviceConfirm?.platform)} · Registration {deviceConfirm?.registration_ref || "unknown"}
              </Typography>
              <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                {deviceConfirm?.action === "revoke"
                  ? "This phone stays blocked until an administrator allows reconnect."
                  : deviceConfirm?.action === "unlink"
                    ? "The employee can register this phone again from Mobile Ops."
                    : "The block is cleared. The employee still has to refresh from Mobile Ops."}
              </Typography>
            </DialogContent>
            <DialogActions>
              <Button sx={buttonSx} disabled={deviceBusy} onClick={() => setDeviceConfirm(null)}>Cancel</Button>
              <Button variant="contained" color={deviceConfirm?.action === "revoke" ? "warning" : "primary"} sx={buttonSx} disabled={deviceBusy} onClick={confirmDeviceAction}>
                {deviceConfirm?.action === "reconnect" ? "Allow reconnect" : deviceConfirm?.action === "unlink" ? "Unlink" : "Revoke"}
              </Button>
            </DialogActions>
          </Dialog>
        </Stack>
      ) : null}

      {view === "history" ? (
        <Stack spacing={1}>
          <TextField size="small" label="Filter by event or person" value={historyQuery} onChange={(event) => setHistoryQuery(event.target.value)} />
          <Typography variant="body2" color="text.secondary">
            A provider acceptance is not a confirmed display. This app does not record an acknowledgment.
            {" "}Pending {outboxHealth.pending || 0} · dead {outboxHealth.dead || 0}.
            Times are Eastern.
          </Typography>
          {outbox.length ? (
            <Stack spacing={0.5}>
              {outbox.slice(0, 8).map((event) => (
                <Stack key={event.id} direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Typography variant="body2">
                    {event.module_key} · {event.event_key} · {event.status} · attempt {event.attempt_count || 0}
                    {event.created_at_et ? ` · ${event.created_at_et}` : ""}
                    {event.last_error ? ` · ${event.last_error}` : ""}
                    {event.provider_notification_id
                      ? ` · provider ${event.provider_notification_id}`
                      : " · provider not accepted"}
                    {" "}· device delivery unconfirmed
                  </Typography>
                  {event.status === "dead" || event.status === "partial" ? (
                    <Button
                      size="small"
                      onClick={() => {
                        retryNotificationOutbox(event.id)
                          .then(() => getNotificationOutbox())
                          .then((res) => {
                            setOutbox(res.data?.events || []);
                            setOutboxHealth(res.data?.health || {});
                          })
                          .catch(() => {});
                      }}
                    >
                      Retry failed recipients
                    </Button>
                  ) : null}
                </Stack>
              ))}
            </Stack>
          ) : null}
          {history.map((event, index) => {
            const key = `${event.event_key}-${event.when}-${index}`;
            const open = openEvent === key;
            return (
              <Box key={key} sx={cardSx}>
                <Button fullWidth sx={{ ...buttonSx, justifyContent: "space-between", color: OPS_MOBILE.navy }} onClick={() => setOpenEvent(open ? "" : key)}>
                  <span>{event.title}</span>
                  <span>{formatDeliveryWhen(event.when)}</span>
                </Button>
                <Typography variant="body2">
                  {event.recipient_count} {event.recipient_count === 1 ? "recipient" : "recipients"} · {event.accepted || 0} reached the provider · {event.unavailable || 0} had no phone · {event.failed || 0} failed
                </Typography>
                {open ? (event.recipients || []).map((person, personIndex) => (
                  <Typography key={`${person.user_id}-${personIndex}`} variant="body2" color="text.secondary">
                    {person.employee_name} · {resultLabel(person.result)}
                  </Typography>
                )) : null}
              </Box>
            );
          })}
          {history.length === 0 ? <Typography variant="body2">No matching deliveries.</Typography> : null}
        </Stack>
      ) : null}

      {view === "advanced" ? advanced : null}
    </Stack>
  );
}
