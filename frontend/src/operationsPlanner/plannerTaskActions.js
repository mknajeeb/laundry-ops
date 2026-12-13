import { copyTaskAssignments, moveTaskTo } from "./plannerGeometry";
import { plannerRecurrenceKey, plannerTaskKind } from "./plannerTaskSections";
import { hiddenTask, lockedTask, sharedTask } from "./plannerTaskStatus";

export function protectionReason(task) {
  if (lockedTask(task)) return "Started, completed, or verified work stays on this assignment.";
  return "";
}

/** Assigned work, including overdue work that has not started, can still be scheduled. */
export function taskActionMenu(task) {
  if (!task?.history_only && plannerTaskKind(task) !== "daily") {
    return {
      locked: false,
      items: [
        { id: "edit", label: "Edit repeating task", enabled: true },
        { id: "stop", label: "Stop repeating for this employee", enabled: true },
        { id: "delete", label: "Remove from this employee", enabled: true },
      ],
      note: "Completed work stays in history.",
    };
  }
  const reason = protectionReason(task);
  const shared = sharedTask(task);
  if (reason) {
    return {
      locked: true,
      items: [{ id: "view", label: "View details", enabled: true, reason: "" }],
      note: reason,
    };
  }
  const copyReason = shared
    ? "A shared activity is not copied as a separate task."
    : "";
  return {
    locked: false,
    items: [
      { id: "edit", label: "Edit", enabled: true, reason: "" },
      { id: "move", label: "Move", enabled: true, reason: "" },
      { id: "copy", label: "Copy", enabled: !shared, reason: copyReason },
      { id: "delete", label: "Delete", enabled: true, reason: "" },
    ],
    note: shared ? "Shared activities move and delete together. Use Edit to change who is on the group." : "",
  };
}

export function groupMembers(tasks, source) {
  if (!source?.assignment_group_id) return source ? [source] : [];
  const recurrenceKey = plannerRecurrenceKey(source);
  return (tasks || []).filter((item) => (
    !hiddenTask(item)
    && !item.history_only
    && item.assignment_group_id === source.assignment_group_id
    && Number(item.day_of_week) === Number(source.day_of_week)
    && (!item.display_week || !source.display_week || item.display_week === source.display_week)
    && (!recurrenceKey || plannerRecurrenceKey(item) === recurrenceKey)
  ));
}

function memberIds(members) {
  return new Set(members.map((item) => item.id));
}

export function moveSharedGroupToDay(tasks, source, day) {
  const list = tasks || [];
  const members = groupMembers(list, source);
  if (!members.length) return { tasks: list, note: "That shared activity is no longer on this day." };
  if (members.some((item) => protectionReason(item))) {
    return { tasks: list, note: "This shared activity has started, completed, or verified work, so the group stays on this day." };
  }
  if (Number(day) === Number(source.day_of_week)) return { tasks: list, note: "" };
  const ids = memberIds(members);
  return {
    tasks: list.map((item) => (
      ids.has(item.id)
        ? { ...item, day_of_week: Number(day), changed: !item.draft }
        : item
    )),
    note: "",
  };
}

export function setSharedParticipants(tasks, source, userIds) {
  const list = tasks || [];
  const members = groupMembers(list, source);
  if (!members.length) return { tasks: list, note: "That shared activity is no longer on this day." };
  const wanted = [...new Set((userIds || []).map(Number).filter((id) => Number.isFinite(id)))];
  if (wanted.length < 2) {
    return { tasks: list, note: "A shared activity needs at least two people. The group was not changed." };
  }
  const lockedLeftOut = members.filter((item) => protectionReason(item) && !wanted.includes(Number(item.user_id)));
  if (lockedLeftOut.length) {
    return { tasks: list, note: "Someone who already started or finished stays on this shared activity." };
  }
  const ids = memberIds(members);
  let next = list.map((item) => {
    if (!ids.has(item.id)) return item;
    if (wanted.includes(Number(item.user_id))) return item;
    return { ...item, remove: true };
  }).filter((item) => !(item.draft && item.remove));
  const present = new Set(groupMembers(next, { ...source, day_of_week: source.day_of_week }).map((item) => Number(item.user_id)));
  const template = members[0];
  const stamp = Date.now();
  wanted.forEach((userId) => {
    if (present.has(userId)) return;
    next.push({
      ...template,
      id: `draft-task-${stamp}-${userId}-${source.day_of_week}`,
      draft: true,
      changed: false,
      remove: false,
      user_id: userId,
      status: "assigned",
      activity_status: "",
      activity_status_label: "",
      activity_started_at: null,
      activity_ended_at: null,
      activity_duration_seconds: null,
      assignment_group_id: source.assignment_group_id,
      execution_mode: "shared",
    });
  });
  return { tasks: next, note: "" };
}

export function dropTaskAssignment(tasks, source, userId, day) {
  const list = tasks || [];
  if (!source) return { tasks: list, note: "" };
  if (sharedTask(source)) {
    if (Number(userId) !== Number(source.user_id)) {
      return {
        tasks: list,
        note: "A shared activity moves as a group. Drop it on the same employee to change the day, or use Actions to change participants.",
      };
    }
    return moveSharedGroupToDay(list, source, day);
  }
  return moveTaskTo(list, source, userId, day);
}

export function deleteAssignment(tasks, source) {
  const list = tasks || [];
  if (sharedTask(source)) {
    const members = groupMembers(list, source);
    if (members.some((item) => protectionReason(item))) {
      return { tasks: list, note: "This shared activity has started, completed, or verified work, so it was not deleted." };
    }
    const ids = memberIds(members);
    return {
      tasks: list.map((item) => (ids.has(item.id) ? { ...item, remove: true } : item)).filter((item) => !(item.draft && item.remove)),
      note: "",
    };
  }
  const reason = protectionReason(source);
  if (reason) return { tasks: list, note: reason };
  return {
    tasks: list.map((item) => (item === source || item.id === source.id ? { ...item, remove: true } : item)).filter((item) => !(item.draft && item.remove)),
    note: "",
  };
}

export function copyIndividual(tasks, source, userIds, days) {
  const result = copyTaskAssignments(tasks, source, userIds, days);
  if (result.refused || result.tasks === tasks) return result;
  const original = new Set((tasks || []).map((item) => item.id));
  return {
    refused: "",
    tasks: result.tasks.map((item) => {
      if (original.has(item.id)) return item;
      return {
        ...item,
        category_code: source.category_code || null,
        remarks: source.remarks || null,
        estimated_minutes: item.timing_mode === "anytime" ? (source.estimated_minutes || null) : null,
        end_time: item.timing_mode === "specific_time" ? (item.end_time || source.end_time || null) : null,
      };
    }),
  };
}

export function buildAssignmentDrafts({
  people = [],
  days = [],
  role = "",
  category = "",
  placement = "anytime",
  start = "",
  end = "",
  minutes = "",
  sharing = "individual",
} = {}) {
  if (!role) return { error: "Choose a task." };
  if (!people.length) return { error: "Choose at least one employee." };
  if (sharing === "shared" && people.length < 2) return { error: "A shared task needs at least two employees." };
  if (!days.length) return { error: "Choose at least one day." };
  let timing = "anytime";
  let estimated = null;
  let startTime = null;
  let endTime = null;
  if (placement === "timed") {
    if (!start || !end) return { error: "A timed task needs a start and an end." };
    timing = "specific_time";
    startTime = start;
    endTime = end;
  } else if (placement === "duration") {
    const value = Number(minutes);
    if (!Number.isInteger(value) || value < 1 || value > 720) {
      return { error: "Allocated minutes must be a whole number from 1 to 720." };
    }
    estimated = value;
  }
  const stamp = Date.now();
  const sharedDays = new Map();
  if (sharing === "shared") days.forEach((value) => sharedDays.set(String(value), crypto.randomUUID()));
  const tasks = [];
  people.forEach((userId) => {
    days.forEach((value) => {
      const groupId = sharedDays.get(String(value)) || null;
      tasks.push({
        id: `draft-task-${stamp}-${userId}-${value}`,
        draft: true,
        user_id: Number(userId),
        day_of_week: Number(value),
        role,
        category_code: category || null,
        timing_mode: timing,
        start_time: startTime,
        end_time: endTime,
        estimated_minutes: estimated,
        execution_mode: groupId ? "shared" : "individual",
        assignment_group_id: groupId,
        status: "assigned",
      });
    });
  });
  return { tasks };
}
