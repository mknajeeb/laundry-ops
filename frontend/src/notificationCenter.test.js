import {
  bulkExclusion,
  clearEmployees,
  formatDeliveryWhen,
  pageOf,
  resultLabel,
  selectEmployees,
  setExclusion,
  toggleEmployee,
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

  it("formats a delivery without calling acceptance a receipt", () => {
    expect(formatDeliveryWhen("2026-12-03 09:24:01")).toBe("Dec 3 · 9:24 AM");
    expect(resultLabel("accepted")).toBe("Accepted by provider");
    expect(resultLabel("no_device")).toBe("No eligible device");
  });
});
