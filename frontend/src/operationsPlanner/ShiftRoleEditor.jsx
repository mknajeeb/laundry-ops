import { useImperativeHandle, useState } from "react";
import { displayScheduleRoleName, scheduleRoleLabel } from "../components/weeklySchedule/weeklyScheduleRoles";
import { effectiveRoleRows, storedRoleSegments } from "./plannerGeometry";
import { clockMinutes } from "./plannerModel";
import { plannerRoleOptions } from "./plannerRoleChoices";

const clock = (value) => String(value || "").slice(0, 5);
const emptyChange = { role: "", start_time: "", end_time: "", flexible_end: false };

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

export default function ShiftRoleEditor({ entry, roles, onChange, pendingRoleRef }) {
  const [next, setNext] = useState(emptyChange);
  const rows = editableRows(entry);
  const effective = effectiveRoleRows({ ...entry, role_assignments: rows });
  const adding = Boolean(next.role || next.start_time || next.end_time || next.flexible_end);
  const canAdd = roles.some(({ code }) => code === next.role) && clockMinutes(next.start_time) != null
    && (next.flexible_end || (clockMinutes(next.end_time) != null && next.start_time !== next.end_time));
  useImperativeHandle(pendingRoleRef, () => () => {
    if (!adding) return "";
    if (!next.role) return "Choose a role for the new role change.";
    if (clockMinutes(next.start_time) == null) return "Enter the new role change’s start time.";
    if (!next.flexible_end && clockMinutes(next.end_time) == null) return "Enter the new role change’s end time or select No fixed end time.";
    if (!canAdd) return "Check the new role change’s role and times.";
    return "Select Add role to include the new role change, or cancel it.";
  }, [adding, canAdd, next]);

  const isOpen = (row) => row.flexible_end === true || (row.flexible_end == null && entry.flexible_end && !row.end_time);
  const save = (items) => {
    const role_assignments = items.map((row) => {
      const { role, start_time, end_time, remarks } = row;
      const flexible_end = isOpen(row);
      return {
        role,
        start_time: clock(start_time),
        end_time: flexible_end ? null : clock(end_time),
        ...(flexible_end || !end_time ? { flexible_end } : {}),
        ...(remarks ? { remarks } : {}),
      };
    });
    onChange({ role_assignments, role: [...new Set(items.map((item) => item.role))].join(","), initialRoleInheritsShift: false });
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
    const noEnd = isOpen(row);
    return <>
      <label>Role<select aria-label={label} value={row.role} onChange={(e) => update({ role: e.target.value })}>{options(row.role, rows.includes(row))}</select></label>
      <label>Start<input aria-label={`${label} start`} type="time" value={clock(row.start_time)} onChange={(e) => update({ start_time: e.target.value })} /></label>
      <label>End<input aria-label={`${label} end`} type="time" disabled={noEnd} value={noEnd ? "" : clock(row.end_time)} onChange={(e) => update({ end_time: e.target.value })} /></label>
      <label className="check"><input aria-label={`${label} no fixed end time`} type="checkbox" checked={noEnd} onChange={(e) => update({ flexible_end: e.target.checked, end_time: e.target.checked ? null : "" })} /> No fixed end time</label>
    </>;
  }
  const chooseInitialRole = (role) => onChange({ role, role_assignments: [], initialRoleInheritsShift: true });
  return <section className="sec" aria-label="Role timings">
    <h3>Roles</h3>
    <p className="quiet">A new initial role starts with the shift’s timing. You can edit role times independently. An open role runs until the next role starts or the shift ends, if either time is known.</p>
    {rows.length === 0 && !entry.role ? (
      <label>Initial role<select aria-label="Initial role" value="" onChange={(event) => chooseInitialRole(event.target.value)}>{options("", false)}</select></label>
    ) : null}
    <ul className="segs">
      {rows.map((row, index) => {
        const label = index ? `Role change ${index}` : "Initial role";
        const resolved = effective.find((r) => r.index === index);
        return <li key={index} className="role-timing">
          <strong>{label}</strong>
          <div className="role-timing-fields">
            {fields(row, label, (change) => {
              if (entry.initialRoleInheritsShift && rows.length === 1 && change.role) {
                chooseInitialRole(change.role);
                return;
              }
              save(rows.map((item, i) => i === index ? { ...item, flexible_end: isOpen(item), ...change } : item));
            })}
          </div>
          {resolved?.flexible_end && resolved.end_time ? <small>Effective end: {resolved.end_time}</small> : null}
          <button type="button" className="btn danger" onClick={() => {
            if (rows.length === 1) setNext(emptyChange);
            save(rows.filter((_, i) => i !== index));
          }}>Remove role</button>
        </li>;
      })}
    </ul>
    {rows.length || entry.role ? <div className="role-timing">
      <strong>Add role change</strong>
      <div className="role-timing-fields">{fields(next, "New role", (change) => setNext((previous) => ({ ...previous, ...change })))}</div>
      <button type="button" className="btn" disabled={!canAdd} onClick={() => {
        const start = clockMinutes(entry.start_time);
        const changeAt = clockMinutes(next.start_time);
        const duration = (clockMinutes(entry.end_time) - start + 1440) % 1440;
        const offset = (changeAt - start + 1440) % 1440;
        const split = entry.initialRoleInheritsShift && rows.length === 1 && !entry.flexible_end
          && start != null && clockMinutes(entry.end_time) != null && offset > 0 && offset < duration;
        save([...(split ? [{ ...rows[0], end_time: next.start_time }] : rows), next]);
        setNext(emptyChange);
      }}>Add role</button>
      {adding ? <button type="button" className="btn" onClick={() => setNext(emptyChange)}>Cancel role change</button> : null}
    </div> : null}
  </section>;
}
