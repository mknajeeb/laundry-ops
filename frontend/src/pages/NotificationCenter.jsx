import { useCallback, useEffect, useMemo, useState } from "react";
import {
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
import {
  getNotificationCenter,
  getNotificationManagementUsers,
  previewNotificationBroadcast,
  sendNotificationBroadcast,
} from "../api";
import { OPS_MOBILE } from "../opsMobile/tokens";
import {
  clearEmployees,
  employeeId,
  formatDeliveryWhen,
  resultLabel,
  selectEmployees,
  toggleEmployee,
} from "../notificationCenter";
import NotificationAssignments from "./NotificationAssignments";

const cardSx = {
  border: `1px solid ${OPS_MOBILE.border}`,
  borderRadius: `${OPS_MOBILE.radius.card}px`,
  bgcolor: OPS_MOBILE.surface,
  p: 1.5,
};

const buttonSx = { textTransform: "none", px: 1.5, py: 0.75, fontWeight: 700 };

function Stat({ label, value, tone }) {
  return (
    <Box sx={{ ...cardSx, minWidth: 0 }}>
      <Typography sx={{ fontSize: "1.5rem", fontWeight: 800, color: tone || OPS_MOBILE.navy, lineHeight: 1.1 }}>
        {value}
      </Typography>
      <Typography variant="body2" color="text.secondary">{label}</Typography>
    </Box>
  );
}

function personLine(person) {
  const account = person.username ? ` · ${person.username}` : "";
  return `${person.employee_name || "Employee"}${account}`;
}

export default function NotificationCenter() {
  const [view, setView] = useState("home");
  const [center, setCenter] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("attention");
  const [query, setQuery] = useState("");
  const [audience, setAudience] = useState("all");
  const [selected, setSelected] = useState([]);
  const [groupId, setGroupId] = useState(null);
  const [directory, setDirectory] = useState([]);
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [preview, setPreview] = useState(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [sendNote, setSendNote] = useState("");
  const [historyQuery, setHistoryQuery] = useState("");
  const [openEvent, setOpenEvent] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    getNotificationCenter()
      .then((res) => {
        setCenter(res.data || null);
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
    if (view !== "announce" || audience !== "selected") return undefined;
    const handle = setTimeout(() => {
      getNotificationManagementUsers(query)
        .then((res) => setDirectory(res.data?.users || []))
        .catch(() => setDirectory([]));
    }, 200);
    return () => clearTimeout(handle);
  }, [audience, query, view]);

  const counts = center?.counts || {};
  const employees = center?.employees || [];
  const visibleEmployees = employees.filter((person) => {
    const text = `${person.employee_name} ${person.username}`.toLowerCase();
    if (query && view === "readiness" && !text.includes(query.toLowerCase())) return false;
    if (filter === "ready") return person.reachable;
    if (filter === "attention") return !person.reachable;
    if (filter === "missing") return person.readiness === "not_registered";
    return true;
  });
  const history = useMemo(() => {
    const needle = historyQuery.trim().toLowerCase();
    return (center?.deliveries || []).filter((event) => {
      if (!needle) return true;
      const people = (event.recipients || []).map((row) => row.employee_name).join(" ");
      return `${event.title} ${event.event_key} ${people}`.toLowerCase().includes(needle);
    });
  }, [center, historyQuery]);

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

  if (loading) return <CircularProgress size={22} />;
  if (error) return <Alert severity="warning">{error}</Alert>;

  return (
    <Stack spacing={1.5} data-testid="notification-center">
      <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
        {[
          ["home", "Overview"],
          ["announce", "Send Announcement"],
          ["recipients", "Manage Recipients"],
          ["readiness", "Device Readiness"],
          ["history", "Delivery History"],
        ].map(([id, label]) => (
          <Button
            key={id}
            size="small"
            variant={view === id ? "contained" : "outlined"}
            onClick={() => setView(id)}
            sx={{ ...buttonSx, bgcolor: view === id ? OPS_MOBILE.navy : undefined }}
          >
            {label}
          </Button>
        ))}
      </Stack>

      {view === "home" ? (
        <Stack spacing={1.5}>
          <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr 1fr", sm: "repeat(4, 1fr)" }, gap: 1 }}>
            <Stat label="Ready" value={counts.ready || 0} tone={OPS_MOBILE.success} />
            <Stat label="Need attention" value={counts.needs_attention || 0} tone="#b45309" />
            <Stat label="No phone" value={counts.not_registered || 0} />
            <Stat label="Assigned, unreachable" value={(center?.critical_assignees || []).length} tone={OPS_MOBILE.danger} />
          </Box>
          {counts.verification_pending ? (
            <Typography variant="body2" color="text.secondary">
              {counts.verification_pending} registered {counts.verification_pending === 1 ? "phone is" : "phones are"} waiting for a provider check.
            </Typography>
          ) : null}
          {(center?.critical_assignees || []).length ? (
            <Alert severity="warning">
              Assigned people without a reachable phone: {(center.critical_assignees || []).map((person) => personLine(person)).join(", ")}
            </Alert>
          ) : null}
          <Box sx={cardSx}>
            <Typography sx={{ fontWeight: 800, mb: 0.5 }}>Recent deliveries</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
              Accepted by the provider does not mean the phone displayed it.
            </Typography>
            {(center?.deliveries || []).slice(0, 4).map((event) => (
              <Typography key={`${event.event_key}-${event.when}`} variant="body2" sx={{ py: 0.4 }}>
                {event.title} · {formatDeliveryWhen(event.when)} · {event.accepted || 0} accepted · {event.unavailable || 0} unavailable · {event.failed || 0} failed
              </Typography>
            ))}
            {(center?.deliveries || []).length === 0 ? <Typography variant="body2">No recent push deliveries.</Typography> : null}
          </Box>
        </Stack>
      ) : null}

      {view === "announce" ? (
        <Stack spacing={1.5} sx={cardSx}>
          <Typography sx={{ fontWeight: 800 }}>Send announcement</Typography>
          <Typography variant="body2" color="text.secondary">
            Push only. Sending is turned off until a separate approval. A registered phone does not receive this unless the person is in the audience.
          </Typography>
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            {[
              ["all", "All active employees"],
              ["selected", "Selected employees"],
              ["group", "Saved group"],
            ].map(([id, label]) => (
              <Button key={id} size="small" variant={audience === id ? "contained" : "outlined"} sx={buttonSx} onClick={() => { setAudience(id); setPreview(null); }}>
                {label}
              </Button>
            ))}
          </Stack>
          {audience === "selected" ? (
            <Stack spacing={1}>
              <TextField size="small" label="Search employees" value={query} onChange={(event) => setQuery(event.target.value)} />
              <Stack direction="row" spacing={1}>
                <Button size="small" sx={buttonSx} onClick={() => setSelected(selectEmployees(directory))}>Select all</Button>
                <Button size="small" sx={buttonSx} onClick={() => setSelected(clearEmployees())}>Clear</Button>
                <Typography variant="body2" sx={{ alignSelf: "center" }}>{selected.length} selected</Typography>
              </Stack>
              {directory.map((person) => (
                <Stack key={person.id} direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Checkbox
                    size="small"
                    checked={selected.includes(employeeId(person))}
                    onChange={() => setSelected((current) => toggleEmployee(current, person.id))}
                  />
                  <Typography variant="body2">{person.employee_name || person.display_name || person.username} · {person.username}</Typography>
                </Stack>
              ))}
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
          <Button variant="contained" sx={{ ...buttonSx, alignSelf: "flex-start" }} disabled={!title.trim() || !message.trim()} onClick={review}>
            Review and confirm
          </Button>
          <Dialog open={confirmOpen} onClose={() => setConfirmOpen(false)} fullWidth>
            <DialogTitle>Send this announcement?</DialogTitle>
            <DialogContent>
              <Typography variant="body2" sx={{ mb: 1 }}>
                {preview?.recipient_count || 0} people selected. {preview?.reachable_count || 0} can receive a push. {preview?.unreachable_count || 0} cannot.
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {(preview?.unreachable || []).map((person) => person.employee_name).join(", ") || "Everyone selected has a reachable phone."}
              </Typography>
            </DialogContent>
            <DialogActions>
              <Button onClick={() => setConfirmOpen(false)} sx={buttonSx}>Cancel</Button>
              <Button variant="contained" onClick={confirmSend} sx={buttonSx}>Confirm send</Button>
            </DialogActions>
          </Dialog>
        </Stack>
      ) : null}

      {view === "recipients" ? <NotificationAssignments /> : null}

      {view === "readiness" ? (
        <Stack spacing={1.5}>
          <TextField size="small" label="Search employees" value={query} onChange={(event) => setQuery(event.target.value)} />
          <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
            {[
              ["attention", "Needs assistance"],
              ["missing", "Not registered"],
              ["ready", "Ready"],
              ["all", "All employees"],
            ].map(([id, label]) => (
              <Button key={id} size="small" variant={filter === id ? "contained" : "outlined"} sx={buttonSx} onClick={() => setFilter(id)}>
                {label}
              </Button>
            ))}
          </Stack>
          <Box sx={cardSx}>
            <Typography sx={{ fontWeight: 800, mb: 0.5 }}>Onboarding</Typography>
            {(center?.checklist || []).map((step) => (
              <Typography key={step} variant="body2" color="text.secondary">{step}</Typography>
            ))}
          </Box>
          {visibleEmployees.map((person) => (
            <Box key={person.user_id} sx={{ ...cardSx, py: 1 }}>
              <Typography sx={{ fontWeight: 700 }}>{personLine(person)}</Typography>
              <Typography variant="body2">
                {person.readiness_label} · {person.device_count} {person.device_count === 1 ? "phone" : "phones"}
                {person.platforms?.length ? ` · ${person.platforms.join(", ")}` : ""}
                {person.last_registration ? ` · ${person.last_registration}` : ""}
              </Typography>
              <Typography variant="body2" color="text.secondary">{person.action}</Typography>
            </Box>
          ))}
          {visibleEmployees.length === 0 ? <Typography variant="body2">No employees in this view.</Typography> : null}
        </Stack>
      ) : null}

      {view === "history" ? (
        <Stack spacing={1}>
          <TextField size="small" label="Filter by event, person, or result" value={historyQuery} onChange={(event) => setHistoryQuery(event.target.value)} />
          <Typography variant="body2" color="text.secondary">
            Accepted by the provider is not a confirmed delivery. This app does not record an acknowledgment.
          </Typography>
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
                  Sent to {event.recipient_count} assigned {event.recipient_count === 1 ? "employee" : "employees"} · {event.accepted || 0} accepted · {event.unavailable || 0} unavailable · {event.failed || 0} failed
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
    </Stack>
  );
}
