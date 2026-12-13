import { useRef, useState } from "react";
import { copyScheduleConflicts, copyScheduleRequest } from "./plannerCopy";

const DESTINATIONS = [
  ["next_week", "Next week"],
  ["all_future", "All future"],
  ["selected_weeks", "Selected weeks"],
];

export default function PlannerScheduleCopyDialog({ source, nextWeek, employees, onCheck, onClose, onCopied }) {
  const [destination, setDestination] = useState("next_week");
  const [weeks, setWeeks] = useState([]);
  const [date, setDate] = useState("");
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const busyRef = useRef(false);

  function reset() {
    setPreview(null);
    setError("");
  }

  function addWeek() {
    try {
      const request = copyScheduleRequest(source, "selected_weeks", [...weeks, date]);
      setWeeks(request.selected_weeks);
      setDate("");
      reset();
    } catch (failure) {
      setError(failure.message);
    }
  }

  async function submit(event) {
    event.preventDefault();
    if (busyRef.current || preview?.conflict_count || (destination === "selected_weeks" && date)) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      const body = copyScheduleRequest(source, destination, weeks, preview?.token);
      const result = await onCheck(body);
      if (result.preview) setPreview(result.preview);
      if (!result.ok) {
        setError(result.error || "The schedule was not copied.");
        if (!result.preview) setPreview(null);
      } else if (body.preview === false) {
        onCopied(result.preview);
      }
    } catch (failure) {
      setError(failure.response?.data?.error || failure.message || "The schedule copy could not be checked.");
      setPreview(null);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  const conflicts = copyScheduleConflicts(preview?.conflicts, employees);
  return (
    <div className="ops-dialog-back">
      <form className="ops-dialog" role="dialog" aria-modal="true" aria-labelledby="copy-schedule-title" onSubmit={submit}>
        <h2 id="copy-schedule-title">Copy Schedule</h2>
        <p>Copy saved shifts, role times, breaks and dated task assignments from the week of {source}. Task history is not copied. The copy is saved as a draft and is not published.</p>
        <fieldset disabled={busy}>
          <legend>Copy to</legend>
          {DESTINATIONS.map(([value, name]) => (
            <label key={value}>
              <input type="radio" name="copy-schedule-destination" value={value} checked={destination === value} onChange={() => { setDestination(value); reset(); }} />
              {name}{value === "next_week" ? ` (${nextWeek})` : ""}
            </label>
          ))}
          {destination === "all_future" ? <p className="quiet">Save a repeating schedule and fill each future week when it is opened.</p> : null}
          {destination === "selected_weeks" ? (
            <div>
              <label>Week starting Monday <input type="date" min={nextWeek} value={date} onChange={(event) => { setDate(event.target.value); reset(); }} /></label>
              <button type="button" className="btn" disabled={!date} onClick={addWeek}>Add week</button>
              <ul>
                {weeks.map((week) => (
                  <li key={week}>{week} <button type="button" className="btn" aria-label={`Remove week ${week}`} onClick={() => {
                    setWeeks(weeks.filter((item) => item !== week));
                    reset();
                  }}>Remove</button></li>
                ))}
              </ul>
            </div>
          ) : null}
        </fieldset>
        {preview ? (
          <div aria-live="polite">
            <p>{preview.shift_count} shift{preview.shift_count === 1 ? "" : "s"} and {preview.task_count} task assignment{preview.task_count === 1 ? "" : "s"} per week. {preview.future ? `Repeats from ${preview.weeks[0]}.` : `Destination: ${preview.weeks.join(", ")}.`}</p>
            {preview.tasks_enabled === false ? <p className="quiet">Tasks are off for this company, so only shifts will be copied.</p> : null}
            {preview.open_week_tasks ? <p className="quiet">Tasks without a fixed day stay on their existing recurrence and are not copied onto a specific day.</p> : null}
            {conflicts.length ? (
              <>
                <p className="ops-warn">Nothing will be copied while there are conflicts. Existing schedules are left unchanged.</p>
                <ul className="review-list">{conflicts.map((line) => <li key={line}>{line}</li>)}</ul>
                {preview.conflict_count > conflicts.length ? <p>{preview.conflict_count - conflicts.length} more conflicts.</p> : null}
              </>
            ) : null}
          </div>
        ) : null}
        {error ? <p role="alert" className="ops-warn">{error}</p> : null}
        <div className="dialog-actions">
          <button type="button" className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          {preview?.conflict_count ? <button type="button" className="btn" disabled={busy} onClick={reset}>Clear preview</button> : null}
          <button type="submit" className="btn primary" disabled={busy || Boolean(preview?.conflict_count) || (destination === "selected_weeks" && (!weeks.length || Boolean(date)))}>
            {busy ? "Checking…" : preview ? "Copy schedule" : "Preview copy"}
          </button>
        </div>
      </form>
    </div>
  );
}
