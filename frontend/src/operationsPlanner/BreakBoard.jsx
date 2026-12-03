import { useState } from "react";
import { DAY_ORDER, breakOverlapBands, clockMinutes, minutesToClock } from "./plannerModel";
import {
  barBox,
  moveBreakTo,
  removeBreak,
  resizeBreak,
  shiftKey,
  slideBreak,
  timelineAxis,
  visibleBreaks,
} from "./plannerGeometry";
import { breakScheduleText, formatRange12, plannerDateLabel } from "./plannerClipboard";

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
  orgName = "VeeWash",
  onCommit,
  onEdit,
  onCopy,
  onMode,
  onDay,
}) {
  const [perspective, setPerspective] = useState("timeline");
  const [summaryOpen, setSummaryOpen] = useState(true);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [employeeFilter, setEmployeeFilter] = useState([]);
  const [roleFilter, setRoleFilter] = useState("");
  const [focus, setFocus] = useState(null);
  const [note, setNote] = useState("");
  const [copied, setCopied] = useState(false);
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
      setNote(text);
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
        <div className="seg" role="group" aria-label="Day or week">
          <button type="button" aria-pressed={mode === "day"} onClick={() => onMode?.("day")}>Day</button>
          <button type="button" aria-pressed={mode === "week"} onClick={() => onMode?.("week")}>Week</button>
        </div>
        {mode === "week" ? (
          <div className="seg" role="group" aria-label="Break perspective">
            <button type="button" aria-pressed={perspective === "timeline"} onClick={() => setPerspective("timeline")}>Timeline</button>
            <button type="button" aria-pressed={perspective === "grid"} onClick={() => setPerspective("grid")}>Employee grid</button>
          </div>
        ) : null}
        <button type="button" className="btn" aria-expanded={filtersOpen} onClick={() => setFiltersOpen((open) => !open)}>Filters</button>
        <button type="button" className="btn" aria-expanded={summaryOpen} onClick={() => setSummaryOpen((open) => !open)}>Overlap</button>
        <span className="spacer" />
        <button type="button" className="btn" onClick={copySchedule}>{copied ? "Copied" : "Copy Schedule"}</button>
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

function DayTimeline({ employees, entries, allEntries, day, axis, hours, focus, onEdit, onCopy, onChange, onMove, onRemove }) {
  return (
    <div className="break-sheet" aria-label="Breaks for the day">
      <div className="break-head">
        <div className="who">Employee</div>
        <div className="axis">{hours.map((minute) => {
          const box = barBox(minutesToClock(minute), minutesToClock(minute + 60), axis);
          return <b key={minute} style={{ left: box.left }}>{hourTick(minute)}</b>;
        })}</div>
      </div>
      <div className="break-overlap-row">
        <div className="who">On break</div>
        <div className="track">
          {breakOverlapBands(entries).map((band) => (
            <span
              key={`${band.start}-${band.end}`}
              className={`count-bar${focus && focus.start === band.start ? " is-on" : ""}`}
              style={barBox(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)), axis)}
            >
              {band.count}
            </span>
          ))}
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
            <div className="track">
              {bars.map(({ entry, slot, index }) => (
                <BreakBar
                  key={`${shiftKey(entry)}-${slot.start_time}-${index}`}
                  entry={entry}
                  slot={slot}
                  index={visibleBreaks(entry).findIndex((item) => item.start_time === slot.start_time && item.end_time === slot.end_time)}
                  axis={axis}
                  focused={focus?.userIds?.includes(Number(employee.user_id))}
                  onEdit={() => onEdit?.(entry)}
                  onCopy={() => onCopy?.(entry)}
                  onChange={(next) => onChange(entry, index, next)}
                  onRemove={() => onRemove(entry, visibleBreaks(entry).findIndex((item) => item.start_time === slot.start_time && item.end_time === slot.end_time))}
                />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function BreakBar({ entry, slot, index, axis, focused, onEdit, onCopy, onChange, onRemove }) {
  const box = barBox(slot.start_time, slot.end_time, axis);
  const start = clockMinutes(slot.start_time);
  let end = clockMinutes(slot.end_time);
  if (end != null && start != null && end <= start) end += 24 * 60;
  function nudge(event) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const delta = event.key === "ArrowLeft" ? -15 : 15;
    const next = event.shiftKey ? resizeBreak(entry, index, "end", end + delta) : slideBreak(entry, index, start + delta);
    onChange(next);
  }
  return (
    <span className={`break-bar${focused ? " is-on" : ""}`} style={box}>
      <button
        type="button"
        className="break-edge"
        aria-label={`Shorten or lengthen the start of the break at ${formatRange12(slot.start_time, slot.end_time)}`}
        onPointerDown={(event) => dragEdge(event, axis, (minutes) => onChange(resizeBreak(entry, index, "start", minutes)))}
      />
      <button
        type="button"
        className="break-body"
        draggable
        aria-label={`Break ${formatRange12(slot.start_time, slot.end_time)}. Arrow keys move it. Shift plus an arrow changes the end.`}
        onClick={(event) => {
          if (event.currentTarget.dataset.dragged === "1") {
            delete event.currentTarget.dataset.dragged;
            return;
          }
          onEdit();
        }}
        onKeyDown={nudge}
        onDragStart={(event) => {
          event.dataTransfer.setData("text/plain", `break|${shiftKey(entry)}|${slot.start_time}|${slot.end_time}`);
          event.dataTransfer.effectAllowed = "move";
        }}
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          dragSlide(event, axis, start, (minutes) => onChange(slideBreak(entry, index, minutes)));
        }}
      >
        {formatRange12(slot.start_time, slot.end_time)}
      </button>
      <button
        type="button"
        className="break-edge"
        aria-label="Change the break end"
        onPointerDown={(event) => dragEdge(event, axis, (minutes) => onChange(resizeBreak(entry, index, "end", minutes)))}
      />
      <button type="button" className="break-mini" aria-label="Copy this break" onClick={onCopy}>Copy</button>
      <button type="button" className="break-mini" aria-label="Delete this break" onClick={onRemove}>Delete</button>
    </span>
  );
}

function dragSlide(event, axis, origin, apply) {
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
  }
  function up() {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    if (moved) {
      event.currentTarget.dataset.dragged = "1";
      apply(last);
    }
  }
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function dragEdge(event, axis, apply) {
  event.stopPropagation();
  const track = event.currentTarget.closest(".track");
  if (!track) return;
  const rect = track.getBoundingClientRect();
  let last = null;
  function minutesAt(clientX) {
    const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
    return Math.round((axis.startMin + ratio * axis.span) / 15) * 15;
  }
  function move(next) { last = minutesAt(next.clientX); }
  function up() {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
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

function packBands(bands) {
  const lanes = [];
  return bands.map((band) => {
    let lane = lanes.findIndex((end) => end <= band.start);
    if (lane < 0) {
      lane = lanes.length;
      lanes.push(band.end);
    } else lanes[lane] = band.end;
    return { ...band, lane };
  });
}

function WeekTimeline({ employees, entries, weekStart, onOpenDay }) {
  const axis = { startMin: 6 * 60, endMin: 22 * 60, span: 16 * 60 };
  const hours = [];
  for (let minute = axis.startMin; minute < axis.endMin; minute += 120) hours.push(minute);
  return (
    <div className="week-timeline" aria-label="Breaks across the week">
      <div className="week-day week-axis-row">
        <span />
        <div className="week-scroll">
          <div className="week-scale">
            {hours.map((minute) => (
              <b key={minute} style={{ left: barBox(minutesToClock(minute), minutesToClock(minute + 60), axis).left }}>{hourTick(minute)}</b>
            ))}
          </div>
        </div>
      </div>
      {DAY_ORDER.map((value) => {
        const dayEntries = entries.filter((entry) => Number(entry.day_of_week) === Number(value));
        const placed = packBands(breakOverlapBands(dayEntries));
        const lanes = Math.max(1, ...placed.map((band) => band.lane + 1));
        return (
          <section className="week-day" key={value}>
            <button type="button" className="day-toggle" onClick={() => onOpenDay(value)}>
              {SHORT[value]}
              <small>{plannerDateLabel(weekStart, value).split(", ").slice(1).join(", ")}</small>
            </button>
            <div className="week-scroll">
              <div className="week-track" style={{ height: 8 + lanes * 28 }}>
                {placed.map((band) => {
                  const names = band.userIds.map((id) => personName(employees, id)).join(", ");
                  const label = formatRange12(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)));
                  return (
                    <button
                      key={`${band.start}-${band.end}`}
                      type="button"
                      className="mini-break"
                      style={{ ...barBox(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)), axis), top: 4 + band.lane * 28 }}
                      title={`${label} · ${band.count} on break · ${names}`}
                      aria-label={`${label}, ${band.count} on break, ${names}. Open ${SHORT[value]}.`}
                      onClick={() => onOpenDay(value)}
                    >
                      {band.count}
                    </button>
                  );
                })}
              </div>
            </div>
            {placed.length ? (
              <p className="week-caption">
                {placed.map((band) => `${formatRange12(minutesToClock(band.start), minutesToClock(band.end % (24 * 60)))}: ${band.userIds.map((id) => personName(employees, id)).join(", ")}`).join(" · ")}
              </p>
            ) : <p className="week-caption">No timed breaks</p>}
          </section>
        );
      })}
    </div>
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
