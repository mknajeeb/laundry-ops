// Display helpers for Supervisor Performance. They sort and label existing
// payload fields. They do not calculate productivity.

export function employeeSortValue(employee, key) {
  if (key === "employee") return String(employee?.employee || "").toLocaleLowerCase();
  if (key === "status") return String(employee?.status_label || "");
  const value = employee?.[key];
  if (value == null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : String(value).toLocaleLowerCase();
}

export function sortEmployees(employees, key, direction) {
  const rows = [...(employees || [])];
  const sign = direction === "desc" ? -1 : 1;
  rows.sort((left, right) => {
    const a = employeeSortValue(left, key);
    const b = employeeSortValue(right, key);
    if (a == null && b == null) return String(left.employee || "").localeCompare(String(right.employee || ""));
    if (a == null) return 1;
    if (b == null) return -1;
    if (typeof a === "number" && typeof b === "number") return (a - b) * sign;
    return String(a).localeCompare(String(b)) * sign;
  });
  return rows;
}

export function filterEmployees(employees, search) {
  const needle = String(search || "").trim().toLocaleLowerCase();
  if (!needle) return [...(employees || [])];
  return (employees || []).filter((row) => String(row.employee || "").toLocaleLowerCase().includes(needle));
}

export function completionSpan(first, last) {
  if (!first || !last || first === last) return null;
  const start = Date.parse(String(first).replace(" ", "T"));
  const end = Date.parse(String(last).replace(" ", "T"));
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return (end - start) / 3600000;
}

export function referenceRate(pounds, first, last) {
  const hours = completionSpan(first, last);
  if (hours == null || hours <= 0) return null;
  const weight = Number(pounds);
  if (!Number.isFinite(weight) || weight <= 0) return null;
  return weight / hours;
}

export function filterOrders(orders, category) {
  const rows = [...(orders || [])];
  if (!category || category === "all") return rows;
  return rows.filter((row) => row.primary_category === category);
}

function sameEmployee(employee, userId, name) {
  if (userId != null && userId !== "" && employee?.user_id != null) {
    return Number(employee.user_id) === Number(userId);
  }
  const wanted = String(name || "").trim().toLocaleLowerCase();
  return Boolean(wanted) && String(employee?.employee || "").trim().toLocaleLowerCase() === wanted;
}

// Same employee drawer payload the API builds from an already loaded day.
// Opening the drawer does not rebuild the day.
export function employeeDetailFromDay(day, employee) {
  if (!day || !employee) return null;
  const employees = day.employees || [];
  const matches = employees.filter((row) => sameEmployee(row, employee.user_id, employee.employee));
  const shown = matches.length === 1 ? matches[0] : employee;
  const employeeName = String(shown.employee || "").trim().toLocaleLowerCase();
  const orders = (day.reconciliation?.bags || [])
    .filter((bag) => String(bag.employee || "").trim().toLocaleLowerCase() === employeeName)
    .slice()
    .sort((left, right) => {
      const byTime = String(left.completion_at || "").localeCompare(String(right.completion_at || ""));
      return byTime || String(left.bag_id || "").localeCompare(String(right.bag_id || ""));
    });
  const times = orders.map((bag) => bag.completion_at).filter(Boolean);
  return {
    date_et: day.date_et,
    employee: shown,
    orders,
    outside_session_orders: orders.filter((bag) => bag.primary_category === "outside_session"),
    first_completion_at: times[0] || shown.first_completion_at,
    last_completion_at: times[times.length - 1] || shown.last_completion_at,
    order_count: orders.length,
    order_pounds: Math.round(orders.reduce((sum, bag) => sum + Number(bag.pounds || 0), 0) * 10000) / 10000,
  };
}
