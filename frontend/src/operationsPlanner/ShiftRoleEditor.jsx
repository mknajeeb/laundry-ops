import { useState } from "react";
import { displayScheduleRoleName, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { effectiveRoleRows, storedRoleSegments } from "./plannerGeometry";
import { clockMinutes } from "./plannerModel";
import { plannerRoleOptions } from "./plannerRoleChoices";

const clock = (value) => String(value || "").slice(0, 5);

function editableRows(entry) {
  const rows = storedRoleSegments(entry);
  const origin = clockMinutes(entry.start_time) ?? 0;
  const offset = (row) => {
    const minute = clockMinutes(row.start_time);
    return minute == null ? Infinity : (minute - origin + 1440) % 1440;
  };
  if (rows.length) return rows.sort((a, b) => offset(a) - offset(b));
  const role = String(entry.role || "").trim();
  return role && !role.includes(",") ? [{
    role,
    start_time: entry.start_time,
    end_time: entry.flexible_end ? null : entry.end_time,
    flexible_end: Boolean(entry.flexible_end),
  }] : [];
}

export default function ShiftRoleEditor({ entry, roles, onChange }) {
  const [next, setNext] = useState({ role: "", start_time: "", end_time: "", flexible_end: false });
  const rows = editableRows(entry);
  const effective = effectiveRoleRows({ ...entry, role_assignments: rows });
  const save = (items) => {
    const role_assignments = items.map(({ role, start_time, end_time, flexible_end, remarks }) => ({
      role,
      start_time: clock(start_time),
      end_time: flexible_end ? null : clock(end_time),
      ...(flexible_end || !end_time ? { flexible_end: Boolean(flexible_end) } : {}),
      ...(remarks ? { remarks } : {}),
    }));
    onChange({ role_assignments, role: [...new Set(items.map((item) => item.role))].join(",") });
  };
  const options = (selected, saved) => <>
    <option value="" disabled={Boolean(selected)}>Choose a role</option>
    {plannerRoleOptions(roles, {
      selected: saved ? selected : "",
      labelForCode: (code, name) => name ? displayScheduleRoleName(code, name) : scheduleRoleLabel(code),
    }).map(({ code, label, savedOnly }) => (
      <option key={code} value={code}>{label}{savedOnly ? " (saved)" : ""}</option>
    ))}
  </>;
  function fields(row, label, update) {
    const noEnd = row.flexible_end === true || (row.flexible_end == null && !row.end_time && rows.includes(row));
    return <>
      <label>Role<select aria-label={label} value={row.role} onChange={(e) => update({ role: e.target.value })}>{options(row.role, rows.includes(row))}</select></label>
      <label>Start<input aria-label={`${label} start`} type="time" value={clock(row.start_time)} onChange={(e) => update({ start_time: e.target.value })} /></label>
      <label>End<input aria-label={`${label} end`} type="time" disabled={noEnd} value={noEnd ? "" : clock(row.end_time)} onChange={(e) => update({ end_time: e.target.value })} /></label>
      <label className="check"><input aria-label={`${label} no fixed end time`} type="checkbox" checked={noEnd} onChange={(e) => update({ flexible_end: e.target.checked, end_time: e.target.checked ? null : "" })} /> No fixed end time</label>
    </>;
  }
  const nextRow = { ...next, start_time: next.start_time || (!rows.length ? entry.start_time : "") };
  return <section className="sec" aria-label="Role timings">
    <h3>Roles</h3>
    <p className="quiet">Role times are independent of shift times. An open role runs until the next role starts or the shift ends, if either time is known.</p>
    <ul className="segs">
      {rows.map((row, index) => {
        const label = index ? `Role change ${index}` : "Initial role";
        const resolved = effective.find((r) => r.index === index);
        return <li key={index} className="role-timing">
          <strong>{label}</strong>
          <div className="role-timing-fields">
            {fields(row, label, (change) => save(rows.map((item, i) => i === index ? {
              ...item,
              flexible_end: item.flexible_end ?? !item.end_time,
              ...change,
            } : { ...item, flexible_end: item.flexible_end ?? !item.end_time })))}
          </div>
          {resolved?.flexible_end && resolved.end_time ? <small>Effective end: {resolved.end_time}</small> : null}
          <button type="button" className="btn danger" onClick={() => save(rows.filter((_, i) => i !== index)
            .map((item) => ({ ...item, flexible_end: item.flexible_end ?? !item.end_time })))}>Remove role</button>
        </li>;
      })}
    </ul>
    <div className="role-timing">
      <strong>{rows.length ? "Add role change" : "Add initial role"}</strong>
      <div className="role-timing-fields">{fields(nextRow, "New role", (change) => setNext((previous) => ({ ...previous, ...change })))}</div>
      <button type="button" className="btn" disabled={!roles.some(({ code }) => code === nextRow.role) || !nextRow.start_time || (!nextRow.flexible_end && (!nextRow.end_time || nextRow.start_time === nextRow.end_time))} onClick={() => {
        save([...rows.map((item) => ({ ...item, flexible_end: item.flexible_end ?? !item.end_time })), nextRow]);
        setNext({ role: "", start_time: "", end_time: "", flexible_end: false });
      }}>Add role</button>
    </div>
  </section>;
}
