/** Recurrence preview. Weekdays use Sunday = 0, the same index the schedule stores. */

const WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export function addIsoDays(iso, days) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year || !month || !day) return "";
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return date.toISOString().slice(0, 10);
}

export function scheduleDow(iso) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year) return null;
  return new Date(Date.UTC(year, month - 1, day)).getUTCDay();
}

export function weekDate(monday, dayOfWeek) {
  const offset = Number(dayOfWeek) === 0 ? 6 : Number(dayOfWeek) - 1;
  return addIsoDays(monday, offset);
}

export function generationWeekStarts(today, anchor) {
  const seeds = [today, addIsoDays(today, -7), addIsoDays(today, 7)];
  if (anchor) seeds.push(anchor);
  const weeks = [];
  seeds.forEach((seed) => {
    if (!seed) return;
    const sunday = addIsoDays(seed, -scheduleDow(seed));
    if (!weeks.includes(sunday)) weeks.push(sunday);
    if (scheduleDow(seed) === 1) {
      const ending = addIsoDays(seed, 6);
      if (!weeks.includes(ending)) weeks.push(ending);
    }
  });
  return weeks;
}

export function datesForRule({ weekdays = [], start = "", end = "", today = "", anchor = "" } = {}) {
  const days = [...new Set(weekdays.map(Number))].filter((day) => day >= 0 && day <= 6);
  if (!start || !days.length || !today) return [];
  const found = [];
  generationWeekStarts(today, anchor || start).forEach((week) => {
    days.forEach((dow) => {
      const day = addIsoDays(week, dow);
      if (day < start) return;
      if (end && day > end) return;
      if (!found.includes(day)) found.push(day);
    });
  });
  found.sort();
  return found;
}

export function formatLongDate(iso) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year) return "";
  return new Intl.DateTimeFormat("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, day)));
}

export function formatWeekdayDate(iso) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year) return "";
  return new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, day)));
}

function weekdayList(weekdays) {
  const names = [...new Set(weekdays.map(Number))].filter((day) => day >= 0 && day <= 6).sort((a, b) => {
    const order = [1, 2, 3, 4, 5, 6, 0];
    return order.indexOf(a) - order.indexOf(b);
  }).map((day) => WEEKDAY_NAMES[day]);
  if (names.length <= 1) return names[0] || "";
  if (names.length === 2) return `${names[0]} and ${names[1]}`;
  return `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]}`;
}

export function describeRecurrence({
  frequency = "once",
  weekdays = [],
  start = "",
  end = "",
  dates = [],
  timesPerWeek = 1,
} = {}) {
  if (frequency === "once") {
    const labels = dates.map(formatWeekdayDate).filter(Boolean);
    if (!labels.length) return "Choose the assignment date.";
    if (labels.length === 1) return `One time on ${labels[0]}.`;
    return `One time on ${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}.`;
  }
  if (!start) return "Choose the date this repetition starts.";
  const range = end
    ? `from ${formatLongDate(start)} through ${formatLongDate(end)}`
    : `from ${formatLongDate(start)}, with no end date`;
  if (frequency === "times_per_week") {
    const count = Math.max(1, Math.round(Number(timesPerWeek) || 1));
    return `${count} ${count === 1 ? "time" : "times"} per week ${range}. Any day counts. The task stays open until that many completions are recorded, then the count starts again the next week.`;
  }
  if (frequency === "ongoing") {
    return `Ongoing ${range}. It stays assigned after each completion, and every completion is kept.`;
  }
  if (frequency === "daily" || weekdays.length === 7) return `Every day ${range}.`;
  const days = weekdayList(weekdays);
  if (!days) return "Choose at least one weekday.";
  return `Every ${days} ${range}.`;
}

const OPEN_WEEK = new Set(["times_per_week", "ongoing"]);

export function restartRepeatSettings(stopped, selectedDate, today) {
  const frequency = stopped.cadence === "weekdays" ? "weekly" : stopped.cadence;
  return {
    frequency,
    start: selectedDate > today ? selectedDate : today,
    days: (stopped.weekdays || []).map(String),
    timesPerWeek: String(stopped.weekly_frequency || 1),
  };
}

export function recurrencePreview({
  frequency = "once",
  weekdays = [],
  start = "",
  end = "",
  today = "",
  anchor = "",
  dates = [],
  timesPerWeek = 1,
} = {}) {
  const created = frequency === "once"
    ? [...dates].filter(Boolean).sort()
    : OPEN_WEEK.has(frequency)
      ? []
      : datesForRule({ weekdays, start, end, today, anchor });
  const sentence = describeRecurrence({ frequency, weekdays, start, end, dates: created, timesPerWeek });
  const openWeekDetail = "This task has no fixed day. A preferred time or expected duration can still be saved on the rule, but those minutes are not deducted from any day. Actual duration is the total of each recorded completion. Coverage is not reduced until a completion is recorded. Completed and verified history stays in place.";
  const detail = frequency === "once"
    ? (created.length ? `${created.length} draft ${created.length === 1 ? "assignment stays" : "assignments stay"} on this week until you save it.` : "")
    : OPEN_WEEK.has(frequency)
      ? openWeekDetail
      : (created.length
        ? `${created.length} ${created.length === 1 ? "assignment is" : "assignments are"} written now, for the current, previous, next, and opened weeks. ${end ? "Nothing is created after the end date." : "No end date means the rule continues until you stop it; a later week is written when you open it."} Completed work is not replaced.`
        : `No date in the weeks written now matches this rule. ${end ? "The rule still ends on the date you chose." : "No end date means it continues until you stop it."} Opening a later week writes the matching dates.`);
  return { sentence, detail, dates: created };
}

export function recurrencePayload({
  taskCode,
  weekStart,
  weekdays,
  start,
  end,
  people,
  sharing,
  placement,
  minutes,
  startTime,
  endTime,
  frequency = "weekly",
  timesPerWeek = 1,
  stopped = null,
}) {
  const openWeek = frequency === "times_per_week" || frequency === "ongoing";
  const cadence = frequency === "daily"
    ? "daily"
    : frequency === "times_per_week"
      ? "times_per_week"
      : frequency === "ongoing"
        ? "ongoing"
        : "weekdays";
  const count = Math.max(1, Math.round(Number(timesPerWeek) || 1));
  return {
    task_code: taskCode,
    week_start: weekStart,
    ...(stopped ? { action: "restart", restart_generation: stopped.generation } : {}),
    recurrence: {
      mode: "recurring",
      cadence,
      weekdays: openWeek ? [] : weekdays.map(Number),
      weekly_frequency: frequency === "times_per_week" ? count : frequency === "ongoing" ? 0 : weekdays.length,
      effective_start: start || null,
      effective_end: end || null,
      assignee_user_ids: people.map(Number),
      execution_mode: sharing === "shared" && people.length > 1 ? "shared" : "individual",
      allocated_minutes: placement === "duration" ? Number(minutes) : null,
      time_window: placement === "timed" ? { start: startTime, end: endTime } : null,
      active: true,
      paused: false,
    },
  };
}
