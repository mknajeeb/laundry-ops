const LABELS = {
  assigned: "Assigned",
  pending: "Assigned",
  not_started: "Assigned",
  overdue: "Assigned",
  in_progress: "In progress",
  partial: "In progress",
  completed: "Completed",
  pending_approval: "Pending verification",
  pending_verification: "Pending verification",
  waiting: "Pending verification",
  approved: "Verified",
  verified: "Verified",
  rejected: "Needs redo",
  excused: "Excused",
  skipped: "Skipped",
  inactive: "Inactive",
};

const LOCKED = new Set([
  "in_progress",
  "pending_approval",
  "pending_verification",
  "approved",
  "verified",
  "rejected",
  "completed",
]);

const HISTORY = new Set([
  "pending_approval",
  "pending_verification",
  "approved",
  "verified",
  "completed",
]);

const HIDDEN = new Set(["deleted", "canceled", "cancelled"]);

export function taskStatusCode(task) {
  return String(task?.activity_status || task?.status || "assigned").trim().toLowerCase();
}

export function taskStatusLabel(task) {
  return LABELS[taskStatusCode(task)] || "Assigned";
}

/** Catalog name, otherwise the written description. Codes and series keys stay hidden. */
export function visibleTaskTitle(task, catalogLabel = "") {
  const role = String(task?.role || "").trim();
  for (const candidate of [task?.task_name, catalogLabel]) {
    const text = String(candidate || "").trim();
    if (!text || text === role || text.startsWith("recurring:") || text.startsWith("custom_")) continue;
    return text;
  }
  const remarks = String(task?.remarks || "").trim();
  if (remarks && !remarks.startsWith("recurring:")) return remarks;
  if (!role || role.startsWith("custom_") || role.startsWith("recurring:")) return "Task";
  const words = role.replace(/^agroup_/, "").replace(/[_-]+/g, " ").trim();
  return words.replace(/\b[a-z]/g, (letter) => letter.toUpperCase()) || "Task";
}

export function lockedTask(task) {
  return LOCKED.has(taskStatusCode(task));
}

export function historyTask(task) {
  return HISTORY.has(taskStatusCode(task));
}

export function hiddenTask(task) {
  return HIDDEN.has(taskStatusCode(task)) || HIDDEN.has(String(task?.status || "").toLowerCase()) || Boolean(task?.remove);
}

export function sharedTask(task) {
  return Boolean(task?.assignment_group_id) || task?.execution_mode === "shared";
}

export function taskCalendarDate(displayWeek, dayOfWeek) {
  const match = String(displayWeek || "").match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return "";
  const offset = Number(dayOfWeek) === 0 ? 6 : Number(dayOfWeek) - 1;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + offset));
  return date.toISOString().slice(0, 10);
}

/**
 * Date scope for the task list.
 * Day mode is the selected day of the opened week.
 * Week mode is that week.
 * Tasks loaded with the opened week have no display_week of their own.
 * All dates is the only scope that includes other weeks.
 */
export function taskInPlannerDateScope(task, { mode = "week", day = 1, weekStart = "", allDates = false } = {}) {
  if (allDates) return true;
  const storedWeek = task?.display_week;
  const onOpenedWeek = !storedWeek || storedWeek === weekStart;
  if (!onOpenedWeek) return false;
  if (mode === "day") return Number(task?.day_of_week) === Number(day);
  return true;
}

export function clockMinutes(value) {
  const match = String(value || "").match(/^(\d{1,2}):(\d{2})/);
  if (!match) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

/** Unfinished work past its due date. Anytime work is overdue only after that calendar day. */
export function taskIsOverdue(task, { displayWeek = "", today = "", minutes = 0 } = {}) {
  const label = taskStatusLabel(task);
  if (label !== "Assigned" && label !== "In progress") return false;
  const calendar = task?.calendar_date || taskCalendarDate(task?.display_week || displayWeek, task?.day_of_week);
  if (!calendar || !today) return false;
  if (calendar > today) return false;
  if (calendar < today) return true;
  if (task?.timing_mode !== "specific_time") return false;
  const due = clockMinutes(task?.end_time) ?? clockMinutes(task?.start_time);
  return due != null && minutes > due;
}
