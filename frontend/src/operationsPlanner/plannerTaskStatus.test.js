import { describe, expect, it } from "vitest";
import { taskCalendarDate, taskIsOverdue } from "./plannerTaskStatus";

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
