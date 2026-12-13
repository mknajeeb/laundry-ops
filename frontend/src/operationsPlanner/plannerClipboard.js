import { formatTime12 } from "../components/datetime/scheduleTimeUi";
import { DAY_NAMES, breakOverlapBands, minutesToClock } from "./plannerModel";
import { flexibleAssignedRole, flexibleRoleChanges, storedRoleSegments, visibleBreaks } from "./plannerGeometry";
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

const COPY_TEXT = {
  en: {
    locale: "en-US",
    week: (range) => `Week of ${range}`,
    off: "Day off",
    onwards: (clock) => `${clock} onwards`,
    role: "Role",
    roleChange: "Role change",
    breakTimed: "Break",
    breakOpen: (minutes) => `Break, no set time: ${minutes} min`,
    task: "Task",
    weekly: "This week, any day",
    ongoing: "Ongoing",
    times: (done, required) => (done == null ? `${required} times this week` : `${done} of ${required} this week`),
    stays: "Stays assigned until it is stopped",
    shared: "Shared",
    anytime: "Anytime",
  },
  es: {
    locale: "es",
    week: (range) => `Semana del ${range}`,
    off: "Día libre",
    onwards: (clock) => `${clock} en adelante`,
    role: "Rol",
    roleChange: "Cambio de rol",
    breakTimed: "Descanso",
    breakOpen: (minutes) => `Descanso sin hora: ${minutes} min`,
    task: "Tarea",
    weekly: "Esta semana, cualquier día",
    ongoing: "En curso",
    times: (done, required) => (done == null ? `${required} veces esta semana` : `${done} de ${required} esta semana`),
    stays: "Sigue asignada hasta que se detenga",
    shared: "Compartida",
    anytime: "En cualquier momento",
  },
};

function copyPhrase(locale) {
  return COPY_TEXT[locale] || COPY_TEXT.en;
}

function utcWeekDate(weekStart, dayOfWeek) {
  const match = String(weekStart || "").match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!match) return null;
  const offset = Number(dayOfWeek) === 0 ? 6 : Number(dayOfWeek) - 1;
  return new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + offset));
}

function weekRangeText(weekStart, locale) {
  const start = utcWeekDate(weekStart, 1);
  const end = utcWeekDate(weekStart, 0);
  if (!start || !end) return "";
  if (String(locale).startsWith("es")) {
    const month = new Intl.DateTimeFormat("es", { month: "long", timeZone: "UTC" }).format(end);
    return `${start.getUTCDate()} al ${end.getUTCDate()} de ${month} de ${end.getUTCFullYear()}`;
  }
  const month = new Intl.DateTimeFormat("en-US", { month: "long", timeZone: "UTC" }).format(start);
  if (start.getUTCMonth() === end.getUTCMonth()) return `${month} ${start.getUTCDate()}–${end.getUTCDate()}, ${end.getUTCFullYear()}`;
  const endMonth = new Intl.DateTimeFormat("en-US", { month: "long", timeZone: "UTC" }).format(end);
  return `${month} ${start.getUTCDate()}–${endMonth} ${end.getUTCDate()}, ${end.getUTCFullYear()}`;
}

function dayHeading(weekStart, dayOfWeek, locale) {
  const date = utcWeekDate(weekStart, dayOfWeek);
  if (!date) return DAY_NAMES[dayOfWeek] || "";
  return new Intl.DateTimeFormat(copyPhrase(locale).locale, {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).format(date);
}

export function onwardsLabel(start) {
  const clock = formatTime12(start);
  return clock ? `${clock} onwards` : "Onwards";
}

function openWeekKind(task) {
  const cadence = String(task?.cadence || task?.recurrence?.cadence || "");
  if (cadence === "times_per_week" || cadence === "ongoing") return cadence;
  return "";
}

const SPANISH_OPERATIONAL_ROLES = {
  operator: "Lavar-Secar",
  "wash-dry": "Lavar-Secar",
  "wash dry": "Lavar-Secar",
  wash: "Lavar-Secar",
  folder: "Doblar",
  fold: "Doblar",
  folding: "Doblar",
  sort: "Clasificar",
  sorter: "Clasificar",
  sorting: "Clasificar",
  "wash-dry-fold": "Lavar-Secar-Doblar",
  "wash dry fold": "Lavar-Secar-Doblar",
};

function roleText(role, locale) {
  const raw = String(role || "").trim();
  if (!raw) return "";
  if (String(locale).startsWith("es")) {
    const key = raw.toLowerCase().replaceAll("_", " ").replaceAll("-", " ");
    const compact = key.replaceAll(" ", "-");
    const translated = SPANISH_OPERATIONAL_ROLES[compact] || SPANISH_OPERATIONAL_ROLES[key];
    if (translated) return translated;
  }
  return raw.replaceAll("_", " ");
}

function roleLines(entry, phrase, locale) {
  const segments = storedRoleSegments(entry).filter((segment) => segment.start_time && segment.end_time);
  if (entry.flexible_end) {
    const assigned = roleText(flexibleAssignedRole(entry), locale);
    const lines = assigned ? [`${phrase.role}: ${assigned}`] : [];
    const changes = flexibleRoleChanges(entry);
    if (changes.some((segment) => !segment.end_time)) {
      return [...lines, ...changes.map((segment) => `${phrase.roleChange}: ${roleText(segment.role, locale)} ${
        segment.end_time ? formatRange12(segment.start_time, segment.end_time) : phrase.onwards(formatTime12(segment.start_time))
      }`)];
    }
    // Older flexible shifts may have explicitly bounded roles, without a final open segment.
    return [...lines, ...segments.map((segment) => `${phrase.roleChange}: ${roleText(segment.role, locale)} ${formatRange12(segment.start_time, segment.end_time)}`)];
  }
  if (!segments.length) {
    const role = roleText(entry.role, locale);
    return role ? [`${phrase.role}: ${role}`] : [];
  }
  const label = segments.length > 1 ? phrase.roleChange : phrase.role;
  return segments.map((segment) => `${label}: ${roleText(segment.role, locale)} ${formatRange12(segment.start_time, segment.end_time)}`);
}

function shareTaskTitle(task, catalog) {
  const named = String(task?.task_name || task?.name || "").trim();
  if (named) return named;
  return taskTitle(task, catalog);
}

function taskLine(task, catalog, phrase) {
  const timing = task?.timing_mode === "specific_time" && task?.start_time
    ? formatRange12(task.start_time, task.end_time)
    : (Number(task?.estimated_minutes || task?.duration_minutes || 0) > 0
      ? `${Math.round(Number(task.estimated_minutes || task.duration_minutes))} min`
      : phrase.anytime);
  const shared = sharedTask(task) ? ` — ${phrase.shared}` : "";
  return `${phrase.task}: ${shareTaskTitle(task, catalog)} — ${timing}${shared}`;
}

/**
 * One employee's week as plain text for a message.
 * Weekly and ongoing work stays out of a single day. Other employees, notes, and pay are left out.
 */
export function employeeScheduleText({
  locale = "en",
  orgName = companyDisplayName(),
  employeeName = "",
  userId = null,
  weekStart = "",
  entries = [],
  tasks = [],
  catalog = [],
} = {}) {
  const phrase = copyPhrase(locale === "es" ? "es" : "en");
  const selected = (row) => userId == null || Number(row?.user_id) === Number(userId);
  const mine = (entries || []).filter((entry) => entry && !entry.remove && selected(entry));
  const visibleTasks = (tasks || []).filter((task) => task && !task.remove && !hiddenTask(task) && selected(task));
  const standing = [];
  const seenStanding = new Set();
  visibleTasks.forEach((task) => {
    const kind = openWeekKind(task);
    if (!kind) return;
    const key = `${kind}:${task.role}:${task.id || ""}`;
    if (seenStanding.has(key)) return;
    seenStanding.add(key);
    standing.push(task);
  });
  const lines = [employeeName || "Employee", companyDisplayName(orgName)];
  const range = weekRangeText(weekStart, phrase.locale);
  if (range) lines.push(phrase.week(range));
  [1, 2, 3, 4, 5, 6, 0].forEach((day) => {
    const shifts = mine.filter((entry) => Number(entry.day_of_week) === day);
    const dayTasks = visibleTasks.filter((task) => Number(task.day_of_week) === day && !openWeekKind(task));
    lines.push("", dayHeading(weekStart, day, phrase.locale));
    if (!shifts.length && !dayTasks.length) {
      lines.push(phrase.off);
      return;
    }
    shifts.forEach((entry) => {
      const start = formatTime12(entry.start_time);
      if (entry.flexible_end || !entry.end_time) lines.push(start ? phrase.onwards(start) : phrase.onwards(""));
      else lines.push(formatRange12(entry.start_time, entry.end_time));
      roleLines(entry, phrase, phrase.locale).forEach((line) => lines.push(line));
      visibleBreaks(entry).forEach((slot) => {
        if (slot.start_time && slot.end_time) lines.push(`${phrase.breakTimed}: ${formatRange12(slot.start_time, slot.end_time)}`);
        else if (Number(slot.minutes) > 0) lines.push(phrase.breakOpen(Math.round(Number(slot.minutes))));
      });
    });
    dayTasks.forEach((task) => lines.push(taskLine(task, catalog, phrase)));
  });
  const weekly = standing.filter((task) => openWeekKind(task) === "times_per_week");
  const ongoing = standing.filter((task) => openWeekKind(task) === "ongoing");
  if (weekly.length) {
    lines.push("", phrase.weekly);
    weekly.forEach((task) => {
      const required = Number(task.weekly_frequency || task.weekly_progress?.required || 0);
      const done = task.weekly_progress?.completed;
      const progress = required > 0 ? ` — ${phrase.times(done == null ? null : Number(done), required)}` : "";
      lines.push(`${shareTaskTitle(task, catalog)}${progress}${sharedTask(task) ? ` — ${phrase.shared}` : ""}`);
    });
  }
  if (ongoing.length) {
    lines.push("", phrase.ongoing);
    ongoing.forEach((task) => {
      lines.push(`${shareTaskTitle(task, catalog)} — ${phrase.stays}${sharedTask(task) ? ` — ${phrase.shared}` : ""}`);
    });
  }
  return lines.join("\n").trim();
}
