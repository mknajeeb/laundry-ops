import { describe, expect, it } from "vitest";
import { applyReportingAdjustment, applySessionDecision, previewFromDay } from "./dayOverlay";

const day = {
  date_et: "2026-12-29",
  pending_session_count: 1,
  approved_productivity: {
    approved_bags: 1,
    pending_bags: 1,
    approved_hours: 2,
    approved_pounds: 80,
    approved_lbs_per_hour: 40,
  },
  volume: { completed_bags: 2, approved_bags: 1 },
  reconciliation: {
    categories: { approved: 1, pending: 1 },
    bags: [
      { bag_id: "A", session_id: "S1", session_ids: ["S1"], primary_category: "approved", publication_status: "APPROVED" },
      { bag_id: "B", session_id: "S2", session_ids: ["S2"], primary_category: "pending", publication_status: "UNAPPROVED" },
    ],
  },
  employees: [
    {
      employee: "Amna",
      user_id: 21,
      reported_rate: 40,
      rinse_adjustment_percent: 0,
      rinse_reporting_rate: 40,
      target: 40,
      sessions: [
        { session_id: "S1", publication_status: "APPROVED", orders_completed: 1, eligible_hours: 2, reported_lbs: 80, original_lbs: 80 },
        { session_id: "S2", publication_status: "UNAPPROVED", orders_completed: 1, eligible_hours: 1, reported_lbs: 40, original_lbs: 40 },
      ],
    },
  ],
  rinse_reporting: { publication_status: "draft", exceptions: [{ kind: "pending_sessions", count: 1 }], exception_count: 1 },
};

describe("dayOverlay", () => {
  it("approves a pending session without rebuilding the day payload from the server", () => {
    const updated = applySessionDecision(day, "S2", "approve");
    expect(updated.pending_session_count).toBe(0);
    expect(updated.approved_productivity.approved_bags).toBe(2);
    expect(updated.employees[0].reported_rate).toBe(40);
    expect(updated.reconciliation.bags[1].primary_category).toBe("approved");
    expect(updated.rinse_reporting.publishing_enabled).toBe(false);
  });

  it("changes only the Rinse reporting rate", () => {
    const updated = applyReportingAdjustment(day, { percent: 10, reason: "trial" });
    expect(updated.employees[0].reported_rate).toBe(40);
    expect(updated.employees[0].rinse_reporting_rate).toBe(44);
    expect(previewFromDay(updated).employees[0].rinse_reporting_rate).toBe(44);
  });
});
