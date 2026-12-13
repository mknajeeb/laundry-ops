import { useState } from "react";
import BreakBoard from "./BreakBoard";
import TaskBoard from "./TaskBoard";
import { plannerTaskCadenceFixture } from "./fixtures/plannerTaskCadence";
import "./plannerSurface.css";

const EMPLOYEES = [
  { user_id: 11, display_name: "Ana Ruiz" },
  { user_id: 12, display_name: "Ben Cole" },
  { user_id: 13, display_name: "Cara Diaz" },
  { user_id: 14, display_name: "Devon Lee" },
];

const ENTRIES = [
  { user_id: 11, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_slots: [{ start_time: "10:00", end_time: "10:15", timed: true }, { start_time: "12:00", end_time: "12:30", timed: true }, { start_time: "12:10", end_time: "12:25", timed: true }] },
  { user_id: 12, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_slots: [{ start_time: "12:15", end_time: "12:45", timed: true }] },
  { user_id: 13, day_of_week: 1, start_time: "09:00", end_time: "17:00", break_slots: [{ start_time: "12:00", end_time: "13:00", timed: true }] },
  { user_id: 14, day_of_week: 1, start_time: "07:00", end_time: "15:00", break_slots: [{ start_time: "11:30", end_time: "11:45", timed: true }] },
  { user_id: 11, day_of_week: 2, start_time: "08:00", end_time: "16:00", break_slots: [{ start_time: "13:00", end_time: "13:20", timed: true }] },
  { user_id: 12, day_of_week: 2, start_time: "10:00", end_time: "18:00", break_slots: [{ start_time: "14:00", end_time: "14:30", timed: true }] },
  { user_id: 13, day_of_week: 3, start_time: "08:00", end_time: "16:00", break_minutes: 30, break_slots: null },
];

function task(partial) {
  return {
    timing_mode: "specific_time",
    start_time: "09:00",
    end_time: "09:30",
    day_of_week: 1,
    role: "fold",
    display_week: "2026-12-07",
    ...partial,
  };
}

const STARTER = [
  task({ id: 1, user_id: 11, task_name: "Fold rush", status: "assigned" }),
  task({ id: 2, user_id: 12, task_name: "Shared floor check", status: "assigned", assignment_group_id: "g-floor", execution_mode: "shared", start_time: "11:00", end_time: "11:20" }),
  task({ id: 3, user_id: 13, task_name: "Shared floor check", status: "assigned", assignment_group_id: "g-floor", execution_mode: "shared", start_time: "11:00", end_time: "11:20" }),
  task({ id: 4, user_id: 14, task_name: "Overdue bag pull", status: "assigned", calendar_date: "2026-12-01", day_of_week: 1 }),
  task({ id: 5, user_id: 11, task_name: "Wash cycle", status: "in_progress", start_time: "10:00", end_time: "10:40" }),
  task({ id: 6, user_id: 12, task_name: "Completed shared close", status: "completed", assignment_group_id: "g-close", execution_mode: "shared", day_of_week: 2 }),
  task({ id: 7, user_id: 13, task_name: "Completed shared close", status: "completed", assignment_group_id: "g-close", execution_mode: "shared", day_of_week: 2 }),
  task({ id: 8, user_id: 14, task_name: "Pending count", status: "pending_verification", day_of_week: 3, timing_mode: "anytime", start_time: "", end_time: "" }),
  task({ id: 9, user_id: 11, task_name: "Verified opening", status: "verified", day_of_week: 4, timing_mode: "duration", estimated_minutes: 20, start_time: "", end_time: "" }),
];

export default function PlannerUxHarness() {
  const company = new URLSearchParams(window.location.search).get("tasks");
  const fixture = ["Rinse", "VeeWash"].includes(company) ? plannerTaskCadenceFixture(company) : null;
  const [tasks, setTasks] = useState(fixture?.tasks || STARTER);
  const [entries, setEntries] = useState(ENTRIES);
  const [log, setLog] = useState([]);
  const [surface, setSurface] = useState("tasks");
  const [breakMode, setBreakMode] = useState("week");
  const [breakDay, setBreakDay] = useState(1);
  const [taskMode, setTaskMode] = useState("week");
  const [taskDay, setTaskDay] = useState(1);

  function record(label) {
    setLog((rows) => [`${label} · ${tasks.length} assignments`, ...rows].slice(0, 6));
  }

  async function saveTaskFixture(body) {
    if (!body.occurrence) return { ok: false, error: "This fixture only edits its existing rules." };
    const matches = (task) => task.role === body.task_code && body.user_ids?.includes(task.user_id);
    if (body.preview) {
      const selected = tasks.filter(matches);
      return { ok: true, remove_count: 0, protected_count: selected.reduce((total, task) => total + (task.completion_history?.length || 0), 0), rule_active_after: false };
    }
    if (body.action === "future") {
      setTasks((rows) => rows.map((row) => row.role === body.task_code ? {
        ...row,
        recurrence: { ...row.recurrence, ...body.recurrence },
        weekly_progress: { ...row.weekly_progress, required: body.recurrence.weekly_frequency ?? row.weekly_progress?.required },
      } : row));
    } else if (body.action === "update_future") {
      setTasks((rows) => rows.map((row) => matches(row) ? {
        ...row,
        allocated_minutes: body.placement === "duration" ? Number(body.minutes) : null,
        time_window: body.placement === "timed" ? { start: body.start, end: body.end } : null,
      } : row));
    } else if (body.action.startsWith("remove_")) {
      setTasks((rows) => rows.map((row) => matches(row) ? { ...row, recurrence_active: false } : row));
    } else {
      return { ok: false, error: "This action is not available in the fixture." };
    }
    record(body.action);
    return { ok: true };
  }

  return (
    <div className="ops-planner ops-v2" style={{ minHeight: "100vh", background: "#f8fafc" }}>
      <header className="top">
        <div className="brand"><strong>Planner review</strong><em>Isolated fixtures</em></div>
        <div className="seg" role="group" aria-label="Review surface">
          <button type="button" aria-pressed={surface === "tasks"} onClick={() => setSurface("tasks")}>Tasks</button>
          <button type="button" aria-pressed={surface === "breaks"} onClick={() => setSurface("breaks")}>Breaks</button>
        </div>
        {(surface === "breaks" && breakMode === "day") || (surface === "tasks" && taskMode === "day") ? (
          <button type="button" className="btn" onClick={() => surface === "tasks" ? setTaskMode("week") : setBreakMode("week")}>Week</button>
        ) : null}
      </header>
      {surface === "tasks" ? (
        <TaskBoard
          tasks={tasks}
          employees={fixture?.employees || EMPLOYEES}
          entries={entries}
          orgName={fixture?.orgName}
          weekStart={fixture?.weekStart || "2026-12-07"}
          weekLabel="Dec 7–13, 2026"
          mode={taskMode}
          day={taskDay}
          onMode={setTaskMode}
          onDay={setTaskDay}
          onSaveRecurrence={fixture ? saveTaskFixture : undefined}
          onChange={(next) => {
            const added = next.filter((item) => !tasks.some((current) => current.id === item.id)).length;
            const removed = tasks.filter((item) => !next.some((current) => current.id === item.id && !item.remove)).length;
            setTasks(next.filter((item) => !item.remove));
            record(added ? `Copied ${added}` : removed ? `Removed ${removed}` : "Updated");
          }}
        />
      ) : (
        <BreakBoard
          employees={EMPLOYEES}
          entries={entries}
          weekStart="2026-12-07"
          weekLabel="Dec 7–13, 2026"
          mode={breakMode}
          day={breakDay}
          onMode={setBreakMode}
          onDay={setBreakDay}
          onCommit={(next) => {
            setEntries(next);
            record("Breaks updated");
          }}
        />
      )}
      <p className="task-summary" data-review-log="1">{log[0] || "No action yet"}</p>
    </div>
  );
}
