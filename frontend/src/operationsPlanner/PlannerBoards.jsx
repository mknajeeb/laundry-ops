import { useState } from "react";
import { DAY_NAMES, DAY_ORDER, breakLoad, clockMinutes, minutesToClock, productiveRoleHours, staffingHours, taskWindow } from "./plannerModel";
import { roleColor, staffingFigures, visibleBreaks } from "./plannerGeometry";
import { scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";

function personName(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
}

function overlapsWindow(start, end, otherStart, otherEnd) {
  return start < otherEnd && otherStart < end;
}

export function taskConflicts(task, entries) {
  const window = taskWindow(task);
  if (!window.scheduled) return [];
  const shifts = (entries || []).filter((entry) => Number(entry.user_id) === Number(task.user_id) && Number(entry.day_of_week) === Number(task.day_of_week));
  const notes = [];
  const inside = shifts.some((entry) => {
    const start = clockMinutes(entry.start_time);
    let end = clockMinutes(entry.end_time);
    if (start == null || end == null) return false;
    if (end <= start) end += 24 * 60;
    return window.start >= start && window.end <= end;
  });
  if (!shifts.length || !inside) notes.push("Outside a scheduled shift");
  const onBreak = shifts.some((entry) => visibleBreaks(entry).some((slot) => {
    if (!slot.start_time) return false;
    const start = clockMinutes(slot.start_time);
    let end = clockMinutes(slot.end_time);
    if (start == null || end == null) return false;
    if (end <= start) end += 24 * 60;
    return overlapsWindow(window.start, window.end, start, end);
  }));
  if (onBreak) notes.push("Overlaps a timed break");
  return notes;
}

function roleTitle(role) {
  const text = String(role || "");
  if (!text) return "No role";
  if (text.includes(",")) return text.split(",").map((part) => scheduleRoleLabel(part.trim())).join(" · ");
  return scheduleRoleLabel(text);
}

function dayRoleFigures(entries, tasks, role, day) {
  return productiveRoleHours(entries, tasks, role, day);
}

function hourWindowLabel(hour) {
  const start = minutesToClock(hour * 60);
  const end = hour + 1 === 24 ? "24:00" : minutesToClock((hour + 1) * 60);
  return `${start}–${end}`;
}

function hoursLabel(value) {
  return `${Number(value || 0).toFixed(1)}h`;
}

function roleStaff(entries, role, day) {
  return (entries || []).flatMap((entry) => {
    if (Number(entry.day_of_week) !== Number(day)) return [];
    const segments = (entry.role_assignments || []).filter((item) => item.role === role && item.start_time && item.end_time);
    if (segments.length) {
      return segments.map((item) => ({
        entry,
        start: String(item.start_time).slice(0, 5),
        end: String(item.end_time).slice(0, 5),
      }));
    }
    const named = String(entry.role || "").split(",").map((item) => item.trim()).includes(role);
    if (!named) return [];
    return [{
      entry,
      start: String(entry.start_time || "").slice(0, 5),
      end: String(entry.end_time || "").slice(0, 5),
      unsplit: true,
    }];
  });
}

export function CoverageBoard({ entries, tasks = [], requirements, employees, day, days, onOpenShift }) {
  const shown = (days && days.length ? days : [day]);
  const [picked, setPicked] = useState(null);
  const roles = [...new Set((entries || []).flatMap((entry) => {
    const segments = (entry.role_assignments || []).map((item) => item.role).filter(Boolean);
    const codes = segments.length ? segments : String(entry.role || "").split(",").map((item) => item.trim()).filter(Boolean);
    return codes.filter((code) => !String(code).includes(","));
  }))];
  const storedTargets = (requirements || []).filter((item) => item && (item.required_headcount || item.hourly_headcount));
  const pickedHours = picked ? staffingHours(entries, storedTargets, picked.role, picked.day) : [];
  const breakWindows = pickedHours.flatMap((row) => (row.slices || []).filter((slice) => slice.onBreak > 0).map((slice) => ({ ...slice, hour: row.hour })));
  return (
    <section className="coverage-board" aria-label="Role coverage">
      <header>
        <h2>Staffing coverage</h2>
        <p>Each cell is scheduled employees, gross role hours, and net role hours. Gross is scheduled time on that role. Net subtracts a timed break only where it overlaps that role. An untimed break is subtracted only when the shift has that single role. Time on several roles at once is split across those roles. Open a cell to see scheduled and available employees through the day. A shortage appears only where a target is stored.</p>
        <p className="quiet">Hourly availability excludes only known timed breaks. Untimed breaks cannot be placed on the timeline.</p>
      </header>
      <div className="coverage-grid week-board" role="table" aria-label="Coverage for the week">
        <div className="week-head"><span>Role</span>{shown.map((value) => <span key={value}>{DAY_NAMES[value].slice(0, 3)}</span>)}</div>
        {roles.map((role) => (
          <div className="week-row" key={role}>
            <strong>{roleTitle(role)}</strong>
            {shown.map((value) => {
              const cell = dayRoleFigures(entries, tasks, role, value);
              const target = storedTargets.find((item) => item.role === role);
              const short = target && target.required_headcount && cell.people < Number(target.required_headcount);
              return (
                <div key={value}>
                  <button
                    type="button"
                    className={`week-chip${short ? " is-open" : ""}${picked?.day === value && picked?.role === role ? " is-on" : ""}`}
                    aria-label={cell.people ? `${roleTitle(role)} ${DAY_NAMES[value]}: ${cell.people} scheduled, ${hoursLabel(cell.grossHours)} gross, ${hoursLabel(cell.netHours)} net, ${hoursLabel(cell.productiveHours)} productive${Number(cell.durationOnlyMinutes) ? `, ${cell.durationOnlyMinutes} min anytime` : ""}${Number(cell.unallocatedUntimedHours) > 0 ? `, ${hoursLabel(cell.unallocatedUntimedHours)} untimed off the clock` : ""}` : `${roleTitle(role)} ${DAY_NAMES[value]}: nobody scheduled`}
                    onClick={() => setPicked({ day: value, role, ...cell })}
                  >
                    {cell.people ? (
                      <>
                        <span>{cell.people} scheduled</span>
                        <small>{hoursLabel(cell.grossHours)} gross</small>
                        <small>{hoursLabel(cell.netHours)} net</small>
                        <small>{hoursLabel(cell.productiveHours)} productive</small>
                        {Number(cell.unallocatedUntimedHours) > 0 ? <small>{hoursLabel(cell.unallocatedUntimedHours)} unassigned</small> : null}
                      </>
                    ) : "—"}
                  </button>
                </div>
              );
            })}
          </div>
        ))}
        <div className="week-row">
          <strong>Unallocated staffing</strong>
          {shown.map((value) => {
            const shifts = (entries || []).filter((entry) => Number(entry.day_of_week) === Number(value));
            const byPerson = new Map();
            shifts.forEach((entry) => {
              const key = Number(entry.user_id);
              byPerson.set(key, [...(byPerson.get(key) || []), entry]);
            });
            let people = 0;
            let hours = 0;
            byPerson.forEach((group) => {
              const figures = staffingFigures(group);
              if (figures.unallocated > 0) {
                people += 1;
                hours += figures.unallocated;
              }
            });
            return <div key={value}><span className="week-chip">{people ? <><span>{people} scheduled</span><small>{hours.toFixed(1)}h gross</small></> : "—"}</span></div>;
          })}
        </div>
      </div>
      {!storedTargets.length ? <p className="quiet">No target is stored. Open a cell for available staffing. The counts above are scheduled employees and role hours, not shortages.</p> : null}
      {picked ? (
        <div className="cov-day">
          <h3>{DAY_NAMES[picked.day]} · {roleTitle(picked.role)} · {picked.people} scheduled · {hoursLabel(picked.grossHours)} gross · {hoursLabel(picked.netHours)} net · {hoursLabel(picked.productiveHours)} productive</h3>
          {Number(picked.timedTaskHours) > 0 ? <p>Productive hours remove {hoursLabel(picked.timedTaskHours)} of timed task time that is not already a break. Payroll hours stay on gross and net.</p> : null}
          {Number(picked.durationOnlyMinutes) > 0 ? <p>{picked.durationOnlyMinutes} minutes of duration-only work have no clock time, so no hour is reduced.</p> : null}
          {Number(picked.unattributedDurationMinutes) > 0 ? <p>{picked.unattributedDurationMinutes} minutes of duration-only work are not assigned to one role because the shift has more than one role.</p> : null}
          {picked.shared ? <p>Hours on this role are its share of time that is also assigned to another role.</p> : null}
          {Number(picked.untimedHours) > 0 ? <p>Net includes {hoursLabel(picked.untimedHours)} of untimed break. That break is not placed on the clock.</p> : null}
          {Number(picked.severalRoleUntimedHours) > 0 ? <p>{hoursLabel(picked.severalRoleUntimedHours)} of untimed break is not assigned to {roleTitle(picked.role)} because the shift has more than one role. It is not placed on the clock.</p> : null}
          {Number(picked.openTimeUntimedHours) > 0 ? <p>{hoursLabel(picked.openTimeUntimedHours)} of untimed break is not placed on the clock. It stays off {roleTitle(picked.role)} because part of the shift has no role.</p> : null}
          <p className="quiet">The first figure in each hour is scheduled headcount. The second is available headcount. A range means the number changes during that hour.</p>
          <div className="cov-hours">
            {pickedHours.map((row) => {
              const windowLabel = hourWindowLabel(row.hour);
              const span = row.lowAvailable === row.highAvailable ? `${row.lowAvailable} av` : `${row.lowAvailable}–${row.highAvailable} av`;
              const detail = (row.slices || []).map((slice) => `${slice.start}–${slice.end}: ${slice.scheduled} scheduled, ${slice.available} available`).join(". ");
              return (
                <div
                  key={row.hour}
                  className={`cov-cell ${row.required == null ? "ok" : row.status}`}
                  title={detail || `${windowLabel}: ${row.scheduled} scheduled`}
                  aria-label={`${windowLabel}, ${row.scheduled} scheduled, ${span}${row.required == null ? "" : `, target ${row.required}`}`}
                >
                  <b>{windowLabel}</b>
                  <span>{row.scheduled} sch</span>
                  <span>{row.required == null ? span : `${span} / ${row.required}`}</span>
                </div>
              );
            })}
          </div>
          <ul className="cov-slices">
            {breakWindows.map((slice) => (
              <li key={`${slice.hour}-${slice.start}-${slice.end}`}>{slice.start}–{slice.end}: {slice.scheduled} scheduled, {slice.available} available, {slice.onBreak} on a timed break</li>
            ))}
          </ul>
          {!breakWindows.length && picked.people ? <p className="quiet">No timed break overlaps this role, so scheduled employees stay available through each hour.</p> : null}
          <ul className="cov-staff">
            {roleStaff(entries, picked.role, picked.day).map((row, index) => (
              <li key={`${row.entry.id || row.entry.user_id}-${row.start}-${index}`}>
                <b>{personName(employees, row.entry.user_id)}</b>
                <span>{row.start && row.end ? `${row.start}–${row.end}` : "Not split"}{row.unsplit ? " · not split by role" : ""}</span>
                <button type="button" className="btn" onClick={() => onOpenShift?.(row.entry)}>Open in schedule</button>
              </li>
            ))}
          </ul>
          {!roleStaff(entries, picked.role, picked.day).length ? <p className="quiet">Nobody is scheduled in this role.</p> : null}
        </div>
      ) : null}
      {!roles.length ? <p className="quiet">No roles are scheduled.</p> : null}
    </section>
  );
}

export function BreakImpact({ entries, day, unscheduledCount }) {
  const rows = breakLoad(entries, day);
  const peak = rows.reduce((max, row) => Math.max(max, row.onBreak), 0);
  return (
    <section className="coverage-board" aria-label="Break staffing">
      <header>
        <h2>{DAY_NAMES[day]} breaks and coverage</h2>
        <p>
          {unscheduledCount
            ? `${unscheduledCount} breaks have no clock time. Timed overlap below does not include them, so a zero is confirmed timed overlap only.`
            : "Every stored break on this day has a clock time, so the overlap count is complete."}
          {peak ? ` Peak timed overlap is ${peak}.` : ""}
        </p>
      </header>
      <div className="hour-row">
        {rows.map((row) => (
          <div key={row.hour} className={`hour-chip ${row.onBreak > 2 ? "short" : "ok"}`}>
            <b>{hourWindowLabel(row.hour)}</b>
            <span>{row.onBreak} on break</span>
            <span>{row.working} working</span>
          </div>
        ))}
      </div>
    </section>
  );
}
