import {
  bulkExclusion,
  clearEmployees,
  formatDeliveryWhen,
  issuesRecipientGaps,
  matchesReadinessFilter,
  overviewMetrics,
  pageOf,
  resultLabel,
  selectEmployees,
  setExclusion,
  toggleEmployee,
  unreachableAssignees,
} from "./notificationCenter";

describe("announcement selection", () => {
  const people = [
    { user_id: 1, employee_name: "Ada" },
    { user_id: 2, employee_name: "Bea" },
  ];

  it("selects, toggles, and clears exact employees", () => {
    const all = selectEmployees(people);
    expect(all).toEqual([1, 2]);
    expect(toggleEmployee(all, 2)).toEqual([1]);
    expect(toggleEmployee([1], 2)).toEqual([1, 2]);
    expect(clearEmployees()).toEqual([]);
    expect(selectEmployees([{ user_id: 1 }, { user_id: 1 }])).toEqual([1]);
  });

  it("pages the directory and updates exclusions in bulk", () => {
    const rows = Array.from({ length: 25 }, (_, index) => ({ user_id: index + 1 }));
    expect(pageOf(rows, 2, 20).rows).toHaveLength(5);
    expect(pageOf(rows, 9, 20).page).toBe(2);
    const excluded = bulkExclusion([], [1, 2], true);
    expect(setExclusion(excluded, 2, false)).toEqual([1]);
    expect(bulkExclusion([1], [1, 3], false)).toEqual([]);
  });

  it("counts the same employees the readiness filters display", () => {
    const employees = [
      { user_id: 1, employee_name: "Ada", username: "ada", readiness: "ready" },
      { user_id: 2, employee_name: "Bea", username: "bea", readiness: "verification_pending" },
      { user_id: 3, employee_name: "Cam", username: "cam", readiness: "permission_required" },
      { user_id: 4, employee_name: "Muhammad Najeeb", username: "muhammad", readiness: "opted_out" },
      { user_id: 5, employee_name: "Muhammad Najeeb", username: "veeadmin", readiness: "not_registered" },
      { user_id: 6, employee_name: "Dee", username: "dee", readiness: "admin_revoked" },
    ];
    const metrics = overviewMetrics(employees);
    expect(metrics).toEqual({ ready: 1, attention: 2, missing: 1 });
    expect(employees.filter((person) => matchesReadinessFilter(person, "ready"))).toHaveLength(metrics.ready);
    expect(employees.filter((person) => matchesReadinessFilter(person, "attention")).map((person) => person.username)).toEqual(["cam", "muhammad"]);
    expect(employees.filter((person) => matchesReadinessFilter(person, "missing")).map((person) => person.username)).toEqual(["veeadmin"]);
    expect(matchesReadinessFilter(employees[1], "ready")).toBe(false);
    expect(matchesReadinessFilter(employees[5], "attention")).toBe(false);
    expect(matchesReadinessFilter(employees[5], "blocked")).toBe(true);
  });

  it("warns only for unreachable Issues recipients and keeps usernames", () => {
    const assignees = [
      { user_id: 4, username: "muhammad", reachable: false, event_keys: ["lost_found.item_reported"] },
      { user_id: 5, username: "veeadmin", reachable: false, event_keys: ["lost_found.item_reported"] },
      { user_id: 1, username: "ada", reachable: true, event_keys: ["lost_found.item_reported"] },
      { user_id: 8, username: "finance", reachable: false, event_keys: ["finance.drc.mobile_section.submitted"] },
    ];
    expect(unreachableAssignees(assignees).map((person) => person.username)).toEqual(["muhammad", "veeadmin", "finance"]);
    expect(issuesRecipientGaps(assignees).map((person) => person.username)).toEqual(["muhammad", "veeadmin"]);
  });

  it("formats a delivery without calling acceptance a receipt", () => {
    expect(formatDeliveryWhen("2026-12-03 09:24:01")).toBe("Dec 3 · 9:24 AM");
    expect(resultLabel("accepted")).toBe("Accepted by provider");
    expect(resultLabel("no_device")).toBe("No eligible device");
  });
});
