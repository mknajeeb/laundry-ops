import { useEffect, useMemo, useState } from "react";
import { DEFAULT_CATEGORY_TABS } from "../components/tasks/taskDashboardLabels";
import { scheduleRoleCatalog, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { TASK_TIMING, TASK_TIMING_OPTIONS } from "../components/weeklySchedule/weeklyScheduleTaskTiming";
import { DAY_ORDER } from "./plannerModel";
import { taskScheduleText, plannerDateLabel, taskTimingText } from "./plannerClipboard";
import { hiddenTask, sharedTask, taskStatusLabel } from "./plannerTaskStatus";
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
const AXIS_START = 6 * 60;
const AXIS_END = 22 * 60;

function personName(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
}

function taskTitle(task) {
  return scheduleRoleLabel(task?.role) || "Task";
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
  onChange,
  onMode,
  onDay,
}) {
  const [assignOpen, setAssignOpen] = useState(false);
  const [showCompleted, setShowCompleted] = useState(false);
  const [withTasks, setWithTasks] = useState(false);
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

  const counts = useMemo(() => {
    const rows = (tasks || []).filter((task) => !hiddenTask(task) && days.includes(Number(task.day_of_week)));
    return {
      assigned: rows.filter((task) => taskStatusLabel(task) === "Assigned").length,
      progress: rows.filter((task) => taskStatusLabel(task) === "In progress").length,
      completed: rows.filter((task) => ["Completed", "Pending verification", "Verified"].includes(taskStatusLabel(task))).length,
    };
  }, [tasks, days]);

  const visible = (tasks || []).filter((task) => {
    if (hiddenTask(task)) return false;
    if (!showCompleted && ["Completed", "Pending verification", "Verified"].includes(taskStatusLabel(task))) return false;
    if (!days.includes(Number(task.day_of_week))) return false;
    if (filters.employees.length && !filters.employees.includes(String(task.user_id))) return false;
    if (filters.category && task.category_code && task.category_code !== filters.category) return false;
    if (filters.status && taskStatusLabel(task) !== filters.status) return false;
    if (filters.query) {
      const blob = `${taskTitle(task)} ${personName(employees, task.user_id)}`.toLowerCase();
      if (!blob.includes(filters.query.toLowerCase())) return false;
    }
    return true;
  });

  const shownEmployees = employees.filter((employee) => {
    if (filters.employees.length && !filters.employees.includes(String(employee.user_id))) return false;
    const mine = visible.filter((task) => Number(task.user_id) === Number(employee.user_id));
    if (withTasks && !mine.length) return false;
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
      showCompleted,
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
        <div className="seg" role="group" aria-label="Day or week">
          <button type="button" aria-pressed={mode === "day"} onClick={() => onMode?.("day")}>Day</button>
          <button type="button" aria-pressed={mode === "week"} onClick={() => onMode?.("week")}>Week</button>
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
        <label className="check">
          <input type="checkbox" checked={withTasks} onChange={(event) => setWithTasks(event.target.checked)} />
          With tasks
        </label>
        <label className="check">
          <input type="checkbox" checked={showCompleted} onChange={(event) => setShowCompleted(event.target.checked)} />
          Show completed
        </label>
        <button type="button" className="btn" onClick={copySchedule}>{copied ? "Copied" : "Copy schedule"}</button>
        <button type="button" className="btn primary" onClick={() => openAssign()}>Add task</button>
      </div>
      <p className="task-summary">
        <span>{counts.assigned} assigned</span>
        <span>{counts.progress} in progress</span>
        <span>{counts.completed} completed or verified</span>
        {weekLabel ? <span>{weekLabel}</span> : null}
      </p>
      {note ? <p className="lens-note" role="status">{note}</p> : null}
      {mode === "day" ? (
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

function TaskCard({ task, tasks, employees, onOpen, onMenu, onTip, onTipEnd, onDragStart, onDragEnd }) {
  const locked = Boolean(protectionReason(task));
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
      </button>
      <span className="task-side">
        <span className={`status-dot is-${taskStatusLabel(task).toLowerCase().replaceAll(" ", "-")}`} title={taskStatusLabel(task)} aria-label={taskStatusLabel(task)} />
        {shared ? <span className="shared-mark" title={`${people.length} participants`}>Shared</span> : null}
        <button type="button" className="task-menu" aria-haspopup="menu" aria-label={`Actions for ${taskTitle(task)}`} onClick={onMenu}>Actions</button>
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

function TaskDetail({ task, intent, tasks, employees, entries, weekStart, onClose, onApply, onRemove }) {
  const locked = Boolean(protectionReason(task));
  const shared = sharedTask(task);
  const people = groupMembers(tasks, task);
  const [copyPeople, setCopyPeople] = useState([]);
  const [copyDays, setCopyDays] = useState([]);
  const [moveUser, setMoveUser] = useState(String(task.user_id));
  const [moveDay, setMoveDay] = useState(String(task.day_of_week));
  const [participants, setParticipants] = useState(people.map((item) => String(item.user_id)));

  function patch(next) {
    if (locked) return;
    const ids = shared ? new Set(people.map((item) => item.id)) : new Set([task.id]);
    onApply?.({
      tasks: tasks.map((item) => (ids.has(item.id) ? { ...item, ...next, changed: !item.draft } : item)),
    });
  }

  return (
    <aside className="lens-detail" aria-label="Task detail">
      <header>
        <h2>{taskTitle(task)}</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <TaskFacts task={task} tasks={tasks} employees={employees} entries={entries} weekStart={weekStart} />
      {locked ? null : (
        <div className="lens-fields">
          <label>
            Timing
            <select aria-label="Task timing" value={task.timing_mode === "specific_time" ? "specific_time" : "anytime"} onChange={(event) => patch(event.target.value === "anytime" ? { timing_mode: "anytime", start_time: null, end_time: null } : { timing_mode: "specific_time" })}>
              <option value="anytime">Duration only</option>
              <option value="specific_time">Timed</option>
            </select>
          </label>
          {task.timing_mode === "specific_time" ? (
            <>
              <label>Start <input aria-label="Task start" type="time" step="900" value={String(task.start_time || "").slice(0, 5)} onChange={(event) => patch({ timing_mode: "specific_time", start_time: event.target.value })} /></label>
              <label>End <input aria-label="Task end" type="time" step="900" value={String(task.end_time || "").slice(0, 5)} onChange={(event) => patch({ timing_mode: "specific_time", end_time: event.target.value })} /></label>
            </>
          ) : (
            <label>Estimated minutes <input aria-label="Estimated minutes" type="number" min="1" step="5" value={task.estimated_minutes || ""} onChange={(event) => patch({ timing_mode: "anytime", estimated_minutes: Number(event.target.value) || null, start_time: null, end_time: null })} /></label>
          )}
          <label>Note <input aria-label="Assignment note" value={task.remarks || ""} onChange={(event) => patch({ remarks: event.target.value })} /></label>
        </div>
      )}
      {shared && !locked ? (
        <div className="lens-fields">
          <h3>Participants</h3>
          <div className="pick-row">
            {employees.map((employee) => (
              <label key={employee.user_id}>
                <input type="checkbox" checked={participants.includes(String(employee.user_id))} onChange={() => setParticipants((current) => toggleValue(current, employee.user_id))} />
                {employee.display_name}
              </label>
            ))}
          </div>
          <button type="button" className="btn" onClick={() => { onApply?.(setSharedParticipants(tasks, task, participants)); onClose(); }}>Update participants</button>
        </div>
      ) : null}
      {!locked && !shared && intent === "copy" ? (
        <div className="lens-fields">
          <h3>Copy</h3>
          <div className="pick-row">
            {employees.map((employee) => (
              <label key={employee.user_id}>
                <input type="checkbox" checked={copyPeople.includes(String(employee.user_id))} onChange={() => setCopyPeople((current) => toggleValue(current, employee.user_id))} />
                {employee.display_name}
              </label>
            ))}
          </div>
          <div className="pick-row">
            {DAY_ORDER.map((value) => (
              <label key={value}>
                <input type="checkbox" checked={copyDays.includes(String(value))} onChange={() => setCopyDays((current) => toggleValue(current, value))} />
                {SHORT[value]}
              </label>
            ))}
          </div>
          <button type="button" className="btn" onClick={() => { onApply?.(copyIndividual(tasks, task, copyPeople.map(Number), copyDays.map(Number))); onClose(); }}>Copy task</button>
        </div>
      ) : null}
      {!locked && intent === "move" ? (
        <div className="lens-fields">
          <h3>Move</h3>
          {shared ? <p className="quiet">The whole group moves to the new day. Participants stay the same.</p> : (
            <select aria-label="Move to employee" value={moveUser} onChange={(event) => setMoveUser(event.target.value)}>
              {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
            </select>
          )}
          <select aria-label="Move to day" value={moveDay} onChange={(event) => setMoveDay(event.target.value)}>
            {DAY_ORDER.map((value) => <option key={value} value={value}>{SHORT[value]}</option>)}
          </select>
          <button type="button" className="btn" onClick={() => { onApply?.(dropTaskAssignment(tasks, task, shared ? task.user_id : Number(moveUser), Number(moveDay))); onClose(); }}>Move task</button>
        </div>
      ) : null}
      {locked ? null : <button type="button" className="btn danger" onClick={onRemove}>Delete</button>}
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
  const [employeeQuery, setEmployeeQuery] = useState("");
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
      <input aria-label="Find an employee" placeholder="Find an employee" value={employeeQuery} onChange={(event) => setEmployeeQuery(event.target.value)} />
      <div className="pick-row" role="group" aria-label="Employees">
        {employees.filter((employee) => String(employee.display_name || "").toLowerCase().includes(employeeQuery.toLowerCase())).map((employee) => (
          <label key={employee.user_id}>
            <input type="checkbox" checked={people.includes(String(employee.user_id))} onChange={() => setPeople((current) => toggleValue(current, employee.user_id))} />
            {employee.display_name}
          </label>
        ))}
      </div>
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
