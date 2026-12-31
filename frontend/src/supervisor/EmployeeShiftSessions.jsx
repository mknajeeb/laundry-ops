import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import {
  deletePayrollTimeRecordBreak,
  deletePayrollTimeRecordSegment,
  getSupervisorEmployeeSessions,
  getTaskTrackingSelectionTree,
  patchPayrollTimeRecordBreak,
  patchPayrollTimeRecordSegment,
  postPayrollTimeRecordBreak,
  postPayrollTimeRecordSegment,
} from "../api";
import { categoryMenuOptions, roleMenuOptions } from "../payroll/roleSegmentOptions";
import ShiftSessionTimeline from "../payroll/ShiftSessionTimeline";
import EmployeeDayActivity from "./EmployeeDayActivity";
import { ordersForAttendanceRecord } from "./timelineOrders";

function toDatetimeLocal(val) {
  if (!val) return "";
  const s = String(val).trim().replace(" ", "T");
  return s.length >= 16 ? s.slice(0, 16) : s;
}

function toApiDateTime(local, original) {
  if (!local) return "";
  const minute = local.length >= 16 ? local.slice(0, 16) : local;
  if (original && toDatetimeLocal(original) === minute) {
    const match = String(original).trim().match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})/);
    if (match) return `${match[1]} ${match[2]}`;
  }
  return local.length === 16 ? `${local.replace("T", " ")}:00` : local;
}

export default function EmployeeShiftSessions({ userId, employee, date, canView, canEdit, onChanged, orders, reference }) {
  const [records, setRecords] = useState([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [tree, setTree] = useState([]);
  const [sessionEditor, setSessionEditor] = useState(null);
  const [breakEditor, setBreakEditor] = useState(null);
  const [saving, setSaving] = useState(false);
  const [tasks, setTasks] = useState([]);
  const [conflictSegmentIds, setConflictSegmentIds] = useState([]);

  const load = useCallback(async () => {
    if (!userId || !date) return;
    setLoading(true);
    try {
      const res = await getSupervisorEmployeeSessions({ date, user_id: userId });
      setRecords(res.data?.items || []);
      setError("");
      setConflictSegmentIds([]);
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || "Could not load shift sessions");
    } finally {
      setLoading(false);
    }
  }, [userId, date]);

  function rememberConflict(err, fallback) {
    const message = err?.response?.data?.error || err?.message || fallback;
    setError(message);
    setConflictSegmentIds([...String(message).matchAll(/segment (\d+)/g)].map((match) => Number(match[1])));
  }

  useEffect(() => {
    load();
  }, [load]);

  async function ensureTree() {
    if (tree.length) return tree;
    const res = await getTaskTrackingSelectionTree();
    const next = Array.isArray(res.data) ? res.data : [];
    setTree(next);
    return next;
  }

  async function refresh() {
    await load();
    if (onChanged) onChanged();
  }

  if (loading && !records.length) return <Typography sx={{ fontSize: 13, color: "#64748b" }}>Loading shift sessions…</Typography>;
  if (error && !records.length) return <Alert severity="error">{error}</Alert>;
  if (!records.length) {
    return (
      <Stack spacing={1}>
        <Typography sx={{ fontSize: 13, color: "#64748b" }}>No attendance shift is recorded for this employee on {date}.</Typography>
        <EmployeeDayActivity employee={employee} userId={userId} date={date} records={records} onTasks={setTasks} />
      </Stack>
    );
  }

  return (
    <Stack spacing={1.25}>
      {error ? <Alert severity="error" onClose={() => setError("")}>{error}</Alert> : null}
      {notice ? <Alert severity="warning" onClose={() => setNotice("")}>{notice}</Alert> : null}
      {records.map((record) => (
        <Box key={record.id}>
          <Stack direction="row" spacing={1} sx={{ mb: 0.75 }} flexWrap="wrap" useFlexGap>
            <Typography sx={{ fontSize: 13, fontWeight: 800 }}>
              Shift {toDatetimeLocal(record.clock_in_at).slice(11) || "—"} – {record.clock_out_at ? toDatetimeLocal(record.clock_out_at).slice(11) : "Open"}
            </Typography>
            {canEdit ? (
              <>
                <Button
                  size="small"
                  variant="outlined"
                  sx={{ textTransform: "none" }}
                  onClick={async () => {
                    await ensureTree();
                    setSessionEditor({
                      record,
                      segment: null,
                      category_id: "",
                      role_id: "",
                      started_at: toDatetimeLocal(record.clock_in_at),
                      ended_at: toDatetimeLocal(record.clock_out_at),
                    });
                  }}
                >
                  Add session
                </Button>
                <Button
                  size="small"
                  variant="outlined"
                  sx={{ textTransform: "none" }}
                  disabled={record.status === "open" || !record.clock_out_at}
                  onClick={() =>
                    setBreakEditor({
                      record,
                      breakRow: null,
                      mode: "add",
                      start: toDatetimeLocal(record.clock_in_at),
                      end: "",
                    })
                  }
                >
                  Add break
                </Button>
              </>
            ) : null}
          </Stack>
          <ShiftSessionTimeline
            record={{ ...record, tasks: record.tasks?.length ? record.tasks : tasks }}
            orders={ordersForAttendanceRecord(orders, record, records)}
            reference={reference}
            conflictSegmentIds={conflictSegmentIds}
            humanDurations
            onAssignGap={
              canEdit
                ? async (gap) => {
                    await ensureTree();
                    setSessionEditor({
                      record,
                      segment: null,
                      category_id: "",
                      role_id: "",
                      started_at: toDatetimeLocal(gap.startRaw),
                      ended_at: toDatetimeLocal(gap.endRaw),
                      started_at_original: gap.startRaw,
                      ended_at_original: gap.endRaw,
                    });
                  }
                : undefined
            }
            onSplitSession={
              canEdit
                ? async (segment) => {
                    await ensureTree();
                    setSessionEditor({
                      record,
                      segment,
                      split: true,
                      category_id: segment.category_id || "",
                      role_id: segment.role_id || "",
                      started_at: toDatetimeLocal(segment.started_at),
                      ended_at: toDatetimeLocal(segment.ended_at),
                      split_at: "",
                    });
                  }
                : undefined
            }
            onEditSession={
              canEdit
                ? async (segment) => {
                    await ensureTree();
                    setSessionEditor({
                      record,
                      segment,
                      category_id: segment.category_id || "",
                      role_id: segment.role_id || "",
                      started_at: toDatetimeLocal(segment.started_at),
                      ended_at: toDatetimeLocal(segment.ended_at),
                    });
                  }
                : undefined
            }
            onDeleteSession={
              canEdit
                ? async (segment) => {
                    try {
                      await deletePayrollTimeRecordSegment(record.id, segment.id);
                      await refresh();
                    } catch (err) {
                      rememberConflict(err, "Could not delete session");
                    }
                  }
                : undefined
            }
            onEditBreak={
              canEdit
                ? (breakRow) =>
                    setBreakEditor({
                      record,
                      breakRow,
                      mode: breakRow.status === "open" ? "close" : "edit",
                      start: toDatetimeLocal(breakRow.break_start_at),
                      end: toDatetimeLocal(breakRow.break_end_at),
                    })
                : undefined
            }
            onDeleteBreak={
              canEdit
                ? async (breakRow) => {
                    try {
                      await deletePayrollTimeRecordBreak(record.id, breakRow.id);
                      await refresh();
                    } catch (err) {
                      setError(err?.response?.data?.error || err?.message || "Could not delete break");
                    }
                  }
                : undefined
            }
          />
        </Box>
      ))}
      <EmployeeDayActivity employee={employee} userId={userId} date={date} records={records} onTasks={setTasks} />

      <Dialog open={Boolean(sessionEditor)} onClose={() => !saving && setSessionEditor(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{sessionEditor?.split ? "Split role session" : sessionEditor?.segment ? "Edit role session" : "Add role session"}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.25} sx={{ mt: 1 }}>
            <TextField
              select
              size="small"
              label="Category"
              value={sessionEditor?.category_id || ""}
              onChange={(event) => setSessionEditor((prev) => ({ ...prev, category_id: event.target.value, role_id: "" }))}
            >
              {categoryMenuOptions(tree, sessionEditor?.segment || {}).map((opt) => (
                <MenuItem key={opt.id} value={opt.id}>{opt.label}</MenuItem>
              ))}
            </TextField>
            <TextField
              select
              size="small"
              label="Role"
              value={sessionEditor?.role_id || ""}
              onChange={(event) => setSessionEditor((prev) => ({ ...prev, role_id: event.target.value }))}
            >
              {roleMenuOptions(tree, sessionEditor?.category_id, sessionEditor?.segment || {}).map((opt) => (
                <MenuItem key={opt.id} value={opt.id}>{opt.label}</MenuItem>
              ))}
            </TextField>
            <TextField
              size="small"
              type="datetime-local"
              label="Start"
              InputLabelProps={{ shrink: true }}
              value={sessionEditor?.started_at || ""}
              onChange={(event) => setSessionEditor((prev) => ({ ...prev, started_at: event.target.value }))}
            />
            <TextField
              size="small"
              type="datetime-local"
              label="End"
              InputLabelProps={{ shrink: true }}
              value={sessionEditor?.ended_at || ""}
              onChange={(event) => setSessionEditor((prev) => ({ ...prev, ended_at: event.target.value }))}
            />
            {sessionEditor?.split ? (
              <TextField
                size="small"
                type="datetime-local"
                label="Split at"
                InputLabelProps={{ shrink: true }}
                value={sessionEditor?.split_at || ""}
                onChange={(event) => setSessionEditor((prev) => ({ ...prev, split_at: event.target.value }))}
              />
            ) : null}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setSessionEditor(null)} disabled={saving}>Cancel</Button>
          <Button
            variant="contained"
            disabled={saving}
            onClick={async () => {
              if (!sessionEditor?.category_id || !sessionEditor?.role_id || !sessionEditor?.started_at) {
                setError("Category, role, and start time are required.");
                return;
              }
              setSaving(true);
              try {
                const save = async (extendShift) => {
                  if (sessionEditor.split) {
                    const splitAt = toApiDateTime(sessionEditor.split_at, null);
                    if (!splitAt || splitAt <= toApiDateTime(sessionEditor.started_at, sessionEditor.segment?.started_at) || splitAt >= toApiDateTime(sessionEditor.ended_at, sessionEditor.segment?.ended_at)) {
                      throw new Error("Split time must fall inside the session.");
                    }
                    await patchPayrollTimeRecordSegment(sessionEditor.record.id, sessionEditor.segment.id, {
                      category_id: Number(sessionEditor.category_id),
                      role_id: Number(sessionEditor.role_id),
                      started_at: toApiDateTime(sessionEditor.started_at, sessionEditor.segment?.started_at || sessionEditor.started_at_original),
                      ended_at: splitAt,
                      extend_shift: extendShift,
                    });
                    return postPayrollTimeRecordSegment(sessionEditor.record.id, {
                      category_id: Number(sessionEditor.category_id),
                      role_id: Number(sessionEditor.role_id),
                      started_at: splitAt,
                      ended_at: toApiDateTime(sessionEditor.ended_at, sessionEditor.segment?.ended_at || sessionEditor.ended_at_original),
                      extend_shift: extendShift,
                    });
                  }
                  const payload = {
                    category_id: Number(sessionEditor.category_id),
                    role_id: Number(sessionEditor.role_id),
                    started_at: toApiDateTime(sessionEditor.started_at, sessionEditor.segment?.started_at || sessionEditor.started_at_original),
                    ended_at: toApiDateTime(sessionEditor.ended_at, sessionEditor.segment?.ended_at || sessionEditor.ended_at_original),
                    extend_shift: extendShift,
                  };
                  return sessionEditor.segment?.id
                    ? patchPayrollTimeRecordSegment(sessionEditor.record.id, sessionEditor.segment.id, payload)
                    : postPayrollTimeRecordSegment(sessionEditor.record.id, payload);
                };
                let res;
                try {
                  res = await save(false);
                } catch (err) {
                  const message = err?.response?.data?.error || err?.message || "";
                  if (!String(message).includes("SHIFT_EXTENSION_REQUIRED")) throw err;
                  const confirmed = window.confirm("This session is outside the recorded shift. Extend the shift boundary? Payable hours will change.");
                  if (!confirmed) throw err;
                  res = await save(true);
                }
                if (res.data?.session?.approval_cleared) {
                  setNotice("Payroll approval was cleared because payable hours changed. Review and approve the shift again.");
                }
                setSessionEditor(null);
                setConflictSegmentIds([]);
                await refresh();
              } catch (err) {
                rememberConflict(err, "Could not save session");
              } finally {
                setSaving(false);
              }
            }}
          >
            Save session
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(breakEditor)} onClose={() => !saving && setBreakEditor(null)} maxWidth="xs" fullWidth>
        <DialogTitle>{breakEditor?.mode === "add" ? "Add break" : breakEditor?.mode === "close" ? "Close break" : "Edit break"}</DialogTitle>
        <DialogContent>
          <Stack spacing={1.25} sx={{ mt: 1 }}>
            {breakEditor?.mode !== "close" ? (
              <TextField
                size="small"
                type="datetime-local"
                label="Break start"
                InputLabelProps={{ shrink: true }}
                value={breakEditor?.start || ""}
                onChange={(event) => setBreakEditor((prev) => ({ ...prev, start: event.target.value }))}
              />
            ) : null}
            <TextField
              size="small"
              type="datetime-local"
              label="Break end"
              InputLabelProps={{ shrink: true }}
              value={breakEditor?.end || ""}
              onChange={(event) => setBreakEditor((prev) => ({ ...prev, end: event.target.value }))}
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setBreakEditor(null)} disabled={saving}>Cancel</Button>
          <Button
            variant="contained"
            disabled={saving}
            onClick={async () => {
              setSaving(true);
              try {
                if (breakEditor.mode === "add") {
                  await postPayrollTimeRecordBreak(breakEditor.record.id, {
                    break_start_at: toApiDateTime(breakEditor.start),
                    break_end_at: toApiDateTime(breakEditor.end),
                  });
                } else if (breakEditor.mode === "close") {
                  await patchPayrollTimeRecordBreak(breakEditor.record.id, breakEditor.breakRow.id, {
                    action: "close",
                    break_end_at: toApiDateTime(breakEditor.end, breakEditor.breakRow.break_end_at),
                  });
                } else {
                  await patchPayrollTimeRecordBreak(breakEditor.record.id, breakEditor.breakRow.id, {
                    break_start_at: toApiDateTime(breakEditor.start, breakEditor.breakRow.break_start_at),
                    break_end_at: toApiDateTime(breakEditor.end, breakEditor.breakRow.break_end_at),
                  });
                }
                setBreakEditor(null);
                await refresh();
                setNotice("Break saved. Productivity and payable hours use the updated break ledger.");
              } catch (err) {
                setError(err?.response?.data?.error || err?.message || "Could not save break");
              } finally {
                setSaving(false);
              }
            }}
          >
            Save break
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
