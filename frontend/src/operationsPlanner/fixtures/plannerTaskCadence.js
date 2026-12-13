// Synthetic org-isolated task contracts. IDs are local to the fixture.
export const PLANNER_TASK_FIXTURE_WEEK = "2026-12-07";
export const PLANNER_TASK_FIXTURE_DATE = "2026-12-10";

function activity(id, status, date) {
  return {
    id,
    status,
    business_date: date,
    started_at: `${date} 08:00:00`,
    ended_at: `${date} 08:20:00`,
    duration_seconds: 1200,
  };
}

export function plannerTaskCadenceFixture(company) {
  const rinse = company === "Rinse";
  const user = rinse ? 100 : 200;
  const first = rinse ? "Daily intake" : "Daily laundry check";
  const weekly = rinse ? "Weekly lint rounds" : "Weekly cart reset";
  const ongoing = rinse ? "Ongoing bag prep" : "Ongoing supply count";
  const base = { user_id: user, display_week: PLANNER_TASK_FIXTURE_WEEK, timing_mode: "anytime" };
  const task = (id, info) => ({ ...base, id: user * 10 + id, ...info });
  const tasks = [
    task(1, { day_of_week: 4, calendar_date: PLANNER_TASK_FIXTURE_DATE, role: "daily", task_name: first, cadence: "daily", status: "assigned" }),
    task(2, { day_of_week: 1, calendar_date: PLANNER_TASK_FIXTURE_WEEK, role: "daily", task_name: first, cadence: "daily", status: "assigned" }),
    task(3, { day_of_week: 4, calendar_date: PLANNER_TASK_FIXTURE_DATE, role: "redo", task_name: "Redo a check", activity_status: "rejected" }),
    task(4, {
      day_of_week: 1, calendar_date: PLANNER_TASK_FIXTURE_WEEK, role: "weekly", task_name: weekly,
      cadence: "times_per_week", recurring: true, activity_status: "completed", recurrence_key: "weekly:2026-12-06:slot:1",
      weekly_progress: { completed: rinse ? 1 : 2, required: rinse ? 3 : 2 },
      completion_history: [
        activity(user + 1, "completed", "2026-12-08"),
        ...(rinse ? [] : [activity(user + 2, "pending_approval", PLANNER_TASK_FIXTURE_DATE)]),
      ],
    }),
    task(5, {
      day_of_week: 1, calendar_date: PLANNER_TASK_FIXTURE_WEEK, role: "ongoing", task_name: ongoing,
      cadence: "ongoing", recurring: true, activity_status: "approved", recurrence_key: "ongoing:2026-12-06:slot:1",
      weekly_progress: { completed: 2, required: null },
      completion_history: [
        activity(user + 3, "approved", "2026-12-09"),
        activity(user + 4, "completed", PLANNER_TASK_FIXTURE_DATE),
      ],
    }),
  ];
  return {
    orgName: company,
    weekStart: PLANNER_TASK_FIXTURE_WEEK,
    employees: [{ user_id: user, display_name: rinse ? "Rinse Employee" : "VeeWash Employee" }],
    mobileActionableIds: [tasks[0].id, tasks[2].id, ...(rinse ? [tasks[3].id] : []), tasks[4].id],
    tasks,
  };
}
