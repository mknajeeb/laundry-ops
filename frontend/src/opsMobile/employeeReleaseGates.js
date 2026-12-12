/**
 * Release gates for employee break return and floor Report Issue.
 *
 * On break the hub hides Role (allowed false, blocked_reason on_break).
 * That hide is not "role tracking is off". VeeWash must still pick a role.
 * Washpro, which does not use role tracking, ends the break directly.
 *
 * Report Issue follows its own Mobile PIN checkbox and the company Issues
 * module. The manager Issues tile, an Issues deny, and Task Review do not
 * grant or remove it.
 */

export function resumeNeedsRole(organizationSlug, roleFeature) {
  const slug = String(organizationSlug || "").trim().toLowerCase();
  const role = roleFeature && typeof roleFeature === "object" ? roleFeature : {};
  return slug !== "washpro" && (role.allowed === true || role.blocked_reason === "on_break");
}

export function employeeMayReportIssues(hub) {
  if (!hub || hub.is_system === true) return false;
  return hub.report_issue_allowed === true;
}

/** The checkbox stays visible when the company Issues module is off. */
export function employeeIssueReportTile(hub, t) {
  if (!hub || hub.is_system === true) return null;
  if (employeeMayReportIssues(hub)) {
    return { id: "lost_found_report", disabled: false };
  }
  if (hub.report_issue_needs_clock === true) {
    return {
      id: "lost_found_report",
      disabled: true,
      disabledHelper: "Clock in at the attendance kiosk first.",
    };
  }
  if (hub.report_issue_grant === true && hub.issue_reports_enabled === false) {
    const helper = typeof t === "function"
      ? t("mobileOps.issuesCompanyOff")
      : "Issues are turned off for this company.";
    return { id: "lost_found_report", disabled: true, disabledHelper: helper };
  }
  return null;
}

/** Direct resume answered "pick a role" — open the picker instead of failing. */
export function directResumeNeedsRolePicker(status, body) {
  return status >= 200 && status < 300 && body?.ok === true && body?.needs_selection === true;
}
