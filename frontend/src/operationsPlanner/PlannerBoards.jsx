import { useState } from "react";
import { DAY_NAMES, breakLoad, clockMinutes, minutesToClock, productiveRoleHours, resolvedShiftRoles, rolesMatch, staffingHours, taskWindow } from "./plannerModel";
import { staffingFigures, visibleBreaks } from "./plannerGeometry";
import { startsAtLabel } from "./plannerClipboard";
import { plannerConfiguredRoleLabel } from "./plannerRoleChoices";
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

function roleTitle(role, roleChoices = []) {
  const text = String(role || "");
  if (!text) return "No role";
  if (text.includes(",")) return text.split(",").map((part) => roleTitle(part.trim(), roleChoices)).join(" · ");
  const configured = plannerConfiguredRoleLabel(roleChoices, text);
  if (configured) return configured;
  const labeled = scheduleRoleLabel(text);
  if (labeled && labeled !== text) return labeled;
  return text.replace(/^agroup_/, "").replace(/[_-]+/g, " ").replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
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
  if (value == null || !Number.isFinite(Number(value))) return "Undetermined";
  return `${Number(value).toFixed(1)}h`;
}

function entryIsOpenShift(entry) {
  return Boolean(entry?.flexible_end) || (clockMinutes(entry?.start_time) != null && clockMinutes(entry?.end_time) == null);
}

function roleStaff(entries, role, day) {
  return (entries || []).flatMap((entry) => {
    if (Number(entry.day_of_week) !== Number(day)) return [];
    const shiftFlexible = entryIsOpenShift(entry);
    const resolved = resolvedShiftRoles(entry).filter((item) => rolesMatch(item.role, role));
    if (!resolved.length) return [];
    return resolved.map((item) => ({
      entry,
      role: item.role,
      startClock: item.startClock || String(entry.start_time || "").slice(0, 5),
      endClock: item.flexible ? "" : (item.endClock || String(entry.end_time || "").slice(0, 5)),
      flexible: Boolean(item.flexible),
      shiftFlexible,
      unsplit: item.source === "shift",
    }));
  });
}

function flexibleBreakWindows(entries, employees, role, day) {
  const items = [];
  for (const entry of entries || []) {
    if (Number(entry.day_of_week) !== Number(day)) continue;
    const flexSegments = resolvedShiftRoles(entry).filter((item) => item.flexible && rolesMatch(item.role, role));
    if (!flexSegments.length) continue;
    const earliest = Math.min(...flexSegments.map((item) => item.start));
    for (const slot of visibleBreaks(entry)) {
      if (!slot.start_time || !slot.end_time) continue;
      const start = clockMinutes(slot.start_time);
      let end = clockMinutes(slot.end_time);
      if (start == null || end == null) continue;
      if (end <= start) end += 24 * 60;
      if (end <= earliest) continue;
      items.push({
        key: `${entry.id || entry.user_id}-${slot.start_time}-${slot.end_time}`,
        name: personName(employees, entry.user_id),
        start: String(slot.start_time).slice(0, 5),
        end: String(slot.end_time).slice(0, 5),
      });
    }
  }
  return items;
}

function collectCoverageRoles(entries) {
  const seen = new Map();
  const addRole = (raw) => {
    const code = String(raw || "").trim();
    if (!code || code.includes(",")) return;
    const key = code.toLowerCase();
    if (!seen.has(key)) seen.set(key, code);
  };
  for (const entry of entries || []) {
    const resolved = resolvedShiftRoles(entry);
    if (resolved.length) {
      resolved.forEach((item) => addRole(item.role));
      continue;
    }
    const segments = (entry.role_assignments || []).map((item) => item?.role).filter(Boolean);
    const codes = segments.length ? segments : String(entry.role || "").split(",").map((item) => item.trim()).filter(Boolean);
    codes.forEach(addRole);
  }
  return [...seen.values()];
}

function cellSplitLabel(cell) {
  return `${cell.fixedPeople} fixed · ${cell.flexiblePeople} flexible`;
}

function cellAriaLabel(roleLabel, dayName, cell) {
  if (!cell.people) return `${roleLabel} ${dayName}: nobody scheduled`;
  const parts = [`${roleLabel} ${dayName}: ${cell.people} scheduled`, `${cell.fixedPeople} fixed, ${cell.flexiblePeople} flexible`];
  if (cell.hasConfirmedHours && !cell.hasUndeterminedHours) {
    parts.push(`${hoursLabel(cell.confirmedGrossHours)} gross`, `${hoursLabel(cell.confirmedNetHours)} net`, `${hoursLabel(cell.confirmedProductiveHours)} productive`);
  } else if (cell.hasConfirmedHours && cell.hasUndeterminedHours) {
    parts.push(
      `${hoursLabel(cell.confirmedGrossHours)} confirmed gross`,
      `${hoursLabel(cell.confirmedNetHours)} confirmed net`,
      `${hoursLabel(cell.confirmedProductiveHours)} confirmed productive`,
      `${cell.undeterminedPeople} flexible with undetermined hours`,
    );
  } else {
    parts.push("hours undetermined");
  }
  if (Number(cell.durationOnlyMinutes)) parts.push(`${cell.durationOnlyMinutes} min anytime`);
  if (Number(cell.unallocatedUntimedHours) > 0) parts.push(`${hoursLabel(cell.unallocatedUntimedHours)} untimed off the clock`);
  return parts.join(", ");
}

function pickedHeading(picked, cell, roleChoices) {
  const base = `${DAY_NAMES[picked.day]} · ${roleTitle(picked.role, roleChoices)} · ${cell.people} scheduled (${cell.fixedPeople} fixed, ${cell.flexiblePeople} flexible)`;
  if (!cell.people) return `${base} · 0.0h gross · 0.0h net · 0.0h productive`;
  if (!cell.hasConfirmedHours && cell.hasUndeterminedHours) return `${base} · Hours undetermined`;
  if (cell.hasConfirmedHours && cell.hasUndeterminedHours) {
    return `${base} · ${hoursLabel(cell.confirmedGrossHours)} confirmed gross · ${hoursLabel(cell.confirmedNetHours)} confirmed net · ${hoursLabel(cell.confirmedProductiveHours)} confirmed productive · +${cell.undeterminedPeople} flexible (hours undetermined)`;
  }
  return `${base} · ${hoursLabel(cell.confirmedGrossHours)} gross · ${hoursLabel(cell.confirmedNetHours)} net · ${hoursLabel(cell.confirmedProductiveHours)} productive`;
}

function flexibleHourLine(row) {
  if (!row.flexible) return null;
  if (row.flexibleStarting > 0 && row.flexibleOngoing > 0) return `+${row.flexibleStarting} flex starts · ${row.flexibleOngoing} end ?`;
  if (row.flexibleStarting > 0) return `${row.confirmed ? "+" : ""}${row.flexibleStarting} flex starts`;
  return `${row.confirmed ? "+" : ""}${row.flexible} flex (end ?)`;
}

function unallocatedDaySummary(entries, day) {
  const shifts = (entries || []).filter((entry) => Number(entry.day_of_week) === Number(day));
  const byPerson = new Map();
  shifts.forEach((entry) => {
    const key = Number(entry.user_id);
    byPerson.set(key, [...(byPerson.get(key) || []), entry]);
  });
  const people = new Set();
  const fixedPeople = new Set();
  const flexiblePeople = new Set();
  let hours = 0;
  byPerson.forEach((group, userId) => {
    const figures = staffingFigures(group);
    if (figures.unallocated > 0) {
      people.add(userId);
      fixedPeople.add(userId);
      hours += figures.unallocated;
    }
    const openUnassigned = group.some((entry) => entryIsOpenShift(entry) && resolvedShiftRoles(entry).length === 0);
    if (openUnassigned) {
      people.add(userId);
      flexiblePeople.add(userId);
    }
  });
  return {
    people: people.size,
    fixedPeople: fixedPeople.size,
    flexiblePeople: flexiblePeople.size,
    hasConfirmedHours: hours > 0,
    hasUndeterminedHours: flexiblePeople.size > 0,
    hours,
  };
}

export function CoverageBoard({ entries, tasks = [], requirements, employees, roleChoices = [], day, days, onOpenShift, initialPicked = null }) {
  const shown = (days && days.length ? days : [day]);
  const isDayView = shown.length === 1;
  const [picked, setPicked] = useState(initialPicked);
  const roles = collectCoverageRoles(entries);
  const storedTargets = (requirements || []).filter((item) => item && (item.required_headcount || item.hourly_headcount));
  const activePicked = picked && shown.includes(picked.day) ? picked : null;
  const pickedCell = activePicked ? dayRoleFigures(entries, tasks, activePicked.role, activePicked.day) : null;
  const pickedHours = activePicked ? staffingHours(entries, storedTargets, activePicked.role, activePicked.day, tasks) : [];
  const pickedStaff = activePicked ? roleStaff(entries, activePicked.role, activePicked.day) : [];
  const breakWindows = pickedHours.flatMap((row) => (row.slices || []).filter((slice) => slice.onBreak > 0).map((slice) => ({ ...slice, hour: row.hour })));
  const flexBreakWindows = activePicked ? flexibleBreakWindows(entries, employees, activePicked.role, activePicked.day) : [];
  const hasFlexibleHourly = pickedHours.some((row) => row.flexible > 0);
  return (
    <section className="coverage-board" aria-label="Role coverage">
      <header>
        <h2>Staffing coverage</h2>
        <p>Gross and net are confirmed payroll hours. Productive is confirmed time after task allocations. Flexible shifts without a fixed end time count in scheduled headcount with undetermined hours.</p>
      </header>
      <div
        className={`coverage-grid week-board${isDayView ? " is-day" : ""}`}
        role="table"
        aria-label={isDayView ? `Coverage for ${DAY_NAMES[shown[0]]}` : "Coverage for the week"}
      >
        <div className="week-head">
          <span>Role</span>
          {shown.map((value) => <span key={value}>{isDayView ? DAY_NAMES[value] : DAY_NAMES[value].slice(0, 3)}</span>)}
        </div>
        {roles.map((role) => (
          <div className="week-row" key={role}>
            <strong>{roleTitle(role, roleChoices)}</strong>
            {shown.map((value) => {
              const cell = dayRoleFigures(entries, tasks, role, value);
              const target = storedTargets.find((item) => rolesMatch(item.role, role));
              const short = target && target.required_headcount && cell.people < Number(target.required_headcount);
              const selected = activePicked?.day === value && rolesMatch(activePicked?.role, role);
              return (
                <div key={value}>
                  <button
                    type="button"
                    className={`week-chip${short ? " is-open" : ""}${selected ? " is-on" : ""}${cell.hasUndeterminedHours && !short ? " is-flex" : ""}`}
                    aria-label={cellAriaLabel(roleTitle(role, roleChoices), DAY_NAMES[value], cell)}
                    onClick={() => setPicked({ day: value, role })}
                  >
                    {cell.people ? (
                      <>
                        <span>{cell.people} scheduled</span>
                        <small className="cov-split">{cellSplitLabel(cell)}</small>
                        {cell.hasConfirmedHours && !cell.hasUndeterminedHours ? (
                          <>
                            <small>{hoursLabel(cell.confirmedGrossHours)} gross</small>
                            <small>{hoursLabel(cell.confirmedNetHours)} net</small>
                            <small>{hoursLabel(cell.confirmedProductiveHours)} productive</small>
                          </>
                        ) : null}
                        {cell.hasConfirmedHours && cell.hasUndeterminedHours ? (
                          <>
                            <small>{hoursLabel(cell.confirmedGrossHours)} confirmed gross</small>
                            <small>{hoursLabel(cell.confirmedNetHours)} confirmed net</small>
                            <small>{hoursLabel(cell.confirmedProductiveHours)} confirmed productive</small>
                            <small className="cov-undetermined">+ {cell.undeterminedPeople} flexible · hours undetermined</small>
                          </>
                        ) : null}
                        {!cell.hasConfirmedHours && cell.hasUndeterminedHours ? (
                          <small className="cov-undetermined">Hours undetermined</small>
                        ) : null}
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
            const summary = unallocatedDaySummary(entries, value);
            return (
              <div key={value}>
                <span className="week-chip">
                  {summary.people ? (
                    <>
                      <span>{summary.people} scheduled</span>
                      {summary.hasUndeterminedHours ? <small className="cov-split">{cellSplitLabel(summary)}</small> : null}
                      {summary.hasConfirmedHours ? <small>{summary.hours.toFixed(1)}h {summary.hasUndeterminedHours ? "confirmed " : ""}gross</small> : null}
                      {summary.hasUndeterminedHours ? (
                        <small className="cov-undetermined">
                          {summary.hasConfirmedHours ? `+ ${summary.flexiblePeople} flexible · hours undetermined` : "Hours undetermined"}
                        </small>
                      ) : null}
                    </>
                  ) : "—"}
                </span>
              </div>
            );
          })}
        </div>
      </div>
      {!storedTargets.length ? <p className="quiet">No target is stored. Open a cell for available staffing. The counts above are scheduled employees and confirmed role hours, not shortages.</p> : null}
      {activePicked && pickedCell ? (
        <div className="cov-day">
          <h3>{pickedHeading(activePicked, pickedCell, roleChoices)}</h3>
          {pickedCell.hasUndeterminedHours ? (
            <p className="cov-note">Confirmed gross, net, and productive hours include fixed-end time only. Flexible shifts without a fixed end time have undetermined hours and are not counted as zero or estimated.</p>
          ) : null}
          {Number(pickedCell.flexibleDurationOnlyMinutes) > 0 ? (
            <p>{pickedCell.flexibleDurationOnlyMinutes} min of anytime tasks are on flexible shifts with undetermined hours and are not deducted from confirmed productive hours.</p>
          ) : null}
          {Number(pickedCell.unattributedDurationMinutes) > 0 ? <p>{pickedCell.unattributedDurationMinutes} min not tied to one role.</p> : null}
          {pickedCell.shared ? <p>Hours on this role are its share of time that is also assigned to another role.</p> : null}
          {Number(pickedCell.untimedHours) > 0 ? <p>Net includes {hoursLabel(pickedCell.untimedHours)} of untimed break. That break is not placed on the clock.</p> : null}
          {Number(pickedCell.severalRoleUntimedHours) > 0 ? <p>{hoursLabel(pickedCell.severalRoleUntimedHours)} of untimed break is not assigned to {roleTitle(activePicked.role, roleChoices)} because the shift has more than one role. It is not placed on the clock.</p> : null}
          {Number(pickedCell.openTimeUntimedHours) > 0 ? <p>{hoursLabel(pickedCell.openTimeUntimedHours)} of untimed break is not placed on the clock. It stays off {roleTitle(activePicked.role, roleChoices)} because part of the shift has no role.</p> : null}
          <h4>Hourly coverage</h4>
          {hasFlexibleHourly ? (
            <p className="quiet">Confirmed counts include fixed-end staffing only and are compared against targets. Flexible counts show potential staffing with an undetermined end time starting in or continuing from an earlier hour. Continuing flexible hours stay on the Eastern calendar-day Coverage window through 23:00. That window is a display boundary, not a scheduled end time.</p>
          ) : null}
          <div className="cov-hours">
            {pickedHours.map((row) => {
              const windowLabel = hourWindowLabel(row.hour);
              const span = row.lowAvailable === row.highAvailable ? `${row.lowAvailable} av` : `${row.lowAvailable}–${row.highAvailable} av`;
              const confSpan = row.lowAvailable === row.highAvailable ? `${row.lowAvailable} conf` : `${row.lowAvailable}–${row.highAvailable} conf`;
              const flexText = flexibleHourLine(row);
              const detailParts = (row.slices || []).map((slice) => `${slice.start}–${slice.end}: ${slice.scheduled} confirmed scheduled, ${slice.available} confirmed available`);
              if (row.flexible > 0) {
                detailParts.push(`${row.flexible} flexible (end undetermined${row.flexibleStarting ? `, ${row.flexibleStarting} starting` : ""}${row.flexibleOnBreak ? `, ${row.flexibleOnBreak} on timed break` : ""})`);
              }
              const toneClass = row.required != null
                ? row.status
                : (row.confirmed === 0 && row.flexible > 0 ? "is-flex" : "ok");
              const ariaParts = [
                windowLabel,
                `${row.confirmed} confirmed scheduled`,
                row.required == null ? `${row.lowAvailable === row.highAvailable ? row.lowAvailable : `${row.lowAvailable}–${row.highAvailable}`} confirmed available` : `${row.lowAvailable === row.highAvailable ? row.lowAvailable : `${row.lowAvailable}–${row.highAvailable}`} confirmed available, target ${row.required}`,
              ];
              if (row.flexible > 0) {
                ariaParts.push(`${row.flexible} flexible with undetermined end${row.flexibleStarting ? `, ${row.flexibleStarting} starting` : ""}`);
              }
              return (
                <div
                  key={row.hour}
                  className={`cov-cell ${toneClass}${row.flexible > 0 ? " has-flex" : ""}`}
                  title={detailParts.join(". ") || `${windowLabel}: ${row.confirmed} confirmed`}
                  aria-label={ariaParts.join(", ")}
                >
                  <b>{windowLabel}</b>
                  {row.flexible > 0 ? (
                    <>
                      <span>{row.required == null ? confSpan : `${confSpan} / ${row.required}`}</span>
                      <span className="cov-flex-tag">{flexText}</span>
                      {row.flexibleOnBreak > 0 ? <small>{row.flexibleOnBreak} flex break</small> : null}
                    </>
                  ) : (
                    <>
                      <span>{row.scheduled} sch</span>
                      <span>{row.required == null ? span : `${span} / ${row.required}`}</span>
                    </>
                  )}
                </div>
              );
            })}
          </div>
          {breakWindows.length || flexBreakWindows.length ? (
            <ul className="cov-slices">
              {breakWindows.map((slice) => (
                <li key={`${slice.hour}-${slice.start}-${slice.end}`}>{slice.start}–{slice.end}: {slice.scheduled} scheduled, {slice.available} available, {slice.onBreak} on a timed break</li>
              ))}
              {flexBreakWindows.map((item) => (
                <li key={item.key}>{item.start}–{item.end}: {item.name} on a timed break (flexible shift, end undetermined)</li>
              ))}
            </ul>
          ) : null}
          {!breakWindows.length && !flexBreakWindows.length && pickedCell.people ? (
            <p className="quiet">
              {pickedCell.hasUndeterminedHours
                ? "No timed break overlaps this role."
                : "No timed break overlaps this role, so scheduled employees stay available through each hour."}
            </p>
          ) : null}
          <ul className="cov-staff">
            {pickedStaff.map((row, index) => (
              <li key={`${row.entry.id || row.entry.user_id}-${row.role}-${row.startClock}-${index}`}>
                <b>{personName(employees, row.entry.user_id)}</b>
                <span className="cov-staff-role">{roleTitle(row.role, roleChoices)}</span>
                <span>
                  {row.flexible
                    ? startsAtLabel(row.startClock)
                    : (row.startClock && row.endClock ? `${row.startClock}–${row.endClock}` : "Not split")}
                  {row.unsplit ? " · full shift role" : ""}
                </span>
                <span className={`cov-status ${row.flexible ? "is-flex" : (row.shiftFlexible ? "is-mixed" : "is-fixed")}`}>
                  {row.flexible
                    ? "Flexible end (undetermined)"
                    : (row.shiftFlexible ? "Fixed role end · flexible shift" : "Fixed end")}
                </span>
                <button type="button" className="btn" onClick={() => onOpenShift?.(row.entry)}>Open in schedule</button>
              </li>
            ))}
          </ul>
          {!pickedStaff.length ? <p className="quiet">Nobody is scheduled in this role.</p> : null}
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
