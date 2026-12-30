import { describe, expect, it } from "vitest";
import { employeeExceptions, performanceSummary } from "./performanceSummary";

describe("performanceSummary", () => {
  it("keeps approved speed separate from provisional speed when work is pending", () => {
    const summary = performanceSummary({
      reconciliation: { total_completed: 20, categories: { outside_session: 2 } },
      pending_session_count: 3,
      approved_productivity: {
        approved_bags: 10,
        approved_pounds: 200,
        approved_hours: 5,
        approved_lbs_per_hour: 40,
        pending_bags: 10,
        pending_pounds: 100,
        pending_hours: 5,
        excluded_bags: 0,
      },
      employees: [{ missing_session: true, review_required: true }],
    });
    expect(summary.approvedRate).toBe(40);
    expect(summary.provisionalRate).toBe(30);
    expect(summary.approvedHourCoverage).toBe(0.5);
    expect(summary.substantialPending).toBe(true);
    expect(summary.pendingSessions).toBe(3);
    expect(summary.exceptions).toBe(3);
    expect(summary.missingSessions).toBe(1);
    expect(summary.outsideSessionBags).toBe(2);
  });

  it("lists employee exceptions without inventing a rate", () => {
    expect(employeeExceptions({ missing_session: true, pending_bags: 2, below_target: true })).toEqual([
      "Missing session",
      "Pending approval",
      "Below target",
    ]);
  });
});
