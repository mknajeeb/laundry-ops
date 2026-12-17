import { DAY_NAMES } from "./plannerModel";
import { draftOperations, incompleteNewShift, saveableShift, storedRoleSegments } from "./plannerGeometry";
import { scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { startsAtLabel } from "./plannerClipboard";

function roleText(role) {
  const names = String(role || "").split(",").map((part) => part.trim()).filter(Boolean).map((code) => {
    const label = scheduleRoleLabel(code);
    return label && label !== code ? label : code.replaceAll("_", " ");
  });
  return names.join(", ") || "no role";
}

function cellKey(userId, day) {
  return `${Number(userId)}:${Number(day)}`;
}

const REPEAT_HORIZON_WEEKS = 16;

function isoDate(value) {
  const text = String(value || "").slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : "";
}

function addIsoDays(iso, days) {
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10);
}

/** Monday the schedule treats as current. Sunday opens the following Monday. */
export function scheduleMonday(today) {
  const iso = isoDate(today);
  if (!iso) return "";
  const [year, month, day] = iso.split("-").map(Number);
  const weekday = new Date(Date.UTC(year, month - 1, day)).getUTCDay();
  if (weekday === 0) return addIsoDays(iso, 1);
  return addIsoDays(iso, -(weekday - 1));
}

/**
 * Shifts a repeating save will write. This week is the changed days only.
 * This week and future, and future only, use the same 16-week horizon as the server.
 */
export function affectedShiftCount({ scope = "this_week", cells = [], selectedWeeks = "", anchor, today } = {}) {
  const floor = scheduleMonday(today);
  const start = isoDate(anchor);
  const startIsMonday = start && new Date(`${start}T00:00:00Z`).getUTCDay() === 1;
  let weeks = [];
  if (startIsMonday && (scope === "this_week" || scope === "this_and_future" || scope === "future_only")) {
    let cursor = scope === "future_only" ? addIsoDays(start, 7) : start;
    const limit = scope === "this_week" ? 1 : REPEAT_HORIZON_WEEKS;
    for (let index = 0; index < limit && cursor; index += 1) {
      if (floor && cursor >= floor) weeks.push(cursor);
      cursor = addIsoDays(cursor, 7);
    }
  } else if (scope === "selected_weeks") {
    weeks = String(selectedWeeks || "").split(",").map((item) => isoDate(item.trim())).filter((item) => {
      if (!item || (floor && item < floor)) return false;
      return new Date(`${item}T00:00:00Z`).getUTCDay() === 1;
    });
  }
  const perWeek = (cells || []).reduce((sum, cell) => {
    const count = Array.isArray(cell?.shifts) ? cell.shifts.filter((item) => item?.start_time).length : 0;
    return sum + Math.max(count, 1);
  }, 0);
  return { weeks: weeks.length, perWeek, shifts: perWeek * weeks.length };
}

/**
 * A change repeats only when that employee-day already has a pattern, or the
 * manager asks to apply it to future weeks. Any other edit stays on this week.
 */
export function scopeDecision(before, after, recurringCells = []) {
  const operations = draftOperations(before, after);
  const covered = new Set((recurringCells || []).map((cell) => cellKey(cell.user_id, cell.day_of_week)));
  const recurring = patternCells(before, after).some((cell) => covered.has(cellKey(cell.user_id, cell.day_of_week)));
  return {
    operations,
    recurring,
    blocked: [],
    reason: recurring ? "This day already repeats. This week only is an exception and leaves the pattern in place." : "",
  };
}

export function patternCells(before, after) {
  const operations = draftOperations(before, after);
  if (!operations.length) return [];
  const keys = [...new Set(operations.flatMap((op) => {
    const saved = op.op === "update" && (before || []).find((entry) => String(entry.id) === String(op.id));
    const destination = cellKey(op.user_id, op.day_of_week);
    return saved ? [cellKey(saved.user_id, saved.day_of_week), destination] : [destination];
  }))];
  return keys.map((key) => {
    const [userId, day] = key.split(":").map(Number);
    const shifts = (after || []).filter((entry) => cellKey(entry.user_id, entry.day_of_week) === key && saveableShift(entry));
    return { user_id: userId, day_of_week: day, shift: shifts[0] || null, shifts };
  });
}

function clockLabel(entry) {
  if (!entry) return "removed";
  const slots = Array.isArray(entry.break_slots) ? entry.break_slots : [];
  const timed = slots.filter((slot) => slot?.start_time && slot?.end_time).map((slot) => `${String(slot.start_time).slice(0, 5)}–${String(slot.end_time).slice(0, 5)}`);
  const breakText = timed.length ? `break ${timed.join(", ")}` : (Number(entry.break_minutes) > 0 ? `break ${entry.break_minutes} min, no clock time` : "no break");
  const segments = storedRoleSegments(entry).map((segment) => {
    const start = String(segment.start_time || "").slice(0, 5);
    return `${roleText(segment.role)} ${!segment.end_time && (segment.flexible_end || entry.flexible_end)
      ? startsAtLabel(start) : `${start}–${String(segment.end_time || "").slice(0, 5)}`}`;
  });
  const roles = segments.length ? segments.join(", ") : roleText(entry.role);
  const when = entry.flexible_end || !entry.end_time
    ? startsAtLabel(entry.start_time)
    : `${String(entry.start_time || "").slice(0, 5)}–${String(entry.end_time || "").slice(0, 5)}`;
  return `${when} · ${roles} · ${breakText}`;
}

/** A failed save keeps the draft. The message says what to change. */
export function explainSaveError(error) {
  const text = String(error || "").trim();
  if (!text) return "This save did not go through. Nothing was saved, and the draft is still here.";
  if (text.includes("a role is required") || text.includes("at least one role")) {
    return "Add a role for this shift. The hours and break stay as entered. Nothing was saved, and the draft is still here.";
  }
  if (text.includes("start_time and end_time") || text.includes("needs a start and end") || text.includes("Add a start and end")) {
    return "This shift needs a start and end. Nothing was saved, and the draft is still here.";
  }
  if (text.includes("same role cannot overlap")) {
    return "The same role is entered more than once for overlapping times. Remove the extra row, then save again. Nothing was saved, and the draft is still here.";
  }
  if (text.includes("role segments must sit inside")) {
    return "A role extends past the saved shift. Confirm the new hours before saving. Nothing was saved, and the draft is still here.";
  }
  if (text.includes("Nothing was saved")) return text;
  return `${text} Nothing was saved, and the draft is still here.`;
}

export function scopedSaveNotice(result) {
  const text = [];
  text.push(result.current_week_saved ? "Current week saved." : "Current week unchanged.");
  if (result.pattern_saved) text.push("Recurring pattern saved.");
  if (result.future_weeks_updated?.length) text.push(`Other weeks updated: ${result.future_weeks_updated.join(", ")}.`);
  if (result.identical_weeks?.length) text.push(`Identical weeks skipped: ${result.identical_weeks.join(", ")}.`);
  if (result.skipped_weeks?.length) text.push(`Conflicting changes not applied: ${result.skipped_weeks.join(", ")}.`);
  if (result.republish_required?.length) text.push(`Needs new approval: ${result.republish_required.join(", ")}. Employees still see the last published schedule.`);
  return text.join(" ");
}

/** A 2xx with ok is the only path that may say the save landed. Conflicts keep the draft. */
export function interpretSaveResponse(status, body = {}) {
  const code = String(body?.code || "");
  if (status === 409 && code === "confirmation_required") {
    return { saved: false, reload: false, keepDraft: true, confirm: true, error: "", conflict: code };
  }
  if (status === 409 || body?.ok === false) {
    return {
      saved: false,
      reload: false,
      keepDraft: true,
      confirm: false,
      error: body?.error || "This save did not go through.",
      conflict: code || "conflict",
    };
  }
  if (status >= 400) {
    return {
      saved: false,
      reload: false,
      keepDraft: true,
      confirm: false,
      error: body?.error || "Could not save the schedule.",
      conflict: code,
    };
  }
  return { saved: true, reload: true, keepDraft: false, confirm: false, error: "", conflict: "" };
}

export function incompleteShiftLines(entries, employees = []) {
  const nameOf = (userId) => employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
  return (entries || []).filter(incompleteNewShift).map((entry) => ({
    employee: nameOf(entry.user_id),
    day: DAY_NAMES[entry.day_of_week] || "",
    detail: entry.flexible_end ? "Needs a start time" : "Needs a start and end",
    flexible_end: Boolean(entry.flexible_end),
  }));
}

export function reviewLines(before, after, employees = []) {
  const nameOf = (userId) => employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
  return draftOperations(before, after).map((op) => {
    const saved = (before || []).find((entry) => String(entry.id) === String(op.id));
    return {
      kind: op.op === "create" ? "Add" : op.op === "delete" ? "Remove" : "Change",
      employee: nameOf(op.user_id),
      day: DAY_NAMES[op.day_of_week] || "",
      before: op.op === "create" ? "—" : clockLabel(saved),
      after: op.op === "delete" ? "removed" : clockLabel(op.shift),
    };
  });
}

function assignmentChanged(saved, task) {
  return Number(saved?.user_id) !== Number(task?.user_id) || taskDetail(saved) !== taskDetail(task);
}

function taskDetail(task) {
  if (!task) return "removed";
  if (task.timing_mode === "specific_time" && task.start_time) {
    const clock = ` ${String(task.start_time).slice(0, 5)}${task.end_time ? `–${String(task.end_time).slice(0, 5)}` : ""}`;
    return `${roleText(task.role)} · ${DAY_NAMES[task.day_of_week] || ""}${clock}`;
  }
  const minutes = Number(task.estimated_minutes || 0);
  const timing = minutes > 0 ? ` · ${Math.round(minutes)} min` : " · anytime";
  return `${roleText(task.role)} · ${DAY_NAMES[task.day_of_week] || ""}${timing}`;
}

export function removedTaskIds(before, after, explicitIds = []) {
  const still = new Set((after || []).filter((task) => task?.id != null).map((task) => String(task.id)));
  const gone = new Set();
  const remember = (id) => {
    const text = String(id ?? "");
    if (!/^\d+$/.test(text) || still.has(text)) return;
    gone.add(text);
  };
  for (const id of explicitIds || []) remember(id);
  for (const task of before || []) {
    if (task?.draft) continue;
    remember(task?.id);
  }
  return gone;
}

export function withoutRemovedTasks(tasks, removedIds) {
  const gone = removedIds instanceof Set ? removedIds : new Set([...(removedIds || [])].map((id) => String(id)));
  return (tasks || []).filter((task) => task?.id == null || !gone.has(String(task.id)));
}

export function dropPersistedTasks(bundle, removedIds) {
  if (!bundle) return bundle;
  return { ...bundle, tasks: withoutRemovedTasks(bundle.tasks, removedIds) };
}

/** True when Save Draft would write nothing. A `changed` flag with the same details does not count. */
export function draftIsUnchanged(baseline, draft) {
  const operations = draftOperations(baseline?.entries || [], draft?.entries || []);
  const tasks = taskChanges(baseline?.tasks || [], draft?.tasks || []);
  const staffing = staffingChanges(baseline?.requirements || [], draft?.requirements || []);
  const incomplete = incompleteShiftLines(draft?.entries || []);
  return !operations.length && !tasks.length && !staffing.length && !incomplete.length;
}

export function recurrenceSavedNotice(action) {
  if (action === "restart") {
    return "Restarted the repeating task. Earlier cancellations and completed work stay in history.";
  }
  if (action === "remove_series") {
    return "Removed the repeating series. Completed work stays in history. This is already saved.";
  }
  if (action === "remove_future") {
    return "Removed this date and later dates. Completed work stays in history. This is already saved.";
  }
  if (action === "remove_occurrence") {
    return "Removed this date only. Later dates stay. Completed work stays in history. This is already saved.";
  }
  return "";
}

export function taskChanges(before, after) {
  const prior = new Map((before || []).filter((task) => task.id).map((task) => [String(task.id), task]));
  return (after || []).flatMap((task) => {
    if (task.remove && !task.draft) {
      return [{ kind: "Remove task", employee: task.user_id, day: DAY_NAMES[task.day_of_week] || "", detail: `${taskDetail(prior.get(String(task.id)) || task)} → removed` }];
    }
    if (task.draft && !task.remove) {
      return [{ kind: "Add task", employee: task.user_id, day: DAY_NAMES[task.day_of_week] || "", detail: `— → ${taskDetail(task)}` }];
    }
    const saved = prior.get(String(task.id));
    if (task.changed && saved && assignmentChanged(saved, task)) {
      const before = taskDetail(saved);
      const after = taskDetail(task);
      const moved = Number(saved.user_id) !== Number(task.user_id);
      const detail = moved && before === after
        ? `${before} → employee ${task.user_id}`
        : `${before} → ${after}`;
      return [{ kind: "Change task", employee: task.user_id, day: DAY_NAMES[task.day_of_week] || "", detail }];
    }
    return [];
  });
}

export function staffingChanges(before, after) {
  const stamp = (item) => `${item.role}|${item.day_of_week ?? "all"}|${item.start_time}|${item.end_time}|${item.required_headcount}`;
  const prior = new Set((before || []).map(stamp));
  return (after || []).filter((item) => !prior.has(stamp(item))).map((item) => ({
    kind: "Staffing",
    detail: `${item.role} ${item.day_of_week == null ? "every day" : DAY_NAMES[item.day_of_week]} ${item.start_time}–${item.end_time} need ${item.required_headcount}`,
  }));
}
