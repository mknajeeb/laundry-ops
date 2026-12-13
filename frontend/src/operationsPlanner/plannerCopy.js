import { asList, storedRoleSegments } from "./plannerGeometry";

let draftSerial = 0;

export function nextDraftId() {
  draftSerial += 1;
  return `draft-${Date.now()}-${draftSerial}`;
}

/** Normalize a saved API entry without losing the open-end setting on reload. */
export function entryShift(entry) {
  return copiedShift(entry, { id: entry.id });
}

/** A schedule copy. Task rows and completion history are not part of the shift. */
export function copiedShift(entry, { userId = entry.user_id, dayOfWeek = entry.day_of_week, id = nextDraftId() } = {}) {
  return {
    id,
    user_id: Number(userId),
    day_of_week: Number(dayOfWeek),
    start_time: String(entry.start_time || "").slice(0, 5),
    end_time: entry.flexible_end ? "" : String(entry.end_time || "").slice(0, 5),
    flexible_end: Boolean(entry.flexible_end),
    role: entry.role || "",
    break_minutes: Number(entry.break_minutes || 0),
    break_slots: asList(entry.break_slots).map((slot) => ({ ...slot })),
    role_assignments: storedRoleSegments(entry).map((item) => ({ ...item })),
  };
}

function sameCell(entry, userId, day) {
  return Number(entry.user_id) === Number(userId) && Number(entry.day_of_week) === Number(day);
}

export function copyEmployeeDay(entries, userId, fromDay, toDay) {
  const source = (entries || []).filter((entry) => sameCell(entry, userId, fromDay));
  return [...(entries || []), ...source.map((entry) => copiedShift(entry, { userId, dayOfWeek: toDay }))];
}

export function copyEmployeeWeek(entries, fromUser, toUser) {
  const source = (entries || []).filter((entry) => Number(entry.user_id) === Number(fromUser));
  return [...(entries || []), ...source.map((entry) => copiedShift(entry, { userId: toUser, dayOfWeek: entry.day_of_week }))];
}

export function copyDay(entries, fromDay, toDay) {
  const source = (entries || []).filter((entry) => Number(entry.day_of_week) === Number(fromDay));
  return [...(entries || []), ...source.map((entry) => copiedShift(entry, { userId: entry.user_id, dayOfWeek: toDay }))];
}

/** Shifts for another week. The caller loads that week and keeps these as unsaved drafts. */
export function copyWeekShifts(entries) {
  return (entries || []).map((entry) => copiedShift(entry, { userId: entry.user_id, dayOfWeek: entry.day_of_week }));
}

export function isMonday(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return date.getUTCDay() === 1 && date.toISOString().slice(0, 10) === value;
}

export function copyScheduleRequest(source, destination, selectedWeeks = [], token) {
  const request = { source_week: source, destination, preview: !token };
  if (destination === "selected_weeks") {
    if (!selectedWeeks.length) throw new Error("Add at least one Monday to copy to.");
    if (selectedWeeks.some((week) => !isMonday(week) || week <= source)) {
      throw new Error("Select Mondays after the source week.");
    }
    request.selected_weeks = [...new Set(selectedWeeks)].sort();
    if (request.selected_weeks.length > 52) throw new Error("Select up to 52 Mondays.");
  }
  if (token) request.preview_token = token;
  return request;
}

const COPY_CONFLICT_MESSAGES = {
  shift: "A shift already exists",
  task: "A matching task assignment already exists",
  task_recurrence: "An existing task recurrence already covers this date",
  exception: "A one-week schedule exception already exists",
  pattern: "An existing repeating schedule covers this date",
  approved: "This week is approved",
  published: "This week is published",
  legacy_template: "The old week-to-week template is active. Stop it before saving a repeating copy.",
  unavailable_employee: "This employee cannot receive new assignments",
};

export function copyScheduleConflicts(conflicts = [], employees = []) {
  const people = new Map(employees.map((employee) => [Number(employee.user_id), employee.display_name]));
  const days = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  return [...new Set(conflicts.map(({ week, kind, user_id: user, day_of_week: day }) => [
    week,
    user ? (people.get(Number(user)) || `Employee ${user}`) : "",
    day == null ? "" : days[day],
    COPY_CONFLICT_MESSAGES[kind] || "An existing schedule prevents this copy",
  ].filter(Boolean).join(" · ")))];
}
