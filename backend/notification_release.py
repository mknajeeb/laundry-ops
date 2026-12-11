"""Activation and rollback for Notifications V2.

Production stays on the immediate path until these switches are turned on.
Nothing in this module enables them.
"""

from __future__ import annotations

ACTIVATION_SEQUENCE = (
    "Deploy the API with NOTIFICATION_OUTBOX_DISPATCH and NOTIFICATION_OUTBOX_WORKER unset.",
    "Apply backend/sql/notification_infra_v2.sql. Running it again is safe and does not drop history.",
    "Confirm new events are stored and the immediate sender does not also send them.",
    "Start the dedicated worker App Service with NOTIFICATION_OUTBOX_WORKER=1 and NOTIFICATION_OUTBOX_DISPATCH=0.",
    "Confirm /health/live returns alive and the heartbeat row updates while no provider call is made.",
    "Set NOTIFICATION_OUTBOX_DISPATCH=1 on the worker only after the queue looks right.",
    "Leave ONESIGNAL_WASHPRO_DISPATCH unset until the Washpro OneSignal pair is confirmed.",
    "Do not enable broadcast dispatch.",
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
