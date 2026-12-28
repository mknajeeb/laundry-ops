/**
 * Temporary Rinse partner Performance gate.
 *
 * Restore Rinse partner Performance by setting this to `true` and the matching
 * backend flag `RINSE_PARTNER_PERFORMANCE_ENABLED` in
 * `backend/rinse_partner_access.py`.
 *
 * Management roles (ADMIN / OPS / MANAGER / platform admins) keep access
 * regardless of this flag. Historical Performance data and calculations stay
 * in place; this only controls partner-facing nav, routes, and API reads.
 *
 * Other partner modules, including Recording Equipment Dashboard, stay on the
 * existing `partnerModuleVisible` / `partnerLanding` path.
 */
export const RINSE_PARTNER_PERFORMANCE_ENABLED = false;

export const RINSE_PERFORMANCE_PATH = "/rinse/performance";
export const RINSE_PARTNER_FALLBACK_PATH = "/performance/weekly-schedule";

export function rinsePartnerPerformanceEnabled() {
  return RINSE_PARTNER_PERFORMANCE_ENABLED === true;
}

export function rinsePartnerDefaultPath() {
  return rinsePartnerPerformanceEnabled()
    ? RINSE_PERFORMANCE_PATH
    : RINSE_PARTNER_FALLBACK_PATH;
}

export function isRinsePerformancePath(pathname) {
  const path = String(pathname || "").replace(/\/+$/, "") || "/";
  return path === RINSE_PERFORMANCE_PATH || path.startsWith(`${RINSE_PERFORMANCE_PATH}/`);
}
