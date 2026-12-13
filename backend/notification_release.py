"""Activation and rollback for Notifications V2.

Production stays on the immediate path until these switches are turned on.
Nothing in this module enables them.
"""

from __future__ import annotations

ACTIVATION_SEQUENCE = (
    "Back up the database. Do not change ONESIGNAL_WASHPRO_DISPATCH.",
    "Start the worker App Service with NOTIFICATION_WORKER_HTTP=1, NOTIFICATION_OUTBOX_WORKER=0, and NOTIFICATION_OUTBOX_DISPATCH=0 before any event uses the outbox. Confirm GET /health/live returns 200 and no MySQL connection is opened.",
    "Apply backend/sql/notification_infra_v2.sql while the current API is still running. Running it again is safe and does not drop history. The current API keeps sending immediately.",
    "Copy the existing database and OneSignal settings onto the worker. Set NOTIFICATION_OUTBOX_WORKER=1 and leave dispatch off. Confirm the heartbeat updates and still no provider call is made.",
    "Set NOTIFICATION_OUTBOX_DISPATCH=1 on the worker only.",
    "Deploy the API with NOTIFICATION_OUTBOX_DISPATCH unset. A new event is stored once and the request does not also send it. The worker sends it.",
    "Keep the Washpro and VeeWash OneSignal applications, recipient assignments, entitlements, and administrator mobile permissions as they are. An organization without its own credentials still sends nothing.",
    "Do not enable broadcast dispatch. Do not activate Planner or Inventory events from this rollout. Do not classify an existing phone as shared until that phone is approved.",
)

ROLLBACK_SEQUENCE = (
    "Set NOTIFICATION_OUTBOX_DISPATCH=0. Stored events stay pending and are not sent.",
    "Set NOTIFICATION_OUTBOX_WORKER=0 or stop the worker App Service. Pending rows remain.",
    "Do not drop notification_outbox, notification_inbox, notification_deliveries, or device_class.",
    "The immediate sender runs only when the outbox table is absent. Leaving the tables in place keeps one path.",
)


def activation_sequence() -> list[str]:
    return list(ACTIVATION_SEQUENCE)


def rollback_sequence() -> list[str]:
    return list(ROLLBACK_SEQUENCE)
