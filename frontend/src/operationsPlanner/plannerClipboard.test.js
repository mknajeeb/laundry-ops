import { describe, expect, it } from "vitest";
import { breakScheduleText, companyDisplayName, employeeScheduleText, startsAtLabel, taskScheduleText } from "./plannerClipboard";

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

describe("one employee schedule message", () => {
  const catalog = [{ code: "floor_cleaning", name: "Floor Cleaning" }, { code: "dryer_lint", name: "Dryer Lint" }];
  const entries = [
    {
      user_id: 7,
      day_of_week: 2,
      start_time: "06:00",
      flexible_end: true,
      end_time: "",
      role: "fold",
      role_assignments: [
        { role: "fold", start_time: "06:00", end_time: "10:00" },
        { role: "wash", start_time: "10:00", end_time: "14:00" },
      ],
      break_slots: [{ start_time: "12:00", end_time: "12:30" }, { minutes: 15 }],
    },
    { user_id: 8, day_of_week: 2, start_time: "08:00", end_time: "16:00", role: "wash", break_slots: [] },
  ];
  const tasks = [
    { user_id: 7, day_of_week: 2, role: "floor_cleaning", timing_mode: "anytime", estimated_minutes: 20, assignment_group_id: "g", execution_mode: "shared" },
    { user_id: 7, day_of_week: 1, role: "dryer_lint", cadence: "times_per_week", weekly_frequency: 3, weekly_progress: { completed: 1, required: 3 }, remarks: "manager note" },
    { user_id: 7, day_of_week: 1, role: "lobby", cadence: "ongoing", task_name: "Lobby reset" },
    { user_id: 7, day_of_week: 3, role: "supplies", task_name: "Restock supplies", timing_mode: "anytime" },
    { user_id: 8, day_of_week: 3, role: "floor_cleaning", timing_mode: "anytime" },
  ];

  it("copies only that employee in English, with an open end and standing work apart from the days", () => {
    const text = employeeScheduleText({
      locale: "en",
      orgName: "Washpro",
      employeeName: "Amina Cole",
      userId: 7,
      weekStart: "2026-12-07",
      entries,
      tasks,
      catalog,
    });
    expect(text.startsWith("Amina Cole\nWashpro")).toBe(true);
    expect(text).toContain("Week of December 7–13, 2026");
    expect(text).toMatch(/^Starts at 6:00 AM$/m);
    expect(text).toContain("Role: fold 6:00–10:00 AM");
    expect(text).toContain("Role change: wash 10:00 AM–2:00 PM");
    expect(text).toContain("Break: 12:00–12:30 PM");
    expect(text).toContain("Break, no set time: 15 min");
    expect(text).toContain("Task: Floor Cleaning — 20 min — Shared");
    expect(text).toContain("Task: Restock supplies — Anytime");
    expect(text).toContain("Day off");
    const wednesday = text.indexOf("Wednesday");
    const thursday = text.indexOf("Thursday");
    expect(text.slice(wednesday, thursday)).toContain("Restock supplies");
    expect(text.slice(wednesday, thursday)).not.toContain("Day off");
    expect(text).toContain("This week, any day");
    expect(text).toContain("Dryer Lint — 1 of 3 this week");
    expect(text).toContain("Ongoing");
    expect(text).toContain("Lobby reset — Stays assigned until it is stopped");
    expect(text).not.toContain("Lily");
    expect(text).not.toContain("08:00");
    expect(text).not.toContain("16:00");
    expect(text).not.toContain("manager note");
    expect(text).not.toContain("pay");
    const monday = text.indexOf("Monday");
    const weekly = text.indexOf("This week, any day");
    expect(text.slice(monday, weekly)).not.toContain("Dryer Lint");
  });

  it("copies the same schedule in Spanish", () => {
    const text = employeeScheduleText({
      locale: "es",
      orgName: "Washpro",
      employeeName: "Amina Cole",
      userId: 7,
      weekStart: "2026-12-07",
      entries,
      tasks,
      catalog,
    });
    expect(text).toContain("Semana del 7 al 13 de diciembre de 2026");
    expect(text).toMatch(/^Empieza a las 6:00 AM$/m);
    expect(text).toContain("Rol: Doblar 6:00–10:00 AM");
    expect(text).toContain("Cambio de rol: Lavar-Secar 10:00 AM–2:00 PM");
    expect(text).toContain("Tarea: Restock supplies — En cualquier momento");
    expect(text).toContain("Día libre");
    expect(text).not.toContain("Rol: fold");
    expect(text).not.toContain("Rol: wash");
    expect(text).toContain("Esta semana, cualquier día");
    expect(text).toContain("En curso");
    expect(text).not.toContain("Day off");
    expect(text).not.toContain("user 8");
  });

  it("uses the same start wording for a known clock and never fabricates a missing clock", () => {
    expect(startsAtLabel("05:00:00")).toBe("Starts at 5:00 AM");
    expect(startsAtLabel("05:00", "es-US")).toBe("Empieza a las 5:00 AM");
    expect(startsAtLabel("")).toBe("Start not set");
    expect(startsAtLabel(null, "es")).toBe("Hora de inicio sin definir");
  });
});
