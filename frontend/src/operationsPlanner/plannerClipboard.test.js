import { describe, expect, it } from "vitest";
import { breakScheduleText, companyDisplayName, taskScheduleText } from "./plannerClipboard";

const employees = [
  { user_id: 1, display_name: "Amna Yousaf" },
  { user_id: 2, display_name: "Lily Chen" },
  { user_id: 3, display_name: "Varun Kumar" },
];

const catalog = [
  { code: "dryer_lint", name: "Dryer Lint Cleaning" },
  { code: "floor_cleaning", name: "Floor Cleaning" },
];

describe("company name", () => {
  it("uses the signed-in company and does not assume VeeWash", () => {
    expect(companyDisplayName("Washpro")).toBe("Washpro");
    expect(companyDisplayName("VeeWash")).toBe("VeeWash");
    expect(companyDisplayName("  ")).toBe("Company");
    expect(companyDisplayName()).toBe("Company");

    const washpro = taskScheduleText({ orgName: "Washpro", mode: "day", day: 1, tasks: [] });
    const veewash = taskScheduleText({ orgName: "VeeWash", mode: "day", day: 1, tasks: [] });
    const unnamed = taskScheduleText({ mode: "day", day: 1, tasks: [] });
    expect(washpro.startsWith("Washpro — Tasks")).toBe(true);
    expect(washpro).not.toContain("VeeWash");
    expect(veewash.startsWith("VeeWash — Tasks")).toBe(true);
    expect(unnamed.startsWith("Company — Tasks")).toBe(true);
    expect(unnamed).not.toContain("VeeWash");

    const washproBreaks = breakScheduleText({ orgName: "Washpro", mode: "day", day: 1, entries: [] });
    expect(washproBreaks.startsWith("Washpro — Breaks")).toBe(true);
    expect(washproBreaks).not.toContain("VeeWash");
  });
});

describe("task schedule clipboard", () => {
  const tasks = [
    { id: 1, user_id: 1, day_of_week: 1, role: "dryer_lint", timing_mode: "specific_time", start_time: "09:00", end_time: "09:15", status: "assigned" },
    { id: 2, user_id: 2, day_of_week: 1, role: "floor_cleaning", timing_mode: "anytime", estimated_minutes: 20, status: "assigned", assignment_group_id: "g1", execution_mode: "shared" },
    { id: 3, user_id: 3, day_of_week: 1, role: "floor_cleaning", timing_mode: "anytime", estimated_minutes: 20, status: "assigned", assignment_group_id: "g1", execution_mode: "shared" },
    { id: 4, user_id: 1, day_of_week: 1, role: "dryer_lint", timing_mode: "specific_time", start_time: "15:00", end_time: "15:20", status: "completed" },
    { id: 5, user_id: 2, day_of_week: 1, role: "dryer_lint", status: "canceled" },
  ];

  it("copies the visible day, hides completed work, and names shared participants", () => {
    const text = taskScheduleText({
      orgName: "VeeWash",
      weekStart: "2026-11-30",
      mode: "day",
      day: 1,
      tasks,
      employees,
      catalog,
      groupBy: "employee",
    });
    expect(text).toContain("VeeWash — Tasks");
    expect(text).toContain("Monday, November 30");
    expect(text).toContain("Amna Yousaf");
    expect(text).toContain("• Dryer Lint Cleaning — 9:00–9:15 AM — Assigned");
    expect(text).toContain("• Floor Cleaning — 20 min — Assigned — Shared with Varun Kumar");
    expect(text).not.toContain("15:00");
    expect(text).not.toContain("Completed");
    expect(text).not.toContain("g1");
  });
});

describe("break schedule clipboard", () => {
  const entries = [
    { user_id: 1, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_slots: [{ start_time: "09:00", end_time: "09:30", timed: true }] },
    { user_id: 2, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_slots: [{ start_time: "09:00", end_time: "09:30", timed: true }] },
    { user_id: 3, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_slots: [{ minutes: 30 }] },
  ];

  it("groups timed overlap and lists untimed breaks separately", () => {
    const text = breakScheduleText({
      orgName: "VeeWash",
      weekStart: "2026-11-30",
      mode: "day",
      day: 1,
      entries,
      employees,
    });
    expect(text).toContain("VeeWash — Breaks");
    expect(text).toContain("9:00–9:30 AM — 2 employees");
    expect(text).toContain("Amna Yousaf, Lily Chen");
    expect(text).toContain("1 still scheduled");
    expect(text).toContain("Untimed breaks");
    expect(text).toContain("Varun Kumar — 30 min");
    expect(text.indexOf("Untimed breaks")).toBeGreaterThan(text.indexOf("9:00–9:30 AM"));
  });
});
