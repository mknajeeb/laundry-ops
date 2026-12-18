import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { CoverageBoard } from "./PlannerBoards";
import { DAY_ORDER } from "./plannerModel";

const WASHPRO_ROLES = [
  { code: "wash_dry", name: "Wash-Dry", short_code: "WD" },
  { code: "fold", name: "Fold", short_code: "FLD" },
  { code: "hang_dry", name: "Hang Dry", short_code: "HD" },
];

const VEEWASH_ROLES = [
  { code: "attendant", name: "Attendant", short_code: "ATT" },
  { code: "fold", name: "Fold", short_code: "FLD" },
];

describe("CoverageBoard flexible shift coverage", () => {
  it("renders Washpro flexible-only shifts in weekly view with headcount, configured labels, and undetermined hours", () => {
    const entries = [
      {
        id: 1,
        user_id: 10,
        day_of_week: 1,
        start_time: "05:00",
        end_time: null,
        flexible_end: true,
        role: "wash_dry",
        break_slots: [],
        role_assignments: [{ role: "wash_dry", start_time: "05:00", end_time: null, flexible_end: true }],
      },
      {
        id: 2,
        user_id: 11,
        day_of_week: 1,
        start_time: "05:30",
        end_time: null,
        flexible_end: true,
        role: "wash_dry",
        break_slots: [],
        role_assignments: [{ role: "wash_dry", start_time: "05:30", end_time: null, flexible_end: true }],
      },
    ];
    const employees = [
      { user_id: 10, display_name: "Ana Perez" },
      { user_id: 11, display_name: "Carlos Diaz" },
    ];
    const html = renderToStaticMarkup(
      <CoverageBoard
        entries={entries}
        tasks={[]}
        requirements={[]}
        employees={employees}
        roleChoices={WASHPRO_ROLES}
        day={1}
        days={DAY_ORDER}
        initialPicked={{ day: 1, role: "wash_dry" }}
      />
    );
    expect(html).toContain("Wash-Dry");
    expect(html).toContain("2 scheduled");
    expect(html).toContain("0 fixed · 2 flexible");
    expect(html).toContain("Hours undetermined");
    expect(html).not.toContain("0.0h");
    expect(html).toContain("Ana Perez");
    expect(html).toContain("Carlos Diaz");
    expect(html).toContain("Starts at 5:00 AM");
    expect(html).toContain("Starts at 5:30 AM");
    expect(html).toContain("Flexible end (undetermined)");
    expect(html).toContain("2 flex starts");
  });

  it("renders mixed fixed and flexible shifts in daily view with separate confirmed and undetermined hours", () => {
    const entries = [
      {
        id: 11,
        user_id: 20,
        day_of_week: 2,
        start_time: "08:00",
        end_time: "16:00",
        flexible_end: false,
        role: "attendant",
        break_minutes: 30,
        break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
        role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
      },
      {
        id: 12,
        user_id: 21,
        day_of_week: 2,
        start_time: "06:00",
        end_time: null,
        flexible_end: true,
        role: "attendant",
        break_slots: [],
        role_assignments: [{ role: "attendant", start_time: "06:00", end_time: null, flexible_end: true }],
      },
    ];
    const tasks = [
      { id: 5, user_id: 20, day_of_week: 2, timing_mode: "specific_time", start_time: "10:00", end_time: "11:00", role: "attendant" },
    ];
    const requirements = [{ role: "attendant", day_of_week: 2, start_time: "08:00", end_time: "16:00", required_headcount: 2 }];
    const employees = [
      { user_id: 20, display_name: "Maya Patel" },
      { user_id: 21, display_name: "Jordan Lee" },
    ];
    const html = renderToStaticMarkup(
      <CoverageBoard
        entries={entries}
        tasks={tasks}
        requirements={requirements}
        employees={employees}
        roleChoices={VEEWASH_ROLES}
        day={2}
        days={[2]}
        initialPicked={{ day: 2, role: "attendant" }}
      />
    );
    expect(html).toContain('aria-label="Coverage for Tuesday"');
    expect(html).toContain("coverage-grid week-board is-day");
    expect(html).toContain("Attendant");
    expect(html).toContain("2 scheduled");
    expect(html).toContain("1 fixed · 1 flexible");
    expect(html).toContain("8.0h confirmed gross");
    expect(html).toContain("7.5h confirmed net");
    expect(html).toContain("6.5h confirmed productive");
    expect(html).toContain("+ 1 flexible · hours undetermined");
    expect(html).toContain("Maya Patel");
    expect(html).toContain("08:00–16:00");
    expect(html).toContain("Fixed end");
    expect(html).toContain("Jordan Lee");
    expect(html).toContain("Starts at 6:00 AM");
    expect(html).toContain("Flexible end (undetermined)");
    expect(html).toContain("1 conf / 2");
    expect(html).toContain("+1 flex (end ?)");
  });

  it("shows flexible shifts with no role in unallocated staffing instead of dropping them", () => {
    const entries = [
      {
        id: 31,
        user_id: 30,
        day_of_week: 3,
        start_time: "07:00",
        end_time: null,
        flexible_end: true,
        role: "",
        break_slots: [],
        role_assignments: [],
      },
    ];
    const html = renderToStaticMarkup(
      <CoverageBoard
        entries={entries}
        tasks={[]}
        requirements={[]}
        employees={[{ user_id: 30, display_name: "Sam Rivera" }]}
        roleChoices={WASHPRO_ROLES}
        day={3}
        days={[3]}
      />
    );
    expect(html).toContain("Unallocated staffing");
    expect(html).toContain("1 scheduled");
    expect(html).toContain("0 fixed · 1 flexible");
    expect(html).toContain("Hours undetermined");
    expect(html).not.toContain("0.0h");
  });
});
