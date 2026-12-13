import { useEffect, useMemo, useState } from "react";
import { formatWeekdayDate } from "./plannerRecurrence";
import { plannerStandingAction, plannerTaskKind, plannerWeeklyProgress } from "./plannerTaskSections";
import { taskStatusLabel } from "./plannerTaskStatus";

function recurrenceFields(task) {
  const recurrence = task.recurrence || {};
  const window = recurrence.time_window ?? task.time_window;
  const minutes = recurrence.allocated_minutes ?? task.allocated_minutes;
  return {
    count: String(plannerWeeklyProgress(task).required ?? ""),
    effectiveEnd: String(recurrence.effective_end ?? task.effective_end ?? ""),
    timing: window?.start && window?.end ? "timed" : Number(minutes) > 0 ? "duration" : "anytime",
    start: String(window?.start ?? "").slice(0, 5),
    end: String(window?.end ?? "").slice(0, 5),
    minutes: String(minutes ?? ""),
  };
}

export default function StandingTaskDetail({
  task, title, name, intent, weekStart, history, onOpenHistory, onClose, onFocusCapture, onSaveRecurrence,
}) {
  const weekly = plannerTaskKind(task) === "times_per_week";
  const { completed, required } = plannerWeeklyProgress(task);
  const original = recurrenceFields(task);
  const [values, setValues] = useState(original);
  const [mode, setMode] = useState(intent || "details");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(null);
  const historicalWeek = Boolean(task.display_week && task.display_week !== weekStart);
  const removal = mode === "stop" || mode === "remove";
  const action = mode === "stop" ? "remove_future" : "remove_series";
  const removalRequest = useMemo(() => plannerStandingAction(task, weekStart, action), [task, weekStart, action]);
  const canManage = Boolean(onSaveRecurrence) && !historicalWeek && !task.unassigned_occurrence && task.recurrence_active !== false;

  useEffect(() => {
    if (!removal || !canManage) return undefined;
    let cancelled = false;
    async function check() {
      try {
        const result = await onSaveRecurrence({ ...removalRequest, preview: true });
        if (cancelled) return;
        if (!result || result.ok === false || result.error) {
          setError(result?.error || "Could not check which assignments will be affected.");
          return;
        }
        setPreview(result);
      } catch (err) {
        if (!cancelled) setError(err?.message || "Could not check which assignments will be affected.");
      }
    }
    check();
    return () => { cancelled = true; };
  }, [removal, canManage, removalRequest, onSaveRecurrence]);

  function choose(next) {
    setMode(next);
    setValues(original);
    setError("");
    setPreview(null);
  }

  function field(key, value) {
    setValues((current) => ({ ...current, [key]: value }));
  }

  async function submit(event) {
    event.preventDefault();
    if (!canManage || pending || (removal && !preview)) return;
    let body;
    if (removal) {
      body = removalRequest;
    } else if (mode === "timing") {
      if (values.timing === "timed" && (!values.start || !values.end || values.end <= values.start)) {
        setError("Enter a preferred start and a later end.");
        return;
      }
      body = plannerStandingAction(task, weekStart, "update_future", {
        placement: values.timing,
        start: values.start,
        end: values.end,
        minutes: values.minutes,
      });
    } else {
      const changes = {};
      if (weekly && values.count !== original.count) changes.weekly_frequency = Number(values.count);
      if (values.effectiveEnd !== original.effectiveEnd) changes.effective_end = values.effectiveEnd || null;
      if (!Object.keys(changes).length) {
        choose("details");
        return;
      }
      body = plannerStandingAction(task, weekStart, "future", { recurrence: changes });
    }
    setPending(true);
    setError("");
    try {
      const result = await onSaveRecurrence(body);
      if (!result || result.ok === false || result.error) {
        setError(result?.error || "The repeating task was not changed.");
        return;
      }
      onClose();
    } catch (err) {
      setError(err?.message || "The repeating task was not changed.");
    } finally {
      setPending(false);
    }
  }

  return (
    <aside className="assign-drawer" aria-label="Repeating task details">
      <header>
        <div>
          <h2>{title}</h2>
          <p>{name} · {weekly ? "Weekly" : "Ongoing"} · Any day</p>
        </div>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <form className="planner-standing-form" onSubmit={submit}>
        <div className="assign-scroll" onFocusCapture={onFocusCapture}>
          <p>{weekly
            ? (completed != null && required != null ? `${completed} of ${required} completed this week.` : required ? `${required} required each week.` : "Weekly completion target.")
            : "Unlimited completions. This task stays assigned after each completion."}</p>
          {historicalWeek ? <p className="quiet">Open this task’s week to manage the repeating assignment.</p> : null}
          {mode === "edit" && canManage ? (
            <section className="lens-fields">
              <h3>Edit repeating task</h3>
              <p>Changes apply to this repeating rule for all its employees. Recorded completions stay in history.</p>
              {weekly ? <label>Completions required each week
                <input type="number" min="1" step="1" required value={values.count} onChange={(event) => field("count", event.target.value)} />
              </label> : null}
              <label>End date (optional)
                <input type="date" min={task.recurrence?.effective_start || task.effective_start || undefined} value={values.effectiveEnd} onChange={(event) => field("effectiveEnd", event.target.value)} />
              </label>
            </section>
          ) : null}
          {mode === "timing" && canManage ? (
            <section className="lens-fields">
              <h3>Edit preferred timing</h3>
              <p>Changes apply to {name} from the opened week forward. The task still has no fixed weekday.</p>
              <label>Preferred timing
                <select value={values.timing} onChange={(event) => field("timing", event.target.value)}>
                  <option value="anytime">Anytime</option>
                  <option value="duration">Duration only</option>
                  <option value="timed">Preferred time window</option>
                </select>
              </label>
              {values.timing === "duration" ? <label>Expected minutes
                <input type="number" min="1" max="720" step="1" required value={values.minutes} onChange={(event) => field("minutes", event.target.value)} />
              </label> : null}
              {values.timing === "timed" ? (
                <>
                  <label>Preferred start <input type="time" required value={values.start} onChange={(event) => field("start", event.target.value)} /></label>
                  <label>Preferred end <input type="time" required value={values.end} onChange={(event) => field("end", event.target.value)} /></label>
                </>
              ) : null}
            </section>
          ) : null}
          {removal && canManage ? (
            <section className="lens-fields">
              <h3>{mode === "stop" ? `Stop repeating for ${name}?` : `Remove ${name} from the series?`}</h3>
              <p>{mode === "stop"
                ? `This stops generating tasks for this employee. Open assignments from the week of ${formatWeekdayDate(weekStart) || weekStart} forward are removed.`
                : "This removes the employee from the rule and removes their open assignments from all weeks."} Completed and in-progress records stay in history.</p>
              {preview ? <p>{preview.remove_count ?? 0} open to remove · {preview.protected_count ?? 0} protected</p> : error ? null : <p role="status">Checking affected assignments…</p>}
              {preview?.rule_active_after === false ? <p>No other employees will remain on this rule.</p> : null}
            </section>
          ) : null}
          {error ? <p role="alert" className="ops-warn">{error}</p> : null}
          <section aria-label="Completion history">
            <h3>Completion history</h3>
            {history.length ? (
              <ul className="task-ledger">
                {[...history].sort((a, b) => String(b.activity_ended_at || b.calendar_date).localeCompare(String(a.activity_ended_at || a.calendar_date))).map((record) => (
                  <li key={record.id}>
                    <button className="btn" type="button" onClick={() => onOpenHistory(record)}>
                      {formatWeekdayDate(record.calendar_date) || "Recorded completion"} · {taskStatusLabel(record)}
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p className="quiet">No completions recorded.</p>}
          </section>
        </div>
        <footer>
          {canManage && mode === "details" ? (
            <>
              <button type="button" className="btn primary" onClick={() => choose("edit")}>Edit repeating task</button>
              <button type="button" className="btn" onClick={() => choose("timing")}>Edit preferred timing</button>
              <button type="button" className="btn" onClick={() => choose("stop")}>Stop repeating</button>
              <button type="button" className="btn danger" onClick={() => choose("remove")}>Remove from series</button>
            </>
          ) : canManage ? (
            <>
              <button type="button" className="btn" onClick={() => choose("details")} disabled={pending}>Cancel</button>
              <button type="submit" className={`btn ${removal ? "danger" : "primary"}`} disabled={pending || (removal && !preview)}>
                {pending ? "Saving…" : mode === "stop" ? "Stop repeating" : mode === "remove" ? "Remove from series" : mode === "timing" ? "Save preferred timing" : "Save repeating task"}
              </button>
            </>
          ) : null}
        </footer>
      </form>
    </aside>
  );
}
