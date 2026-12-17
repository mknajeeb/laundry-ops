import { describe, expect, it } from "vitest";
import { draftSaveIssues } from "./plannerSaveValidation";
import { draftOperations } from "./plannerGeometry";

const employees = [{ user_id: 7, display_name: "Ana Ruiz" }];
const open = {
  id: "draft-1", user_id: 7, day_of_week: 1,
  start_time: "05:00", end_time: "", flexible_end: true, role: "wash",
};
const fixed = { ...open, end_time: "13:00", flexible_end: false };
const issues = (entry, before = [], tasks = []) => draftSaveIssues(before, [entry], tasks, employees);

describe("Planner preflight before asking which weeks to save", () => {
  it("accepts an initial role inherited from either shift envelope with no explicit segment", () => {
    expect(issues(open)).toEqual([]);
    expect(issues(fixed)).toEqual([]);
  });

  it("names a role-less flexible shift even when the operation has sufficient clock times", () => {
    const entry = { ...open, role: "" };
    expect(draftOperations([], [entry])).toHaveLength(1);
    expect(issues(entry)).toEqual(["Ana Ruiz · Monday: Choose an initial role."]);
  });

  it("checks touched partial additions that cannot generate a write and checks existing edits", () => {
    const partial = { ...fixed, start_time: "", end_time: "" };
    expect(draftOperations([], [partial])).toEqual([]);
    expect(issues(partial)[0]).toMatch(/shift start time.*shift end time/);
    const saved = { ...fixed, id: 8 };
    expect(issues({ ...saved, start_time: "" }, [saved])[0]).toMatch(/shift start time/);
    expect(issues({ ...partial, role: "" })).toEqual([]);
    expect(issues({ ...saved, role: "" }, [{ ...saved, role: "" }])).toEqual([]);
  });

  it("identifies missing end times on fixed roles, including inside flexible shifts", () => {
    const row = { role: "wash", start_time: "05:00", end_time: "", flexible_end: false };
    expect(issues({ ...open, role_assignments: [row] })[0]).toMatch(/role end time or select No fixed end time/);
    expect(issues({ ...open, role_assignments: [{ ...row, flexible_end: true }] })).toEqual([]);
  });

  it("supports later role changes and mixed breaks, and calls out invalid times without changing the draft", () => {
    const entry = {
      ...open, start_time: "22:00", role: "wash,fold",
      role_assignments: [
        { role: "wash", start_time: "22:00", end_time: null, flexible_end: true },
        { role: "fold", start_time: "01:00", end_time: "05:00" },
      ],
      break_slots: [{ start_time: "02:00", end_time: "02:15" }, { minutes: 25 }],
    };
    expect(issues(entry)).toEqual([]);
    const invalid = { ...entry, end_time: "02:00", flexible_end: false };
    const snapshot = structuredClone(invalid);
    const task = { draft: true, user_id: 7, day_of_week: 1, name: "Lint Check", timing_mode: "specific_time" };
    expect(issues(invalid, [], [task]).join(" ")).toMatch(/role within the shift.*break 1 within the shift.*Lint Check task/);
    expect(invalid).toEqual(snapshot);
  });

  it("flags overlapping edited allocations without rejecting untouched historical rows", () => {
    const saved = { ...fixed, id: 8, role: "wash,fold", role_assignments: [
      { role: "wash", start_time: "05:00", end_time: "12:00" },
      { role: "fold", start_time: "11:00", end_time: "13:00" },
    ] };
    expect(issues(saved, [saved])).toEqual([]);
    expect(issues({ ...saved, break_slots: [{ minutes: 15 }] }, [saved])[0]).toContain("role times don’t overlap");
  });
});
