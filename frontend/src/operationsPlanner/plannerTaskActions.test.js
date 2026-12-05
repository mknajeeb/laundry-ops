import { describe, expect, it } from "vitest";
import {
  buildAssignmentDrafts,
  copyIndividual,
  deleteAssignment,
  dropTaskAssignment,
  moveSharedGroupToDay,
  setSharedParticipants,
  taskActionMenu,
} from "./plannerTaskActions";

const shared = [
  { id: 1, user_id: 7, day_of_week: 1, role: "floor", assignment_group_id: "g1", execution_mode: "shared", status: "assigned", timing_mode: "anytime" },
  { id: 2, user_id: 8, day_of_week: 1, role: "floor", assignment_group_id: "g1", execution_mode: "shared", status: "assigned", timing_mode: "anytime" },
];

describe("task action menu", () => {
  function ids(task) {
    return taskActionMenu(task).items.filter((item) => item.enabled).map((item) => item.id);
  }

  it("keeps schedule actions for assigned and overdue work that has not started", () => {
    expect(ids({ status: "assigned" })).toEqual(["edit", "move", "copy", "delete"]);
    expect(ids({ status: "assigned", calendar_date: "2026-10-10" })).toEqual(["edit", "move", "copy", "delete"]);
    const shared = taskActionMenu({ status: "assigned", assignment_group_id: "g1", execution_mode: "shared" });
    expect(shared.items.find((item) => item.id === "copy").enabled).toBe(false);
    expect(shared.items.find((item) => item.id === "copy").reason).toMatch(/not copied/);
    expect(shared.items.filter((item) => item.enabled).map((item) => item.id)).toEqual(["edit", "move", "delete"]);
  });

  it("offers only details once work has started, finished, or is waiting for verification", () => {
    for (const status of ["in_progress", "completed", "pending_approval", "approved"]) {
      const menu = taskActionMenu({ status, assignment_group_id: "g1" });
      expect(menu.locked).toBe(true);
      expect(menu.items.map((item) => item.id)).toEqual(["view"]);
      expect(menu.note).toMatch(/stays on this assignment/);
    }
  });
});

describe("task assignment actions", () => {
  it("moves an individual assignment and refuses a shared drop onto another employee", () => {
    const task = { id: 5, user_id: 7, day_of_week: 1, role: "mop", status: "assigned", timing_mode: "anytime" };
    const moved = dropTaskAssignment([task], task, 8, 3);
    expect(moved.tasks[0].user_id).toBe(8);
    expect(moved.tasks[0].day_of_week).toBe(3);
    expect(moved.tasks[0].changed).toBe(true);
    const refused = dropTaskAssignment(shared, shared[0], 9, 2);
    expect(refused.tasks).toEqual(shared);
    expect(refused.note).toMatch(/moves as a group/);
  });

  it("moves a shared group to another day without changing its identity", () => {
    const moved = moveSharedGroupToDay(shared, shared[0], 4);
    expect(moved.tasks.map((item) => item.assignment_group_id)).toEqual(["g1", "g1"]);
    expect(moved.tasks.map((item) => item.user_id)).toEqual([7, 8]);
    expect(moved.tasks.every((item) => item.day_of_week === 4)).toBe(true);
    const done = [{ ...shared[0], status: "completed" }, shared[1]];
    expect(moveSharedGroupToDay(done, done[0], 4).tasks).toEqual(done);
  });

  it("adds and removes unlocked participants and keeps a completed member", () => {
    const added = setSharedParticipants(shared, shared[0], [7, 8, 9]);
    expect(added.tasks).toHaveLength(3);
    expect(added.tasks[2].assignment_group_id).toBe("g1");
    expect(added.tasks[2].draft).toBe(true);
    const removed = setSharedParticipants(shared, shared[0], [7, 9]);
    expect(removed.tasks.find((item) => item.id === 2).remove).toBe(true);
    const done = [{ ...shared[0], status: "approved" }, shared[1]];
    const kept = setSharedParticipants(done, done[0], [8, 9]);
    expect(kept.tasks).toEqual(done);
    expect(kept.note).toMatch(/already started or finished/);
  });

  it("deletes an active assignment and keeps completed history", () => {
    const gone = deleteAssignment([{ id: 5, user_id: 7, status: "assigned" }], { id: 5, user_id: 7, status: "assigned" });
    expect(gone.tasks[0].remove).toBe(true);
    const history = { id: 6, user_id: 7, status: "completed" };
    const kept = deleteAssignment([history], history);
    expect(kept.tasks).toEqual([history]);
    expect(kept.note).toMatch(/stays on this assignment/);
  });

  it("copies an individual task onto several days and refuses a shared copy", () => {
    const source = { id: 5, user_id: 7, day_of_week: 1, role: "mop", timing_mode: "anytime", estimated_minutes: 20, category_code: "intra_day" };
    const copied = copyIndividual([source], source, [8], [2, 3]);
    expect(copied.tasks).toHaveLength(3);
    expect(copied.tasks[1].estimated_minutes).toBe(20);
    expect(copied.tasks[1].assignment_group_id).toBeNull();
    const refused = copyIndividual(shared, shared[0], [9], [2]);
    expect(refused.refused).toMatch(/shared activity/);
  });

  it("builds timed, duration, and anytime drafts without inventing minutes", () => {
    const timed = buildAssignmentDrafts({ people: ["7"], days: ["1"], role: "mop", placement: "timed", start: "10:00", end: "10:30" });
    expect(timed.tasks[0].timing_mode).toBe("specific_time");
    expect(timed.tasks[0].estimated_minutes).toBeNull();
    const duration = buildAssignmentDrafts({ people: ["7", "8"], days: ["1", "2"], role: "mop", placement: "duration", minutes: 20, sharing: "shared" });
    expect(duration.tasks).toHaveLength(4);
    expect(duration.tasks.every((task) => task.estimated_minutes === 20 && task.execution_mode === "shared")).toBe(true);
    expect(new Set(duration.tasks.map((task) => task.assignment_group_id)).size).toBe(2);
    const anytime = buildAssignmentDrafts({ people: ["7"], days: ["3"], role: "mop", placement: "anytime" });
    expect(anytime.tasks[0].estimated_minutes).toBeNull();
    expect(buildAssignmentDrafts({ people: ["7"], days: ["1"], role: "mop", placement: "duration", minutes: "" }).error).toMatch(/Allocated minutes/);
  });
});
