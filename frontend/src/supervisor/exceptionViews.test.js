import { describe, expect, it } from "vitest";
import {
  bagsOutsideAttendance,
  bagsWithScanFlag,
  overlappingFolderSessions,
  openFolderSessions,
  incorrectRoleEmployees,
  unresolvedBags,
  employeeReferenceFromTeam,
} from "./exceptionViews";

describe("exceptionViews", () => {
  it("lists completed bags outside recorded attendance", () => {
    const bags = bagsOutsideAttendance(
      [
        { bag_id: "IN", employee: "Francis (Veewash)", completion_at: "2026-12-30 14:10:00" },
        { bag_id: "OUT", employee: "Francis (Veewash)", completion_at: "2026-12-30 14:17:00" },
      ],
      [{ employee: "Francis (Veewash)", clock_in_at: "2026-12-30 05:28:19", clock_out_at: "2026-12-30 14:16:19" }],
    );
    expect(bags.map((bag) => bag.bag_id)).toEqual(["OUT"]);
  });

  it("does not flag a bag that falls inside a later attendance record", () => {
    const bags = bagsOutsideAttendance(
      [{ bag_id: "IN", employee: "Ingris", completion_at: "2026-12-30 14:57:00" }],
      [{
        employee: "Ingris",
        clock_in_at: "2026-12-30 04:55:48",
        clock_out_at: "2026-12-30 15:07:32",
        attendance_intervals: [
          { clock_in_at: "2026-12-30 04:55:48", clock_out_at: "2026-12-30 09:38:44" },
          { clock_in_at: "2026-12-30 10:02:44", clock_out_at: "2026-12-30 15:07:32" },
        ],
      }],
    );
    expect(bags).toEqual([]);
  });

  it("keeps scan flags separate from completed-production classification", () => {
    const bags = bagsWithScanFlag(
      [
        { bag_id: "A", flags: ["missing_start"] },
        { bag_id: "B", flags: ["implausible"] },
      ],
      "missing_start",
    );
    expect(bags.map((bag) => bag.bag_id)).toEqual(["A"]);
  });

  it("does not treat a production completion as a verified folding completion", () => {
    const bags = bagsWithScanFlag(
      [{
        bag_id: "4MZZ7YATUT",
        flags: ["missing_completion"],
        start_at: "2026-12-31 13:11:00",
        completion_at: null,
        production_completed_at: "2026-12-31 13:37:00",
        order_completed_at: "2026-12-31 13:37:00",
      }],
      "missing_completion",
    );
    expect(bags[0].completion_at).toBeNull();
    expect(bags[0].classification_reason).toContain("folding completion scan is missing");
  });

  it("finds overlapping and open folding sessions", () => {
    const employees = [{
      employee: "Ada",
      sessions: [
        { session_id: "S1", start_time: "2026-12-30 09:00:00", end_time: "2026-12-30 11:00:00", role_status: "closed" },
        { session_id: "S2", start_time: "2026-12-30 10:30:00", end_time: "2026-12-30 12:00:00", role_status: "closed" },
        { session_id: "S3", start_time: "2026-12-30 14:29:25", end_time: null, role_status: "open" },
      ],
    }];
    expect(overlappingFolderSessions(employees)).toHaveLength(1);
    expect(openFolderSessions(employees).map((row) => row.session_id)).toEqual(["S3"]);
  });

  it("lists missing role sessions and unresolved bags separately", () => {
    expect(incorrectRoleEmployees([
      { employee: "Singh", missing_session: true },
      { employee: "Ada", missing_session: false },
    ]).map((row) => row.employee)).toEqual(["Singh"]);
    expect(unresolvedBags([
      { bag_id: "U1", primary_category: "unresolved" },
      { bag_id: "A1", primary_category: "approved" },
    ]).map((bag) => bag.bag_id)).toEqual(["U1"]);
  });

  it("reuses the loaded team scan reference for one employee", () => {
    const reference = employeeReferenceFromTeam(
      {
        bags: [
          { bag_id: "A", employee: "Yessenia", valid: true, pounds: 30, duration_seconds: 1800, flags: [] },
          { bag_id: "B", employee: "Ada", valid: true, pounds: 10, duration_seconds: 600, flags: [] },
        ],
        metrics: { reference_only: true },
      },
      { employee: "Yessenia" },
    );
    expect(reference.bags.map((bag) => bag.bag_id)).toEqual(["A"]);
    expect(reference.metrics.valid_bags).toBe(1);
    expect(reference.metrics.valid_pounds).toBe(30);
  });

  it("counts overlapping employee bag intervals once in labor scan speed", () => {
    const reference = employeeReferenceFromTeam(
      {
        bags: [
          { bag_id: "A", employee: "Ada", valid: true, pounds: 20, duration_seconds: 3600, start_at: "2026-12-31 10:00:00", completion_at: "2026-12-31 11:00:00", flags: [] },
          { bag_id: "B", employee: "Ada", valid: true, pounds: 20, duration_seconds: 3600, start_at: "2026-12-31 10:30:00", completion_at: "2026-12-31 11:30:00", flags: [] },
        ],
        metrics: { reference_only: true },
      },
      { employee: "Ada" },
    );
    expect(reference.metrics.average_bag_speed).toBe(20);
    expect(reference.metrics.aggregate_bag_duration_speed).toBe(20);
    expect(reference.metrics.labor_scan_speed).toBe(26.67);
  });
});
