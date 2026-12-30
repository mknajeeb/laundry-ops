import { wallEpochMs } from "./timeRecordGaps";

function durationSeconds(startMs, endMs) {
  if (startMs == null || endMs == null || endMs <= startMs) return null;
  return Math.round((endMs - startMs) / 1000);
}

function intervalsOverlap(aStart, aEnd, bStart, bEnd) {
  if (aStart == null || bStart == null) return false;
  const aClose = aEnd == null ? Number.POSITIVE_INFINITY : aEnd;
  const bClose = bEnd == null ? Number.POSITIVE_INFINITY : bEnd;
  return aStart < bClose && bStart < aClose;
}

export function buildShiftTimeline(record) {
  const clockIn = wallEpochMs(record?.clock_in_at);
  const clockOut = wallEpochMs(record?.clock_out_at);
  const activities = [];
  for (const segment of record?.role_segments || []) {
    activities.push({
      kind: "session",
      key: `session-${segment.id}`,
      startMs: wallEpochMs(segment.started_at),
      endMs: wallEpochMs(segment.ended_at),
      startRaw: segment.started_at,
      endRaw: segment.ended_at,
      open: !segment.ended_at,
      label: segment.display_label || segment.role_name_snapshot || segment.role_name || "Role session",
      folding: String(segment.role_code || "").toUpperCase() === "FOLDER" || /fold/i.test(segment.display_label || segment.role_name_snapshot || segment.role_name || ""),
      miscellaneous: String(segment.role_code || "").toUpperCase() === "MISC",
      source: segment,
    });
  }
  const undatedTasks = [];
  for (const task of record?.tasks || []) {
    const timed = Boolean(task?.started_at && task?.ended_at && String(task.started_at) !== String(task.ended_at));
    if (!timed) {
      undatedTasks.push({
        kind: "task",
        key: `task-${task.assignment_key || task.task}`,
        startMs: null,
        endMs: null,
        startRaw: null,
        endRaw: null,
        open: false,
        label: task.task || "Task",
        durationKnown: false,
        source: task,
      });
      continue;
    }
    activities.push({
      kind: "task",
      key: `task-${task.assignment_key || task.task}`,
      startMs: wallEpochMs(task.started_at),
      endMs: wallEpochMs(task.ended_at),
      startRaw: task.started_at,
      endRaw: task.ended_at,
      open: false,
      label: task.task || "Task",
      durationKnown: true,
      overlapsSession: (record?.role_segments || []).some((segment) =>
        intervalsOverlap(
          wallEpochMs(task.started_at),
          wallEpochMs(task.ended_at),
          wallEpochMs(segment.started_at),
          wallEpochMs(segment.ended_at),
        ),
      ),
      source: task,
    });
  }
  for (const breakRow of record?.breaks || []) {
    const open = String(breakRow?.status || "") === "open";
    activities.push({
      kind: "break",
      key: `break-${breakRow.id}`,
      startMs: wallEpochMs(breakRow.break_start_at),
      endMs: wallEpochMs(breakRow.break_end_at),
      startRaw: breakRow.break_start_at,
      endRaw: breakRow.break_end_at,
      open,
      label: "Break",
      deducted: Boolean(breakRow.deducted) && !open,
      source: breakRow,
    });
  }
  activities.sort((a, b) => (a.startMs ?? 0) - (b.startMs ?? 0) || a.kind.localeCompare(b.kind));

  const events = [];
  let cursor = clockIn;
  let cursorRaw = record?.clock_in_at || null;
  for (const activity of activities) {
    if (cursor != null && activity.startMs != null && activity.startMs - cursor >= 60_000) {
      events.push({
        kind: "gap",
        key: `gap-${cursor}`,
        startMs: cursor,
        endMs: activity.startMs,
        startRaw: cursorRaw,
        endRaw: activity.startRaw,
        open: false,
        label: "Unallocated",
        durationSeconds: durationSeconds(cursor, activity.startMs),
      });
    }
    events.push({
      ...activity,
      durationSeconds: durationSeconds(activity.startMs, activity.endMs),
    });
    const closedAt = activity.endMs;
    if (closedAt != null && (cursor == null || closedAt > cursor)) {
      cursor = closedAt;
      cursorRaw = activity.endRaw;
    }
  }
  if (cursor != null && clockOut != null && clockOut - cursor >= 60_000) {
    events.push({
      kind: "gap",
      key: `gap-${cursor}-end`,
      startMs: cursor,
      endMs: clockOut,
      startRaw: cursorRaw,
      endRaw: record?.clock_out_at || null,
      open: false,
      label: "Unallocated",
      durationSeconds: durationSeconds(cursor, clockOut),
    });
  }

  const overlaps = [];
  for (let i = 0; i < activities.length; i += 1) {
    for (let j = i + 1; j < activities.length; j += 1) {
      if (activities[i].kind === "task" || activities[j].kind === "task") continue;
      if (intervalsOverlap(activities[i].startMs, activities[i].endMs, activities[j].startMs, activities[j].endMs)) {
        overlaps.push([activities[i].key, activities[j].key]);
      }
    }
  }
  const overlapKeys = new Set(overlaps.flat());
  for (const event of events) {
    event.overlap = overlapKeys.has(event.key);
  }
  events.push(...undatedTasks);
  return {
    events,
    flags: {
      openSession: activities.some((item) => item.kind === "session" && item.open),
      openBreak: activities.some((item) => item.kind === "break" && item.open),
      unallocated: events.some((item) => item.kind === "gap"),
      overlap: overlaps.length > 0,
      overlapCount: overlaps.length,
    },
  };
}
