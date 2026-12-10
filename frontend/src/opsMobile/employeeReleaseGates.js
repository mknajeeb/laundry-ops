/**
 * Release gates for employee break return and floor Report Issue.
 *
 * On break the hub hides Role (allowed false, blocked_reason on_break).
 * That hide is not "role tracking is off". VeeWash must still pick a role.
 * Washpro, which does not use role tracking, ends the break directly.
 *
 * Report Issue follows the company Issues module. The manager Issues tile
 * stays a separate permission and must not be required to file a report.
 */

export function resumeNeedsRole(organizationSlug, roleFeature) {
  const slug = String(organizationSlug || "").trim().toLowerCase();
  const role = roleFeature && typeof roleFeature === "object" ? roleFeature : {};
  return slug !== "washpro" && (role.allowed === true || role.blocked_reason === "on_break");
}

export function employeeMayReportIssues(hub) {
  if (!hub || hub.is_system === true) return false;
  if (hub.issue_reports_enabled === true) return true;
  if (hub.issue_reports_enabled === false) return false;
  return hub?.features?.issues?.allowed === true;
}

/** Direct resume answered "pick a role" — open the picker instead of failing. */
export function directResumeNeedsRolePicker(status, body) {
  return status >= 200 && status < 300 && body?.ok === true && body?.needs_selection === true;
}
