/** Which checkout lanes a session may see. The server remains authoritative. */

export function visibleRushTabs(access) {
  if (!access?.ready) return [];
  const standard = !!access.allow_standard;
  const rush = !!access.allow_rush;
  const tabs = [];
  if (standard && rush) tabs.push("ALL");
  if (rush) tabs.push("RUSH");
  if (standard) tabs.push("NON-RUSH");
  return tabs;
}

export function orderVisibleForLanes(row, access, rushOf) {
  if (!access?.ready) return false;
  const rush = rushOf(row) === "RUSH";
  if (rush) return !!access.allow_rush;
  return !!access.allow_standard;
}

export function initialRushTab(access, requested) {
  const tabs = visibleRushTabs(access);
  if (requested && tabs.includes(requested)) return requested;
  return tabs[0] || "ALL";
}
