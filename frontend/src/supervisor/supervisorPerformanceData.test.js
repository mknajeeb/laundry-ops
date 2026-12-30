import { describe, expect, it } from "vitest";
import { employeeDetailFromDay, filterEmployees, filterOrders, referenceRate, sortEmployees } from "./supervisorPerformanceData";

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

  it("builds the employee drawer from the day already on screen", () => {
    const detail = employeeDetailFromDay(
      {
        date_et: "2026-12-29",
        employees: [{ user_id: 8, employee: "Bea", bags: 1 }],
        reconciliation: {
          bags: [
            { bag_id: "B2", employee: "Bea", completion_at: "2026-12-29 11:00:00", pounds: 10, primary_category: "pending" },
            { bag_id: "A1", employee: "Ada", completion_at: "2026-12-29 09:00:00", pounds: 8, primary_category: "approved" },
            { bag_id: "B1", employee: "Bea", completion_at: "2026-12-29 10:00:00", pounds: 12, primary_category: "outside_session" },
          ],
        },
      },
      { user_id: 8, employee: "Bea" },
    );
    expect(detail.orders.map((row) => row.bag_id)).toEqual(["B1", "B2"]);
    expect(detail.outside_session_orders.map((row) => row.bag_id)).toEqual(["B1"]);
    expect(detail.order_pounds).toBe(22);
    expect(detail.first_completion_at).toBe("2026-12-29 10:00:00");
  });
});
