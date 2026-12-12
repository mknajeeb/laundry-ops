import { useEffect, useMemo, useState } from "react";
import { DEFAULT_CATEGORY_TABS } from "../components/tasks/taskDashboardLabels";
import { scheduleRoleCatalog, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { DAY_ORDER } from "./plannerModel";
import { businessTodayYmd } from "../utils/businessTime";
import { companyDisplayName, taskScheduleText, plannerDateLabel, taskTimingText } from "./plannerClipboard";
import { formatWeekdayDate, recurrencePayload, recurrencePreview, weekDate } from "./plannerRecurrence";
import { taskChanges } from "./plannerReview";
import { hiddenTask, sharedTask, taskInPlannerDateScope, taskIsOverdue, taskStatusLabel, visibleTaskTitle } from "./plannerTaskStatus";
import {
  buildAssignmentDrafts,
  copyIndividual,
  deleteAssignment,
  dropTaskAssignment,
  groupMembers,
  protectionReason,
  setSharedParticipants,
  taskActionMenu,
} from "./plannerTaskActions";
import CopyScheduleDialog from "./CopyScheduleDialog";

function visibleAssignmentNote(remarks) {
  const text = String(remarks || "");
  return text.startsWith("recurring:") ? "" : text;
}

function recurringRemarks(original, edited) {
  const stored = String(original || "");
  if (stored.startsWith("recurring:")) return stored;
  return edited;
}

function clearFooterOverlap(scroller) {
  const footer = scroller.parentElement?.querySelector("footer");
  if (!footer) return;
  for (let pass = 0; pass < 4; pass += 1) {
    const footerTop = footer.getBoundingClientRect().top;
    const hit = [...scroller.querySelectorAll("button, input, select, textarea")].find((el) => {
      const r = el.getBoundingClientRect();
      return r.height > 8 && r.top < footerTop && r.bottom > footerTop + 1;
    });
    if (!hit) return;
    const r = hit.getBoundingClientRect();
    scroller.scrollTop += r.bottom - (footerTop - 12);
  }
}

function revealDrawerField(event) {
  const field = event.target;
  if (!(field instanceof Element)) return;
  const scroller = field.closest(".assign-scroll");
  if (!scroller) return;
  const target = field.closest("label, .time-pair") || field;
  const margin = 16;
  const fieldBox = target.getBoundingClientRect();
  const box = scroller.getBoundingClientRect();
  if (fieldBox.bottom > box.bottom - margin) {
    scroller.scrollTop += fieldBox.bottom - box.bottom + margin;
  } else if (fieldBox.top < box.top + margin) {
    scroller.scrollTop -= box.top + margin - fieldBox.top;
  }
}

function useDrawerKeyboard() {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return undefined;
    const apply = () => {
      const inset = Math.max(0, Math.round(window.innerHeight - viewport.height - viewport.offsetTop));
      document.querySelectorAll(".assign-layer").forEach((layer) => {
        layer.style.setProperty("--keyboard-inset", `${inset}px`);
      });
      document.querySelectorAll(".assign-scroll").forEach(clearFooterOverlap);
      const active = document.activeElement;
      if (active instanceof Element) revealDrawerField({ target: active });
    };
    viewport.addEventListener("resize", apply);
    viewport.addEventListener("scroll", apply);
    apply();
    return () => {
      viewport.removeEventListener("resize", apply);
      viewport.removeEventListener("scroll", apply);
      document.querySelectorAll(".assign-layer").forEach((layer) => {
        layer.style.removeProperty("--keyboard-inset");
      });
    };
  }, []);
}

const SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const STATUSES = ["Assigned", "In progress", "Completed", "Pending verification", "Verified"];
const VIEWS = [
  ["active", "Active"],
  ["overdue", "Overdue"],
  ["history", "Completed"],
  ["all", "All tasks"],
  ["week", "This week"],
  ["dates", "All dates"],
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
  return visibleTaskTitle(task, scheduleRoleLabel(task?.role));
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
  orgName = companyDisplayName(),
  catalog,
  reviewTasks = [],
  onOpenWeek,
  onChange,
  onMode,
  onDay,
  onSaveRecurrence,
  assignRequest = 0,
}) {
  const [assignOpen, setAssignOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  useDrawerKeyboard();
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      document.querySelectorAll(".assign-scroll").forEach(clearFooterOverlap);
    });
    return () => cancelAnimationFrame(frame);
  }, [assignOpen, detail]);
  const [view, setView] = useState("week");
  const [allEmployees, setAllEmployees] = useState(false);
  const [filters, setFilters] = useState({ employees: [], category: "", status: "", query: "" });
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

  const allDates = view === "dates";
  const dateScope = { mode, day, weekStart, allDates };
  const scopeLabel = allDates
    ? "All dates"
    : (mode === "day" ? plannerDateLabel(weekStart, day) : (weekLabel || "This week"));

  const counts = useMemo(() => {
    const rows = library.filter((task) => !hiddenTask(task) && taskInPlannerDateScope(task, dateScope));
    return {
      active: rows.filter((task) => !due(task) && ["Assigned", "In progress"].includes(taskStatusLabel(task))).length,
      overdue: rows.filter((task) => due(task)).length,
      completed: rows.filter((task) => ["Completed", "Pending verification", "Verified"].includes(taskStatusLabel(task))).length,
    };
  }, [library, mode, day, weekStart, allDates, today, minutesNow]);

  const visible = library.filter((task) => {
    if (hiddenTask(task)) return false;
    if (!taskInPlannerDateScope(task, dateScope)) return false;
    if (view === "active" && (due(task) || !["Assigned", "In progress"].includes(taskStatusLabel(task)))) return false;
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

  useEffect(() => {
    if (!assignRequest) return;
    setSeed({ userId: "", day: String(day) });
    setAssignOpen(true);
    setDetail(null);
  }, [assignRequest]);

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
      </div>
      <p className="task-summary">
        <span>{counts.active} active</span>
        <span>{counts.overdue} overdue</span>
        <span>{counts.completed} completed or verified</span>
        <span>{scopeLabel}</span>
      </p>
      {allDates ? (
        <p className="lens-note" role="status">All dates lists every saved assignment. It is not limited to {mode === "day" ? plannerDateLabel(weekStart, day) : (weekLabel || "this week")}.</p>
      ) : null}
      {note ? <p className="lens-note" role="status">{note}</p> : null}
      {view !== "week" ? (
        <TaskLedger
          tasks={visible}
          allTasks={library}
          employees={employees}
          weekStart={weekStart}
          emptyLabel={allDates ? "Nothing in All dates." : `Nothing on ${scopeLabel}.`}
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
          {!shownEmployees.length ? <p className="quiet">{visible.length ? "No employees match this view." : "No tasks are assigned this week."}</p> : null}
        </div>
      )}
      {menu ? (
        <TaskMenu
          menu={menu}
          onEdit={() => { setDetail(menu.task); setMenu(null); }}
          onMove={() => { setDetail({ ...menu.task, intent: "move" }); setMenu(null); }}
          onCopy={() => { setDetail({ ...menu.task, intent: "copy" }); setMenu(null); }}
          onDelete={() => {
            if (menu.task?.recurring) {
              setDetail({ ...menu.task, startRemoval: true });
              setMenu(null);
              return;
            }
            removeTask(menu.task);
          }}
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
        <div className="assign-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) setDetail(null); }}>
        <TaskDetail
          task={activeTask}
          intent={detail.intent}
          startRemoval={Boolean(detail.startRemoval)}
          tasks={tasks}
          roster={library}
          employees={employees}
          entries={entries}
          weekStart={weekStart}
          onClose={() => setDetail(null)}
          onApply={apply}
          onRemove={() => removeTask(activeTask)}
          onSaveRecurrence={onSaveRecurrence}
        />
        </div>
      ) : null}
      {copyText ? <CopyScheduleDialog text={copyText} onClose={() => setCopyText("")} /> : null}
      {assignOpen ? (
        <AssignTask
          employees={employees}
          catalog={source}
          seed={seed}
          weekStart={weekStart}
          onClose={() => setAssignOpen(false)}
          onSaveRecurrence={onSaveRecurrence}
          onAdd={(additions) => {
            onChange?.([...(tasks || []), ...additions]);
            setAssignOpen(false);
          }}
        />
      ) : null}
    </section>
  );
}

function TaskLedger({ tasks, allTasks, employees, weekStart, emptyLabel = "Nothing in this view.", onOpen, onMenu, onTip, onTipEnd, onOpenWeek }) {
  if (!tasks.length) return <p className="quiet">{emptyLabel}</p>;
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
        {readOnly ? null : locked ? (
          <button type="button" className="task-menu is-details" onClick={onOpen}>Details</button>
        ) : (
          <button type="button" className="task-menu" aria-haspopup="menu" aria-label={`Actions for ${taskTitle(task)}`} onClick={onMenu}>Actions</button>
        )}
      </span>
    </div>
  );
}

function TaskMenu({ menu, onEdit, onMove, onCopy, onDelete }) {
  const model = taskActionMenu(menu.task);
  const run = { view: onEdit, edit: onEdit, move: onMove, copy: onCopy, delete: onDelete };
  return (
    <div className="context-menu" role="menu" style={{ left: menu.x, top: menu.y }} onMouseDown={(event) => event.stopPropagation()}>
      {model.items.map((item) => (
        <button
          key={item.id}
          type="button"
          role="menuitem"
          className={item.id === "delete" ? "danger" : undefined}
          disabled={!item.enabled}
          title={item.reason || undefined}
          onClick={() => { if (item.enabled) run[item.id]?.(); }}
        >
          {item.label}
        </button>
      ))}
      {model.items.filter((item) => !item.enabled && item.reason).map((item) => (
        <p key={`${item.id}-why`} className="menu-reason">{item.label} is unavailable. {item.reason}</p>
      ))}
      {model.note ? <p className="menu-reason">{model.note}</p> : null}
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
      {task.recurring ? <p>Repeats on this series.</p> : null}
      {visibleAssignmentNote(task.remarks) && visibleAssignmentNote(task.remarks) !== taskTitle(task) ? <p>Note · {visibleAssignmentNote(task.remarks)}</p> : null}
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
  const eligible = (employees || []).filter((employee) => employee.assignable !== false);
  const byId = new Map((employees || []).map((employee) => [String(employee.user_id), employee]));
  const chosen = selected.map((id) => byId.get(String(id))).filter(Boolean);
  const needle = query.trim().toLowerCase();
  const matches = eligible.filter((employee) => (
    !selected.includes(String(employee.user_id))
    && (!needle || String(employee.display_name || "").toLowerCase().includes(needle))
  ));
  function selectShown() {
    const ids = matches.map((employee) => String(employee.user_id));
    onChange([...new Set([...selected, ...ids])]);
  }
  return (
    <div className="people-picker">
      <div className="picker-head">
        <span>{label}</span>
        <span className="picker-actions">
          <button type="button" onClick={selectShown}>Select all</button>
          <button type="button" onClick={() => onChange([])}>Clear all</button>
        </span>
      </div>
      <div className="chips" aria-label="Selected employees">
        {chosen.map((employee) => (
          <button key={employee.user_id} type="button" onClick={() => onChange(selected.filter((id) => id !== String(employee.user_id)))}>
            {employee.display_name} <span aria-hidden="true">×</span>
          </button>
        ))}
        {!chosen.length ? <em>Nobody selected</em> : null}
      </div>
      <input aria-label={`Search ${label}`} placeholder="Search employees" value={query} onChange={(event) => setQuery(event.target.value)} />
      <ul className="picker-list">
        {matches.map((employee) => (
          <li key={employee.user_id}>
            <button type="button" onClick={() => onChange([...selected, String(employee.user_id)])}>{employee.display_name}</button>
          </li>
        ))}
        {!matches.length ? <li className="quiet">No eligible employees match.</li> : null}
      </ul>
    </div>
  );
}

function TaskDetail({ task, intent, startRemoval = false, tasks, roster, employees, entries, weekStart, onClose, onApply, onRemove, onSaveRecurrence }) {
  const locked = Boolean(protectionReason(task));
  const otherWeek = Boolean(task.display_week && task.display_week !== weekStart);
  const shared = sharedTask(task);
  const people = groupMembers(roster || tasks, task);
  const [placement, setPlacement] = useState(task.timing_mode === "specific_time" ? "timed" : (Number(task.estimated_minutes) > 0 ? "duration" : "anytime"));
  const timing = placement === "timed" ? "specific_time" : "anytime";
  const [start, setStart] = useState(String(task.start_time || "").slice(0, 5));
  const [end, setEnd] = useState(String(task.end_time || "").slice(0, 5));
  const [minutes, setMinutes] = useState(task.estimated_minutes || "");
  const [remarks, setRemarks] = useState(visibleAssignmentNote(task.remarks));
  const [copyPeople, setCopyPeople] = useState([]);
  const [copyDays, setCopyDays] = useState([]);
  const [moveUser, setMoveUser] = useState(String(task.user_id));
  const [moveDay, setMoveDay] = useState(String(task.day_of_week));
  const [participants, setParticipants] = useState(people.map((item) => String(item.user_id)));
  const [removalOpen, setRemovalOpen] = useState(Boolean(startRemoval));
  const [editScope, setEditScope] = useState("this");
  const draftTask = {
    ...task,
    timing_mode: timing,
    start_time: timing === "specific_time" ? start : null,
    end_time: timing === "specific_time" ? end : null,
  };
  const shiftNote = outsideShift(draftTask, entries);

  async function save(close) {
    if (locked || otherWeek || shiftNote) return;
    if (task.recurring && editScope !== "this") {
      const anchor = task.calendar_date || weekDate(weekStart, task.day_of_week);
      const result = await onSaveRecurrence?.({
        occurrence: true,
        action: editScope === "series" ? "update_series" : "update_future",
        task_code: task.role,
        calendar_date: anchor,
        week_start: weekStart,
        user_ids: [Number(task.user_id)],
        placement,
        start,
        end,
        minutes,
      });
      if (!result || result.ok === false || result.error) return;
      if (close) onClose();
      return;
    }
    const ids = shared ? new Set(people.map((item) => item.id)) : new Set([task.id]);
    let next = tasks.map((item) => (
      ids.has(item.id)
        ? {
          ...item,
          timing_mode: timing,
          start_time: timing === "specific_time" ? start : null,
          end_time: timing === "specific_time" ? end : null,
          estimated_minutes: placement === "duration" ? (Number(minutes) || null) : null,
          remarks: recurringRemarks(task.remarks, remarks),
          changed: !item.draft,
        }
        : item
    ));
    let result = { tasks: next };
    if (shared) result = setSharedParticipants(next, { ...task, ...result.tasks.find((item) => item.id === task.id) }, participants);
    next = result.tasks || next;
    if (intent === "move") result = dropTaskAssignment(next, task, shared ? task.user_id : Number(moveUser), Number(moveDay));
    if (!locked && !shared && intent === "copy") result = copyIndividual(result.tasks || next, task, copyPeople.map(Number), copyDays.map(Number));
    if (!taskChanges(tasks, result.tasks || next).length) {
      if (close) onClose();
      return;
    }
    onApply?.(result);
    if (close) onClose();
  }

  return (
    <aside className="assign-drawer" aria-label="Task detail">
      <header>
        <div>
          <h2>{taskTitle(task)}</h2>
          <p>{personName(employees, task.user_id, task.employee_name)} · {task.calendar_date || plannerDateLabel(weekStart, task.day_of_week)} · {taskStatusLabel(task)}</p>
        </div>
        <button type="button" className="btn" onClick={onClose}>{locked ? "Close" : "Cancel"}</button>
      </header>
      <div className="assign-scroll" onFocusCapture={revealDrawerField}>
      <TaskFacts task={task} tasks={roster || tasks} employees={employees} entries={entries} weekStart={task.display_week || weekStart} />
      {otherWeek ? <p className="quiet">This assignment is on another week. Open that week to edit it.</p> : null}
      {!locked && !otherWeek ? (
        <div className="lens-fields">
          <label>
            Timing
            <select aria-label="Task timing" value={placement} onChange={(event) => setPlacement(event.target.value)}>
              <option value="timed">Timed</option>
              <option value="duration">Duration only</option>
              <option value="anytime">Anytime</option>
            </select>
          </label>
          {placement === "timed" ? (
            <>
              <label>Start <input aria-label="Task start" type="time" step="900" value={start} onChange={(event) => setStart(event.target.value)} /></label>
              <label>End <input aria-label="Task end" type="time" step="900" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
            </>
          ) : placement === "duration" ? (
            <label>Allocated minutes <input aria-label="Estimated minutes" type="number" min="1" max="720" step="1" value={minutes} onChange={(event) => setMinutes(event.target.value)} /></label>
          ) : (
            <p className="quiet">Anytime work has no allocated minutes and does not reduce productive hours.</p>
          )}
          {String(task.remarks || "").startsWith("recurring:") ? <p className="quiet">Repeats on this series.</p> : (
            <label>Note <textarea aria-label="Assignment note" rows={3} value={remarks} onChange={(event) => setRemarks(event.target.value)} /></label>
          )}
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
      {task.recurring && !locked && !otherWeek && intent !== "move" && intent !== "copy" ? (
        <div role="group" aria-label="Edit scope">
          <h3>Which dates</h3>
          {[
            ["this", "This date only. Later dates, and every other employee, stay on the series time."],
            ["future", "This employee from this date forward, including weeks opened later. Other employees keep the series time. Completed work stays."],
            ["series", "Every employee on this series, including weeks opened later. A personal future time is replaced. Completed work stays."],
          ].map(([value, copy]) => (
            <label key={value} className="scope-choice">
              <input type="radio" name="edit-scope" checked={editScope === value} onChange={() => setEditScope(value)} />
              <span>{copy}</span>
            </label>
          ))}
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
      </div>
      <footer>
        {locked || otherWeek ? <button type="button" className="btn" onClick={onClose}>Close</button> : (
          <>
            <button type="button" className="btn primary" disabled={Boolean(shiftNote)} onClick={() => save(true)}>Save</button>
            <button type="button" className="btn" onClick={onClose}>Cancel</button>
            <button type="button" className="btn danger" onClick={() => setRemovalOpen(true)}>Delete</button>
          </>
        )}
      </footer>
      {removalOpen ? (
        <RemovalDialog
          task={task}
          tasks={roster || tasks}
          employees={employees}
          weekStart={weekStart}
          onClose={() => setRemovalOpen(false)}
          onRemoveDraft={() => { onRemove(); setRemovalOpen(false); }}
          onRemoved={() => { setRemovalOpen(false); onClose(); }}
          onSaveRecurrence={onSaveRecurrence}
        />
      ) : null}
    </aside>
  );
}

function RemovalDialog({ task, tasks, employees, weekStart, onClose, onRemoveDraft, onRemoved, onSaveRecurrence }) {
  const [scope, setScope] = useState(task.recurring ? "remove_occurrence" : "draft");
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const name = personName(employees, task.user_id, task.employee_name);
  const anchor = task.calendar_date || weekDate(weekStart, task.day_of_week);
  const mine = (tasks || []).filter((item) => (
    item.role === task.role
    && Number(item.user_id) === Number(task.user_id)
    && String(item.remarks || "").startsWith("recurring:")
  ));
  const future = mine.filter((item) => (item.calendar_date || "") >= anchor && !protectionReason(item));
  const protectedCount = mine.filter((item) => protectionReason(item)).length;
  const others = new Set((tasks || []).filter((item) => item.role === task.role && Number(item.user_id) !== Number(task.user_id)).map((item) => item.user_id)).size;

  async function loadPreview(next) {
    setScope(next);
    setError("");
    if (next === "draft" || !onSaveRecurrence) {
      setPreview(null);
      return;
    }
    const result = await onSaveRecurrence({
      occurrence: true,
      preview: true,
      action: next,
      task_code: task.role,
      recurrence_key: task.recurrence_key || String(task.remarks || "").replace(/^recurring:/, ""),
      calendar_date: anchor,
      week_start: weekStart,
      user_ids: [Number(task.user_id)],
    });
    if (result?.ok === false || result?.error) {
      setError(result?.error || "This scope could not be checked.");
      setPreview(null);
      return;
    }
    setPreview(result);
  }

  useEffect(() => {
    if (task.recurring) loadPreview("remove_occurrence");
  }, []);

  const localCopy = {
    draft: `Delete this one-time assignment for ${name} on ${formatWeekdayDate(anchor) || anchor}. It stays in the draft until you save the week.`,
    remove_occurrence: `This removes ${name}'s assignment on ${formatWeekdayDate(anchor) || anchor} only. Later dates stay. Completed work stays in history.`,
    remove_future: `This removes ${future.length} open assignment${future.length === 1 ? "" : "s"} for ${name} on or after ${formatWeekdayDate(anchor) || anchor}. ${protectedCount} completed or in-progress record${protectedCount === 1 ? "" : "s"} stay. ${others ? "Other employees on this task stay assigned." : "No other employee is on this task."}`,
    remove_series: `This stops the repeating task for ${name}. ${protectedCount} completed or in-progress record${protectedCount === 1 ? "" : "s"} stay in history. ${others ? "Other employees keep their own assignments." : "No other employee is on this task."} Future dates are not generated again.`,
  };
  const serverNote = preview
    ? ` ${preview.remove_count} open assignment${preview.remove_count === 1 ? "" : "s"} can be removed. ${preview.protected_count} protected record${preview.protected_count === 1 ? "" : "s"} stay.`
    : "";
  const retireNote = preview && preview.rule_active_after === false
    ? " This is the last employee on the series. Removing them stops the repeating rule, and later weeks are not generated."
    : "";

  return (
    <div className="ops-dialog-back">
      <form className="ops-dialog" onSubmit={async (event) => {
        event.preventDefault();
        if (scope === "draft") {
          onRemoveDraft();
          return;
        }
        const result = await onSaveRecurrence({
          occurrence: true,
          action: scope,
          task_code: task.role,
          recurrence_key: task.recurrence_key || String(task.remarks || "").replace(/^recurring:/, ""),
          calendar_date: anchor,
          week_start: weekStart,
          user_ids: [Number(task.user_id)],
        });
        if (result?.ok === false || result?.error) {
          setError(result?.error || "The assignment was not removed.");
          return;
        }
        if (onRemoved) onRemoved();
        else onClose();
      }}>
        <h2>{task.recurring ? "Remove a repeating assignment" : "Delete this assignment?"}</h2>
        {task.recurring ? (
          <div role="group" aria-label="Removal scope">
            {[
              ["remove_occurrence", "This occurrence only"],
              ["remove_future", "This and future occurrences"],
              ["remove_series", "Entire series"],
            ].map(([value, label]) => (
              <label key={value} className="scope-choice">
                <input type="radio" name="removal-scope" checked={scope === value} onChange={() => loadPreview(value)} />
                <span>{label}</span>
              </label>
            ))}
          </div>
        ) : null}
        <p>{localCopy[scope]}{serverNote}{retireNote}</p>
        {error ? <p className="ops-warn">{error}</p> : null}
        <div className="dialog-actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn danger">Remove</button>
        </div>
      </form>
    </div>
  );
}

function AssignTask({ employees, catalog, seed, weekStart, onClose, onAdd, onSaveRecurrence }) {
  const eligibleSeed = (employees || []).some((employee) => String(employee.user_id) === String(seed?.userId) && employee.assignable !== false);
  const [people, setPeople] = useState(eligibleSeed && seed?.userId ? [String(seed.userId)] : []);
  const [days, setDays] = useState(seed?.day ? [String(seed.day)] : ["1"]);
  const [role, setRole] = useState("");
  const [category, setCategory] = useState("intra_day");
  const [placement, setPlacement] = useState("anytime");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [minutes, setMinutes] = useState("");
  const [sharing, setSharing] = useState("individual");
  const [query, setQuery] = useState("");
  const [frequency, setFrequency] = useState("once");
  const [timesPerWeek, setTimesPerWeek] = useState("3");
  const [startDate, setStartDate] = useState(weekDate(weekStart, seed?.day || 1));
  const [endDate, setEndDate] = useState("");
  const [noEnd, setNoEnd] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    const field = document.querySelector(
      '[aria-label="Assign task"] [aria-label="Estimated minutes"], [aria-label="Assign task"] [aria-label="Planned end"], [aria-label="Assign task"] [aria-label="Series end"]',
    );
    if (field) revealDrawerField({ target: field });
  }, [placement, frequency, noEnd]);
  const choices = (catalog || []).filter((item) => (
    item.uses_time_slots === false
    && item.active !== false
    && item.company_defined === true
    && `${item.name || ""} ${item.code || ""}`.toLowerCase().includes(query.trim().toLowerCase())
  ));

  async function submit(event) {
    event.preventDefault();
    const built = buildAssignmentDrafts({
      people,
      days: frequency === "daily" ? ["1"] : days,
      role,
      category,
      placement,
      start,
      end,
      minutes,
      sharing,
    });
    if (built.error) {
      setError(built.error);
      return;
    }
    setError("");
    if (frequency === "once") {
      onAdd(built.tasks);
      return;
    }
    if (!onSaveRecurrence) {
      setError("Recurrence cannot be saved from this screen.");
      return;
    }
    if (!startDate) {
      setError("Choose the date this repetition starts.");
      return;
    }
    const openWeek = frequency === "times_per_week" || frequency === "ongoing";
    const weekdays = frequency === "daily" ? [0, 1, 2, 3, 4, 5, 6] : days.map(Number);
    if (!openWeek && !weekdays.length) {
      setError("Choose at least one weekday.");
      return;
    }
    const weeklyCount = Math.max(1, Math.round(Number(timesPerWeek) || 1));
    if (frequency === "times_per_week" && !Number.isInteger(weeklyCount)) {
      setError("Choose how many times this task is required each week.");
      return;
    }
    let result;
    try {
      result = await onSaveRecurrence(recurrencePayload({
        taskCode: role,
        weekStart,
        weekdays,
        start: startDate,
        end: noEnd ? "" : endDate,
        people,
        sharing,
        placement,
        minutes,
        startTime: start,
        endTime: end,
        frequency,
        timesPerWeek: weeklyCount,
      }));
    } catch (err) {
      setError(err?.message || "The recurring assignment was not saved.");
      return;
    }
    if (!result || result.ok === false || result.error) {
      setError(result?.error || "The recurring assignment was not saved.");
      return;
    }
    onClose();
  }

  const preview = recurrencePreview({
    frequency,
    weekdays: frequency === "daily" ? [0, 1, 2, 3, 4, 5, 6] : days.map(Number),
    start: frequency === "once" ? "" : startDate,
    end: frequency === "once" || noEnd ? "" : endDate,
    today: businessTodayYmd(),
    anchor: weekStart,
    dates: frequency === "once" ? days.map((value) => weekDate(weekStart, Number(value))).filter(Boolean) : [],
    timesPerWeek,
  });

  function setAllDays() {
    setDays(DAY_ORDER.map(String));
  }

  return (
    <div className="assign-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <form className="assign-drawer" role="dialog" aria-label="Assign task" onSubmit={submit}>
        <header>
          <div>
            <p className="eyebrow">Operations Planner</p>
            <h2>Assign task</h2>
          </div>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
        </header>
        <div className="assign-scroll" onFocusCapture={revealDrawerField}>
          {error ? <p className="note" role="alert">{error}</p> : null}
          <section>
            <h3>Task</h3>
            <label>
              Category
              <select aria-label="Task category" value={category} onChange={(event) => { setCategory(event.target.value); setRole(""); }}>
                {DEFAULT_CATEGORY_TABS.map((item) => <option key={item.code} value={item.code}>{item.name}</option>)}
              </select>
            </label>
            <label>
              Find a task
              <input aria-label="Find a task" placeholder="Search tasks" value={query} onChange={(event) => setQuery(event.target.value)} />
            </label>
            <ul className="picker-list" aria-label="Task">
              {choices.map((item) => (
                <li key={item.code}>
                  <button type="button" aria-pressed={role === item.code} onClick={() => setRole(item.code)}>
                    {item.name || scheduleRoleLabel(item.code)}
                  </button>
                </li>
              ))}
              {!choices.length ? <li className="quiet">No tasks match.</li> : null}
            </ul>
          </section>
          <section>
            <h3>Employees</h3>
            <div className="choice-row" role="group" aria-label="Assignment kind">
              <button type="button" aria-pressed={sharing === "individual"} onClick={() => setSharing("individual")}>Individual</button>
              <button type="button" aria-pressed={sharing === "shared"} onClick={() => setSharing("shared")}>Shared</button>
            </div>
            <PeoplePicker label="Employees" employees={employees} selected={people} onChange={setPeople} />
          </section>
          <section>
            <h3>When</h3>
            <div className="choice-row" role="group" aria-label="Task timing">
              <button type="button" aria-pressed={placement === "timed"} onClick={() => setPlacement("timed")}>Timed</button>
              <button type="button" aria-pressed={placement === "duration"} onClick={() => setPlacement("duration")}>Duration only</button>
              <button type="button" aria-pressed={placement === "anytime"} onClick={() => setPlacement("anytime")}>Anytime</button>
            </div>
            {placement === "timed" ? (
              <div className="time-pair">
                <label>Start <input aria-label="Planned start" type="time" step="900" value={start} onChange={(event) => setStart(event.target.value)} /></label>
                <label>End <input aria-label="Planned end" type="time" step="900" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
              </div>
            ) : null}
            {placement === "duration" ? (
              <label>
                Allocated minutes
                <input aria-label="Estimated minutes" type="number" min="1" max="720" step="1" value={minutes} onChange={(event) => setMinutes(event.target.value)} />
              </label>
            ) : null}
            {placement === "anytime" ? <p className="quiet">No allocated minutes. Productive hours stay unchanged.</p> : null}
            {frequency === "times_per_week" || frequency === "ongoing" ? (
              <p className="quiet">No fixed day. A time or duration is recorded on each completion. It is not deducted from a guessed day.</p>
            ) : null}
          </section>
          <section>
            <h3>Repeat and dates</h3>
            <div className="choice-row" role="group" aria-label="Repeat">
              <button type="button" aria-pressed={frequency === "once"} onClick={() => setFrequency("once")}>One time</button>
              <button type="button" aria-pressed={frequency === "daily"} onClick={() => setFrequency("daily")}>Every day</button>
              <button type="button" aria-pressed={frequency === "weekly"} onClick={() => setFrequency("weekly")}>Every week</button>
              <button type="button" aria-pressed={frequency === "times_per_week"} onClick={() => setFrequency("times_per_week")}>X times per week</button>
              <button type="button" aria-pressed={frequency === "ongoing"} onClick={() => setFrequency("ongoing")}>Ongoing</button>
            </div>
            {frequency === "times_per_week" ? (
              <label>
                Completions required each week
                <input
                  aria-label="Times per week"
                  type="number"
                  min="1"
                  step="1"
                  value={timesPerWeek}
                  onChange={(event) => setTimesPerWeek(event.target.value)}
                />
              </label>
            ) : null}
            {frequency === "ongoing" ? (
              <p className="quiet">The task stays on the active list until you stop it, remove it, or its end date arrives. Each completion is a separate record.</p>
            ) : null}
            {frequency === "once" ? (
              <>
                <p className="quiet">Choose the dates in this week. This does not create a repeating series.</p>
                <div className="day-picks" role="group" aria-label="Assignment dates">
                  {DAY_ORDER.map((value) => (
                    <button key={value} type="button" aria-pressed={days.includes(String(value))} onClick={() => setDays((current) => toggleValue(current, value))}>
                      {SHORT[value]} {weekDate(weekStart, value).slice(8)}
                    </button>
                  ))}
                </div>
              </>
            ) : null}
            {frequency === "weekly" ? (
              <>
                <div className="picker-head">
                  <span>Weekdays</span>
                  <span className="picker-actions">
                    <button type="button" onClick={setAllDays}>Select all</button>
                    <button type="button" onClick={() => setDays([])}>Clear all</button>
                  </span>
                </div>
                <div className="day-picks" role="group" aria-label="Weekdays">
                  {DAY_ORDER.map((value) => (
                    <button key={value} type="button" aria-pressed={days.includes(String(value))} onClick={() => setDays((current) => toggleValue(current, value))}>
                      {SHORT[value]}
                    </button>
                  ))}
                </div>
              </>
            ) : null}
            {frequency !== "once" ? (
              <>
                <label>
                  Starts
                  <input aria-label="Series start" type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} />
                </label>
                <label className="check">
                  <input type="checkbox" checked={noEnd} onChange={(event) => setNoEnd(event.target.checked)} /> No end date
                </label>
                {noEnd ? <p className="quiet">No end date means the rule continues until you stop it. Saving writes the current, previous, next, and opened weeks. Opening a later week writes that week. It does not create an endless list of rows today.</p> : null}
                {noEnd ? null : (
                  <label>
                    Ends
                    <input aria-label="Series end" type="date" value={endDate} onChange={(event) => setEndDate(event.target.value)} />
                  </label>
                )}
              </>
            ) : null}
          </section>
          <section aria-label="Assignment preview">
            <h3>Preview</h3>
            <p>{preview.sentence}</p>
            <p className="quiet">{preview.detail}</p>
            {preview.dates.length ? <p className="quiet">{preview.dates.slice(0, 8).map(formatWeekdayDate).join("; ")}{preview.dates.length > 8 ? ` and ${preview.dates.length - 8} more` : ""}</p> : null}
          </section>
        </div>
        <footer>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn primary">{frequency === "once" ? "Add to draft" : "Save recurring assignment"}</button>
        </footer>
      </form>
    </div>
  );
}
