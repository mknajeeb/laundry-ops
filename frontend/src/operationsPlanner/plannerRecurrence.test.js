import { describe, expect, it } from "vitest";
import { datesForRule, describeRecurrence, recurrencePayload, restartRepeatSettings } from "./plannerRecurrence";
import { visibleTaskTitle } from "./plannerTaskStatus";
import { employeeWeekModel, employeeWeekPdf, employeeWeekSvg } from "./plannerScheduleDocument";

describe("recurrence preview matches generation", () => {
  it("lists the same Monday Wednesday Friday dates the server generates", () => {
    const dates = datesForRule({
      weekdays: [1, 3, 5],
      start: "2026-12-07",
      end: "2026-12-31",
      today: "2026-12-06",
      anchor: "2026-12-07",
    });
    expect(dates).toEqual(["2026-12-07", "2026-12-09", "2026-12-11", "2026-12-14", "2026-12-16", "2026-12-18"]);
    expect(describeRecurrence({
      frequency: "weekly",
      weekdays: [1, 3, 5],
      start: "2026-12-07",
      end: "2026-12-31",
    })).toBe("Every Monday, Wednesday, and Friday from December 7, 2026 through December 31, 2026.");
  });

  it("stores the chosen start date and leaves an empty end as no end date", () => {
    const body = recurrencePayload({
      taskCode: "lint_cleaning",
      weekStart: "2026-12-07",
      weekdays: [1, 3],
      start: "2026-12-09",
      end: "",
      people: ["34"],
      sharing: "individual",
      placement: "anytime",
      minutes: "",
      startTime: "",
      endTime: "",
    });
    expect(body.recurrence.effective_start).toBe("2026-12-09");
    expect(body.recurrence.effective_end).toBeNull();
    expect(body.recurrence.weekdays).toEqual([1, 3]);
    expect(body.recurrence.time_window).toBeNull();
    expect(body.action).toBeUndefined();
  });

  it("restarts the selected definition with an explicit run and a forward start", () => {
    const stopped = { cadence: "weekdays", weekdays: [0, 3], weekly_frequency: 2, generation: 1 };
    const settings = restartRepeatSettings(stopped, "2026-12-07", "2026-12-09");
    expect(settings).toEqual({ frequency: "weekly", days: ["0", "3"], start: "2026-12-09", timesPerWeek: "2" });
    const body = recurrencePayload({
      taskCode: "lint_cleaning", weekStart: "2026-12-07", weekdays: settings.days,
      start: settings.start, people: ["34"], placement: "anytime", frequency: settings.frequency, stopped,
    });
    expect(body).toMatchObject({
      task_code: "lint_cleaning",
      action: "restart",
      restart_generation: 1,
      recurrence: { weekdays: [0, 3], effective_start: "2026-12-09", assignee_user_ids: [34] },
    });
    expect(body.recurrence.generation).toBeUndefined();
  });
});

describe("employee schedule", () => {
  it("shows a day off, roles, breaks, and net hours without pay", () => {
    const model = employeeWeekModel({
      employeeName: "Angelica",
      orgName: "VeeWash",
      weekStart: "2026-12-07",
      status: "published",
      includeBreaks: true,
      includeTasks: true,
      entries: [
        {
          user_id: 34,
          day_of_week: 1,
          start_time: "09:00",
          end_time: "17:00",
          role: "fold",
          break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
          estimated_cost: 120,
        },
      ],
      tasks: [{ user_id: 34, day_of_week: 1, role: "lint_cleaning", task_name: "Lint", timing_mode: "anytime" }],
    });
    const monday = model.days.find((day) => day.dow === 1);
    const tuesday = model.days.find((day) => day.dow === 2);
    expect(monday.shifts[0].role).toBeTruthy();
    expect(monday.shifts[0].breaks).toContain("12");
    expect(monday.tasks[0].name).toBe("Lint");
    expect(tuesday.off).toBe(true);
    expect(model.net).toBeGreaterThan(7);
    expect(model.status).toBe("Published");
    const svg = employeeWeekSvg(model);
    const pdf = employeeWeekPdf(model);
    expect(svg).toContain("Angelica");
    expect(svg).toContain("Day off");
    expect(svg).not.toContain("estimated_cost");
    expect(svg).not.toContain("$");
    expect(pdf.startsWith("%PDF-1.4")).toBe(true);
    expect(pdf).toContain("Angelica");
  });

  it("uses the written description when a custom task has no catalog name", () => {
    const task = { role: "custom_walk_once", remarks: "Supply check", task_name: "", day_of_week: 3 };
    expect(visibleTaskTitle(task, "custom_walk_once")).toBe("Supply check");
    expect(visibleTaskTitle({ role: "custom_walk_lobby", task_name: "Lobby reset", remarks: "recurring:custom_walk_lobby:slot" }, "Lobby reset")).toBe("Lobby reset");
    const model = employeeWeekModel({
      employeeName: "Amina Cole",
      orgName: "Washpro Test",
      weekStart: "2026-12-07",
      status: "published",
      tasks: [task],
    });
    expect(model.days.find((day) => day.tasks.length).tasks[0].name).toBe("Supply check");
    expect(employeeWeekSvg(model)).not.toContain("custom_walk_once");
    expect(employeeWeekSvg(model)).not.toContain("Custom Walk Once");
  });
});
