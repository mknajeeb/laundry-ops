/** Apply one session decision to the day already on screen. */

const STATUS = {
  approve: "APPROVED",
  exclude: "EXCLUDED",
  return: "UNAPPROVED",
};

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function perHour(numerator, hours) {
  return hours > 0 ? Math.round((numerator / hours) * 10000) / 10000 : null;
}

function reportingRate(approved, percent) {
  if (approved == null || approved === "") return null;
  const rate = Number(approved);
  if (!Number.isFinite(rate)) return null;
  return Math.round(rate * (1 + (Number(percent) || 0) / 100) * 10000) / 10000;
}

function sessionCategory(status, roleStatus) {
  const publication = String(status || "UNAPPROVED").toUpperCase();
  if (publication === "EXCLUDED") return "excluded";
  if (publication === "APPROVED") return "approved";
  if (String(roleStatus || "").toLowerCase() === "unresolved") return "unresolved";
  return "pending";
}

export function applySessionDecision(day, sessionId, action) {
  const status = STATUS[String(action || "").trim().toLowerCase()];
  if (!day || !status || !sessionId) return day;
  const wanted = String(sessionId);
  const next = {
    ...day,
    employees: (day.employees || []).map((employee) => ({
      ...employee,
      sessions: (employee.sessions || []).map((session) => ({ ...session })),
    })),
    reconciliation: {
      ...(day.reconciliation || {}),
      bags: ((day.reconciliation || {}).bags || []).map((bag) => ({ ...bag })),
      categories: { ...((day.reconciliation || {}).categories || {}) },
    },
    approved_productivity: { ...(day.approved_productivity || {}) },
    volume: { ...(day.volume || {}) },
    rinse_reporting: { ...(day.rinse_reporting || {}) },
  };

  const statusBySession = {};
  const roleBySession = {};
  let found = false;
  for (const employee of next.employees) {
    for (const session of employee.sessions || []) {
      if (String(session.session_id || "") === wanted) {
        session.publication_status = status;
        session.excluded = status === "EXCLUDED";
        session.counts_toward_approved = status === "APPROVED";
        session.approval_source = status === "UNAPPROVED" ? null : "Manual";
        found = true;
      }
      statusBySession[String(session.session_id || "")] = session.publication_status;
      roleBySession[String(session.session_id || "")] = session.role_status;
    }
  }
  if (!found) return day;

  const counts = {
    approved: 0,
    pending: 0,
    excluded: 0,
    outside_session: 0,
    nonqualifying: 0,
    unmapped: 0,
    unresolved: 0,
  };
  for (const bag of next.reconciliation.bags) {
    const sessionIds = bag.session_ids && bag.session_ids.length ? bag.session_ids : bag.session_id ? [bag.session_id] : [];
    if (sessionIds.length) {
      const ranked = sessionIds
        .map((sid) => sessionCategory(statusBySession[String(sid)], roleBySession[String(sid)]))
        .sort((left, right) => {
          const rank = { excluded: 0, approved: 1, unresolved: 2, pending: 3 };
          return (rank[left] ?? 9) - (rank[right] ?? 9);
        });
      bag.primary_category = ranked[0] || bag.primary_category;
      bag.publication_status = statusBySession[String(sessionIds[0])] || bag.publication_status;
    }
    if (counts[bag.primary_category] != null) counts[bag.primary_category] += 1;
  }
  next.reconciliation.categories = counts;

  let approvedHours = 0;
  let approvedPounds = 0;
  let approvedSessionBags = 0;
  let pendingHours = 0;
  let pendingPounds = 0;
  let pendingSessionBags = 0;
  let pendingSessions = 0;
  next.employees = next.employees.map((employee) => {
    const sessions = employee.sessions || [];
    if (!sessions.length) return employee;
    let employeeApprovedBags = 0;
    let employeePendingBags = 0;
    let approvedMeasuredHours = 0;
    let approvedMeasuredLbs = 0;
    let pendingMeasuredHours = 0;
    let pendingMeasuredLbs = 0;
    for (const session of sessions) {
      const bags = num(session.orders_completed);
      const hours = num(session.eligible_hours);
      const pounds = num(session.reported_lbs ?? session.original_lbs);
      const excluded = session.excluded || session.publication_status === "EXCLUDED";
      if (session.publication_status === "APPROVED" && !excluded) {
        employeeApprovedBags += bags;
        approvedSessionBags += bags;
        approvedMeasuredHours += hours;
        approvedMeasuredLbs += pounds;
        approvedHours += hours;
        approvedPounds += pounds;
      } else if (!excluded) {
        employeePendingBags += bags;
        pendingSessionBags += bags;
        pendingSessions += 1;
        pendingMeasuredHours += hours;
        pendingMeasuredLbs += pounds;
        pendingHours += hours;
        pendingPounds += pounds;
      }
    }
    const reportedRate =
      employee.rate_basis === "employee_day_manual_rate" && employeeApprovedBags
        ? employee.reported_rate
        : perHour(approvedMeasuredLbs, approvedMeasuredHours);
    const percent = employee.rinse_adjustment_percent || 0;
    const target = num(employee.target);
    const achievement = reportedRate != null && target > 0 ? Math.round((reportedRate / target) * 1000) / 10 : null;
    const excluded = sessions.length > 0 && sessions.every((session) => session.excluded || session.publication_status === "EXCLUDED");
    return {
      ...employee,
      bags: employeeApprovedBags,
      pounds: Math.round(approvedMeasuredLbs * 10000) / 10000,
      recorded_hours: approvedMeasuredHours || null,
      eligible_hours: approvedMeasuredHours || null,
      bags_per_hour: perHour(employeeApprovedBags, approvedMeasuredHours),
      calculated_rate: perHour(approvedMeasuredLbs, approvedMeasuredHours),
      reported_rate: reportedRate,
      achievement_percent: achievement,
      below_target: Boolean(achievement != null && achievement < 100 && !excluded),
      excluded,
      pending_bags: employeePendingBags,
      pending_pounds: Math.round(pendingMeasuredLbs * 10000) / 10000,
      pending_hours: pendingMeasuredHours,
      pending_lbs_per_hour: perHour(pendingMeasuredLbs, pendingMeasuredHours),
      pending_bags_per_hour: perHour(employeePendingBags, pendingMeasuredHours),
      rinse_reporting_rate: reportingRate(reportedRate, percent),
      rinse_reporting_adjusted: Boolean(percent),
    };
  });

  approvedHours = Math.round(approvedHours * 10000) / 10000;
  approvedPounds = Math.round(approvedPounds * 10000) / 10000;
  pendingHours = Math.round(pendingHours * 10000) / 10000;
  pendingPounds = Math.round(pendingPounds * 10000) / 10000;
  next.approved_productivity = {
    ...next.approved_productivity,
    approved_bags: counts.approved,
    approved_session_bags: approvedSessionBags,
    pending_bags: counts.pending,
    pending_session_bags: pendingSessionBags,
    excluded_bags: counts.excluded,
    approved_hours: approvedHours,
    approved_pounds: approvedPounds,
    approved_lbs_per_hour: perHour(approvedPounds, approvedHours),
    approved_bags_per_hour: perHour(approvedSessionBags, approvedHours),
    pending_hours: pendingHours,
    pending_pounds: pendingPounds,
    pending_lbs_per_hour: perHour(pendingPounds, pendingHours),
    pending_bags_per_hour: perHour(pendingSessionBags, pendingHours),
  };
  next.volume = {
    ...next.volume,
    approved_bags: counts.approved,
    approved_pounds: approvedPounds,
  };
  next.pending_session_count = pendingSessions;
  next.below_target = next.employees.filter((row) => row.below_target).map((row) => row.employee);
  const exceptions = [];
  if (pendingSessions) exceptions.push({ kind: "pending_sessions", count: pendingSessions });
  if (counts.outside_session) exceptions.push({ kind: "outside_session", count: counts.outside_session });
  const missing = next.employees.filter((row) => row.missing_session).length;
  if (missing) exceptions.push({ kind: "missing_session", count: missing });
  next.rinse_reporting = {
    ...next.rinse_reporting,
    exceptions,
    exception_count: exceptions.reduce((sum, item) => sum + num(item.count), 0),
    publishing_enabled: false,
    partner_access_enabled: false,
  };
  return next;
}

export function applyReportingAdjustment(day, { employeeUserId = null, percent = 0, reason = "" } = {}) {
  if (!day) return day;
  const nextPercent = Number(percent) || 0;
  const next = {
    ...day,
    employees: (day.employees || []).map((employee) => ({ ...employee })),
    rinse_reporting: { ...(day.rinse_reporting || {}) },
  };
  if (employeeUserId == null) {
    next.rinse_reporting.bulk_percent = nextPercent;
    next.rinse_reporting.bulk_reason = reason;
  }
  next.employees = next.employees.map((employee) => {
    const employeeOverride = employeeUserId != null && Number(employee.user_id) === Number(employeeUserId);
    const keepEmployeeOverride =
      employeeUserId == null &&
      employee.rinse_adjustment_id &&
      employee.rinse_adjustment_percent !== (day.rinse_reporting || {}).bulk_percent;
    if (employeeUserId != null && !employeeOverride) return employee;
    if (keepEmployeeOverride) return employee;
    return {
      ...employee,
      rinse_adjustment_percent: nextPercent,
      rinse_adjustment_reason: reason,
      rinse_reporting_rate: reportingRate(employee.reported_rate, nextPercent),
      rinse_reporting_adjusted: Boolean(nextPercent),
    };
  });
  return next;
}

export function previewFromDay(day) {
  const reporting = day?.rinse_reporting || {};
  return {
    date_et: day?.date_et,
    publication_status: reporting.publication_status || "draft",
    publishing_enabled: false,
    partner_access_enabled: false,
    exceptions: reporting.exceptions || [],
    employees: (day?.employees || [])
      .filter((employee) => employee.reported_rate != null)
      .map((employee) => ({
        user_id: employee.user_id,
        employee: employee.payroll_name || employee.employee,
        approved_rate: employee.reported_rate,
        rinse_adjustment_percent: employee.rinse_adjustment_percent || 0,
        rinse_reporting_rate: employee.rinse_reporting_rate,
        adjusted: Boolean(employee.rinse_reporting_adjusted),
        publication_status: employee.rinse_publication_status || "draft",
      })),
    note: "Adjusted Rinse reporting rates are identified separately from approved productivity.",
  };
}
