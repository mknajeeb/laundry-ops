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
