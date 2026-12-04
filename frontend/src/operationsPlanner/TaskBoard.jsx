import { useEffect, useMemo, useState } from "react";
import { DEFAULT_CATEGORY_TABS } from "../components/tasks/taskDashboardLabels";
import { scheduleRoleCatalog, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { TASK_TIMING, TASK_TIMING_OPTIONS } from "../components/weeklySchedule/weeklyScheduleTaskTiming";
import { DAY_ORDER } from "./plannerModel";
import { businessTodayYmd } from "../utils/businessTime";
import { taskScheduleText, plannerDateLabel, taskTimingText } from "./plannerClipboard";
import { hiddenTask, sharedTask, taskIsOverdue, taskStatusLabel } from "./plannerTaskStatus";
import {
  copyIndividual,
  deleteAssignment,
  dropTaskAssignment,
  groupMembers,
  protectionReason,
  setSharedParticipants,
} from "./plannerTaskActions";
import CopyScheduleDialog from "./CopyScheduleDialog";

const SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const STATUSES = ["Assigned", "In progress", "Completed", "Pending verification", "Verified"];
const VIEWS = [
  ["active", "Active"],
  ["overdue", "Overdue"],
  ["history", "Completed"],
  ["all", "All tasks"],
  ["week", "Week"],
];
const AXIS_START = 6 * 60;
const AXIS_END = 22 * 60;

function personName(employees, userId, fallback = "") {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || fallback || `Employee ${userId}`;
}

function businessMinutesNow() {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "America/New_York",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date());
  const hour = Number(parts.find((part) => part.type === "hour")?.value || 0);
  const minute = Number(parts.find((part) => part.type === "minute")?.value || 0);
  return hour * 60 + minute;
}

function outsideShift(task, entries) {
  if (task?.timing_mode !== "specific_time" || !task?.start_time) return "";
  const shifts = (entries || []).filter((entry) => Number(entry.user_id) === Number(task.user_id) && Number(entry.day_of_week) === Number(task.day_of_week));
  const start = clockMinutes(task.start_time);
  const end = clockMinutes(task.end_time) ?? start;
  if (start == null) return "";
  if (!shifts.length) return "This time is outside the employee's scheduled shift. The scheduled time stays as entered.";
  const fits = shifts.some((shift) => {
    const open = clockMinutes(shift.start_time);
    const close = clockMinutes(shift.end_time);
    return open != null && close != null && start >= open && end <= close;
  });
  return fits ? "" : "This time is outside the employee's scheduled shift. The scheduled time stays as entered.";
}

function taskTitle(task) {
  const named = String(task?.task_name || "").trim();
  if (named && named !== task?.role) return named;
  const labeled = scheduleRoleLabel(task?.role);
  if (labeled && labeled !== task?.role) return labeled;
  const words = String(task?.role || "").replace(/^agroup_/, "").replace(/[_-]+/g, " ").trim();
  if (!words) return "Task";
  return words.replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

function categoryName(code) {
  return DEFAULT_CATEGORY_TABS.find((item) => item.code === code)?.name || "";
}

function clockMinutes(value) {
  const match = String(value || "").match(/(\d{1,2}):(\d{2})/);
  if (!match) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

function toggleValue(list, value) {
  const text = String(value);
  return list.includes(text) ? list.filter((item) => item !== text) : [...list, text];
}

function recordedText(task) {
  const started = task?.activity_started_at;
  const ended = task?.activity_ended_at;
  const seconds = Number(task?.activity_duration_seconds || 0);
  if (!started && !ended && !seconds) return "";
  const minutes = seconds > 0 ? `${Math.round(seconds / 60)} min recorded` : "";
  return [started ? `Started ${String(started).slice(0, 16)}` : "", ended ? `Ended ${String(ended).slice(0, 16)}` : "", minutes].filter(Boolean).join(" · ");
}

function placeLanes(tasks) {
  const laneEnds = [];
  return tasks.map((task) => {
    const start = clockMinutes(task.start_time) ?? AXIS_START;
    const end = clockMinutes(task.end_time) ?? start + 30;
    let lane = laneEnds.findIndex((until) => until <= start);
    if (lane < 0) {
      lane = laneEnds.length;
      laneEnds.push(end);
    } else laneEnds[lane] = end;
    return { task, lane, lanes: 0, start, end };
  }).map((item, _index, all) => ({ ...item, lanes: Math.max(1, ...all.map((row) => row.lane + 1)) }));
}

export default function TaskBoard({
  tasks = [],
  employees = [],
  entries = [],
  day = 1,
  mode = "week",
  weekStart = "",
  weekLabel = "",
  orgName = "VeeWash",
  catalog,
  reviewTasks = [],
  onOpenWeek,
  onChange,
  onMode,
  onDay,
}) {
  const [assignOpen, setAssignOpen] = useState(false);
  const [view, setView] = useState("active");
  const [allEmployees, setAllEmployees] = useState(false);
  const [filters, setFilters] = useState({ employees: [], category: "", status: "", query: "" });
  const [detail, setDetail] = useState(null);
  const [menu, setMenu] = useState(null);
  const [tip, setTip] = useState(null);
  const [drag, setDrag] = useState(null);
  const [note, setNote] = useState("");
  const [copied, setCopied] = useState(false);
  const [copyText, setCopyText] = useState("");
  const [seed, setSeed] = useState(null);
  const days = mode === "day" ? [Number(day)] : DAY_ORDER;
  const source = catalog && catalog.length ? catalog : scheduleRoleCatalog();

  useEffect(() => {
    if (!menu) return undefined;
    function close(event) {
      if (event.target.closest?.(".context-menu")) return;
      setMenu(null);
    }
    const timer = window.setTimeout(() => window.addEventListener("mousedown", close), 0);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("mousedown", close);
    };
  }, [menu]);

  const today = businessTodayYmd();
  const minutesNow = businessMinutesNow();
  const dueContext = { today, minutes: minutesNow };

  const library = useMemo(() => {
    const currentIds = new Set((tasks || []).map((task) => String(task.id)));
    const earlier = (reviewTasks || []).filter((task) => task.display_week !== weekStart && !currentIds.has(String(task.id)));
    return [...(tasks || []), ...earlier];
  }, [tasks, reviewTasks, weekStart]);

  function due(task) {
    return taskIsOverdue(task, { ...dueContext, displayWeek: task.display_week || weekStart });
  }

  const counts = useMemo(() => {
    const rows = library.filter((task) => !hiddenTask(task));
    return {
      active: rows.filter((task) => !due(task) && ["Assigned", "In progress"].includes(taskStatusLabel(task)) && (task.display_week || weekStart) === weekStart).length,
      overdue: rows.filter((task) => due(task)).length,
      completed: rows.filter((task) => ["Completed", "Pending verification", "Verified"].includes(taskStatusLabel(task))).length,
    };
  }, [library, weekStart, today, minutesNow]);

  const visible = library.filter((task) => {
    if (hiddenTask(task)) return false;
    const currentWeek = (task.display_week || weekStart) === weekStart;
    if (view === "week" && !currentWeek) return false;
    if (view === "week" && !days.includes(Number(task.day_of_week))) return false;
    if (view === "active" && (!currentWeek || due(task) || !["Assigned", "In progress"].includes(taskStatusLabel(task)))) return false;
    if (view === "overdue" && !due(task)) return false;
    if (view === "history" && !["Completed", "Pending verification", "Verified"].includes(taskStatusLabel(task))) return false;
    if (filters.employees.length && !filters.employees.includes(String(task.user_id))) return false;
    if (filters.category && task.category_code && task.category_code !== filters.category) return false;
    if (filters.status && taskStatusLabel(task) !== filters.status) return false;
    if (filters.query) {
      const blob = `${taskTitle(task)} ${personName(employees, task.user_id, task.employee_name)}`.toLowerCase();
      if (!blob.includes(filters.query.toLowerCase())) return false;
    }
    return true;
  });

  const shownEmployees = employees.filter((employee) => {
    if (filters.employees.length && !filters.employees.includes(String(employee.user_id))) return false;
    const mine = visible.filter((task) => Number(task.user_id) === Number(employee.user_id));
    if (!allEmployees && !mine.length) return false;
    if (filters.query && !mine.length && !String(employee.display_name || "").toLowerCase().includes(filters.query.toLowerCase())) return false;
    return true;
  });

  function openAssign(employeeId, dayOfWeek) {
    setSeed({
      userId: employeeId ? String(employeeId) : "",
      day: Number.isFinite(Number(dayOfWeek)) ? String(dayOfWeek) : String(day),
    });
    setAssignOpen(true);
    setDetail(null);
    setTip(null);
  }

  function apply(result) {
    if (result.note || result.refused) setNote(result.note || result.refused);
    else if (result.tasks && result.tasks !== tasks) {
      setNote("");
      onChange?.(result.tasks);
    }
  }

  function dropTask(event, userId, dayOfWeek) {
    event.preventDefault();
    const payload = event.dataTransfer.getData("text/plain");
    const id = payload.startsWith("task|") ? payload.slice(5) : drag?.id;
    const sourceTask = (tasks || []).find((task) => String(task.id) === String(id));
    setDrag(null);
    if (!sourceTask) return;
    apply(dropTaskAssignment(tasks, sourceTask, userId, dayOfWeek));
  }

  function openMenu(event, task) {
    event.preventDefault();
    event.stopPropagation();
    const rect = event.currentTarget.getBoundingClientRect();
    const left = Math.min(rect.left, window.innerWidth - 220);
    const top = Math.min(rect.bottom + 4, window.innerHeight - 180);
    setMenu({ x: Math.max(8, left), y: Math.max(8, top), task });
    setTip(null);
  }

  function showTip(event, task) {
    if (drag) return;
    const rect = event.currentTarget.getBoundingClientRect();
    setTip({
      id: task.id,
      top: Math.min(rect.bottom + 6, window.innerHeight - 220),
      left: Math.min(rect.left, window.innerWidth - 280),
    });
  }

  async function copySchedule() {
    const text = taskScheduleText({
      orgName,
      weekStart,
      mode,
      day,
      tasks: visible,
      allTasks: tasks,
      employees,
      catalog: source,
      groupBy: "employee",
      showCompleted: view !== "active",
    });
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopyText(text);
    }
  }

  function removeTask(task) {
    apply(deleteAssignment(tasks, task));
    setDetail(null);
    setMenu(null);
  }

  const activeTask = detail ? ((tasks || []).find((item) => item.id === detail.id) || detail) : null;

  return (
    <section className="lens-board" aria-label="Tasks">
      <div className="lens-toolbar">
        <div className="seg" role="group" aria-label="Task view">
          {VIEWS.map(([id, label]) => (
            <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>
          ))}
        </div>
        <input aria-label="Search employees or tasks" placeholder="Search employee or task" value={filters.query} onChange={(event) => setFilters({ ...filters, query: event.target.value })} />
        <select aria-label="Category" value={filters.category} onChange={(event) => setFilters({ ...filters, category: event.target.value })}>
          <option value="">All categories</option>
          {DEFAULT_CATEGORY_TABS.map((item) => <option key={item.code} value={item.code}>{item.name}</option>)}
        </select>
        <select aria-label="Status" value={filters.status} onChange={(event) => setFilters({ ...filters, status: event.target.value })}>
          <option value="">All statuses</option>
          {STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
        </select>
        {view === "week" ? (
          <label className="check">
            <input type="checkbox" checked={allEmployees} onChange={(event) => setAllEmployees(event.target.checked)} />
            All employees
          </label>
        ) : null}
        <button type="button" className="btn" onClick={copySchedule}>{copied ? "Copied" : "Copy schedule"}</button>
        <button type="button" className="btn primary" onClick={() => openAssign()}>Add task</button>
      </div>
      <p className="task-summary">
        <span>{counts.active} active this week</span>
        <span>{counts.overdue} overdue</span>
        <span>{counts.completed} completed or verified</span>
        {weekLabel ? <span>{weekLabel}</span> : null}
      </p>
      {note ? <p className="lens-note" role="status">{note}</p> : null}
      {view !== "week" ? (
        <TaskLedger
          tasks={visible}
          allTasks={library}
          employees={employees}
          weekStart={weekStart}
          onOpen={(task) => { setDetail(task); setTip(null); }}
          onMenu={openMenu}
          onTip={showTip}
          onTipEnd={() => setTip(null)}
          onOpenWeek={onOpenWeek}
        />
      ) : mode === "day" ? (
        <DayBoard
          employees={shownEmployees}
          tasks={visible}
          allTasks={tasks}
          day={Number(day)}
          drag={drag}
          onDrag={setDrag}
          onDrop={dropTask}
          onOpen={(task) => { setDetail(task); setTip(null); }}
          onMenu={openMenu}
          onTip={showTip}
          onTipEnd={() => setTip(null)}
          onAdd={(userId) => openAssign(userId, day)}
        />
      ) : (
        <div className="plan-grid week" role="table" aria-label="Tasks for the week">
          <div className="plan-head" role="row">
            <span>Employee</span>
            {days.map((value) => (
              <button key={value} type="button" onClick={() => { onDay?.(value); onMode?.("day"); }}>{SHORT[value]}</button>
            ))}
          </div>
          {shownEmployees.map((employee) => (
            <div className="plan-row" role="row" key={employee.user_id}>
              <strong>{employee.display_name}</strong>
              {days.map((value) => {
                const mine = visible.filter((task) => Number(task.user_id) === Number(employee.user_id) && Number(task.day_of_week) === Number(value));
                const reject = drag && ((drag.locked) || (drag.shared && Number(drag.userId) !== Number(employee.user_id)));
                const same = drag && Number(drag.userId) === Number(employee.user_id) && Number(drag.day) === Number(value);
                return (
                  <div
                    key={value}
                    className={`plan-cell${mine.length ? "" : " is-empty"}${drag && !same ? (reject ? " is-reject" : " is-over") : ""}`}
                    onDragOver={(event) => event.preventDefault()}
                    onDrop={(event) => dropTask(event, Number(employee.user_id), Number(value))}
                  >
                    {mine.map((task) => (
                      <TaskCard
                        key={task.id || `${task.role}-${task.user_id}`}
                        task={task}
                        tasks={tasks}
                        employees={employees}
                        onOpen={() => { setDetail(task); setNote(""); setTip(null); }}
                        onMenu={(event) => openMenu(event, task)}
                        onTip={(event) => showTip(event, task)}
                        onTipEnd={() => setTip(null)}
                        onDragStart={() => setDrag({
                          id: task.id,
                          userId: task.user_id,
                          day: task.day_of_week,
                          shared: sharedTask(task),
                          locked: Boolean(protectionReason(task)),
                        })}
                        onDragEnd={() => setDrag(null)}
                      />
                    ))}
                    <button type="button" className="cell-add" aria-label={`Add a task for ${employee.display_name} on ${SHORT[value]}`} onClick={() => openAssign(employee.user_id, value)}>+</button>
                  </div>
                );
              })}
            </div>
          ))}
          {!shownEmployees.length ? <p className="quiet">No employees match this view.</p> : null}
        </div>
      )}
      {menu ? (
        <TaskMenu
          menu={menu}
          onEdit={() => { setDetail(menu.task); setMenu(null); }}
          onMove={() => { setDetail({ ...menu.task, intent: "move" }); setMenu(null); }}
          onCopy={() => { setDetail({ ...menu.task, intent: "copy" }); setMenu(null); }}
          onDelete={() => removeTask(menu.task)}
        />
      ) : null}
      {tip && !drag && !detail ? (
        <TaskFacts
          className="task-popover"
          style={{ top: tip.top, left: tip.left }}
          task={(tasks || []).find((item) => item.id === tip.id)}
          tasks={tasks}
          employees={employees}
          entries={entries}
          weekStart={weekStart}
        />
      ) : null}
      {activeTask ? (
        <TaskDetail
          task={activeTask}
          intent={detail.intent}
          tasks={tasks}
          roster={library}
          employees={employees}
          entries={entries}
          weekStart={weekStart}
          onClose={() => setDetail(null)}
          onApply={apply}
          onRemove={() => removeTask(activeTask)}
        />
      ) : null}
      {copyText ? <CopyScheduleDialog text={copyText} onClose={() => setCopyText("")} /> : null}
      {assignOpen ? (
        <AssignTask
          employees={employees}
          catalog={source}
          seed={seed}
          onClose={() => setAssignOpen(false)}
          onAdd={(additions) => {
            onChange?.([...(tasks || []), ...additions]);
            setAssignOpen(false);
          }}
        />
      ) : null}
    </section>
  );
}

function TaskLedger({ tasks, allTasks, employees, weekStart, onOpen, onMenu, onTip, onTipEnd, onOpenWeek }) {
  if (!tasks.length) return <p className="quiet">Nothing in this view.</p>;
  return (
    <ul className="task-ledger">
      {tasks.map((task) => {
        const otherWeek = Boolean(task.display_week && task.display_week !== weekStart);
        return (
          <li key={task.id || `${task.role}-${task.user_id}-${task.calendar_date}`}>
            <div className="ledger-meta">
              <strong>{personName(employees, task.user_id, task.employee_name)}</strong>
              <span>{task.calendar_date || plannerDateLabel(task.display_week || weekStart, task.day_of_week)}</span>
              {otherWeek ? <button type="button" className="btn" onClick={() => onOpenWeek?.(task.display_week)}>Open week</button> : null}
            </div>
            <TaskCard
              task={task}
              tasks={allTasks}
              employees={employees}
              readOnly={otherWeek}
              onOpen={() => onOpen(task)}
              onMenu={(event) => onMenu(event, task)}
              onTip={(event) => onTip(event, task)}
              onTipEnd={onTipEnd}
            />
          </li>
        );
      })}
    </ul>
  );
}

function TaskCard({ task, tasks, employees, onOpen, onMenu, onTip, onTipEnd, onDragStart, onDragEnd, readOnly = false }) {
  const locked = readOnly || Boolean(protectionReason(task));
  const shared = sharedTask(task);
  const people = groupMembers(tasks, task);
  return (
    <div className={`task-card${locked ? " is-locked" : ""}${shared ? " is-shared" : ""}`}>
      <span
        className="task-grip"
        role="button"
        tabIndex={locked ? -1 : 0}
        draggable={!locked}
        aria-label={locked ? "This assignment cannot be dragged" : `Drag ${taskTitle(task)}`}
        title={locked ? protectionReason(task) : (shared ? "Drag onto this employee to change the day" : "Drag to another employee or day")}
        onDragStart={(event) => {
          if (locked) {
            event.preventDefault();
            return;
          }
          event.dataTransfer.setData("text/plain", `task|${task.id}`);
          event.dataTransfer.effectAllowed = "move";
          onDragStart?.();
        }}
        onDragEnd={onDragEnd}
      />
      <button
        type="button"
        className="task-face"
        aria-label={`${taskTitle(task)}, ${taskTimingText(task)}, ${shared ? "Shared" : "Individual"}, ${taskStatusLabel(task)}`}
        onClick={onOpen}
        onMouseEnter={onTip}
        onMouseLeave={onTipEnd}
        onFocus={onTip}
        onBlur={onTipEnd}
        onKeyDown={(event) => {
          if (event.key === "Escape") onTipEnd?.();
          if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) onMenu(event);
        }}
      >
        <strong>{taskTitle(task)}</strong>
        <span>{taskTimingText(task)}</span>
        <span title={shared ? `${people.length} participants` : undefined}>{shared ? `Shared · ${taskStatusLabel(task)}` : taskStatusLabel(task)}</span>
      </button>
      <span className="task-side">
        <span className={`status-dot is-${taskStatusLabel(task).toLowerCase().replaceAll(" ", "-")}`} title={taskStatusLabel(task)} aria-label={taskStatusLabel(task)} />
        {readOnly ? null : <button type="button" className="task-menu" aria-haspopup="menu" aria-label={`Actions for ${taskTitle(task)}`} onClick={onMenu}>Actions</button>}
      </span>
    </div>
  );
}

function TaskMenu({ menu, onEdit, onMove, onCopy, onDelete }) {
  const reason = protectionReason(menu.task);
  const shared = sharedTask(menu.task);
  return (
    <div className="context-menu" role="menu" style={{ left: menu.x, top: menu.y }} onMouseDown={(event) => event.stopPropagation()}>
      <button type="button" role="menuitem" onClick={onEdit}>Edit</button>
      <button type="button" role="menuitem" disabled={Boolean(reason)} onClick={onMove}>Move</button>
      <button type="button" role="menuitem" disabled={Boolean(reason) || shared} title={shared ? "A shared activity is not copied as a separate task." : reason} onClick={onCopy}>Copy</button>
      <button type="button" role="menuitem" className="danger" disabled={Boolean(reason)} onClick={onDelete}>Delete</button>
      {reason ? <p>{reason}</p> : null}
      {shared && !reason ? <p>Shared activities move together. Use Edit to change who is on the group.</p> : null}
    </div>
  );
}

function TaskFacts({ task, tasks, employees, entries, weekStart, className, style }) {
  if (!task) return null;
  const shared = sharedTask(task);
  const people = groupMembers(tasks, task);
  const shifts = (entries || []).filter((entry) => Number(entry.user_id) === Number(task.user_id) && Number(entry.day_of_week) === Number(task.day_of_week));
  const recorded = recordedText(task);
  const steps = Array.isArray(task.checklist_items) ? task.checklist_items : [];
  return (
    <div className={className || "task-facts"} style={style} role="tooltip">
      <strong>{taskTitle(task)}</strong>
      <p>{personName(employees, task.user_id)} · {plannerDateLabel(weekStart, task.day_of_week) || SHORT[Number(task.day_of_week)]}</p>
      <p>Scheduled · {taskTimingText(task)}</p>
      <p>{recorded || "Recorded activity time is not on this assignment."}</p>
      <p>{shared ? "Shared" : "Individual"} · {taskStatusLabel(task)}</p>
      {shared ? <p>Participants · {people.map((item) => `${personName(employees, item.user_id)} (${taskStatusLabel(item)})`).join(", ")}</p> : null}
      {task.category_code ? <p>Category · {categoryName(task.category_code) || task.category_code}</p> : null}
      {task.remarks ? <p>Note · {task.remarks}</p> : null}
      {steps.length ? <p>Checklist · {steps.map((item) => item.task_name || item.task_code).filter(Boolean).join(", ")}</p> : null}
      {!shifts.length && task.timing_mode === "specific_time" ? <p>This timed task is outside a scheduled shift.</p> : null}
      {protectionReason(task) ? <p>{protectionReason(task)}</p> : null}
    </div>
  );
}

function DayBoard({ employees, tasks, allTasks, day, drag, onDrag, onDrop, onOpen, onMenu, onTip, onTipEnd, onAdd }) {
  return (
    <div className="day-board" aria-label="Tasks for the day">
      {employees.map((employee) => {
        const mine = tasks.filter((task) => Number(task.user_id) === Number(employee.user_id) && Number(task.day_of_week) === Number(day));
        const timed = placeLanes(mine.filter((task) => task.timing_mode === "specific_time" && task.start_time));
        const anytime = mine.filter((task) => !(task.timing_mode === "specific_time" && task.start_time));
        const span = AXIS_END - AXIS_START;
        return (
          <div
            className={`day-row${drag && drag.shared && Number(drag.userId) !== Number(employee.user_id) ? " is-reject" : ""}${drag && !drag.shared ? " is-over" : ""}`}
            key={employee.user_id}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => onDrop(event, Number(employee.user_id), Number(day))}
          >
            <strong>{employee.display_name}</strong>
            <div>
              <div className="day-track" style={{ minHeight: Math.max(72, (timed.reduce((max, item) => Math.max(max, item.lane + 1), 1)) * 40) }} aria-label={`Timed tasks for ${employee.display_name}`}>
                {timed.map(({ task, lane, start, end }) => (
                  <div
                    key={task.id}
                    className="day-card"
                    style={{
                      top: lane * 40 + 4,
                      height: 34,
                      left: `${((start - AXIS_START) / span) * 100}%`,
                      width: `${Math.max(12, ((Math.max(end, start + 30) - start) / span) * 100)}%`,
                    }}
                  >
                    <TaskCard
                      task={task}
                      tasks={allTasks}
                      employees={employees}
                      onOpen={() => onOpen(task)}
                      onMenu={(event) => onMenu(event, task)}
                      onTip={(event) => onTip(event, task)}
                      onTipEnd={onTipEnd}
                      onDragStart={() => onDrag({ id: task.id, userId: task.user_id, day: task.day_of_week, shared: sharedTask(task), locked: Boolean(protectionReason(task)) })}
                      onDragEnd={() => onDrag(null)}
                    />
                  </div>
                ))}
                {!timed.length ? <span className="quiet">No timed tasks</span> : null}
              </div>
              <div className="anytime-row">
                <span>Anytime</span>
                {anytime.map((task) => (
                  <TaskCard
                    key={task.id}
                    task={task}
                    tasks={allTasks}
                    employees={employees}
                    onOpen={() => onOpen(task)}
                    onMenu={(event) => onMenu(event, task)}
                    onTip={(event) => onTip(event, task)}
                    onTipEnd={onTipEnd}
                    onDragStart={() => onDrag({ id: task.id, userId: task.user_id, day: task.day_of_week, shared: sharedTask(task), locked: Boolean(protectionReason(task)) })}
                    onDragEnd={() => onDrag(null)}
                  />
                ))}
                <button type="button" className="cell-add" aria-label={`Add a task for ${employee.display_name}`} onClick={() => onAdd(employee.user_id)}>+</button>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function PeoplePicker({ label, employees, selected, onChange }) {
  const [query, setQuery] = useState("");
  const chosen = employees.filter((employee) => selected.includes(String(employee.user_id)));
  const matches = query.trim()
    ? employees.filter((employee) => !selected.includes(String(employee.user_id)) && String(employee.display_name || "").toLowerCase().includes(query.trim().toLowerCase())).slice(0, 8)
    : [];
  return (
    <div className="people-picker">
      <span>{label}</span>
      <div className="chips">
        {chosen.map((employee) => (
          <button key={employee.user_id} type="button" onClick={() => onChange(selected.filter((id) => id !== String(employee.user_id)))}>
            {employee.display_name} <span aria-hidden="true">×</span>
          </button>
        ))}
        {!chosen.length ? <em>None selected</em> : null}
      </div>
      <input aria-label={label} placeholder="Search employees" value={query} onChange={(event) => setQuery(event.target.value)} />
      {matches.length ? (
        <ul>
          {matches.map((employee) => (
            <li key={employee.user_id}>
              <button type="button" onClick={() => { onChange([...selected, String(employee.user_id)]); setQuery(""); }}>{employee.display_name}</button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function TaskDetail({ task, intent, tasks, roster, employees, entries, weekStart, onClose, onApply, onRemove }) {
  const locked = Boolean(protectionReason(task));
  const otherWeek = Boolean(task.display_week && task.display_week !== weekStart);
  const shared = sharedTask(task);
  const people = groupMembers(roster || tasks, task);
  const [timing, setTiming] = useState(task.timing_mode === "specific_time" ? "specific_time" : "anytime");
  const [start, setStart] = useState(String(task.start_time || "").slice(0, 5));
  const [end, setEnd] = useState(String(task.end_time || "").slice(0, 5));
  const [minutes, setMinutes] = useState(task.estimated_minutes || "");
  const [remarks, setRemarks] = useState(task.remarks || "");
  const [copyPeople, setCopyPeople] = useState([]);
  const [copyDays, setCopyDays] = useState([]);
  const [moveUser, setMoveUser] = useState(String(task.user_id));
  const [moveDay, setMoveDay] = useState(String(task.day_of_week));
  const [participants, setParticipants] = useState(people.map((item) => String(item.user_id)));
  const draftTask = {
    ...task,
    timing_mode: timing,
    start_time: timing === "specific_time" ? start : null,
    end_time: timing === "specific_time" ? end : null,
  };
  const shiftNote = outsideShift(draftTask, entries);

  function save(close) {
    if (locked || otherWeek || shiftNote) return;
    const ids = shared ? new Set(people.map((item) => item.id)) : new Set([task.id]);
    let next = tasks.map((item) => (
      ids.has(item.id)
        ? {
          ...item,
          timing_mode: timing,
          start_time: timing === "specific_time" ? start : null,
          end_time: timing === "specific_time" ? end : null,
          estimated_minutes: timing === "specific_time" ? null : (Number(minutes) || null),
          remarks,
          changed: !item.draft,
        }
        : item
    ));
    let result = { tasks: next };
    if (shared) result = setSharedParticipants(next, { ...task, ...result.tasks.find((item) => item.id === task.id) }, participants);
    next = result.tasks || next;
    if (intent === "move") result = dropTaskAssignment(next, task, shared ? task.user_id : Number(moveUser), Number(moveDay));
    if (!locked && !shared && intent === "copy") result = copyIndividual(result.tasks || next, task, copyPeople.map(Number), copyDays.map(Number));
    onApply?.(result);
    if (close) onClose();
  }

  return (
    <aside className="lens-detail" aria-label="Task detail">
      <header>
        <div>
          <h2>{taskTitle(task)}</h2>
          <p>{personName(employees, task.user_id, task.employee_name)} · {task.calendar_date || plannerDateLabel(weekStart, task.day_of_week)} · {taskStatusLabel(task)}</p>
        </div>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
      </header>
      <TaskFacts task={task} tasks={roster || tasks} employees={employees} entries={entries} weekStart={task.display_week || weekStart} />
      {otherWeek ? <p className="quiet">This assignment is on another week. Open that week to edit it.</p> : null}
      {locked ? <p className="quiet">{protectionReason(task)}</p> : null}
      {!locked && !otherWeek ? (
        <div className="lens-fields">
          <label>
            Timing
            <select aria-label="Task timing" value={timing} onChange={(event) => setTiming(event.target.value)}>
              <option value="anytime">Anytime</option>
              <option value="specific_time">Timed</option>
            </select>
          </label>
          {timing === "specific_time" ? (
            <>
              <label>Start <input aria-label="Task start" type="time" step="900" value={start} onChange={(event) => setStart(event.target.value)} /></label>
              <label>End <input aria-label="Task end" type="time" step="900" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
            </>
          ) : (
            <label>Estimated minutes <input aria-label="Estimated minutes" type="number" min="1" step="5" value={minutes} onChange={(event) => setMinutes(event.target.value)} /></label>
          )}
          <label>Note <textarea aria-label="Assignment note" rows={3} value={remarks} onChange={(event) => setRemarks(event.target.value)} /></label>
          {shiftNote ? <p className="note" role="alert">{shiftNote}</p> : null}
        </div>
      ) : null}
      {shared && !locked && !otherWeek ? (
        <PeoplePicker label="Shared participants" employees={employees} selected={participants} onChange={setParticipants} />
      ) : null}
      {!locked && !shared && !otherWeek && intent === "copy" ? (
        <div className="lens-fields">
          <h3>Copy to</h3>
          <PeoplePicker label="Employees" employees={employees} selected={copyPeople} onChange={setCopyPeople} />
          <div className="pick-row" role="group" aria-label="Days">
            {DAY_ORDER.map((value) => (
              <label key={value}>
                <input type="checkbox" checked={copyDays.includes(String(value))} onChange={() => setCopyDays((current) => toggleValue(current, value))} />
                {SHORT[value]} {plannerDateLabel(weekStart, value).split(",")[0]}
              </label>
            ))}
          </div>
        </div>
      ) : null}
      {!locked && !otherWeek && intent === "move" ? (
        <div className="lens-fields">
          <h3>Move</h3>
          {shared ? <p className="quiet">The whole group moves to the new day. Participants stay the same.</p> : (
            <select aria-label="Move to employee" value={moveUser} onChange={(event) => setMoveUser(event.target.value)}>
              {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
            </select>
          )}
          <select aria-label="Move to day" value={moveDay} onChange={(event) => setMoveDay(event.target.value)}>
            {DAY_ORDER.map((value) => <option key={value} value={value}>{SHORT[value]} {plannerDateLabel(weekStart, value)}</option>)}
          </select>
        </div>
      ) : null}
      <footer>
        {!locked && !otherWeek ? <button type="button" className="btn primary" disabled={Boolean(shiftNote)} onClick={() => save(false)}>Save</button> : null}
        {!locked && !otherWeek ? <button type="button" className="btn primary" disabled={Boolean(shiftNote)} onClick={() => save(true)}>Save & Close</button> : null}
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        {!locked && !otherWeek ? <button type="button" className="btn danger" onClick={onRemove}>Delete</button> : null}
      </footer>
    </aside>
  );
}

function AssignTask({ employees, catalog, seed, onClose, onAdd }) {
  const [people, setPeople] = useState(seed?.userId ? [seed.userId] : []);
  const [days, setDays] = useState(seed?.day ? [seed.day] : ["1"]);
  const [role, setRole] = useState("");
  const [category, setCategory] = useState("intra_day");
  const [timing, setTiming] = useState(TASK_TIMING.ANYTIME);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [minutes, setMinutes] = useState("20");
  const [sharing, setSharing] = useState("individual");
  const [query, setQuery] = useState("");
  const choices = (catalog || []).filter((item) => item.uses_time_slots === false && item.active !== false && `${item.name || ""} ${item.code || ""}`.toLowerCase().includes(query.toLowerCase()));

  function submit(event) {
    event.preventDefault();
    if (!role || !people.length || !days.length) return;
    if (timing === TASK_TIMING.SPECIFIC && (!start || !end)) return;
    const stamp = Date.now();
    const sharedDays = new Map();
    if (sharing === "shared" && people.length > 1) days.forEach((value) => sharedDays.set(value, crypto.randomUUID()));
    const additions = [];
    people.forEach((userId) => {
      days.forEach((value) => {
        const groupId = sharedDays.get(value) || null;
        additions.push({
          id: `draft-task-${stamp}-${userId}-${value}`,
          draft: true,
          user_id: Number(userId),
          day_of_week: Number(value),
          role,
          category_code: category,
          timing_mode: timing,
          start_time: timing === TASK_TIMING.SPECIFIC ? start : null,
          end_time: timing === TASK_TIMING.SPECIFIC ? end : null,
          estimated_minutes: timing === TASK_TIMING.SPECIFIC ? null : Math.max(1, Number(minutes) || 0),
          execution_mode: groupId ? "shared" : "individual",
          assignment_group_id: groupId,
          status: "assigned",
        });
      });
    });
    onAdd(additions);
  }

  return (
    <form className="lens-dialog" role="dialog" aria-label="Assign task" onSubmit={submit}>
      <header>
        <h2>Add task</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <select aria-label="Task category" value={category} onChange={(event) => setCategory(event.target.value)}>
        {DEFAULT_CATEGORY_TABS.map((item) => <option key={item.code} value={item.code}>{item.name}</option>)}
      </select>
      <input aria-label="Find a task" placeholder="Find a task" value={query} onChange={(event) => setQuery(event.target.value)} />
      <select aria-label="Task" value={role} onChange={(event) => setRole(event.target.value)} required>
        <option value="">Choose a task</option>
        {choices.map((item) => <option key={item.code} value={item.code}>{item.name || scheduleRoleLabel(item.code)}</option>)}
      </select>
      <PeoplePicker label="Employees" employees={employees} selected={people} onChange={setPeople} />
      <select aria-label="Assignment kind" value={sharing} onChange={(event) => setSharing(event.target.value)}>
        <option value="individual">Individual</option>
        <option value="shared">Shared</option>
      </select>
      <div className="pick-row" role="group" aria-label="Days">
        {DAY_ORDER.map((value) => (
          <label key={value}>
            <input type="checkbox" checked={days.includes(String(value))} onChange={() => setDays((current) => toggleValue(current, value))} />
            {SHORT[value]}
          </label>
        ))}
      </div>
      <select aria-label="Task timing" value={timing} onChange={(event) => setTiming(event.target.value)}>
        {TASK_TIMING_OPTIONS.filter((option) => option.value === TASK_TIMING.ANYTIME || option.value === TASK_TIMING.SPECIFIC).map((option) => (
          <option key={option.value} value={option.value}>{option.value === TASK_TIMING.SPECIFIC ? "Timed" : "Duration only"}</option>
        ))}
      </select>
      {timing === TASK_TIMING.SPECIFIC ? (
        <>
          <input aria-label="Planned start" type="time" step="900" value={start} onChange={(event) => setStart(event.target.value)} required />
          <input aria-label="Planned end" type="time" step="900" value={end} onChange={(event) => setEnd(event.target.value)} required />
        </>
      ) : (
        <input aria-label="Estimated minutes" type="number" min="1" step="5" value={minutes} onChange={(event) => setMinutes(event.target.value)} />
      )}
      <p className="quiet">The assignment stays in the draft until Save.</p>
      <button type="submit" className="btn primary">Add to draft</button>
    </form>
  );
}
