import { describe, expect, it } from "vitest";
import { buildShiftTimeline } from "../payroll/shiftTimeline";
import { ordersForAttendanceRecord, placeOrdersOnTimeline } from "./timelineOrders";

describe("placeOrdersOnTimeline", () => {
  it("places a completion inside the matching session and flags a non-folding session", () => {
    const record = {
      clock_in_at: "2026-12-29 08:00:00",
      clock_out_at: "2026-12-29 12:00:00",
      role_segments: [
        { id: 1, role_code: "SORT", display_label: "Sort", started_at: "2026-12-29 08:00:00", ended_at: "2026-12-29 10:00:00" },
        { id: 2, role_code: "FOLDER", display_label: "Folder", started_at: "2026-12-29 10:00:00", ended_at: "2026-12-29 12:00:00" },
      ],
    };
    const timeline = buildShiftTimeline(record);
    const placed = placeOrdersOnTimeline(timeline.events, [
      { bag_id: "A", completion_at: "2026-12-29 09:00:00", pounds: 10 },
      { bag_id: "B", completion_at: "2026-12-29 11:00:00", pounds: 12 },
    ], record);
    expect(placed.events[0].orders[0].exception).toBe("Completed during a non-folding session");
    expect(placed.events[1].orders[0].bag_id).toBe("B");
    expect(placed.events[1].orders[0].exception).toBe("");
  });

  it("keeps an order outside attendance at its own exception", () => {
    const record = {
      clock_in_at: "2026-12-29 08:00:00",
      clock_out_at: "2026-12-29 12:00:00",
      role_segments: [
        { id: 1, role_code: "FOLDER", display_label: "Folder", started_at: "2026-12-29 08:00:00", ended_at: "2026-12-29 12:00:00" },
      ],
    };
    const timeline = buildShiftTimeline(record);
    const placed = placeOrdersOnTimeline(timeline.events, [
      { bag_id: "C", completion_at: "2026-12-29 07:30:00" },
    ], record);
    expect(placed.loose[0].exception).toBe("Outside attendance");
  });

  it("shows a later-shift bag only on the attendance record that contains it", () => {
    const morning = { id: 1, clock_in_at: "2026-12-30 04:55:48", clock_out_at: "2026-12-30 09:38:44" };
    const afternoon = { id: 2, clock_in_at: "2026-12-30 10:02:44", clock_out_at: "2026-12-30 15:07:32" };
    const orders = [{ bag_id: "F36YQX7IBF", completion_at: "2026-12-30 14:57:00" }];
    expect(ordersForAttendanceRecord(orders, morning, [morning, afternoon])).toEqual([]);
    expect(ordersForAttendanceRecord(orders, afternoon, [morning, afternoon]).map((row) => row.bag_id)).toEqual(["F36YQX7IBF"]);
  });
});
