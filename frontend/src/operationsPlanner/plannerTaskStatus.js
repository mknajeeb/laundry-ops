const LABELS = {
  assigned: "Assigned",
  pending: "Assigned",
  not_started: "Assigned",
  in_progress: "In progress",
  partial: "In progress",
  completed: "Completed",
  pending_approval: "Pending verification",
  pending_verification: "Pending verification",
  waiting: "Pending verification",
  approved: "Verified",
  verified: "Verified",
};

const LOCKED = new Set([
  "in_progress",
  "pending_approval",
  "pending_verification",
  "approved",
  "verified",
  "rejected",
  "completed",
]);

const HISTORY = new Set([
  "pending_approval",
  "pending_verification",
  "approved",
  "verified",
  "completed",
]);

const HIDDEN = new Set(["deleted", "canceled", "cancelled"]);

export function taskStatusCode(task) {
  return String(task?.activity_status || task?.status || "assigned").trim().toLowerCase();
}

export function taskStatusLabel(task) {
  return LABELS[taskStatusCode(task)] || "Assigned";
}

export function lockedTask(task) {
  return LOCKED.has(taskStatusCode(task));
}

export function historyTask(task) {
  return HISTORY.has(taskStatusCode(task));
}

export function hiddenTask(task) {
  return HIDDEN.has(taskStatusCode(task)) || Boolean(task?.remove);
}

export function sharedTask(task) {
  return Boolean(task?.assignment_group_id) || task?.execution_mode === "shared";
}
