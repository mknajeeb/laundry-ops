"""One entry point for operational notification events.

Tasks, the planner, inventory, attendance, maintenance, checkout, and approvals
call enqueue_operational_event. They do not create their own push clients.
This module does not import or change those modules.
"""

from __future__ import annotations

from typing import Any

# Documented for Tracks 3 and 4. Those modules are not called from here.
# Recipients are always user ids inside the same organization_id.
# Idempotency keys are chosen by the caller and must stay stable for a retry.
# Deep links are company-relative paths. The worker turns them into that company's origin.
# Priority does not bypass the 12-hour push expiry. Older items stay in the inbox.
EVENT_CONTRACTS = {
    "lost_found.item_reported": {
        "module_key": "issues",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "item_id"],
        "recipients": "Issue reviewers assigned for this company only.",
        "idempotency": "lf-{organization_id}-{item_id}",
        "deep_link": "/pin/issues",
    },
    "planner.schedule_published": {
        "module_key": "dashboard",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "week_start"],
        "recipients": "Employees on the published schedule in this company.",
        "idempotency": "planner-published-{organization_id}-{week_start}",
        "deep_link": "/pin",
    },
    "planner.schedule_changed": {
        "module_key": "dashboard",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "week_start", "user_id"],
        "recipients": "The employee whose shift changed, in this company.",
        "idempotency": "planner-changed-{organization_id}-{week_start}-{user_id}-{revision}",
        "deep_link": "/pin",
    },
    "planner.coverage_exception": {
        "module_key": "dashboard",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "day"],
        "recipients": "Managers assigned to planner alerts in this company.",
        "idempotency": "planner-coverage-{organization_id}-{day}",
        "deep_link": "/pin",
    },
    "tasks.assigned": {
        "module_key": "tasks",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "task_id"],
        "recipients": "The assignee in this company.",
        "idempotency": "tasks-assigned-{organization_id}-{task_id}-{user_id}",
        "deep_link": "/pin",
    },
    "tasks.reminder": {
        "module_key": "tasks",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "task_id", "remind_at"],
        "recipients": "The assignee in this company.",
        "idempotency": "tasks-reminder-{organization_id}-{task_id}-{remind_at}",
        "deep_link": "/pin",
    },
    "tasks.overdue": {
        "module_key": "tasks",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "task_id"],
        "recipients": "The assignee and the assigned reviewer in this company.",
        "idempotency": "tasks-overdue-{organization_id}-{task_id}-{due_date}",
        "deep_link": "/pin",
    },
    "tasks.completed": {
        "module_key": "tasks",
        "priority": "low",
        "required": ["organization_id", "recipient_user_ids", "task_id"],
        "recipients": "The reviewer assigned for this company.",
        "idempotency": "tasks-completed-{organization_id}-{task_id}",
        "deep_link": "/pin",
    },
    "tasks.review_requested": {
        "module_key": "tasks",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "task_id"],
        "recipients": "Task reviewers assigned in this company.",
        "idempotency": "tasks-review-{organization_id}-{task_id}",
        "deep_link": "/pin",
    },
    "inventory.stock_count": {
        "module_key": "inventory",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "count_id"],
        "recipients": "Inventory assignees in this company.",
        "idempotency": "inventory-count-{organization_id}-{count_id}",
        "deep_link": "/pin",
    },
    "inventory.low_stock": {
        "module_key": "inventory",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "sku"],
        "recipients": "Inventory managers assigned in this company.",
        "idempotency": "inventory-low-{organization_id}-{sku}-{day}",
        "deep_link": "/pin",
    },
    "inventory.discrepancy": {
        "module_key": "inventory",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "count_id", "sku"],
        "recipients": "Inventory managers assigned in this company.",
        "idempotency": "inventory-discrepancy-{organization_id}-{count_id}-{sku}",
        "deep_link": "/pin",
    },
    "inventory.receipt": {
        "module_key": "inventory",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "receipt_id"],
        "recipients": "The receiving employee and inventory managers in this company.",
        "idempotency": "inventory-receipt-{organization_id}-{receipt_id}",
        "deep_link": "/pin",
    },
    "inventory.invoice_submitted": {
        "module_key": "inventory",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "invoice_id"],
        "recipients": "Invoice reviewers assigned in this company.",
        "idempotency": "inventory-invoice-{organization_id}-{invoice_id}",
        "deep_link": "/pin",
    },
    "inventory.reimbursement": {
        "module_key": "inventory",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "reimbursement_id"],
        "recipients": "Reimbursement reviewers assigned in this company.",
        "idempotency": "inventory-reimbursement-{organization_id}-{reimbursement_id}",
        "deep_link": "/pin",
    },
    "inventory.exception": {
        "module_key": "inventory",
        "priority": "high",
        "required": ["organization_id", "recipient_user_ids", "exception_id"],
        "recipients": "Inventory managers assigned in this company.",
        "idempotency": "inventory-exception-{organization_id}-{exception_id}",
        "deep_link": "/pin",
    },
    "attendance.break": {
        "module_key": "attendance",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids"],
        "recipients": "The employee and the assigned attendance manager in this company.",
        "idempotency": "attendance-break-{organization_id}-{user_id}-{day}",
        "deep_link": "/pin",
    },
    "maintenance.requested": {
        "module_key": "maintenance",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "request_id"],
        "recipients": "Maintenance assignees in this company.",
        "idempotency": "maintenance-{organization_id}-{request_id}",
        "deep_link": "/pin",
    },
    "checkout.attention": {
        "module_key": "checkout",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids"],
        "recipients": "Checkout managers assigned in this company.",
        "idempotency": "checkout-{organization_id}-{day}",
        "deep_link": "/pin",
    },
    "approvals.requested": {
        "module_key": "approvals",
        "priority": "normal",
        "required": ["organization_id", "recipient_user_ids", "approval_id"],
        "recipients": "The assigned approver in this company.",
        "idempotency": "approval-{organization_id}-{approval_id}",
        "deep_link": "/pin",
    },
}

OPERATIONAL_EVENTS = {
    key: value["module_key"] for key, value in EVENT_CONTRACTS.items()
}

# These keys already exist in notification_catalog. This rollout does not rename
# them and does not move them onto a new sender.
LIVE_PRODUCTION_EVENTS = (
    "lost_found.item_reported",
    "finance.drc.mobile_section.submitted",
    "finance.drc.mobile_section.returned",
    "maintenance.checklist.submitted",
    "clock_in_reminder",
    "geofence_outside",
    "document_compliance",
)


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
