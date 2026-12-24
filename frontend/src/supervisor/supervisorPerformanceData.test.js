import { describe, expect, it } from "vitest";
import { filterEmployees, filterOrders, referenceRate, sortEmployees } from "./supervisorPerformanceData";

const rows = [
  { employee: "Bea", bags: 2, reported_rate: 30 },
  { employee: "Ada", bags: 5, reported_rate: null },
  { employee: "Cal", bags: 1, reported_rate: 44 },
];

describe("supervisor performance display", () => {
  it("sorts employees and keeps a missing rate last when sorting high to low", () => {
    expect(sortEmployees(rows, "bags", "desc").map((row) => row.employee)).toEqual(["Ada", "Bea", "Cal"]);
    expect(sortEmployees(rows, "reported_rate", "desc").map((row) => row.employee)).toEqual(["Cal", "Bea", "Ada"]);
  });

  it("filters by employee name", () => {
    expect(filterEmployees(rows, "ad").map((row) => row.employee)).toEqual(["Ada"]);
  });

  it("does not invent a reference rate from a single completion", () => {
    expect(referenceRate(40, "2026-12-13 09:15:00", "2026-12-13 09:15:00")).toBeNull();
    expect(referenceRate(40, "2026-12-13 09:00:00", "2026-12-13 11:00:00")).toBe(20);
  });

  it("filters orders by the existing reconciliation category", () => {
    const orders = [
      { bag_id: "A", primary_category: "outside_session" },
      { bag_id: "B", primary_category: "pending" },
    ];
    expect(filterOrders(orders, "outside_session").map((row) => row.bag_id)).toEqual(["A"]);
  });
});
