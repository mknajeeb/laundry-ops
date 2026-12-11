import { formatTime12 } from "../components/datetime/scheduleTimeUi";
import { DAY_NAMES, breakOverlapBands, minutesToClock } from "./plannerModel";
import { visibleBreaks } from "./plannerGeometry";
import { hiddenTask, sharedTask, taskStatusLabel } from "./plannerTaskStatus";

const SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export function formatRange12(start, end) {
  const left = formatTime12(start);
  const right = formatTime12(end);
  if (!left || !right) return left || right || "";
  const [leftClock, leftMeridiem] = left.split(" ");
  const [rightClock, rightMeridiem] = right.split(" ");
  if (leftMeridiem && leftMeridiem === rightMeridiem) return `${leftClock}–${rightClock} ${rightMeridiem}`;
  return `${left}–${right}`;
}

export function plannerDateLabel(weekStart, dayOfWeek) {
  const monday = String(weekStart || "");
  const match = monday.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return DAY_NAMES[dayOfWeek] || "";
  const offset = Number(dayOfWeek) === 0 ? 6 : Number(dayOfWeek) - 1;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + offset));
  return new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).format(date);
}

export function taskTimingText(task) {
  if (task?.timing_mode === "specific_time" && task?.start_time && task?.end_time) {
    return formatRange12(task.start_time, task.end_time);
  }
  const minutes = Number(task?.estimated_minutes || task?.duration_minutes || 0);
  if (minutes > 0) return `${Math.round(minutes)} min`;
  return "Anytime";
}

function personName(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || "Employee";
}

function taskTitle(task, catalog) {
  const code = String(task?.role || "");
  const named = (catalog || []).find((item) => item.code === code);
  if (named?.name) return named.name;
  return code.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase()) || "Task";
}

function participants(tasks, task) {
  if (!task?.assignment_group_id) return [task];
  return (tasks || []).filter((item) => (
    !hiddenTask(item)
    && item.assignment_group_id === task.assignment_group_id
    && Number(item.day_of_week) === Number(task.day_of_week)
  ));
}

/** Signed-in company name. A missing name stays neutral so neither company is assumed. */
export function companyDisplayName(name) {
  const text = String(name ?? "").trim();
  return text || "Company";
}

/**
 * Plain-text task summary for the current day or week.
 * Completed rows appear only when Show Completed is on.
 * Deleted and canceled rows are left out.
 */
export function taskScheduleText({
  orgName = companyDisplayName(),
  weekStart = "",
  mode = "day",
  day = 1,
  tasks = [],
  allTasks = null,
  employees = [],
  catalog = [],
  groupBy = "employee",
  showCompleted = false,
} = {}) {
  const directory = allTasks || tasks;
  const days = mode === "day" ? [Number(day)] : [1, 2, 3, 4, 5, 6, 0];
  const visible = (tasks || []).filter((task) => {
    if (hiddenTask(task)) return false;
    if (!showCompleted && taskStatusLabel(task) === "Completed") return false;
    return days.includes(Number(task.day_of_week));
  });
  const lines = [`${orgName} — Tasks`];
  days.forEach((value) => {
    const mine = visible.filter((task) => Number(task.day_of_week) === Number(value));
    if (!mine.length && mode === "week") return;
    lines.push("", plannerDateLabel(weekStart, value) || SHORT[value]);
    if (!mine.length) {
      lines.push("No tasks");
      return;
    }
    if (groupBy === "task") {
      const groups = new Map();
      mine.forEach((task) => {
        const key = sharedTask(task) ? `shared:${task.assignment_group_id}` : `task:${task.role}:${task.id}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(task);
      });
      groups.forEach((items) => {
        const task = items[0];
        const names = [...new Set(participants(directory, task).map((item) => personName(employees, item.user_id)))];
        const shared = sharedTask(task) ? ` — Shared with ${names.join(", ")}` : "";
        lines.push(`• ${taskTitle(task, catalog)} — ${taskTimingText(task)} — ${taskStatusLabel(task)}${shared}`);
        if (!sharedTask(task)) lines.push(`  ${names.join(", ")}`);
      });
      return;
    }
    const byPerson = new Map();
    mine.forEach((task) => {
      const key = Number(task.user_id);
      if (!byPerson.has(key)) byPerson.set(key, []);
      byPerson.get(key).push(task);
    });
    byPerson.forEach((items, userId) => {
      lines.push(personName(employees, userId));
      items.forEach((task) => {
        const others = participants(directory, task)
          .map((item) => personName(employees, item.user_id))
          .filter((name) => name !== personName(employees, userId));
        const shared = sharedTask(task) && others.length ? ` — Shared with ${others.join(", ")}` : "";
        lines.push(`• ${taskTitle(task, catalog)} — ${taskTimingText(task)} — ${taskStatusLabel(task)}${shared}`);
      });
    });
  });
  return lines.join("\n").trim();
}

function shiftCovers(entry, start, end) {
  const open = clockMinutesSafe(entry.start_time);
  let close = clockMinutesSafe(entry.end_time);
  if (open == null || close == null) return false;
  if (close <= open) close += 24 * 60;
  return open < end && start < close;
}

function clockMinutesSafe(value) {
  const match = String(value || "").match(/^(\d{2}):(\d{2})/);
  if (!match) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

/**
 * Plain-text break summary. Timed overlap windows stay separate from untimed breaks.
 */
export function breakScheduleText({
  orgName = companyDisplayName(),
  weekStart = "",
  mode = "day",
  day = 1,
  entries = [],
  employees = [],
  groupBy = "time",
} = {}) {
  const days = mode === "day" ? [Number(day)] : [1, 2, 3, 4, 5, 6, 0];
  const lines = [`${orgName} — Breaks`];
  days.forEach((value) => {
    const dayEntries = (entries || []).filter((entry) => Number(entry.day_of_week) === Number(value));
    const bands = breakOverlapBands(dayEntries);
    const untimed = dayEntries.flatMap((entry) => visibleBreaks(entry)
      .filter((slot) => !slot.start_time && Number(slot.minutes) > 0)
      .map((slot) => ({ entry, minutes: slot.minutes })));
    if (!bands.length && !untimed.length && mode === "week") return;
    lines.push("", plannerDateLabel(weekStart, value) || SHORT[value]);
    if (groupBy === "employee") {
      const people = new Map();
      dayEntries.forEach((entry) => {
        const slots = visibleBreaks(entry).filter((slot) => slot.start_time || Number(slot.minutes) > 0);
        if (!slots.length) return;
        const key = Number(entry.user_id);
        if (!people.has(key)) people.set(key, []);
        people.get(key).push(...slots);
      });
      if (!people.size) lines.push("No breaks");
      people.forEach((slots, userId) => {
        lines.push(personName(employees, userId));
        slots.forEach((slot) => {
          lines.push(slot.start_time
            ? `• ${formatRange12(slot.start_time, slot.end_time)}`
            : `• ${slot.minutes} min, untimed`);
        });
      });
    } else if (!bands.length) {
      lines.push("No timed breaks");
    } else {
      bands.forEach((band) => {
        const names = band.userIds.map((id) => personName(employees, id));
        const available = dayEntries.filter((entry) => (
          shiftCovers(entry, band.start, band.end) && !band.userIds.includes(Number(entry.user_id))
        )).length;
        lines.push(`${formatRange12(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)))} — ${band.count} ${band.count === 1 ? "employee" : "employees"}`);
        lines.push(names.join(", "));
        if (available) lines.push(`${available} still scheduled`);
      });
    }
    if (groupBy !== "employee" && untimed.length) {
      lines.push("", "Untimed breaks");
      untimed.forEach((item) => {
        lines.push(`${personName(employees, item.entry.user_id)} — ${item.minutes} min`);
      });
    }
  });
  return lines.join("\n").trim();
}
