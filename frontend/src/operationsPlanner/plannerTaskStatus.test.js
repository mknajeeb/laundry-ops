import { describe, expect, it } from "vitest";
import { taskCalendarDate, taskInPlannerDateScope, taskIsOverdue } from "./plannerTaskStatus";

describe("task due dates", () => {
  it("keeps a Sunday on the display week that ends that day", () => {
    expect(taskCalendarDate("2026-11-30", 0)).toBe("2026-12-06");
    expect(taskCalendarDate("2026-11-30", 1)).toBe("2026-11-30");
  });

  it("does not treat an anytime task as overdue just because it has no clock time", () => {
    const task = { timing_mode: "anytime", status: "assigned", day_of_week: 4 };
    expect(taskIsOverdue(task, { displayWeek: "2026-11-30", today: "2026-12-03", minutes: 16 * 60 })).toBe(false);
  });

  it("marks an unfinished anytime task overdue after its calendar day", () => {
    const task = { timing_mode: "anytime", status: "assigned", calendar_date: "2026-12-02" };
    expect(taskIsOverdue(task, { today: "2026-12-03", minutes: 9 * 60 })).toBe(true);
  });

  it("marks a timed task overdue after its scheduled end on the same day", () => {
    const task = { timing_mode: "specific_time", status: "assigned", calendar_date: "2026-12-03", start_time: "09:00", end_time: "09:30" };
    expect(taskIsOverdue(task, { today: "2026-12-03", minutes: 10 * 60 })).toBe(true);
    expect(taskIsOverdue(task, { today: "2026-12-03", minutes: 9 * 60 })).toBe(false);
  });

  it("keeps completed work out of the overdue list", () => {
    const task = { timing_mode: "anytime", activity_status: "completed", calendar_date: "2026-11-01" };
    expect(taskIsOverdue(task, { today: "2026-12-03" })).toBe(false);
  });
});

describe("planner date scope", () => {
  const monday = { day_of_week: 1, display_week: "2026-12-07", calendar_date: "2026-12-07" };
  const tuesday = { day_of_week: 2, display_week: "2026-12-07", calendar_date: "2026-12-08" };
  const openedMonday = { day_of_week: 1 };
  const january = { day_of_week: 0, display_week: "2026-12-28", calendar_date: "2027-01-03" };

  it("limits a Monday day view to that Monday", () => {
    const scope = { mode: "day", day: 1, weekStart: "2026-12-07" };
    expect(taskInPlannerDateScope(monday, scope)).toBe(true);
    expect(taskInPlannerDateScope(openedMonday, scope)).toBe(true);
    expect(taskInPlannerDateScope(tuesday, scope)).toBe(false);
    expect(taskInPlannerDateScope(january, scope)).toBe(false);
  });

  it("limits week view to the opened week", () => {
    const scope = { mode: "week", day: 1, weekStart: "2026-12-07" };
    expect(taskInPlannerDateScope(monday, scope)).toBe(true);
    expect(taskInPlannerDateScope(tuesday, scope)).toBe(true);
    expect(taskInPlannerDateScope(openedMonday, scope)).toBe(true);
    expect(taskInPlannerDateScope(january, scope)).toBe(false);
  });

  it("includes other weeks only for the all-dates overview", () => {
    const scope = { mode: "day", day: 1, weekStart: "2026-12-07", allDates: true };
    expect(taskInPlannerDateScope(tuesday, scope)).toBe(true);
    expect(taskInPlannerDateScope(january, scope)).toBe(true);
  });
});
