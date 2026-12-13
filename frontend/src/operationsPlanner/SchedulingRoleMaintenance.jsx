import { useEffect, useState } from "react";
import { ROLE_COLOR } from "./plannerGeometry";
import { movedSchedulingRoleCodes, schedulingRoleChanges } from "./schedulingRoleMaintenanceModel";
import "./schedulingRoleMaintenance.css";

const ENDPOINT = "/operations-planner/v2/scheduling-roles";
const defaultRoleColor = (code) => ROLE_COLOR[code] || "#334155";

function draftFor(role) {
  return role ?? { name: "", short_code: "", color: null, display_order: "" };
}

function errorText(error) {
  return error?.response?.data?.error || error?.message || "Scheduling roles could not be saved.";
}

/** Mount inside Planner Settings. `onSaved` receives the server's `{ roles }` result. */
export default function SchedulingRoleMaintenance({ api, onSaved }) {
  const [roles, setRoles] = useState(null);
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    api(ENDPOINT)
      .then(({ data }) => { if (active) setRoles(data.roles); })
      .catch((err) => { if (active) setError(errorText(err)); });
    return () => { active = false; };
  }, [api, loadAttempt]);

  async function save(path, method, data, message) {
    setPending(true);
    setError("");
    setNotice("");
    let result;
    try {
      ({ data: result } = await api(path, { method, data }));
      setRoles(result.roles);
      setEditing(null);
      setNotice(message);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setPending(false);
    }
    if (result) onSaved?.(result);
  }

  const shown = (roles || []).filter((row) => row.active || showInactive);
  const inactiveCount = (roles || []).filter((row) => !row.active).length;
  const original = roles?.find((row) => row.code === editing?.code);
  const color = editing?.color || defaultRoleColor(editing?.code);
  const submit = (event) => {
    event.preventDefault();
    const changes = schedulingRoleChanges(editing, original);
    if (!Object.keys(changes).length) {
      setEditing(null);
      return;
    }
    save(original ? `${ENDPOINT}/${encodeURIComponent(original.code)}` : ENDPOINT,
      original ? "PATCH" : "POST", changes, original ? "Scheduling role updated." : "Scheduling role added.");
  };
  const change = (field) => (event) => setEditing((current) => ({ ...current, [field]: event.target.value }));
  const move = (index, offset) => {
    const codes = movedSchedulingRoleCodes(roles, shown, index, offset);
    if (codes) save(`${ENDPOINT}/reorder`, "PUT", { codes }, "Scheduling role order updated.");
  };

  return (
    <section className="ops-scheduling-role-maintenance" aria-label="Scheduling Role Maintenance">
      <h3>Scheduling Role Maintenance</h3>
      <p className="quiet">Manage roles for new shifts. Deactivation keeps existing shifts and does not change clock-in roles.</p>
      {error ? <p role="alert" className="ops-warn">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {!roles && !error ? <p role="status">Loading scheduling roles…</p> : null}
      {!roles && error ? <button type="button" className="btn" onClick={() => { setError(""); setLoadAttempt((value) => value + 1); }}>Retry</button> : null}
      {roles ? (
        <>
          <div className="ops-scheduling-role-actions">
            <button type="button" className="btn" disabled={pending || Boolean(editing)} onClick={() => { setNotice(""); setEditing(draftFor()); }}>
              Add scheduling role
            </button>
            {inactiveCount ? (
              <button type="button" className="btn" disabled={pending || Boolean(editing)} aria-pressed={showInactive} onClick={() => setShowInactive((value) => !value)}>
                {showInactive ? "Hide inactive roles" : `Show inactive roles (${inactiveCount})`}
              </button>
            ) : null}
          </div>
          {editing ? (
            <form onSubmit={submit} aria-label={original ? `Edit ${original.name}` : "Add scheduling role"}>
              <fieldset disabled={pending}>
                <label>Name <input value={editing.name} required maxLength={64} onChange={change("name")} /></label>
                <label>Abbreviation <input value={editing.short_code} required pattern="[A-Za-z0-9]{3}" maxLength={3} onChange={change("short_code")} /></label>
                <label>Color <input type="color" value={color} onChange={change("color")} /></label>
                <label>Display order <input type="number" value={editing.display_order} min={-2147483648} max={2147483647} step={1} required={Boolean(original)} placeholder={original ? undefined : "Last"} onChange={change("display_order")} /></label>
                <div className="ops-scheduling-role-actions">
                  <button type="button" className="btn" disabled={editing.color === null} onClick={() => setEditing((current) => ({ ...current, color: null }))}>Use default color</button>
                  <button type="submit" className="btn">{pending ? "Saving…" : "Save role"}</button>
                  <button type="button" className="btn" onClick={() => { setError(""); setEditing(null); }}>Cancel</button>
                </div>
              </fieldset>
            </form>
          ) : null}
          {shown.length ? (
            <ul>
              {shown.map((role, index) => (
                <li key={role.code}>
                  <span className="ops-scheduling-role-name">
                    <span aria-hidden="true" className="ops-scheduling-role-swatch" style={{ backgroundColor: role.color || defaultRoleColor(role.code) }} />
                    <span>{role.name} <small>{role.short_code}{role.active ? "" : " · Inactive"}</small></span>
                  </span>
                  <span className="ops-scheduling-role-actions">
                    <button type="button" className="btn" aria-label={`Move ${role.name} up`} disabled={pending || Boolean(editing) || index === 0} onClick={() => move(index, -1)}>↑</button>
                    <button type="button" className="btn" aria-label={`Move ${role.name} down`} disabled={pending || Boolean(editing) || index === shown.length - 1} onClick={() => move(index, 1)}>↓</button>
                    <button type="button" className="btn" aria-label={`Edit ${role.name}`} disabled={pending || Boolean(editing)} onClick={() => { setNotice(""); setEditing(draftFor(role)); }}>Edit</button>
                    <button type="button" className="btn" aria-label={`${role.active ? "Deactivate" : "Activate"} ${role.name}`} disabled={pending || Boolean(editing)}
                      onClick={() => save(`${ENDPOINT}/${encodeURIComponent(role.code)}`, "PATCH", { active: !role.active },
                        `${role.name} ${role.active ? "deactivated" : "activated"}.`)}>
                      {role.active ? "Deactivate" : "Activate"}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          ) : <p className="quiet">No active scheduling roles.</p>}
        </>
      ) : null}
    </section>
  );
}
