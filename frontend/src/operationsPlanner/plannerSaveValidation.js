import { asList, changedDraftShifts, storedRoleSegments } from "./plannerGeometry";
import { clockMinutes, DAY_NAMES, spanMinutes } from "./plannerModel";
import { scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";

const DAY = 24 * 60;

function missingTimes(label, start, end, flexible) {
  const issues = [];
  if (clockMinutes(start) == null) issues.push(`Enter ${label} start time.`);
  if (!flexible && clockMinutes(end) == null) {
    issues.push(`Enter ${label} end time${label === "the break" ? "" : " or select No fixed end time"}.`);
  } else if (!flexible && clockMinutes(start) != null && spanMinutes(start, end) == null) {
    issues.push(`Use different start and end times for ${label}.`);
  }
  return issues;
}

function shiftIssues(entry) {
  const issues = missingTimes("the shift", entry.start_time, entry.end_time, entry.flexible_end);
  const roles = storedRoleSegments(entry);
  if (!String(entry.role || "").trim() && !roles.length) issues.push("Choose an initial role.");

  const origin = clockMinutes(entry.start_time);
  const offset = (start) => (clockMinutes(start) - origin + DAY) % DAY;
  const limit = entry.flexible_end ? DAY : spanMinutes(entry.start_time, entry.end_time);
  const windows = [];
  roles.forEach((role) => {
    const label = `the ${scheduleRoleLabel(role.role)} role`;
    const open = role.flexible_end === true || (role.flexible_end == null && entry.flexible_end && !role.end_time);
    const missing = missingTimes(label, role.start_time, role.end_time, open);
    issues.push(...missing);
    if (!missing.length && origin != null && limit != null) {
      const start = offset(role.start_time);
      windows.push({ start, stop: open ? null : start + spanMinutes(role.start_time, role.end_time), open, label });
    }
  });
  windows.sort((a, b) => a.start - b.start);
  let latestEnd = 0;
  windows.forEach((role, i) => {
    const end = role.stop ?? windows[i + 1]?.start ?? limit;
    if (role.start >= limit || end > limit) issues.push(`Keep ${role.label} within the shift.`);
    if (role.start === end || role.start < latestEnd) issues.push(`Adjust ${role.label} so the role times don’t overlap.`);
    latestEnd = Math.max(latestEnd, end);
  });

  asList(entry.break_slots).forEach((slot, index) => {
    const label = `break ${index + 1}`;
    if (!slot.start_time && !slot.end_time && Number(slot.minutes) > 0) return;
    const duration = spanMinutes(slot.start_time, slot.end_time);
    if (!duration) issues.push(`Enter distinct start and end times for ${label}, or use an untimed break.`);
    else if (origin != null && limit != null && offset(slot.start_time) + duration > limit) {
      issues.push(`Keep ${label} within the shift.`);
    }
  });
  return issues;
}

export function draftSaveIssues(before, after, taskEdits, employees) {
  const describe = (item) => {
    const employee = employees.find(({ user_id }) => Number(user_id) === Number(item.user_id));
    return `${employee?.display_name || `Employee ${item.user_id}`} · ${DAY_NAMES[item.day_of_week]}`;
  };
  const shifts = changedDraftShifts(before, after).flatMap((entry) => {
    const issues = shiftIssues(entry);
    return issues.length ? [`${describe(entry)}: ${issues.join(" ")}`] : [];
  });
  const tasks = taskEdits.filter((task) => !task.remove && task.timing_mode === "specific_time"
    && (clockMinutes(task.start_time) == null || clockMinutes(task.end_time) == null))
    .map((task) => `${describe(task)}: Enter a start and end for the ${task.name || scheduleRoleLabel(task.role)} task.`);
  return [...shifts, ...tasks];
}
