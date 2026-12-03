/** Selection helpers for the announcement composer. Sending stays on the server. */

export function employeeId(person) {
  return Number(person?.user_id ?? person?.id);
}

export function toggleEmployee(selected, id) {
  const key = Number(id);
  const current = Array.isArray(selected) ? selected.map(Number) : [];
  return current.includes(key) ? current.filter((row) => row !== key) : [...current, key];
}

export function selectEmployees(people) {
  return [...new Set((people || []).map(employeeId).filter((id) => Number.isFinite(id)))];
}

export function clearEmployees() {
  return [];
}

export function pageOf(rows, page, size = 20) {
  const list = Array.isArray(rows) ? rows : [];
  const perPage = Math.max(1, Number(size) || 20);
  const pages = Math.max(1, Math.ceil(list.length / perPage));
  const current = Math.min(Math.max(1, Number(page) || 1), pages);
  const start = (current - 1) * perPage;
  return { page: current, pages, rows: list.slice(start, start + perPage) };
}

export function setExclusion(excluded, id, exclude) {
  const key = Number(id);
  const current = new Set((excluded || []).map(Number).filter((row) => Number.isFinite(row)));
  if (exclude) current.add(key);
  else current.delete(key);
  return [...current];
}

export function bulkExclusion(excluded, ids, exclude) {
  return (ids || []).reduce((current, id) => setExclusion(current, id, exclude), excluded || []);
}

export function formatDeliveryWhen(value) {
  const text = String(value || "");
  const match = text.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
  if (!match) return text || "—";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const hour = Number(match[4]);
  const suffix = hour >= 12 ? "PM" : "AM";
  const displayHour = hour % 12 || 12;
  return `${months[Number(match[2]) - 1]} ${Number(match[3])} · ${displayHour}:${match[5]} ${suffix}`;
}

export const ATTENTION_CODES = ["permission_required", "opted_out", "unlinked"];
export const ISSUES_EVENT = "lost_found.item_reported";

export function matchesReadinessFilter(person, filter) {
  const code = person?.readiness || "";
  if (filter === "ready") return code === "ready";
  if (filter === "attention") return ATTENTION_CODES.includes(code);
  if (filter === "missing") return code === "not_registered";
  if (filter === "pending") return code === "verification_pending";
  if (filter === "blocked") return code === "admin_revoked";
  return true;
}

export function overviewMetrics(employees) {
  const rows = employees || [];
  return {
    ready: rows.filter((person) => matchesReadinessFilter(person, "ready")).length,
    attention: rows.filter((person) => matchesReadinessFilter(person, "attention")).length,
    missing: rows.filter((person) => matchesReadinessFilter(person, "missing")).length,
  };
}

export function unreachableAssignees(assignees) {
  return (assignees || []).filter((person) => person && person.reachable !== true);
}

export function issuesRecipientGaps(assignees) {
  return unreachableAssignees(assignees).filter((person) => (person.event_keys || []).includes(ISSUES_EVENT));
}

export function resultLabel(result) {
  return {
    accepted: "Accepted by provider",
    no_device: "No eligible device",
    failed: "Provider failed",
    queued: "Queued",
    submitted: "Submitted",
  }[result] || "Provider failed";
}
