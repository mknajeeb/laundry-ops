import { useState } from "react";
import { DAY_NAMES } from "./plannerModel";
import { isMonday } from "./plannerCopy";

const SCOPES = [
  ["this_week", "This week only"],
  ["this_and_future", "This week and all future weeks"],
  ["selected_weeks", "Specific selected weeks"],
];

export default function PlannerShiftSaveScope({
  scope, weeks, earliest, preview, employees, disabled, onScope, onWeeks,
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
          <p>Weeks to save now: {preview.dates.join(", ")}.</p>
          {preview.future ? <p>Later empty weeks will follow this pattern when opened.</p> : null}
          {preview.conflict_count ? (
            <>
              <p className="ops-warn">Nothing was saved. Narrow the scope or edit conflicting weeks individually.</p>
              <ul className="review-list">
                {preview.conflicts.map(({ week, kind, user_id: user, day_of_week: day }) => (
                  <li key={`${week}-${kind}-${user}-${day}`}>
                    {week}: {kind}{user ? ` · ${employees.find((row) => row.user_id === user)?.display_name || `Employee ${user}`} · ${DAY_NAMES[day]}` : ""}
                  </li>
                ))}
              </ul>
              {preview.conflict_count > preview.conflicts.length ? <p>And {preview.conflict_count - preview.conflicts.length} more.</p> : null}
            </>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
