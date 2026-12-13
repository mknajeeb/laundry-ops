import { describe, expect, it } from "vitest";
import { affectedShiftCount, draftIsUnchanged, dropPersistedTasks, explainSaveError, incompleteShiftLines, interpretSaveResponse, patternCells, recurrenceSavedNotice, removedTaskIds, taskChanges, withoutRemovedTasks } from "./plannerReview";

describe("interpretSaveResponse", () => {
  it("treats a committed save as the only success", () => {
    expect(interpretSaveResponse(200, { ok: true }).saved).toBe(true);
  });

  it("keeps the draft when another manager is saving or already saved", () => {
    const busy = interpretSaveResponse(409, { ok: false, code: "busy", error: "Another manager is saving this schedule" });
    const changed = interpretSaveResponse(409, { ok: false, code: "schedule_changed", error: "Another manager saved this week" });
    expect(busy.saved).toBe(false);
    expect(busy.keepDraft).toBe(true);
    expect(busy.reload).toBe(false);
    expect(changed.saved).toBe(false);
    expect(changed.error).toMatch(/Another manager saved/);
  });

  it("counts one week by default and sixteen weeks only after a repeating choice", () => {
    const cells = [{ shifts: [{ start_time: "05:00" }, { start_time: "17:00" }] }];
    const anchor = "2026-11-23";
    const today = "2026-11-22";
    expect(affectedShiftCount({ scope: "this_week", cells, anchor, today })).toEqual({ weeks: 1, perWeek: 2, shifts: 2 });
    expect(affectedShiftCount({ scope: "this_and_future", cells, anchor, today })).toEqual({ weeks: 16, perWeek: 2, shifts: 32 });
    expect(affectedShiftCount({ scope: "future_only", cells, anchor, today }).weeks).toBe(16);
    expect(affectedShiftCount({ scope: "selected_weeks", cells, anchor, today, selectedWeeks: "2026-11-23, 2026-12-07, tuesday" }).shifts).toBe(4);
  });

  it("explains a missing envelope and keeps the draft", () => {
    const rejected = interpretSaveResponse(409, { ok: false, code: "rolled_back", error: "start_time and end_time must be HH:MM" });
    expect(rejected.saved).toBe(false);
    expect(rejected.keepDraft).toBe(true);
    expect(explainSaveError(rejected.error)).toMatch(/needs a start and end/);
    expect(explainSaveError(rejected.error)).not.toMatch(/Add a role/);
    expect(explainSaveError("a role is required")).toMatch(/Add a role/);
    expect(explainSaveError("a role is required")).toMatch(/hours and break stay/);
    expect(explainSaveError(rejected.error)).toMatch(/draft is still here/);
    expect(explainSaveError("the same role cannot overlap itself on one shift")).toMatch(/Remove the extra row/);
  });

  it("names a partial add and leaves it out of a day that also has a valid change", () => {
    const monday = { id: 11, user_id: 7, day_of_week: 1, start_time: "06:00", end_time: "14:00", role: "fold", break_minutes: 0, break_slots: [], role_assignments: [] };
    const blank = { id: "draft-blank", user_id: 9, day_of_week: 1, start_time: "", end_time: "", role: "", break_minutes: 0, break_slots: [], role_assignments: [] };
    const partial = { id: "draft-partial", user_id: 38, day_of_week: 1, start_time: "10:00", end_time: "", role: "fold", break_minutes: 30, break_slots: [], role_assignments: [] };
    const changed = { ...monday, end_time: "15:00" };
    const employees = [{ user_id: 38, display_name: "Amna" }];
    const after = [changed, blank, partial];
    const cells = patternCells([monday], after);
    expect(cells).toHaveLength(1);
    expect(cells[0].shifts.map((shift) => shift.id)).toEqual([11]);
    expect(incompleteShiftLines(after, employees)).toEqual([
      { employee: "Amna", day: "Monday", detail: "Needs a start and end", flexible_end: false },
    ]);
    expect(affectedShiftCount({
      scope: "this_and_future",
      cells,
      anchor: "2026-11-23",
      today: "2026-11-22",
    }).shifts).toBe(16);
  });

  it("asks again only when the server needs a scope confirmation", () => {
    const confirm = interpretSaveResponse(409, { code: "confirmation_required" });
    expect(confirm.saved).toBe(false);
    expect(confirm.confirm).toBe(true);
    expect(confirm.error).toBe("");
  });
});

describe("taskChanges", () => {
  it("treats a duration-only minute change as a saveable edit", () => {
    const before = [{ id: 7, user_id: 8, day_of_week: 1, role: "floor_cleaning", timing_mode: "anytime", estimated_minutes: 20 }];
    const after = [{ ...before[0], estimated_minutes: 25, changed: true }];
    const changes = taskChanges(before, after);
    expect(changes).toHaveLength(1);
    expect(changes[0].detail).toContain("20 min");
    expect(changes[0].detail).toContain("25 min");
  });

  it("leaves an unchanged anytime task out of the save", () => {
    const task = { id: 8, user_id: 7, day_of_week: 5, role: "lint_cleaning", timing_mode: "anytime", estimated_minutes: null };
    expect(taskChanges([task], [{ ...task, changed: true }])).toEqual([]);
  });

  it("treats a same-day move to another employee as a saveable edit", () => {
    const before = [{ id: 7, user_id: 8, day_of_week: 1, role: "floor_cleaning", timing_mode: "anytime", estimated_minutes: 20 }];
    const after = [{ ...before[0], user_id: 9, changed: true }];
    const changes = taskChanges(before, after);
    expect(changes).toHaveLength(1);
    expect(changes[0].kind).toBe("Change task");
    expect(changes[0].employee).toBe(9);
    expect(changes[0].day).toBe("Monday");
    expect(changes[0].detail).toContain("employee 9");
    expect(draftIsUnchanged(
      { entries: [], requirements: [], tasks: before },
      { entries: [], requirements: [], tasks: after },
    )).toBe(false);
  });
});

describe("a saved series removal", () => {
  const kept = { id: 4, user_id: 9, day_of_week: 2, role: "fold", timing_mode: "anytime", start_time: "06:00", end_time: "06:00" };
  const series = { id: 9, user_id: 7, day_of_week: 1, role: "dryer_lint", timing_mode: "anytime", remarks: "recurring:dryer:2026-12-07:slot:1" };
  const shift = { id: 3, user_id: 9, day_of_week: 2, start_time: "06:00", end_time: "10:00", role: "fold" };

  it("drops the saved rows and clears a draft that has nothing else to save", () => {
    const gone = removedTaskIds(
      [series, kept, { id: "draft-task-1", draft: true, user_id: 9, day_of_week: 3, role: "fold" }],
      [kept],
      [9, 4],
    );
    expect([...gone]).toEqual(["9"]);
    const draft = dropPersistedTasks({
      entries: [shift],
      requirements: [],
      tasks: [series, { ...kept, changed: true }],
    }, gone);
    expect(withoutRemovedTasks(draft.tasks, gone).map((task) => task.id)).toEqual([4]);
    expect(draftIsUnchanged({ entries: [shift], requirements: [], tasks: [kept] }, draft)).toBe(true);
    expect(recurrenceSavedNotice("remove_series")).toContain("already saved");
    expect(recurrenceSavedNotice("restart")).toContain("Earlier cancellations and completed work stay in history.");
  });

  it("keeps an unrelated shift edit after the series rows are dropped", () => {
    const gone = removedTaskIds([series], [], [9]);
    const edited = { ...shift, end_time: "14:00" };
    const draft = dropPersistedTasks({
      entries: [edited],
      requirements: [],
      tasks: [series, kept],
    }, gone);
    expect(draft.tasks.map((task) => task.id)).toEqual([4]);
    expect(draftIsUnchanged({ entries: [shift], requirements: [], tasks: [kept] }, draft)).toBe(false);
    expect(draft.entries[0].end_time).toBe("14:00");
  });

  it("keeps Undo from restoring a series that was already saved", () => {
    const gone = removedTaskIds([series], [], [9]);
    const history = [null, { entries: [shift], requirements: [], tasks: [series, kept] }];
    const stripped = history.map((item) => dropPersistedTasks(item, gone));
    expect(stripped[0]).toBeNull();
    expect(stripped[1].tasks.map((task) => task.id)).toEqual([4]);
  });
});

describe("a saved series removal", () => {
  const kept = { id: 4, user_id: 9, day_of_week: 2, role: "fold", timing_mode: "anytime", start_time: "06:00", end_time: "06:00", flexible_end: true };
  const series = { id: 9, user_id: 7, day_of_week: 1, role: "dryer_lint", timing_mode: "anytime", remarks: "recurring:dryer:2026-12-07:slot:1" };
  const shift = { id: 3, user_id: 9, day_of_week: 2, start_time: "06:00", end_time: "10:00", role: "fold", flexible_end: false };

  it("drops the saved rows and clears a draft that has nothing else to save", () => {
    const gone = removedTaskIds(
      [series, kept, { id: "draft-task-1", draft: true, user_id: 9, day_of_week: 3, role: "fold" }],
      [kept],
      [9, 4],
    );
    expect([...gone]).toEqual(["9"]);
    const draft = dropPersistedTasks({
      entries: [shift],
      requirements: [],
      tasks: [series, { ...kept, changed: true }],
    }, gone);
    expect(withoutRemovedTasks(draft.tasks, gone).map((task) => task.id)).toEqual([4]);
    expect(draftIsUnchanged({ entries: [shift], requirements: [], tasks: [kept] }, draft)).toBe(true);
    expect(recurrenceSavedNotice("remove_series")).toContain("already saved");
  });

  it("keeps an unrelated shift edit after the series rows are dropped", () => {
    const gone = removedTaskIds([series], [], [9]);
    const edited = { ...shift, end_time: "14:00" };
    const draft = dropPersistedTasks({
      entries: [edited],
      requirements: [],
      tasks: [series, kept],
    }, gone);
    expect(draft.tasks.map((task) => task.id)).toEqual([4]);
    expect(draftIsUnchanged({ entries: [shift], requirements: [], tasks: [kept] }, draft)).toBe(false);
    expect(draft.entries[0].end_time).toBe("14:00");
  });

  it("keeps Undo from restoring a series that was already saved", () => {
    const gone = removedTaskIds([series], [], [9]);
    const history = [null, { entries: [shift], requirements: [], tasks: [series, kept] }];
    const stripped = history.map((item) => dropPersistedTasks(item, gone));
    expect(stripped[0]).toBeNull();
    expect(stripped[1].tasks.map((task) => task.id)).toEqual([4]);
  });
});
