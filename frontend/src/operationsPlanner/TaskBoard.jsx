import { useEffect, useState } from "react";
import { DEFAULT_CATEGORY_TABS } from "../components/tasks/taskDashboardLabels";
import { scheduleRoleCatalog, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { TASK_TIMING, TASK_TIMING_OPTIONS } from "../components/weeklySchedule/weeklyScheduleTaskTiming";
import { DAY_ORDER } from "./plannerModel";
import { copyTaskAssignments, moveTaskTo } from "./plannerGeometry";
import { taskScheduleText, taskTimingText } from "./plannerClipboard";
import { hiddenTask, historyTask, lockedTask, sharedTask, taskStatusLabel } from "./plannerTaskStatus";
import CopyScheduleDialog from "./CopyScheduleDialog";

const SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const STATUSES = ["Assigned", "In progress", "Completed", "Pending verification", "Verified"];

function personName(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
}

function taskTitle(task) {
  return scheduleRoleLabel(task?.role) || "Task";
}

function participants(tasks, task) {
  if (!task?.assignment_group_id) return [task];
  return (tasks || []).filter((item) => (
    !hiddenTask(item)
    && item.assignment_group_id === task.assignment_group_id
    && Number(item.day_of_week) === Number(task.day_of_week)
  ));
}

function toggleValue(list, value) {
  const text = String(value);
  return list.includes(text) ? list.filter((item) => item !== text) : [...list, text];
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
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [showCompleted, setShowCompleted] = useState(false);
  const [groupBy, setGroupBy] = useState("employee");
  const [filters, setFilters] = useState({
    employees: [],
    tasks: [],
    statuses: [],
    timing: "",
    sharing: "",
    query: "",
  });
  const [detail, setDetail] = useState(null);
  const [menu, setMenu] = useState(null);
  const [note, setNote] = useState("");
  const [copied, setCopied] = useState(false);
  const [copyText, setCopyText] = useState("");
  const [seed, setSeed] = useState(null);
  const days = mode === "day" ? [Number(day)] : DAY_ORDER;
  const source = catalog && catalog.length ? catalog : scheduleRoleCatalog();

  useEffect(() => {
    if (!menu) return undefined;
    function close() { setMenu(null); }
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [menu]);

  const visible = (tasks || []).filter((task) => {
    if (hiddenTask(task)) return false;
    if (!showCompleted && taskStatusLabel(task) === "Completed") return false;
    if (!days.includes(Number(task.day_of_week))) return false;
    if (filters.employees.length && !filters.employees.includes(String(task.user_id))) return false;
    if (filters.tasks.length && !filters.tasks.includes(String(task.role))) return false;
    if (filters.statuses.length && !filters.statuses.includes(taskStatusLabel(task))) return false;
    const timed = task.timing_mode === "specific_time" && task.start_time;
    if (filters.timing === "timed" && !timed) return false;
    if (filters.timing === "duration" && timed) return false;
    if (filters.sharing === "shared" && !sharedTask(task)) return false;
    if (filters.sharing === "individual" && sharedTask(task)) return false;
    if (filters.query) {
      const blob = `${taskTitle(task)} ${personName(employees, task.user_id)}`.toLowerCase();
      if (!blob.includes(filters.query.toLowerCase())) return false;
    }
    return true;
  });

  function openAssign(employeeId, dayOfWeek) {
    setSeed({
      userId: employeeId ? String(employeeId) : "",
      day: Number.isFinite(Number(dayOfWeek)) ? String(dayOfWeek) : String(day),
    });
    setAssignOpen(true);
    setDetail(null);
  }

  function dropTask(event, userId, dayOfWeek) {
    event.preventDefault();
    const payload = event.dataTransfer.getData("text/plain");
    if (!payload.startsWith("task|")) return;
    const sourceTask = (tasks || []).find((task) => String(task.id) === payload.slice(5));
    if (!sourceTask) return;
    const placed = moveTaskTo(tasks, sourceTask, userId, dayOfWeek);
    if (placed.note) setNote(placed.note);
    else if (placed.tasks !== tasks) {
      setNote("");
      onChange?.(placed.tasks);
    }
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
      groupBy,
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
    if (lockedTask(task) || historyTask(task)) {
      setNote("Completed work stays on the original assignment.");
      return;
    }
    onChange?.((tasks || []).map((item) => (
      item === task || item.id === task.id ? { ...item, remove: true } : item
    )).filter((item) => !(item.draft && item.remove)));
    setDetail(null);
    setMenu(null);
  }

  const taskChoices = [...new Set((tasks || []).filter((task) => !hiddenTask(task)).map((task) => task.role))].filter(Boolean);

  return (
    <section className="lens-board" aria-label="Tasks">
      <div className="lens-toolbar">
        <div className="seg" role="group" aria-label="Day or week">
          <button type="button" aria-pressed={mode === "day"} onClick={() => onMode?.("day")}>Day</button>
          <button type="button" aria-pressed={mode === "week"} onClick={() => onMode?.("week")}>Week</button>
        </div>
        <button type="button" className="btn primary" onClick={() => openAssign()}>+ Assign Task</button>
        <details className="lens-more">
          <summary>More</summary>
          <div className="lens-more-panel">
            <div className="seg" role="group" aria-label="Group tasks">
              <button type="button" aria-pressed={groupBy === "employee"} onClick={() => setGroupBy("employee")}>By Employee</button>
              <button type="button" aria-pressed={groupBy === "task"} onClick={() => setGroupBy("task")}>By Task</button>
            </div>
            <button type="button" className="btn" aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}>Filters</button>
            <label className="check">
              <input type="checkbox" checked={showCompleted} onChange={(event) => setShowCompleted(event.target.checked)} />
              Show Completed
            </label>
            <button type="button" className="btn" onClick={copySchedule}>{copied ? "Copied" : "Copy Schedule"}</button>
          </div>
        </details>
      </div>
      {weekLabel ? <p className="lens-when">{weekLabel}</p> : null}
      {filtersOpen ? (
        <div className="lens-filters">
          <input aria-label="Search tasks" placeholder="Search" value={filters.query} onChange={(event) => setFilters({ ...filters, query: event.target.value })} />
          <select aria-label="Timing filter" value={filters.timing} onChange={(event) => setFilters({ ...filters, timing: event.target.value })}>
            <option value="">Timed and duration</option>
            <option value="timed">Timed</option>
            <option value="duration">Duration only</option>
          </select>
          <select aria-label="Sharing filter" value={filters.sharing} onChange={(event) => setFilters({ ...filters, sharing: event.target.value })}>
            <option value="">Individual and shared</option>
            <option value="individual">Individual</option>
            <option value="shared">Shared</option>
          </select>
          <fieldset>
            <legend>Employee</legend>
            {employees.map((employee) => (
              <label key={employee.user_id}>
                <input type="checkbox" checked={filters.employees.includes(String(employee.user_id))} onChange={() => setFilters({ ...filters, employees: toggleValue(filters.employees, employee.user_id) })} />
                {employee.display_name}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>Task</legend>
            {taskChoices.map((role) => (
              <label key={role}>
                <input type="checkbox" checked={filters.tasks.includes(role)} onChange={() => setFilters({ ...filters, tasks: toggleValue(filters.tasks, role) })} />
                {scheduleRoleLabel(role)}
              </label>
            ))}
          </fieldset>
          <fieldset>
            <legend>Status</legend>
            {STATUSES.map((status) => (
              <label key={status}>
                <input type="checkbox" checked={filters.statuses.includes(status)} onChange={() => setFilters({ ...filters, statuses: toggleValue(filters.statuses, status) })} />
                {status}
              </label>
            ))}
          </fieldset>
          <button type="button" className="btn" onClick={() => setFilters({ employees: [], tasks: [], statuses: [], timing: "", sharing: "", query: "" })}>Clear</button>
        </div>
      ) : null}
      {note ? <p className="lens-note" role="status">{note}</p> : null}
      {groupBy === "employee" ? (
        <div className={`plan-grid ${mode}`} role="table" aria-label={mode === "day" ? "Tasks for the day" : "Tasks for the week"}>
          <div className="plan-head" role="row">
            <span>Employee</span>
            {days.map((value) => (
              <button key={value} type="button" onClick={() => { onDay?.(value); onMode?.("day"); }}>{SHORT[value]}</button>
            ))}
          </div>
          {employees.map((employee) => (
            <div className="plan-row" role="row" key={employee.user_id}>
              <strong>{employee.display_name}</strong>
              {days.map((value) => {
                const mine = visible.filter((task) => Number(task.user_id) === Number(employee.user_id) && Number(task.day_of_week) === Number(value));
                return (
                  <div
                    key={value}
                    className="plan-cell"
                    onDragOver={(event) => event.preventDefault()}
                    onDrop={(event) => dropTask(event, Number(employee.user_id), Number(value))}
                  >
                    {mine.map((task) => (
                      <TaskCard
                        key={task.id || `${task.role}-${task.user_id}`}
                        task={task}
                        tasks={tasks}
                        employees={employees}
                        onOpen={() => { setDetail(task); setNote(""); }}
                        onMenu={(event) => {
                          event.preventDefault();
                          event.stopPropagation();
                          setMenu({ x: event.clientX, y: event.clientY, task });
                        }}
                      />
                    ))}
                    <button type="button" className="cell-add" aria-label={`Assign a task to ${employee.display_name} on ${SHORT[value]}`} onClick={() => openAssign(employee.user_id, value)}>+</button>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      ) : (
        <div className="task-groups" aria-label="Tasks grouped by task">
          {[...new Set(visible.map((task) => (sharedTask(task) ? `shared:${task.assignment_group_id}:${task.day_of_week}` : `solo:${task.id}`)))].map((key) => {
            const items = visible.filter((task) => (sharedTask(task) ? `shared:${task.assignment_group_id}:${task.day_of_week}` : `solo:${task.id}`) === key);
            const task = items[0];
            if (!task) return null;
            return (
              <TaskCard
                key={key}
                task={task}
                tasks={tasks}
                employees={employees}
                showPeople
                onOpen={() => setDetail(task)}
                onMenu={(event) => {
                  event.preventDefault();
                  setMenu({ x: event.clientX, y: event.clientY, task });
                }}
              />
            );
          })}
          {!visible.length ? <p className="quiet">No tasks for this view.</p> : null}
        </div>
      )}
      {menu ? (
        <div className="context-menu" role="menu" style={{ left: menu.x, top: menu.y }} onMouseDown={(event) => event.stopPropagation()}>
          <button type="button" role="menuitem" onClick={() => { setDetail(menu.task); setMenu(null); }}>Open</button>
          {sharedTask(menu.task) || lockedTask(menu.task) || historyTask(menu.task) ? null : (
            <>
              <button type="button" role="menuitem" onClick={() => { setDetail({ ...menu.task, intent: "copy" }); setMenu(null); }}>Copy</button>
              <button type="button" role="menuitem" onClick={() => { setDetail({ ...menu.task, intent: "move" }); setMenu(null); }}>Move</button>
              <button type="button" role="menuitem" onClick={() => removeTask(menu.task)}>Delete</button>
            </>
          )}
        </div>
      ) : null}
      {detail ? (
        <TaskDetail
          task={(tasks || []).find((item) => item.id === detail.id) || detail}
          intent={detail.intent}
          tasks={tasks}
          employees={employees}
          entries={entries}
          onClose={() => setDetail(null)}
          onChange={onChange}
          onNote={setNote}
          onRemove={() => removeTask(detail)}
        />
      ) : null}
      {copyText ? <CopyScheduleDialog text={copyText} onClose={() => setCopyText("")} /> : null}
      {assignOpen ? (
        <AssignTask
          employees={employees}
          catalog={source}
          tasks={visible}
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

function TaskCard({ task, tasks, employees, showPeople = false, onOpen, onMenu }) {
  const locked = lockedTask(task) || historyTask(task);
  const shared = sharedTask(task);
  const names = participants(tasks, task).map((item) => personName(employees, item.user_id));
  return (
    <button
      type="button"
      className={`task-card${locked ? " is-locked" : ""}${shared ? " is-shared" : ""}`}
      draggable={!locked && !shared}
      aria-label={`${taskTitle(task)}, ${taskTimingText(task)}, ${shared ? "Shared" : "Individual"}, ${taskStatusLabel(task)}`}
      title={shared ? "A shared activity stays with its group. Drag is off so the checklist is not rewritten." : taskStatusLabel(task)}
      onDragStart={(event) => {
        if (locked || shared) {
          event.preventDefault();
          return;
        }
        event.dataTransfer.setData("text/plain", `task|${task.id}`);
        event.dataTransfer.effectAllowed = "move";
      }}
      onClick={onOpen}
      onContextMenu={onMenu}
      onKeyDown={(event) => {
        if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) onMenu(event);
      }}
    >
      <strong>{taskTitle(task)}</strong>
      <span>{taskTimingText(task)}</span>
      <span className="task-meta">{shared ? "Shared" : "Individual"} · {taskStatusLabel(task)}</span>
      {showPeople || shared ? <span className="task-meta">{names.join(", ")}</span> : null}
    </button>
  );
}

function TaskDetail({ task, intent, tasks, employees, entries, onClose, onChange, onNote, onRemove }) {
  const locked = lockedTask(task) || historyTask(task);
  const shared = sharedTask(task);
  const people = participants(tasks, task);
  const groupLabels = [...new Set(people.map((item) => taskStatusLabel(item)))];
  const groupStatus = groupLabels.length <= 1 ? (groupLabels[0] || taskStatusLabel(task)) : "Mixed";
  const sharedLocked = shared && people.some((item) => lockedTask(item) || historyTask(item));
  const [copyPeople, setCopyPeople] = useState([]);
  const [copyDays, setCopyDays] = useState([]);
  const [moveUser, setMoveUser] = useState(String(task.user_id));
  const [moveDay, setMoveDay] = useState(String(task.day_of_week));
  const conflicts = [];
  if (task.timing_mode === "specific_time" && task.start_time) {
    const shifts = (entries || []).filter((entry) => Number(entry.user_id) === Number(task.user_id) && Number(entry.day_of_week) === Number(task.day_of_week));
    if (!shifts.length) conflicts.push("Outside a scheduled shift");
  }

  function patch(next) {
    if (locked) return;
    onChange?.(tasks.map((item) => (item.id === task.id ? { ...item, ...next, changed: !item.draft } : item)));
  }

  function copy() {
    const result = copyTaskAssignments(tasks, task, copyPeople.map(Number), copyDays.map(Number));
    if (result.refused) onNote?.(result.refused);
    else onChange?.(result.tasks);
    onClose();
  }

  function move() {
    const placed = moveTaskTo(tasks, task, Number(moveUser), Number(moveDay));
    if (placed.note) onNote?.(placed.note);
    else onChange?.(placed.tasks);
    onClose();
  }

  return (
    <aside className="lens-detail" aria-label="Task detail">
      <header>
        <h2>{taskTitle(task)}</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <p>{taskTimingText(task)} · {shared ? "Shared" : "Individual"} · {SHORT[Number(task.day_of_week)]}</p>
      {shared ? (
        <div>
          <h3>Participants</h3>
          <p>Group status · {groupStatus}</p>
          <ul>
            {people.map((item) => (
              <li key={item.id || item.user_id}>{personName(employees, item.user_id)} · {taskStatusLabel(item)}</li>
            ))}
          </ul>
          <p className="quiet">Shared activity. Copy, move, and delete stay off.</p>
        </div>
      ) : <p>{personName(employees, task.user_id)}</p>}
      {conflicts.map((line) => <p key={line} className="lens-note">{line}</p>)}
      {locked ? <p className="quiet">This record is read-only.</p> : shared ? null : (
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
        </div>
      )}
      {!locked && !shared && !sharedLocked && intent === "copy" ? (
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
          <button type="button" className="btn" onClick={copy}>Copy task</button>
        </div>
      ) : null}
      {!locked && !shared && !sharedLocked && intent === "move" ? (
        <div className="lens-fields">
          <h3>Move</h3>
          <select aria-label="Move to employee" value={moveUser} onChange={(event) => setMoveUser(event.target.value)}>
            {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
          </select>
          <select aria-label="Move to day" value={moveDay} onChange={(event) => setMoveDay(event.target.value)}>
            {DAY_ORDER.map((value) => <option key={value} value={value}>{SHORT[value]}</option>)}
          </select>
          <button type="button" className="btn" onClick={move}>Move task</button>
        </div>
      ) : null}
      {locked || shared || sharedLocked ? null : <button type="button" className="btn danger" onClick={onRemove}>Delete</button>}
    </aside>
  );
}

function AssignTask({ employees, catalog, tasks, seed, onClose, onAdd }) {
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
        <h2>Assign task</h2>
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
      <p className="quiet">{tasks.length ? "The assignment stays in the draft until Save." : "Nothing is saved until Save."}</p>
      <button type="submit" className="btn primary">Add to draft</button>
    </form>
  );
}
