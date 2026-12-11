"""One entry point for operational notification events.

Tasks, the planner, inventory, attendance, maintenance, checkout, and approvals
call enqueue_operational_event. They do not create their own push clients.
This module does not import or change those modules.
"""

from __future__ import annotations

from typing import Any

OPERATIONAL_EVENTS = {
    "lost_found.item_reported": "issues",
    "tasks.assigned": "tasks",
    "tasks.review_requested": "tasks",
    "planner.schedule_published": "dashboard",
    "inventory.low_stock": "inventory",
    "attendance.break": "attendance",
    "maintenance.requested": "maintenance",
    "checkout.attention": "checkout",
    "approvals.requested": "approvals",
}


def enqueue_operational_event(
    cursor,
    *,
    organization_id: int,
    event_key: str,
    idempotency_key: str,
    title: str,
    body: str,
    recipient_user_ids: list[int],
    open_path: str = "",
    payload: dict | None = None,
    now=None,
) -> bool:
    """Insert one company-scoped event on the caller's transaction.

    Broadcasts are refused. An unknown event key is refused. The notifications
    module must be enabled for that organization.
    """
    from backend.notification_outbox import enqueue_event
    from backend.tenant_entitlements import organization_module_enabled

    key = str(event_key or "")
    module_key = OPERATIONAL_EVENTS.get(key)
    if not module_key:
        return False
    if not organization_module_enabled(cursor, int(organization_id), "notifications"):
        return False
    recipients = []
    for item in recipient_user_ids or []:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in recipients:
            recipients.append(uid)
    body_payload: dict[str, Any] = dict(payload or {})
    body_payload["recipient_user_ids"] = recipients
    body_payload["open_path"] = str(open_path or body_payload.get("open_path") or "")
    body_payload["replay"] = "inbox_only_after_twelve_hours"
    return enqueue_event(
        cursor,
        organization_id=int(organization_id),
        module_key=module_key,
        event_key=key,
        idempotency_key=idempotency_key,
        title=title,
        body=body,
        payload=body_payload,
        now=now,
    )
