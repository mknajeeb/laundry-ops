"""Event names for Track 2. This module is not imported by the notification service.

Planner release does not send these events and does not depend on Notifications V2.
Do not register them in production until Track 2 accepts the contract.
"""

from __future__ import annotations

PLANNER_NOTIFICATION_EVENTS = (
    {
        "event": "schedule.published",
        "when": "A manager publishes an employee week.",
        "audience": "Employees on that published week.",
    },
    {
        "event": "schedule.changed",
        "when": "A published shift, break, or assignment changes.",
        "audience": "Employees whose published rows changed.",
    },
    {
        "event": "task.assigned",
        "when": "A new task assignment is saved for an employee.",
        "audience": "The newly assigned employees.",
    },
    {
        "event": "task.reminder",
        "when": "A timed task is approaching its window.",
        "audience": "Employees still responsible for the open task.",
    },
    {
        "event": "task.overdue",
        "when": "An open task is past its window.",
        "audience": "The assigned employees and the reviewer.",
    },
    {
        "event": "task.completed",
        "when": "An employee completes a task.",
        "audience": "The reviewer for that organization.",
    },
    {
        "event": "task.review",
        "when": "A reviewer approves or returns a completed task.",
        "audience": "The employee who completed the task.",
    },
    {
        "event": "coverage.exception",
        "when": "A published week is short of the configured coverage.",
        "audience": "Managers for that organization.",
    },
)
