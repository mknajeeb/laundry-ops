import { useState } from "react";
import { DAY_NAMES } from "./plannerModel";
import { isMonday } from "./plannerCopy";
import { scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { startsAtLabel } from "./plannerClipboard";

const SCOPES = [
  ["this_week", "This week only"],
  ["this_and_future", "This week and all future weeks"],
  ["selected_weeks", "Specific selected weeks"],
];

export function conflictsByWeek(conflicts = []) {
  const grouped = new Map();
  for (const row of conflicts) grouped.set(row.week, [...(grouped.get(row.week) || []), row]);
  return grouped;
}

function scheduleDetail(shifts = []) {
  if (!shifts.length) return "No shift";
  return shifts.map((shift) => {
    const roles = String(shift.role || "").split(",").map(scheduleRoleLabel).join(", ");
    const times = (item) => item.flexible_end || !item.end_time ? startsAtLabel(item.start_time) : `${item.start_time}–${item.end_time}`;
    const assignments = (shift.role_assignments || []).map((item) => `${scheduleRoleLabel(item.role)} ${times(item)}`);
    const breaks = (shift.break_slots || []).map((item) => item.start_time
      ? `${item.start_time}–${item.end_time}` : `${item.minutes} min untimed`);
    if (!breaks.length && shift.break_minutes) breaks.push(`${shift.break_minutes} min`);
    return [`${roles} · ${times(shift)}`, ...assignments, ...breaks.map((text) => `Break ${text}`)].join("; ");
  }).join(" / ");
}

export default function PlannerShiftSaveScope({
  scope, weeks, earliest, preview, employees, disabled, onScope, onWeeks, choices = {}, onChoice,
}) {
  const [date, setDate] = useState("");
  const [dateError, setDateError] = useState("");

  function addWeek() {
    if (!isMonday(date) || date < earliest) {
      setDateError("Choose a Monday in the current week or later.");
      return;
    }
    if (weeks.length >= 52 && !weeks.includes(date)) {
      setDateError("Select up to 52 weeks per save.");
      return;
    }
    onWeeks([...new Set([...weeks, date])].sort());
    setDate("");
    setDateError("");
  }

  return (
    <>
      <fieldset disabled={disabled}>
        <legend>Apply shift changes to</legend>
        {SCOPES.map(([value, name]) => (
          <label className="scope-choice" key={value}>
            <input type="radio" name="scope" value={value} checked={scope === value}
              onChange={() => { setDate(""); setDateError(""); onScope(value); }} />
            <span>{name}</span>
          </label>
        ))}
        {scope === "this_and_future" ? <p>Save a repeating shift pattern. Future weeks without schedules fill in when opened.</p> : null}
        {scope === "selected_weeks" ? (
          <>
            <label>Week starting Monday <input type="date" min={earliest} value={date}
              onChange={(event) => { setDate(event.target.value); setDateError(""); }}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); if (date) addWeek(); } }} /></label>
            <button type="button" className="btn" disabled={!date} onClick={addWeek}>Add week</button>
            <ul className="review-list">
              {weeks.map((week) => <li key={week}>{week} <button type="button" className="btn"
                aria-label={`Remove week ${week}`} onClick={() => onWeeks(weeks.filter((value) => value !== week))}>Remove</button></li>)}
            </ul>
            {dateError ? <p role="alert">{dateError}</p> : null}
          </>
        ) : null}
      </fieldset>
      {preview?.token ? (
        <div aria-live="polite">
          <p>Weeks ready to save: {preview.dates.join(", ") || "none without a decision"}.</p>
          {preview.identical_weeks?.length ? <p>Matching employee-days need no rewrite: {preview.identical_weeks.join(", ")}.</p> : null}
          {preview.future ? <p>Later empty weeks will follow this pattern when opened.</p> : null}
          {preview.conflict_count ? (
            <>
              <p className="ops-warn">Nothing was saved yet. Choose what to do for each conflicting week.</p>
              {[...conflictsByWeek(preview.conflicts)].map(([week, rows]) => (
                <fieldset key={week} disabled={disabled}>
                  <legend>Conflict · week of {week}</legend>
                  <ul className="review-list">
                    {rows.map(({ kind, user_id: user, day_of_week: day, existing, proposed }) => (
                      <li key={`${user}-${day}`}>
                        <strong>{kind} · {employees.find((row) => row.user_id === user)?.display_name || `Employee ${user}`} · {DAY_NAMES[day]}</strong>
                        <div>Existing: {scheduleDetail(existing)}</div>
                        <div>Proposed: {scheduleDetail(proposed)}</div>
                      </li>
                    ))}
                  </ul>
                  <label><input type="radio" name={`conflict-${week}`} checked={choices[week] === "skip"}
                    onChange={() => onChoice(week, "skip")} /> Skip {week}</label>
                  {rows.every((row) => row.can_update) ? (
                    <label><input type="radio" name={`conflict-${week}`} checked={choices[week] === "update"}
                      onChange={() => onChoice(week, "update")} /> Update {week}{rows.some((row) => /published|approved/.test(row.kind)) ? " and require new approval" : ""}</label>
                  ) : <p>A separate rule or an ambiguous shift needs to be edited individually.</p>}
                </fieldset>
              ))}
            </>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
