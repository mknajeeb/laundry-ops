/** Display totals from the existing supervisor day payload. No new productivity formula. */

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

export function performanceSummary(data) {
  const approved = data?.approved_productivity || {};
  const approvedHours = num(approved.approved_hours);
  const pendingHours = num(approved.pending_hours);
  const approvedPounds = num(approved.approved_pounds);
  const pendingPounds = num(approved.pending_pounds);
  const coveredHours = approvedHours + pendingHours;
  const employees = data?.employees || [];
  const missingSessions = employees.filter((row) => row.missing_session || row.session_status === "missing_session").length;
  const reviewRequired = employees.filter((row) => row.review_required || row.missing_session).length;
  const outside = num(data?.reconciliation?.categories?.outside_session);
  const excluded = num(approved.excluded_bags);
  return {
    completedBags: num(data?.reconciliation?.total_completed ?? data?.volume?.completed_bags),
    approvedBags: num(approved.approved_bags),
    approvedPounds,
    approvedHours,
    approvedRate: approved.approved_lbs_per_hour ?? null,
    pendingBags: num(approved.pending_bags),
    pendingPounds,
    pendingHours,
    pendingSessions: num(data?.pending_session_count),
    provisionalRate: coveredHours > 0 ? (approvedPounds + pendingPounds) / coveredHours : null,
    approvedHourCoverage: coveredHours > 0 ? approvedHours / coveredHours : null,
    pendingHourCoverage: coveredHours > 0 ? pendingHours / coveredHours : null,
    exceptions: missingSessions + outside + excluded,
    missingSessions,
    reviewRequired,
    outsideSessionBags: outside,
    excludedBags: excluded,
    unmatchedScanNames: num(data?.identity?.unmatched_scan_names),
    incompleteBags: num(data?.incomplete_production?.count),
    substantialPending: pendingHours > 0 && (approvedHours === 0 || pendingHours / coveredHours >= 0.15),
  };
}

export function employeeExceptions(employee) {
  const flags = [];
  if (employee?.missing_session || employee?.session_status === "missing_session") flags.push("Missing session");
  if (Number(employee?.outside_session_bags) > 0) flags.push("Outside session");
  if (Number(employee?.pending_bags) > 0 || Number(employee?.pending_hours) > 0) flags.push("Pending approval");
  if (employee?.excluded) flags.push("Excluded");
  if (employee?.below_target) flags.push("Below target");
  if (employee?.review_required && !flags.includes("Missing session")) flags.push("Review");
  return flags;
}
