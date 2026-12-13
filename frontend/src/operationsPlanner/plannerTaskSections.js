import { addIsoDays, weekDate } from "./plannerRecurrence";
import { hiddenTask, historyTask, taskInPlannerDateScope, taskStatusCode } from "./plannerTaskStatus";

export const PLANNER_TASK_SECTIONS = [
  ["daily", "Daily tasks"],
  ["times_per_week", "Weekly tasks"],
  ["ongoing", "Ongoing tasks"],
];

export function plannerTaskKind(task) {
  const cadence = task?.cadence || task?.recurrence?.cadence;
  return cadence === "times_per_week" || cadence === "ongoing" ? cadence : "daily";
}

export function plannerRecurrenceKey(task) {
  if (task?.recurrence_key) return String(task.recurrence_key);
  const remarks = String(task?.remarks || "");
  return remarks.startsWith("recurring:") ? remarks.slice("recurring:".length) : "";
}

export function plannerTaskRowKey(task) {
  return String(task?.id ?? `${plannerRecurrenceKey(task)}:${task?.user_id ?? ""}`);
}

function completionsOf(task) {
  const rows = task.completion_history || task.activity_history;
  return Array.isArray(rows) ? rows : [];
}

export function plannerWeeklyProgress(task, scope) {
  const { completed, required } = task?.weekly_progress || {};
  const target = Number(required ?? task?.weekly_frequency ?? task?.recurrence?.weekly_frequency);
  const count = completed != null && Number.isInteger(Number(completed)) && Number(completed) >= 0 ? Number(completed) : null;
  const cutoff = scope?.mode === "day" && !scope.allDates ? weekDate(scope.weekStart, scope.day) : "";
  const records = completionsOf(task).map((record) => record.activity || record)
    .filter((record) => taskStatusCode(record) !== "rejected");
  const dated = records.map(activityDate).filter(Boolean);
  return {
    completed: cutoff && dated.length && dated.length === count ? dated.filter((date) => date <= cutoff).length : count,
    required: Number.isInteger(target) && target > 0 ? target : null,
  };
}

function activityDate(activity) {
  return String(activity?.business_date || activity?.ended_at || activity?.completed_at || activity?.started_at || "").slice(0, 10);
}

function mondayContaining(iso) {
  const date = new Date(`${iso}T00:00:00Z`);
  return Number.isNaN(date.valueOf()) ? "" : addIsoDays(iso, -((date.getUTCDay() + 6) % 7));
}

function completionRow(task, activity) {
  const opened = activity?.activity || activity;
  const date = activityDate(opened) || activity?.calendar_date || task.calendar_date;
  const activityId = opened?.id ?? activity?.activity_id;
  return {
    ...task,
    id: `completion:${task.responsibility_id ?? task.id}:${activityId ?? `${date}:${opened?.ended_at || opened?.started_at || ""}`}`,
    responsibility_id: task.responsibility_id ?? task.id,
    history_only: true,
    calendar_date: date,
    display_week: mondayContaining(date) || task.display_week,
    day_of_week: date ? new Date(`${date}T00:00:00Z`).getUTCDay() : task.day_of_week,
    activity_status: opened?.status || activity?.status || "completed",
    activity_started_at: opened?.started_at || null,
    activity_ended_at: opened?.ended_at || opened?.completed_at || null,
    activity_duration_seconds: opened?.duration_seconds ?? null,
  };
}

/** The opened week's editable rows win. Activity records are separate identities. */
export function plannerTaskLibrary(tasks, reviewTasks, weekStart) {
  const reviewById = new Map((reviewTasks || [])
    .filter((task) => !task.history_only && task.id != null)
    .map((task) => [String(task.id), task]));
  const currentIds = new Set((tasks || []).filter((task) => task.id != null).map((task) => String(task.id)));
  const assignments = [
    ...(tasks || []).filter((task) => !task.history_only).map((task) => {
      const saved = reviewById.get(String(task.id));
      const row = { ...saved, ...task };
      return task.changed && saved && Number(task.day_of_week) !== Number(saved.day_of_week)
        ? { ...row, calendar_date: weekDate(weekStart, task.day_of_week) }
        : row;
    }),
    ...(reviewTasks || []).filter((task) => !task.history_only && task.display_week !== weekStart && !currentIds.has(String(task.id))),
  ];
  const recent = [...assignments, ...(tasks || []).filter((task) => task.history_only), ...(reviewTasks || []).filter((task) => task.history_only)];
  const seen = new Set();
  return recent.flatMap((original) => {
    const task = { ...original, recurring: Boolean(original.recurring || plannerRecurrenceKey(original)) };
    const history = completionsOf(task).map((activity) => completionRow(task, activity));
    if (task.history_only) history.push(completionRow(task, task.activity || {
      id: task.activity_id ?? task.id,
      status: taskStatusCode(task),
      business_date: task.calendar_date,
      started_at: task.activity_started_at,
      ended_at: task.activity_ended_at,
      duration_seconds: task.activity_duration_seconds,
    }));
    // Older responses only describe one completion on the standing assignment.
    // Keep that record separate without treating it as the standing task's status.
    if (plannerTaskKind(task) !== "daily" && historyTask(task) && !Array.isArray(task.completion_history) && !history.length && !task.history_only
      && (task.activity_id || task.activity_started_at || task.activity_ended_at)) {
      history.push(completionRow(task, {
        id: task.activity_id ?? "latest",
        status: taskStatusCode(task),
        started_at: task.activity_started_at,
        ended_at: task.activity_ended_at,
        duration_seconds: task.activity_duration_seconds,
      }));
    }
    const historyContainer = task.open_week_history_only && taskStatusCode(task) !== "in_progress";
    return [...(task.history_only || historyContainer ? [] : [task]), ...history.filter((record) => {
      if (seen.has(record.id)) return false;
      seen.add(record.id);
      return true;
    })];
  });
}

export function plannerTaskDate(task, weekStart) {
  return task?.calendar_date || weekDate(task?.display_week || weekStart, task?.day_of_week);
}

function standingInScope(task, { weekStart, mode, day } = {}) {
  if (taskStatusCode(task) === "in_progress") return true;
  const recurrence = task.recurrence || {};
  const start = task.effective_start ?? recurrence.effective_start;
  const end = task.effective_end ?? recurrence.effective_end;
  if (task.recurrence_active === false || recurrence.active === false || recurrence.paused === true) return false;
  const from = mode === "day" ? weekDate(weekStart, day) : weekStart;
  const through = mode === "day" ? from : addIsoDays(weekStart, 6);
  return !(start && through && through < start) && !(end && from && from > end);
}

export function plannerTaskInScope(task, scope) {
  if (hiddenTask(task)) return false;
  const standing = !task.history_only && plannerTaskKind(task) !== "daily";
  if (!standing) return taskInPlannerDateScope(task, scope);
  if (!scope.allDates && !standingInScope(task, scope)) return false;
  return taskInPlannerDateScope(task, { ...scope, mode: "week" });
}

export function plannerTaskIsHistory(task) {
  return Boolean(task.history_only) || (plannerTaskKind(task) === "daily" && historyTask(task));
}

export function plannerTaskIsActive(task, scope) {
  if (hiddenTask(task) || task.history_only || task.draft || task.unassigned_occurrence || task.actionable === false || task.excused) return false;
  const status = taskStatusCode(task);
  if (["excused", "skipped"].includes(status)) return false;
  const kind = plannerTaskKind(task);
  if (kind === "daily") {
    return ["assigned", "pending", "not_started", "overdue", "in_progress", "partial", "rejected"].includes(status);
  }
  if (!standingInScope(task, scope)) return false;
  if (status === "in_progress") return true;
  if (kind === "ongoing") return true;
  const { completed, required } = plannerWeeklyProgress(task, scope);
  return completed == null || required == null || completed < required;
}

export function plannerTaskDisplay(task, scope) {
  if (!task || task.history_only || plannerTaskKind(task) === "daily") return task;
  const status = taskStatusCode(task);
  const progress = plannerWeeklyProgress(task, scope);
  const { completed, required } = progress;
  const quotaMet = completed != null && required != null && completed >= required;
  const inactive = task.recurrence_active === false || task.recurrence?.active === false || task.recurrence?.paused === true;
  return {
    ...task,
    weekly_progress: progress,
    activity_status: ["in_progress", "excused", "skipped"].includes(status)
      ? status
      : inactive ? "inactive" : plannerTaskKind(task) === "times_per_week" && quotaMet ? "completed" : "assigned",
  };
}

/** On the live week, compare the Active view and count to the mobile business day. */
export function plannerActiveScope(scope, today) {
  if (scope.mode !== "week" || scope.allDates || mondayContaining(today) !== scope.weekStart) return scope;
  return { ...scope, mode: "day", day: new Date(`${today}T00:00:00Z`).getUTCDay() };
}

export function plannerStandingAction(task, weekStart, action, changes = {}) {
  return {
    occurrence: true,
    action,
    task_code: task.role,
    recurrence_key: plannerRecurrenceKey(task),
    calendar_date: plannerTaskDate(task, weekStart) || weekStart,
    week_start: weekStart,
    user_ids: [Number(task.user_id)],
    ...changes,
  };
}

/** Rebase a task-only server mutation without overwriting local shift or task edits. */
export function refreshPlannerTaskDraft(bundle, saved, removedIds) {
  if (!bundle) return bundle;
  const savedById = new Map((saved || []).map((task) => [String(task.id), task]));
  const next = (bundle.tasks || []).flatMap((task) => {
    const id = String(task.id);
    if (removedIds.has(id)) return [];
    if (task.draft) return [task];
    const server = savedById.get(id);
    savedById.delete(id);
    if (task.remove) return [{ ...(server || task), remove: true }];
    if (task.changed) {
      const edits = Object.fromEntries(
        ["user_id", "day_of_week", "timing_mode", "start_time", "end_time", "estimated_minutes", "remarks", "assignment_group_id", "execution_mode"]
          .filter((key) => Object.hasOwn(task, key)).map((key) => [key, task[key]]),
      );
      return [{ ...(server || task), ...edits, changed: true }];
    }
    return server ? [server] : [];
  });
  return { ...bundle, tasks: [...next, ...savedById.values()] };
}
