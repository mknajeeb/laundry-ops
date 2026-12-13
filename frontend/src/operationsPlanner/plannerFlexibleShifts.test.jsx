import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import PlannerWorkspace from "./PlannerWorkspace";
import { employeeScheduleText } from "./plannerClipboard";
import { copyWeekShifts, entryShift } from "./plannerCopy";
import {
  applyFlexibleRoleChanges,
  dayScheduleSummary,
  draftOperations,
  effectiveRoleRows,
  flexibleAssignedRole,
  operationsWereSaved,
  relocateShift,
  removeBreak,
  scheduleCardRows,
  scheduledRoleHours,
  staffingFigures,
} from "./plannerGeometry";
import { employeeWeekModel, employeeWeekPdf } from "./plannerScheduleDocument";

const startOnly = {
  id: 5,
  user_id: 7,
  day_of_week: 1,
  start_time: "06:15",
  end_time: null,
  flexible_end: true,
  role: "sort",
  role_assignments: [],
  break_slots: [{ start_time: "08:00", end_time: "08:15" }, { minutes: 15 }],
  break_minutes: 30,
};
const task = { id: 55, user_id: 7, day_of_week: 1, role: "floor_cleaning", timing_mode: "anytime" };
const changes = [{ role: "fold", start_time: "09:00" }, { role: "sort", start_time: "11:00" }];
const changed = applyFlexibleRoleChanges(startOnly, "sort", changes);
const persisted = {
  ...changed,
  role: "fold,sort",
  end_time: null,
  role_assignments: undefined,
  assignments: changed.role_assignments.map((segment) => ({ ...segment, full_shift: false })),
};
const fixed = { ...startOnly, flexible_end: false, end_time: "14:00", role: "fold" };

function renderShift(entry) {
  return renderToStaticMarkup(
    <PlannerWorkspace
      lens="schedule"
      mode="day"
      day={1}
      employees={[{ user_id: 7, display_name: "Ana Ruiz" }]}
      entries={[entry]}
      tasks={[task]}
      planner={{}}
      requirements={[]}
      selectedKey={String(entry.id)}
      editorOpen
      dirty
      weekStart="2028-08-07"
      weekLabel="August 7–13"
    />,
  );
}

describe("start-only shift roles", () => {
  it("uses the assigned role from shift start without requiring segment clocks", () => {
    expect(scheduleCardRows(startOnly)).toEqual([
      { role: "sort", start_time: "06:15", end_time: "", allocated: false, unsplit: false },
    ]);
    expect(applyFlexibleRoleChanges(startOnly, "fold", [])).toMatchObject({
      role: "fold", role_assignments: [], end_time: "", flexible_end: true,
      break_slots: startOnly.break_slots,
    });
    expect(applyFlexibleRoleChanges(startOnly, "sort", [{ role: "fold", start_time: "06:15" }])).toBeNull();
    expect(applyFlexibleRoleChanges(startOnly, "sort", [...changes, { role: "wash", start_time: "09:00" }])).toBeNull();
  });

  it("keeps the assigned role and final open segment through save, copy and relocation", () => {
    expect(changed.role_assignments).toEqual([
      { role: "sort", start_time: "06:15", end_time: "09:00" },
      { role: "fold", start_time: "09:00", end_time: "11:00" },
      { role: "sort", start_time: "11:00", end_time: null },
    ]);
    expect(flexibleAssignedRole(persisted)).toBe("sort");
    const operations = draftOperations([startOnly], [changed]);
    expect(operationsWereSaved([persisted], operations, [startOnly]).ok).toBe(true);
    expect(operationsWereSaved([{ ...persisted, assignments: persisted.assignments.slice(0, -1) }], operations, [startOnly]).ok).toBe(false);
    const loaded = entryShift({ ...persisted, tasks: [task] });
    expect(loaded).toMatchObject({ id: persisted.id, flexible_end: true, end_time: "" });
    const [copy] = copyWeekShifts([loaded]);
    expect(copy).toMatchObject({ flexible_end: true, end_time: "", break_slots: startOnly.break_slots });
    expect(copy).not.toHaveProperty("tasks");
    expect(copy.role_assignments.at(-1)).toMatchObject({ role: "sort", start_time: "11:00", end_time: null });
    expect(draftOperations([], [copy])[0].shift).toMatchObject({ flexible_end: true, start_time: "06:15" });
    const moved = relocateShift(copy, "07:15", 2);
    expect(moved.role_assignments.at(-1)).toMatchObject({ start_time: "12:00", end_time: "" });
    expect(moved.break_slots).toEqual([{ start_time: "09:00", end_time: "09:15" }, { minutes: 15 }]);
  });

  it("does not turn role changes or legacy end placeholders into confirmed hours", () => {
    const open = { ...persisted, end_time: "12:30" };
    expect(staffingFigures(open)).toMatchObject({ total: 0, role: 0, net: 0, open: 1 });
    expect(scheduledRoleHours([open, fixed])).toEqual(scheduledRoleHours(fixed));
    expect(dayScheduleSummary([open], 1)).toMatchObject({ roles: {}, roleCounts: { fold: 1, sort: 1 } });
    const week = employeeWeekModel({ entries: [open] });
    expect(week.hoursCaption).toBe("Hours not determined");
    expect(employeeWeekPdf(week)).not.toContain("Week 0 net hours");
  });

  it("preserves the implicit untimed remainder when editing a legacy timed break", () => {
    const legacy = { ...startOnly, break_slots: startOnly.break_slots.slice(0, 1) };
    expect(removeBreak(legacy, 0)).toMatchObject({ break_slots: [{ minutes: 15 }], break_minutes: 15 });
  });

  it("renders a simple flexible editor and leaves the fixed split and timed break fields intact", () => {
    const flexibleHtml = renderShift(persisted);
    expect(flexibleHtml).toContain("11:00 AM onwards");
    expect(flexibleHtml).toMatch(/Hours not determined/i);
    const fixedHtml = renderShift(fixed);
    for (const markup of [flexibleHtml, fixedHtml]) {
      for (const control of ["Initial role start", "Initial role end", "Initial role no fixed end time", "New role start", "New role end", "New role no fixed end time", "Break 1 start", "Task to assign"]) {
        expect(markup).toContain(`aria-label="${control}"`);
      }
      expect(markup).toContain("> Timed");
      expect(markup).toContain("> Untimed");
    }
    expect(flexibleHtml).not.toContain('aria-label="Shift end"');
    expect(fixedHtml).toContain('aria-label="Shift end"');
  });

  it("copies the assigned role and role changes for the employee", () => {
    const text = employeeScheduleText({ employeeName: "Ana Ruiz", entries: [persisted], tasks: [task] });
    expect(text).toContain("6:15 AM onwards\nRole: sort");
    expect(text).toContain("Role change: fold 9:00–11:00 AM");
    expect(text).toContain("Role change: sort 11:00 AM onwards");
    expect(text).toContain("Break, no set time: 15 min");
    expect(text).toContain("Task:");
  });

  it("keeps precise effective limits and mixed breaks through overnight sharing and copying", () => {
    const mixed = {
      ...startOnly, start_time: "21:09", role: "fold,wash,sort",
      role_assignments: [
        { role: "fold", start_time: "21:09", end_time: null, flexible_end: true },
        { role: "wash", start_time: "22:11", end_time: "00:02" },
        { role: "sort", start_time: "00:02", end_time: null, flexible_end: true },
      ],
      break_slots: [{ start_time: "23:00", end_time: "23:15" }, { minutes: 12 }],
      break_minutes: 27,
    };
    expect(effectiveRoleRows(mixed).map((role) => [role.end_time, role.flexible_end])).toEqual([["22:11", true], ["00:02", false], ["", true]]);
    expect(copyWeekShifts([mixed])[0]).toMatchObject({ role_assignments: mixed.role_assignments, break_slots: mixed.break_slots });
    const spanish = employeeScheduleText({ locale: "es", entries: [mixed] });
    expect(spanish).toContain("Rol: Doblar 9:09–10:11 PM");
    expect(spanish).toContain("12:02 AM en adelante");
    const week = employeeWeekModel({ entries: [mixed] });
    expect(week.days[0].shifts[0]).toMatchObject({ breaks: "11 PM–11:15 PM, 12 min untimed" });
    expect(week.hoursCaption).toBe("Hours not determined");
  });
});
