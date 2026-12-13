import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import TaskBoard from "./TaskBoard";
import { plannerTaskCadenceFixture, PLANNER_TASK_FIXTURE_DATE, PLANNER_TASK_FIXTURE_WEEK } from "./fixtures/plannerTaskCadence";
import {
  plannerActiveScope,
  plannerStandingAction,
  plannerTaskDisplay,
  plannerTaskInScope,
  plannerTaskIsActive,
  plannerTaskIsHistory,
  plannerTaskKind,
  plannerTaskLibrary,
  plannerWeeklyProgress,
  refreshPlannerTaskDraft,
} from "./plannerTaskSections";
import { taskActionMenu } from "./plannerTaskActions";
import { taskStatusLabel } from "./plannerTaskStatus";

vi.mock("../utils/businessTime", async (importOriginal) => ({
  ...await importOriginal(),
  businessTodayYmd: () => "2026-12-10",
}));

const weekStart = PLANNER_TASK_FIXTURE_WEEK;
const dayScope = { weekStart, mode: "day", day: 4 };

describe.each(["Rinse", "VeeWash"])("%s Planner Tasks (synthetic fixture)", (company) => {
  const { mobileActionableIds, ...fixture } = plannerTaskCadenceFixture(company);

  it("matches the mobile actionables for the live business day", () => {
    const activeScope = plannerActiveScope({ weekStart, mode: "week", day: 1 }, PLANNER_TASK_FIXTURE_DATE);
    expect(activeScope).toEqual(dayScope);
    const library = plannerTaskLibrary(fixture.tasks, [], weekStart);
    const active = library.filter((task) => plannerTaskInScope(task, activeScope) && plannerTaskIsActive(task, activeScope));
    expect(active.map((task) => task.id)).toEqual(mobileActionableIds);
    expect(active).not.toContainEqual(expect.objectContaining({ calendar_date: weekStart, cadence: "daily" }));
    expect(active).not.toContainEqual(expect.objectContaining({ history_only: true }));
  });

  it.each([{ mode: "week" }, { mode: "day", day: 4 }, { mode: "day", day: 0 }])("renders sections in $mode mode ($day)", (selection) => {
    const html = renderToStaticMarkup(createElement(TaskBoard, { ...fixture, ...selection }));
    const [_, rest] = html.split('<section class="planner-task-section" aria-label="Daily tasks">');
    const [daily, standing] = rest.split('<section class="planner-task-section" aria-label="Weekly tasks">');
    const [weekly, ongoing] = standing.split('<section class="planner-task-section" aria-label="Ongoing tasks">');
    expect(daily).not.toContain(fixture.tasks[3].task_name);
    expect(daily).not.toContain(fixture.tasks[4].task_name);
    expect(weekly).toContain(fixture.tasks[3].task_name);
    expect(weekly).toContain(company === "Rinse" ? "1 of 3 completed this week" : "2 of 2 completed this week");
    expect(ongoing).toContain(fixture.tasks[4].task_name);
    expect(ongoing).toContain("Unlimited · Any day");
    expect(ongoing).toContain("View ongoing task history");
    const count = selection.day === 0 ? mobileActionableIds.length - 2 : mobileActionableIds.length;
    expect(html).toContain(`${count} active${selection.mode === "week" ? " today" : ""}`);
  });

  it("keeps every weekly and ongoing completion distinct from the standing assignment", () => {
    const library = plannerTaskLibrary(fixture.tasks, [], weekStart);
    const history = library.filter((task) => plannerTaskIsHistory(task));
    expect(history.filter((task) => plannerTaskKind(task) === "ongoing")).toHaveLength(2);
    expect(history.filter((task) => plannerTaskKind(task) === "times_per_week")).toHaveLength(company === "Rinse" ? 1 : 2);
    expect(history.filter((task) => plannerTaskInScope(task, dayScope)).map((task) => task.calendar_date))
      .toEqual(Array(company === "Rinse" ? 1 : 2).fill(PLANNER_TASK_FIXTURE_DATE));
    const weeklyRow = library.find((task) => task.id === fixture.tasks[3].id);
    expect(taskStatusLabel(plannerTaskDisplay(weeklyRow))).toBe(company === "Rinse" ? "Assigned" : "Completed");
    const ongoingRow = library.find((task) => task.id === fixture.tasks[4].id);
    expect(taskStatusLabel(plannerTaskDisplay(ongoingRow))).toBe("Assigned");
  });
});

it("uses the current draft, does not re-add stale current-week records, and deduplicates history", () => {
  const { tasks } = plannerTaskCadenceFixture("Rinse");
  const day = { ...tasks[0], remove: true };
  const ongoing = tasks[4];
  const review = [tasks[0], tasks[1], ongoing, {
    ...ongoing,
    id: `${ongoing.id}-old-api-shape`,
    responsibility_id: ongoing.id,
    history_only: true,
    activity: ongoing.completion_history[0],
    completion_history: undefined,
  }];
  const library = plannerTaskLibrary([day, ongoing], review, weekStart);
  expect(library.filter((task) => plannerTaskInScope(task, dayScope)).map((task) => task.id))
    .toEqual([ongoing.id, `completion:${ongoing.id}:${ongoing.completion_history[1].id}`]);
});

it("never guesses a weekly count or classifies a one-time assignment by role", () => {
  const sameRole = { id: 8, role: "weekly", day_of_week: 4 };
  expect(plannerTaskKind(sameRole)).toBe("daily");
  expect(plannerWeeklyProgress({ ...sameRole, weekly_frequency: 3 })).toEqual({ completed: null, required: 3 });
});

it("offers a stopped repeating task from the same library in the one-time assignment drawer", () => {
  const html = renderToStaticMarkup(createElement(TaskBoard, {
    weekStart,
    assignRequest: 1,
    catalog: [{
      code: "custom_reusable", name: "Refill supplies", uses_time_slots: false, company_defined: true, active: true,
      stopped_recurrence: { cadence: "ongoing", generation: 0 },
    }],
  }));
  expect(html).toContain("Refill supplies (repeat stopped)");
  expect(html).toContain("Add to draft");
});

it("shows completions once without republishing a prior run's open-week anchor", () => {
  const past = {
    id: 8, role: "custom_reusable", day_of_week: 1, open_week_history_only: true, activity_status: "completed",
    completion_history: [{ id: 23, business_date: weekStart, status: "completed" }],
  };
  const current = { ...past, id: 9, open_week_history_only: false, activity_status: "assigned", completion_history: [] };
  expect(plannerTaskLibrary([past, current], [], weekStart).map((row) => row.id)).toEqual(["completion:8:23", 9]);
});

it("keeps ongoing work available off Monday only while the rule applies", () => {
  const base = {
    cadence: "ongoing",
    day_of_week: 1,
    display_week: weekStart,
    recurrence: { effective_start: "2026-12-09", effective_end: "2026-12-11" },
  };
  expect(plannerTaskInScope(base, { ...dayScope, day: 1 })).toBe(false);
  expect(plannerTaskInScope(base, dayScope)).toBe(true);
  expect(plannerTaskInScope(base, { ...dayScope, day: 0 })).toBe(false);
  expect(plannerTaskIsActive({ ...base, recurrence_active: false }, dayScope)).toBe(false);
  expect(plannerTaskIsActive({ ...base, status: "excused" }, dayScope)).toBe(false);
  expect(plannerTaskIsActive({ ...base, draft: true }, dayScope)).toBe(false);
  expect(plannerTaskIsActive({ ...base, cadence: "times_per_week", weekly_progress: { completed: 3, required: 3 }, activity_status: "in_progress" }, dayScope)).toBe(true);
});

it("does not count future or rejected activities toward a selected day's weekly target", () => {
  const { tasks } = plannerTaskCadenceFixture("VeeWash");
  const task = { ...tasks[3], completion_history: [
    ...tasks[3].completion_history,
    { id: 8, business_date: "2026-12-09", status: "rejected" },
  ] };
  const before = { ...dayScope, day: 3 };
  expect(plannerWeeklyProgress(task, before)).toEqual({ completed: 1, required: 2 });
  expect(plannerTaskIsActive(task, before)).toBe(true);
  expect(plannerTaskIsActive(task, dayScope)).toBe(false);
  expect(plannerTaskIsActive({ ...task, unassigned_occurrence: true }, before)).toBe(false);
  expect(plannerTaskIsHistory(plannerTaskLibrary([task], [], weekStart).find((row) => row.activity_status === "rejected"))).toBe(true);
});

it("uses series actions instead of changing the synthetic weekday", () => {
  const task = { id: 3, user_id: 18, day_of_week: 1, role: "prep", cadence: "ongoing", remarks: "recurring:prep:2026-12-06:slot:1", activity_status: "completed" };
  expect(taskActionMenu(task).items.map((item) => item.id)).toEqual(["edit", "stop", "delete"]);
  expect(plannerStandingAction(task, weekStart, "remove_future", { preview: true })).toEqual({
    occurrence: true,
    action: "remove_future",
    task_code: "prep",
    recurrence_key: "prep:2026-12-06:slot:1",
    calendar_date: weekStart,
    week_start: weekStart,
    user_ids: [18],
    preview: true,
  });
  expect(plannerStandingAction(task, weekStart, "remove_series").action).toBe("remove_series");
  expect(plannerStandingAction(task, weekStart, "update_future", { placement: "duration", minutes: "15" })).toMatchObject({
    action: "update_future", placement: "duration", minutes: "15", user_ids: [18],
  });
});

it("refreshes persisted task rows without losing independent draft changes", () => {
  const entries = [{ id: 4, changed: true }];
  const draft = { id: "draft-1", draft: true };
  const localEdit = { id: 3, changed: true, day_of_week: 4 };
  const bundle = { entries, tasks: [{ id: 1 }, { id: 2 }, localEdit, draft] };
  const saved = [{ id: 1, weekly_progress: { completed: 1, required: 3 } }, { id: 3, day_of_week: 2 }, { id: 4 }];
  const next = refreshPlannerTaskDraft(bundle, saved, new Set(["2"]));
  expect(next.entries).toBe(entries);
  expect(next.tasks).toEqual([saved[0], localEdit, draft, saved[2]]);
});
