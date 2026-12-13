/** SessionStorage helpers for /pin/:orgSlug phone hub. */

const SESSION_KEY = "washpro_pin_hub_session";
/** Marks a short Washpro login opened from the phone PIN menu (inventory). */
const APP_SESSION_KEY = "washpro_pin_hub_app_session";

export function loadPinHubSession() {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed?.token || !parsed?.organization_slug || !parsed?.pin) return null;
    return parsed;
  } catch {
    return null;
  }
}

/** Keep the PIN menu fields the launcher reads. A fresh PIN entry uses this object. */
export function pinHubSessionFromApi(body, { pin, slug } = {}) {
  const source = body && typeof body === "object" ? body : {};
  const attendance = source.attendance || null;
  return {
    token: source.token,
    pin,
    organization_slug: source.organization_slug || slug,
    organization_id: source.organization_id,
    employee_id: source.employee_id,
    employee_name: source.employee_name,
    employee_first_name: source.employee_first_name,
    features: source.features || {},
    feature_order: Array.isArray(source.feature_order) ? source.feature_order : undefined,
    maintenance_token: source.maintenance_token || null,
    expires_in_seconds: source.expires_in_seconds,
    attendance,
    selection_tree: Array.isArray(source.selection_tree) ? source.selection_tree : null,
    notifications_enabled: source.notifications_enabled === true,
    ...(source.issue_reports_enabled === true || source.issue_reports_enabled === false
      ? { issue_reports_enabled: source.issue_reports_enabled === true }
      : {}),
    ...(source.issues_access === "allow" || source.issues_access === "deny" || source.issues_access === "inherited"
      ? { issues_access: source.issues_access }
      : {}),
    report_issue_grant: source.report_issue_grant === true,
    report_issue_allowed: source.report_issue_allowed === true,
    report_issue_needs_clock: source.report_issue_needs_clock === true,
    is_system: source.is_system === true,
    management_access: source.management_access === true,
  };
}

export function savePinHubSession(session) {
  try {
    sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
  } catch {
    /* ignore */
  }
}

export function clearPinHubSession() {
  try {
    sessionStorage.removeItem(SESSION_KEY);
  } catch {
    /* ignore */
  }
}

/** Consume one-shot PIN for a feature page (role switch) without clearing the whole hub. */
export function takePinHubPinForSlug(orgSlug) {
  const sess = loadPinHubSession();
  if (!sess) return "";
  const slug = String(orgSlug || "").toLowerCase();
  if (sess.organization_slug !== slug) return "";
  return String(sess.pin || "");
}

export function markPinHubAppSession(orgSlug, module) {
  try {
    sessionStorage.setItem(
      APP_SESSION_KEY,
      JSON.stringify({
        organization_slug: String(orgSlug || "").toLowerCase(),
        module: String(module || ""),
        at: Date.now(),
      }),
    );
  } catch {
    /* ignore */
  }
}

export function isPinCheckoutModule(session) {
  const moduleName = String(session?.module || "");
  return moduleName === "checkout" || moduleName === "rush_checkout";
}

export function loadPinHubAppSession() {
  try {
    const raw = sessionStorage.getItem(APP_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed?.organization_slug) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function clearPinHubAppSession() {
  try {
    sessionStorage.removeItem(APP_SESSION_KEY);
  } catch {
    /* ignore */
  }
}

export function isPinHubAppSessionActive() {
  return !!loadPinHubAppSession();
}

export function pinHubMenuPath(orgSlug) {
  const slug = String(orgSlug || "").trim().toLowerCase();
  return slug ? `/pin/${encodeURIComponent(slug)}` : "/pin";
}
