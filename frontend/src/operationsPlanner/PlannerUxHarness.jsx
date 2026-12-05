import { useState } from "react";
import BreakBoard from "./BreakBoard";
import TaskBoard from "./TaskBoard";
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
  const [tasks, setTasks] = useState(STARTER);
  const [entries, setEntries] = useState(ENTRIES);
  const [log, setLog] = useState([]);
  const [surface, setSurface] = useState("tasks");
  const [breakMode, setBreakMode] = useState("week");
  const [breakDay, setBreakDay] = useState(1);

  function record(label) {
    setLog((rows) => [`${label} · ${tasks.length} assignments`, ...rows].slice(0, 6));
  }

  return (
    <div className="ops-planner ops-v2" style={{ minHeight: "100vh", background: "#f8fafc" }}>
      <header className="top">
        <div className="brand"><strong>Planner review</strong><em>Isolated fixtures</em></div>
        <div className="seg" role="group" aria-label="Review surface">
          <button type="button" aria-pressed={surface === "tasks"} onClick={() => setSurface("tasks")}>Tasks</button>
          <button type="button" aria-pressed={surface === "breaks"} onClick={() => setSurface("breaks")}>Breaks</button>
        </div>
        {surface === "breaks" && breakMode === "day" ? (
          <button type="button" className="btn" onClick={() => setBreakMode("week")}>Week</button>
        ) : null}
      </header>
      {surface === "tasks" ? (
        <TaskBoard
          tasks={tasks}
          employees={EMPLOYEES}
          entries={entries}
          weekStart="2026-12-07"
          weekLabel="Dec 7–13, 2026"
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
