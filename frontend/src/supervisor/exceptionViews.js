/** Exception lists from the already loaded Supervisor day and scan-reference payload. */

function stamp(value) {
  const text = String(value || "").trim().replace("T", " ");
  if (text.length < 16) return null;
  const parsed = Date.parse(text.replace(" ", "T"));
  return Number.isFinite(parsed) ? parsed : null;
}

function employeeForBag(employees, bag) {
  const name = String(bag?.employee || "").trim().toLocaleLowerCase();
  if (!name) return null;
  return (employees || []).find((row) => {
    const rinse = String(row.employee || "").trim().toLocaleLowerCase();
    const payroll = String(row.payroll_name || "").trim().toLocaleLowerCase();
    return rinse === name || payroll === name;
  }) || null;
}

function attendanceIntervals(employee) {
  const rows = employee?.attendance_intervals;
  if (Array.isArray(rows) && rows.length) return rows;
  if (employee?.clock_in_at) {
    return [{ clock_in_at: employee.clock_in_at, clock_out_at: employee.clock_out_at }];
  }
  return [];
}

function coveredByAttendance(completed, employee) {
  return attendanceIntervals(employee).some((interval) => {
    const clockIn = stamp(interval.clock_in_at);
    const clockOut = stamp(interval.clock_out_at);
    if (completed == null || clockIn == null) return false;
    if (completed < clockIn) return false;
    if (clockOut != null && completed > clockOut) return false;
    return true;
  });
}

export function bagsOutsideAttendance(bags, employees) {
  return (bags || []).filter((bag) => {
    const employee = employeeForBag(employees, bag);
    const completed = stamp(bag.completion_at);
    if (completed == null || !attendanceIntervals(employee).length) return false;
    return !coveredByAttendance(completed, employee);
  }).map((bag) => ({
    ...bag,
    classification_reason: "Completed outside recorded attendance",
  }));
}

export function bagsWithScanFlag(referenceBags, flag) {
  return (referenceBags || [])
    .filter((bag) => (bag.flags || []).includes(flag))
    .map((bag) => {
      const productionAt = bag.production_completed_at || bag.order_completed_at;
      const reasons = [...(bag.flags || [])];
      if (!bag.completion_at && productionAt) {
        reasons.push(`Production completed ${productionAt}; folding completion scan is missing`);
      }
      return {
        ...bag,
        completion_at: bag.completion_at || null,
        classification_reason: reasons.join(" · "),
      };
    });
}

export function overlappingFolderSessions(employees) {
  const rows = [];
  for (const employee of employees || []) {
    const sessions = [...(employee.sessions || [])]
      .filter((session) => session.start_time && session.end_time)
      .sort((left, right) => String(left.start_time).localeCompare(String(right.start_time)));
    for (let index = 0; index < sessions.length; index += 1) {
      const current = sessions[index];
      const currentStart = stamp(current.start_time);
      const currentEnd = stamp(current.end_time);
      if (currentStart == null || currentEnd == null) continue;
      for (let next = index + 1; next < sessions.length; next += 1) {
        const other = sessions[next];
        const otherStart = stamp(other.start_time);
        const otherEnd = stamp(other.end_time);
        if (otherStart == null || otherEnd == null) continue;
        if (otherStart >= currentEnd) break;
        if (currentStart < otherEnd && otherStart < currentEnd) {
          rows.push({
            employee: employee.payroll_name || employee.employee,
            user_id: employee.user_id,
            session_id: current.session_id,
            other_session_id: other.session_id,
            start_time: current.start_time,
            end_time: current.end_time,
          });
        }
      }
    }
  }
  return rows;
}

export function incorrectRoleEmployees(employees) {
  return (employees || []).filter((row) => row.missing_session || row.session_status === "missing_session");
}

function namesFor(employee) {
  return [employee?.employee, employee?.payroll_name, ...(employee?.rinse_names || [])]
    .map((name) => String(name || "").trim().toLocaleLowerCase())
    .filter(Boolean);
}

export function employeeReferenceFromTeam(teamReference, employee) {
  if (!teamReference) return null;
  const names = new Set(namesFor(employee));
  const bags = (teamReference.bags || []).filter((bag) => names.has(String(bag.employee || "").trim().toLocaleLowerCase()));
  const valid = bags.filter((bag) => bag.valid && Number(bag.pounds) > 0);
  const pounds = valid.reduce((total, bag) => total + Number(bag.pounds || 0), 0);
  const seconds = valid.reduce((total, bag) => total + Number(bag.duration_seconds || 0), 0);
  const netSeconds = valid.reduce((total, bag) => total + Number(bag.net_duration_seconds || bag.duration_seconds || 0), 0);
  const minutes = seconds / 60;
  const intervals = valid
    .map((bag) => [Date.parse(String(bag.start_at || "").replace(" ", "T")), Date.parse(String(bag.completion_at || "").replace(" ", "T"))])
    .filter(([start, end]) => Number.isFinite(start) && Number.isFinite(end) && end > start)
    .sort((left, right) => left[0] - right[0]);
  const merged = [];
  for (const [start, end] of intervals) {
    if (!merged.length || start > merged[merged.length - 1][1]) merged.push([start, end]);
    else merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], end);
  }
  const laborSeconds = merged.reduce((total, [start, end]) => total + (end - start) / 1000, 0);
  const bagRates = valid
    .filter((bag) => Number(bag.duration_seconds) > 0 && Number(bag.pounds) > 0)
    .map((bag) => Number(bag.pounds) / (Number(bag.duration_seconds) / 3600));
  const starts = bags.map((bag) => bag.start_at).filter(Boolean).sort();
  const completions = bags.map((bag) => bag.completion_at).filter(Boolean).sort();
  return {
    ...teamReference,
    user_id: employee?.user_id ?? null,
    bags,
    metrics: {
      ...(teamReference.metrics || {}),
      valid_bags: valid.length,
      excluded_bags: Math.max(0, bags.length - valid.length),
      valid_pounds: Math.round(pounds * 10000) / 10000,
      elapsed_minutes: Math.round(minutes * 100) / 100,
      raw_elapsed_minutes: Math.round(minutes * 100) / 100,
      net_elapsed_minutes: Math.round((netSeconds / 60) * 100) / 100,
      labor_minutes: Math.round((laborSeconds / 60) * 100) / 100,
      average_minutes_per_bag: valid.length ? Math.round((minutes / valid.length) * 100) / 100 : null,
      weighted_minutes_per_pound: pounds ? Math.round((minutes / pounds) * 10000) / 10000 : null,
      reference_lbs_per_hour: seconds ? Math.round((pounds / (seconds / 3600)) * 100) / 100 : null,
      average_bag_speed: bagRates.length ? Math.round((bagRates.reduce((total, rate) => total + rate, 0) / bagRates.length) * 100) / 100 : null,
      aggregate_scan_speed: seconds ? Math.round((pounds / (seconds / 3600)) * 100) / 100 : null,
      aggregate_bag_duration_speed: seconds ? Math.round((pounds / (seconds / 3600)) * 100) / 100 : null,
      labor_scan_speed: laborSeconds ? Math.round((pounds / (laborSeconds / 3600)) * 100) / 100 : null,
      average_minutes_per_pound: pounds ? Math.round((minutes / pounds) * 10000) / 10000 : null,
      first_start_at: starts[0] || null,
      last_start_at: starts[starts.length - 1] || null,
      first_completion_at: completions[0] || null,
      last_completion_at: completions[completions.length - 1] || null,
      flagged_bags: bags.filter((bag) => (bag.flags || []).length).length,
    },
  };
}

export function unresolvedBags(bags) {
  return (bags || []).filter((bag) => bag.primary_category === "unresolved" || bag.primary_category === "nonqualifying");
}

export function openFolderSessions(employees) {
  const rows = [];
  for (const employee of employees || []) {
    for (const session of employee.sessions || []) {
      if (String(session.role_status || "").toLowerCase() === "open") {
        rows.push({
          employee: employee.payroll_name || employee.employee,
          user_id: employee.user_id,
          session_id: session.session_id,
          start_time: session.start_time,
          end_time: session.end_time,
        });
      }
    }
  }
  return rows;
}
