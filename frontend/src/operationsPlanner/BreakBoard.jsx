import { useState } from "react";
import { DAY_ORDER, breakOverlapBands, clockMinutes, minutesToClock } from "./plannerModel";
import {
  barBox,
  hourStaffing,
  laneBreaks,
  moveBreakTo,
  removeBreak,
  resizeBreak,
  shiftKey,
  slideBreak,
  timelineAxis,
  visibleBreaks,
} from "./plannerGeometry";
import { companyDisplayName, breakScheduleText, formatRange12, plannerDateLabel } from "./plannerClipboard";
import CopyScheduleDialog from "./CopyScheduleDialog";

const SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function personName(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
}

function covers(entry, start, end) {
  const open = clockMinutes(entry.start_time);
  let close = clockMinutes(entry.end_time);
  if (open == null || close == null) return false;
  if (close <= open) close += 24 * 60;
  return open < end && start < close;
}

function availableCount(entries, day, start, end, onBreakIds) {
  return (entries || []).filter((entry) => (
    Number(entry.day_of_week) === Number(day)
    && covers(entry, start, end)
    && !onBreakIds.includes(Number(entry.user_id))
  )).length;
}

export default function BreakBoard({
  entries = [],
  employees = [],
  day = 1,
  mode = "week",
  weekStart = "",
  weekLabel = "",
  orgName = companyDisplayName(),
  onCommit,
  onEdit,
  onCopy,
  onMode,
  onDay,
}) {
  const [perspective, setPerspective] = useState("timeline");
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [employeeFilter, setEmployeeFilter] = useState([]);
  const [roleFilter, setRoleFilter] = useState("");
  const [focus, setFocus] = useState(null);
  const [note, setNote] = useState("");
  const [copied, setCopied] = useState(false);
  const [copyText, setCopyText] = useState("");
  const days = mode === "day" ? [Number(day)] : DAY_ORDER;
  const roster = employees.filter((employee) => {
    if (employeeFilter.length && !employeeFilter.includes(String(employee.user_id))) return false;
    if (!roleFilter) return true;
    return entries.some((entry) => Number(entry.user_id) === Number(employee.user_id) && String(entry.role || "").includes(roleFilter));
  });
  const visibleEntries = entries.filter((entry) => roster.some((employee) => Number(employee.user_id) === Number(entry.user_id)));
  const dayEntries = visibleEntries.filter((entry) => Number(entry.day_of_week) === Number(day));
  const axis = timelineAxis(mode === "day" ? dayEntries : visibleEntries);
  const hours = [];
  for (let minute = axis.startMin; minute < axis.endMin; minute += 60) hours.push(minute);
  const bands = mode === "day"
    ? breakOverlapBands(dayEntries).map((band) => ({ ...band, day }))
    : DAY_ORDER.flatMap((value) => breakOverlapBands(
      visibleEntries.filter((entry) => Number(entry.day_of_week) === Number(value)),
    ).map((band) => ({ ...band, day: value })));
  const peak = bands.reduce((max, band) => Math.max(max, band.count), 0);
  const untimed = (mode === "day" ? dayEntries : visibleEntries).flatMap((entry) => visibleBreaks(entry)
    .filter((slot) => !slot.start_time && Number(slot.minutes) > 0)
    .map((slot) => ({ entry, minutes: slot.minutes })));

  function commitEntries(next, label) {
    onCommit?.(next, label);
  }

  function changeBreak(entry, index, next) {
    if (next === entry) {
      setNote("The break stays inside the shift.");
      return;
    }
    commitEntries(entries.map((item) => (shiftKey(item) === shiftKey(entry) ? next : item)), "Updated a break. Not saved.");
    setNote("");
  }

  async function copySchedule() {
    const text = breakScheduleText({
      orgName,
      weekStart,
      mode,
      day,
      entries: visibleEntries,
      employees: roster,
      groupBy: perspective === "grid" ? "employee" : "time",
    });
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopyText(text);
    }
  }

  function openBand(band, bandDay) {
    setFocus(band);
    if (mode !== "day") {
      onDay?.(bandDay);
      onMode?.("day");
    }
  }

  return (
    <section className="lens-board" aria-label="Breaks">
      <div className="lens-toolbar">
        {mode === "week" ? (
          <div className="seg" role="group" aria-label="Break perspective">
            <button type="button" aria-pressed={perspective === "timeline"} onClick={() => setPerspective("timeline")}>Timeline</button>
            <button type="button" aria-pressed={perspective === "grid"} onClick={() => setPerspective("grid")}>Employee grid</button>
          </div>
        ) : null}
        <details className="lens-more">
          <summary>More</summary>
          <div className="lens-more-panel">
            <button type="button" className="btn" aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}>Filters</button>
            <button type="button" className="btn" aria-expanded={summaryOpen} onClick={() => setSummaryOpen((open) => !open)}>Overlap</button>
            <button type="button" className="btn" onClick={copySchedule}>{copied ? "Copied" : "Copy Schedule"}</button>
          </div>
        </details>
      </div>
      {weekLabel ? <p className="lens-when">{mode === "day" ? plannerDateLabel(weekStart, day) : weekLabel}</p> : null}
      {filtersOpen ? (
        <div className="lens-filters">
          <select aria-label="Role filter" value={roleFilter} onChange={(event) => setRoleFilter(event.target.value)}>
            <option value="">All roles</option>
            {[...new Set(entries.flatMap((entry) => String(entry.role || "").split(",").map((part) => part.trim())).filter(Boolean))].map((role) => (
              <option key={role} value={role}>{role}</option>
            ))}
          </select>
          <fieldset>
            <legend>Employee</legend>
            {employees.map((employee) => (
              <label key={employee.user_id}>
                <input
                  type="checkbox"
                  checked={employeeFilter.includes(String(employee.user_id))}
                  onChange={() => setEmployeeFilter((current) => (
                    current.includes(String(employee.user_id))
                      ? current.filter((id) => id !== String(employee.user_id))
                      : [...current, String(employee.user_id)]
                  ))}
                />
                {employee.display_name}
              </label>
            ))}
          </fieldset>
          <button type="button" className="btn" onClick={() => { setEmployeeFilter([]); setRoleFilter(""); }}>Clear</button>
        </div>
      ) : null}
      {summaryOpen ? (
        <div className="overlap-summary">
          <strong>{peak ? `Peak ${peak} on break at once` : "No timed overlap"}</strong>
          {bands.filter((band) => band.count > 1).slice(0, 8).map((band) => {
            const available = availableCount(visibleEntries, band.day, band.start, band.end, band.userIds);
            return (
              <button key={`${band.day}-${band.start}-${band.end}`} type="button" className="overlap-chip" onClick={() => openBand(band, band.day)}>
                <b>{mode === "week" ? `${SHORT[band.day]} ` : ""}{formatRange12(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)))}</b>
                <span>{band.count} on break · {available} available</span>
                <span>{band.userIds.map((id) => personName(employees, id)).join(", ")}</span>
              </button>
            );
          })}
        </div>
      ) : null}
      {note ? <p className="lens-note" role="status">{note}</p> : null}
      {copyText ? <CopyScheduleDialog text={copyText} onClose={() => setCopyText("")} /> : null}
      {mode === "day" ? (
        <DayTimeline
          employees={roster}
          entries={dayEntries}
          allEntries={entries}
          day={day}
          axis={axis}
          hours={hours}
          focus={focus}
          onEdit={onEdit}
          onCopy={onCopy}
          onChange={changeBreak}
          onMove={(source, slot, userId) => {
            const placed = moveBreakTo(entries, source, slot, userId, day);
            if (placed.note) setNote(placed.note);
            else if (placed.entries !== entries) commitEntries(placed.entries, placed.note || "Moved the break. Not saved.");
          }}
          onRemove={(entry, index) => changeBreak(entry, index, removeBreak(entry, index))}
        />
      ) : perspective === "timeline" ? (
        <WeekTimeline
          employees={roster}
          entries={visibleEntries}
          weekStart={weekStart}
          onOpenDay={(value) => { onDay?.(value); onMode?.("day"); }}
        />
      ) : (
        <EmployeeGrid
          employees={roster}
          entries={visibleEntries}
          days={days}
          onEdit={onEdit}
        />
      )}
      {untimed.length ? (
        <div className="untimed-list">
          <h3>Untimed breaks</h3>
          <ul>
            {untimed.map((item, index) => (
              <li key={`${shiftKey(item.entry)}-${index}`}>
                <button type="button" onClick={() => onEdit?.(item.entry)}>
                  {personName(employees, item.entry.user_id)} · {SHORT[Number(item.entry.day_of_week)]} · {item.minutes} min
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function availabilityText(staff) {
  const count = staff.low === staff.high ? String(staff.low) : `${staff.low}–${staff.high}`;
  const detail = (staff.slices || []).map((slice) => (
    `${formatRange12(slice.start, slice.end)}: ${slice.available} available, ${slice.onBreak} on break`
  )).join(". ");
  const meaning = staff.low === staff.high
    ? `${staff.low} available at the same time`
    : `Fewest available at once: ${staff.low}. Most in this hour: ${staff.high}`;
  return { count, title: detail ? `${meaning}. ${detail}.` : meaning };
}

function DayTimeline({ employees, entries, allEntries, day, axis, hours, focus, onEdit, onCopy, onChange, onMove, onRemove }) {
  return (
    <div className="break-sheet" aria-label="Breaks for the day" style={{ "--hours": hours.length, "--axis-width": `${Math.max(hours.length, 8) * 72}px` }}>
      <div className="break-daybar">
        <strong>Today</strong>
        <span className="timeline-key"><i className="key-work" /> Working <i className="key-break" /> On break</span>
      </div>
      <div className="break-head">
        <div className="who">Employee</div>
        <div className="axis">{hours.map((minute) => {
          const box = barBox(minutesToClock(minute), minutesToClock(minute + 60), axis);
          return <b key={minute} style={{ left: box.left }}>{hourTick(minute)}</b>;
        })}</div>
      </div>
      <div className="break-overlap-row">
        <div className="who" title="Fewest people available at the same time">At once</div>
        <div className="track hour-staff-track">
          {hours.map((minute) => {
            const staff = hourStaffing(entries, day, minute);
            const shown = availabilityText(staff);
            const box = barBox(minutesToClock(minute), minutesToClock(minute + 60), axis);
            return (
              <button
                key={minute}
                type="button"
                className="hour-staff"
                style={{ left: box.left, width: box.width }}
                title={shown.title}
                aria-label={shown.title}
              >
                {staff.working ? shown.count : ""}
              </button>
            );
          })}
        </div>
      </div>
      {employees.map((employee) => {
        const shifts = entries.filter((entry) => Number(entry.user_id) === Number(employee.user_id) && Number(entry.day_of_week) === Number(day));
        const bars = shifts.flatMap((entry) => visibleBreaks(entry).filter((slot) => slot.start_time).map((slot, index) => ({ entry, slot, index })));
        return (
          <div
            className="break-person"
            key={employee.user_id}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              const payload = event.dataTransfer.getData("text/plain");
              if (!payload.startsWith("break|")) return;
              const [, key, start, end] = payload.split("|");
              const source = allEntries.find((entry) => shiftKey(entry) === key);
              if (!source) return;
              onMove(source, { start_time: start, end_time: end, timed: true }, Number(employee.user_id));
            }}
          >
            <div className="who" title={employee.display_name}>{employee.display_name}</div>
            <div className="track" style={{ minHeight: Math.max(44, shifts.reduce((max, entry) => Math.max(max, laneBreaks(visibleBreaks(entry)).reduce((lanes, slot) => Math.max(lanes, slot.lanes), 1)), 1) * 28 + 12) }}>
              {shifts.map((entry) => (
                <span
                  key={`shift-${shiftKey(entry)}`}
                  className="shift-span"
                  style={barBox(entry.start_time, entry.end_time, axis)}
                  title={`${employee.display_name} working ${formatRange12(entry.start_time, entry.end_time)}`}
                />
              ))}
              {bars.map(({ entry, slot, index }) => {
                const placed = laneBreaks(visibleBreaks(entry)).find((item) => item.start_time === slot.start_time && item.end_time === slot.end_time);
                return (
                <BreakBar
                  key={`${shiftKey(entry)}-${slot.start_time}-${index}`}
                  entry={entry}
                  slot={slot}
                  index={visibleBreaks(entry).findIndex((item) => item.start_time === slot.start_time && item.end_time === slot.end_time)}
                  axis={axis}
                  lane={placed?.lane || 0}
                  focused={focus?.userIds?.includes(Number(employee.user_id))}
                  onEdit={() => onEdit?.(entry)}
                  onCopy={() => onCopy?.(entry)}
                  onChange={(next) => onChange(entry, index, next)}
                  onRemove={() => onRemove(entry, visibleBreaks(entry).findIndex((item) => item.start_time === slot.start_time && item.end_time === slot.end_time))}
                />
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function BreakBar({ entry, slot, index, axis, lane = 0, focused, onEdit, onCopy, onChange, onRemove }) {
  const box = barBox(slot.start_time, slot.end_time, axis);
  const start = clockMinutes(slot.start_time);
  let end = clockMinutes(slot.end_time);
  if (end != null && start != null && end <= start) end += 24 * 60;
  const length = end != null && start != null ? end - start : 0;
  const [preview, setPreview] = useState(null);
  const [timeOpen, setTimeOpen] = useState(false);
  const label = formatRange12(slot.start_time, slot.end_time);
  const shown = preview
    ? formatRange12(minutesToClock(preview.start), minutesToClock(preview.end % (24 * 60)))
    : label;
  function nudge(event) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const delta = event.key === "ArrowLeft" ? -15 : 15;
    const next = event.shiftKey ? resizeBreak(entry, index, "end", end + delta) : slideBreak(entry, index, start + delta);
    onChange(next);
  }
  function applyTimes(startValue, endValue) {
    const nextStart = resizeBreak(entry, index, "start", clockMinutes(startValue));
    const next = resizeBreak(nextStart, index, "end", clockMinutes(endValue));
    onChange(next);
    setTimeOpen(false);
  }
  return (
    <span className={`break-bar${focused ? " is-on" : ""}`} style={{ ...box, top: 8 + lane * 30 }}>
      {preview ? <span className="drag-readout" role="status">{shown}</span> : null}
      <button
        type="button"
        className="break-edge start"
        aria-label={`Shorten or lengthen the start of the break at ${label}`}
        onPointerDown={(event) => dragEdge(event, axis, setPreview, "start", end, (minutes) => onChange(resizeBreak(entry, index, "start", minutes)))}
      />
      <button
        type="button"
        className="break-body"
        draggable
        aria-label={`Break ${label}. Arrow keys move it. Shift plus an arrow changes the end.`}
        onClick={(event) => {
          if (event.currentTarget.dataset.dragged === "1") {
            delete event.currentTarget.dataset.dragged;
            return;
          }
          setTimeOpen(true);
        }}
        onKeyDown={nudge}
        onDragStart={(event) => {
          event.dataTransfer.setData("text/plain", `break|${shiftKey(entry)}|${slot.start_time}|${slot.end_time}`);
          event.dataTransfer.effectAllowed = "move";
        }}
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          dragSlide(event, axis, start, length, setPreview, (minutes) => onChange(slideBreak(entry, index, minutes)));
        }}
      />
      <button
        type="button"
        className="break-edge end"
        aria-label="Change the break end"
        onPointerDown={(event) => dragEdge(event, axis, setPreview, "end", start, (minutes) => onChange(resizeBreak(entry, index, "end", minutes)))}
      />
      <button type="button" className="break-mini" aria-label="Edit this break time" onClick={() => setTimeOpen(true)}>Time</button>
      <button type="button" className="break-mini" aria-label="Open the shift" onClick={onEdit}>Shift</button>
      <button type="button" className="break-mini" aria-label="Copy this break" onClick={onCopy}>Copy</button>
      <button type="button" className="break-mini" aria-label="Delete this break" onClick={onRemove}>Delete</button>
      {timeOpen ? (
        <BreakTimeDialog
          start={String(slot.start_time || "").slice(0, 5)}
          end={String(slot.end_time || "").slice(0, 5)}
          onClose={() => setTimeOpen(false)}
          onApply={applyTimes}
          onEdit={onEdit}
        />
      ) : null}
    </span>
  );
}

function BreakTimeDialog({ start, end, onClose, onApply, onEdit }) {
  const [startValue, setStartValue] = useState(start);
  const [endValue, setEndValue] = useState(end);
  return (
    <form
      className="lens-dialog break-time"
      role="dialog"
      aria-label="Break time"
      onSubmit={(event) => {
        event.preventDefault();
        onApply(startValue, endValue);
      }}
      onClick={(event) => event.stopPropagation()}
      onPointerDown={(event) => event.stopPropagation()}
    >
      <header>
        <h2>Break time</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <label>Start <input aria-label="Break start" type="time" step="900" value={startValue} onChange={(event) => setStartValue(event.target.value)} required /></label>
      <label>End <input aria-label="Break end" type="time" step="900" value={endValue} onChange={(event) => setEndValue(event.target.value)} required /></label>
      <div className="dialog-actions">
        <button type="button" className="btn" onClick={onEdit}>Open shift</button>
        <button type="submit" className="btn primary">Apply</button>
      </div>
    </form>
  );
}

function dragSlide(event, axis, origin, length, onPreview, apply) {
  const track = event.currentTarget.closest(".track");
  if (!track) return;
  const rect = track.getBoundingClientRect();
  const startX = event.clientX;
  let moved = false;
  let last = origin;
  function minutesAt(clientX) {
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return Math.round((axis.startMin + ratio * axis.span) / 15) * 15;
  }
  const grabbed = minutesAt(startX);
  function move(next) {
    if (Math.abs(next.clientX - startX) < 4) return;
    moved = true;
    last = origin + (minutesAt(next.clientX) - grabbed);
    onPreview?.({ start: last, end: last + length });
  }
  function up() {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    onPreview?.(null);
    if (moved) {
      event.currentTarget.dataset.dragged = "1";
      apply(last);
    }
  }
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function dragEdge(event, axis, onPreview, edge, other, apply) {
  event.stopPropagation();
  const track = event.currentTarget.closest(".track");
  if (!track) return;
  const rect = track.getBoundingClientRect();
  let last = null;
  function minutesAt(clientX) {
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return Math.round((axis.startMin + ratio * axis.span) / 15) * 15;
  }
  function move(next) {
    last = minutesAt(next.clientX);
    onPreview?.(edge === "start" ? { start: last, end: other } : { start: other, end: last });
  }
  function up() {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    onPreview?.(null);
    if (last != null) apply(last);
  }
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function hourTick(minute) {
  const clock = minutesToClock(minute % (24 * 60));
  const hour = Number(clock.slice(0, 2));
  const suffix = hour >= 12 ? "p" : "a";
  const display = hour % 12 || 12;
  return `${display}${suffix}`;
}

function WeekTimeline({ employees, entries, weekStart, onOpenDay }) {
  return (
    <div className="week-timeline" aria-label="Breaks across the week">
      {DAY_ORDER.map((value) => (
        <VisualDay
          key={value}
          day={value}
          employees={employees}
          entries={entries.filter((entry) => Number(entry.day_of_week) === Number(value))}
          weekStart={weekStart}
          onOpenDay={onOpenDay}
        />
      ))}
    </div>
  );
}

function VisualDay({ day, employees, entries, weekStart, onOpenDay }) {
  const axis = timelineAxis(entries);
  const hours = [];
  for (let minute = axis.startMin; minute < axis.endMin; minute += 60) hours.push(minute);
  const dateLabel = plannerDateLabel(weekStart, day);
  if (!entries.length) {
    return (
      <section className="break-sheet is-empty" aria-label={`Breaks on ${SHORT[day]}`}>
        <div className="break-daybar">
          <button type="button" className="day-toggle" onClick={() => onOpenDay(day)}>
            {SHORT[day]}
            <small>{dateLabel}</small>
          </button>
          <span>No timed breaks</span>
        </div>
      </section>
    );
  }
  return (
    <section className="break-sheet" aria-label={`Breaks on ${SHORT[day]}`} style={{ "--hours": hours.length, "--axis-width": `${Math.max(hours.length, 8) * 72}px` }}>
      <div className="break-daybar">
        <button type="button" className="day-toggle" onClick={() => onOpenDay(day)}>
          {SHORT[day]}
          <small>{dateLabel}</small>
        </button>
        <span className="timeline-key"><i className="key-work" /> Working <i className="key-break" /> On break</span>
      </div>
      <div className="break-head">
        <div className="who">Employee</div>
        <div className="axis">{hours.map((minute) => {
          const box = barBox(minutesToClock(minute), minutesToClock(minute + 60), axis);
          return <b key={minute} style={{ left: box.left }}>{hourTick(minute)}</b>;
        })}</div>
      </div>
      <div className="break-overlap-row">
        <div className="who" title="Fewest people available at the same time">At once</div>
        <div className="track hour-staff-track">
          {hours.map((minute) => {
            const staff = hourStaffing(entries, day, minute);
            const shown = availabilityText(staff);
            const box = barBox(minutesToClock(minute), minutesToClock(minute + 60), axis);
            return (
              <button
                key={minute}
                type="button"
                className="hour-staff"
                style={{ left: box.left, width: box.width }}
                title={shown.title}
                aria-label={shown.title}
              >
                {staff.working ? shown.count : ""}
              </button>
            );
          })}
        </div>
      </div>
      {employees.map((employee) => {
        const shifts = entries.filter((entry) => Number(entry.user_id) === Number(employee.user_id));
        const bars = shifts.flatMap((entry) => laneBreaks(visibleBreaks(entry)).map((slot) => ({ entry, slot })));
        const lanes = Math.max(1, ...bars.map((item) => item.slot.lanes || 1));
        return (
          <div className="break-person" key={employee.user_id}>
            <div className="who" title={employee.display_name}>{employee.display_name}</div>
            <div className="track" style={{ minHeight: 12 + lanes * 30 }}>
              {shifts.map((entry) => (
                <span
                  key={`shift-${shiftKey(entry)}`}
                  className="shift-span"
                  style={barBox(entry.start_time, entry.end_time, axis)}
                  title={`${employee.display_name} working ${formatRange12(entry.start_time, entry.end_time)}`}
                />
              ))}
              {bars.map(({ entry, slot }) => {
                const label = formatRange12(slot.start_time, slot.end_time);
                const staff = hourStaffing(entries, day, Math.floor(slot.start / 60) * 60);
                const during = (staff.slices || []).find((slice) => {
                  const open = clockMinutes(slice.start);
                  const close = clockMinutes(slice.end);
                  return open != null && close != null && open <= slot.start && slot.start < close;
                });
                const duringText = during
                  ? `${formatRange12(during.start, during.end)}: ${during.available} available, ${during.onBreak} on break`
                  : `${staff.low} available at once`;
                return (
                  <button
                    key={`${shiftKey(entry)}-${slot.start_time}-${slot.lane}`}
                    type="button"
                    className="break-bar is-quiet"
                    style={{ ...barBox(slot.start_time, slot.end_time, axis), top: 8 + slot.lane * 30 }}
                    aria-label={`${employee.display_name} on break ${label}. ${duringText}.`}
                    title={`${employee.display_name} · ${label} · ${duringText}`}
                    onClick={() => onOpenDay(day)}
                  />
                );
              })}
            </div>
          </div>
        );
      })}
    </section>
  );
}

function EmployeeGrid({ employees, entries, days, onEdit }) {
  return (
    <div className="plan-grid week" role="table" aria-label="Breaks by employee">
      <div className="plan-head"><span>Employee</span>{days.map((value) => <span key={value}>{SHORT[value]}</span>)}</div>
      {employees.map((employee) => (
        <div className="plan-row" key={employee.user_id}>
          <strong>{employee.display_name}</strong>
          {days.map((value) => {
            const shifts = entries.filter((entry) => Number(entry.user_id) === Number(employee.user_id) && Number(entry.day_of_week) === Number(value));
            return (
              <div className="plan-cell" key={value}>
                {shifts.flatMap((entry) => visibleBreaks(entry).map((slot, index) => (
                  <button key={`${shiftKey(entry)}-${index}`} type="button" className="task-card is-break" onClick={() => onEdit?.(entry)}>
                    <strong>Break</strong>
                    <span>{slot.start_time ? formatRange12(slot.start_time, slot.end_time) : `${slot.minutes} min, untimed`}</span>
                  </button>
                )))}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}
