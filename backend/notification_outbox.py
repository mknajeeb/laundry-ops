"""Durable notification events.

The business transaction inserts the row. A later claim sends it. A retry uses
the same idempotency key, so the provider does not get a second alert.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

BACKOFF_MINUTES = (1, 5, 15, 60, 360)
MIGRATION_FILE = "backend/sql/notification_outbox_v1.sql"


def _now(now: datetime | None = None) -> datetime:
    if now is not None:
        return now
    from backend.payroll_identity import eastern_now_naive

    return eastern_now_naive()


def enqueue_event(
    cursor,
    *,
    organization_id: int,
    module_key: str,
    event_key: str,
    idempotency_key: str,
    title: str,
    body: str,
    payload: dict,
    now: datetime | None = None,
) -> bool:
    """Insert one pending event on the caller's transaction. False when the table is absent."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_outbox"):
        return False
    stamp = _now(now)
    cursor.execute(
        """
        INSERT IGNORE INTO notification_outbox (
          organization_id, module_key, event_key, idempotency_key, title, body,
          payload_json, status, attempt_count, next_attempt_at, created_at
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',0,%s,%s)
        """,
        (
            int(organization_id),
            str(module_key)[:64],
            str(event_key)[:64],
            str(idempotency_key)[:128],
            str(title or "")[:255],
            str(body or "")[:2000],
            json.dumps(payload or {}, default=str),
            stamp,
            stamp,
        ),
    )
    return True


def _claim(cursor, row_id: int, now: datetime) -> bool:
    cursor.execute(
        """
        UPDATE notification_outbox
        SET status='dispatching', attempt_count=attempt_count+1, updated_at=%s
        WHERE id=%s AND status='pending' AND next_attempt_at<=%s
        """,
        (now, int(row_id), now),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) == 1


def _write_inbox(cursor, row: dict, user_ids: list[int], now: datetime) -> None:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_inbox"):
        return
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    link = str(payload.get("open_path") or "")[:500] or None
    for uid in user_ids:
        cursor.execute(
            """
            INSERT IGNORE INTO notification_inbox (
              organization_id, user_id, outbox_id, title, body, deep_link, created_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                int(row["organization_id"]),
                int(uid),
                int(row["id"]),
                str(row.get("title") or "")[:255],
                str(row.get("body") or "")[:2000],
                link,
                now,
            ),
        )


def _finish(cursor, row_id: int, *, status: str, error: str | None, when: datetime) -> None:
    cursor.execute(
        """
        UPDATE notification_outbox
        SET status=%s, last_error=%s, next_attempt_at=%s, updated_at=%s
        WHERE id=%s
        """,
        (status, (error or "")[:500] or None, when, when, int(row_id)),
    )


def dispatch_claimed_issue(cursor, row: dict, now: datetime) -> str:
    """Send one claimed issue event. A provider failure is raised so the row can retry."""
    from backend.lost_found import notify_found_item

    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    result = notify_found_item(cursor, int(row["organization_id"]), payload) or {}
    errors = [
        str(item)
        for item in (result.get("errors") or [])
        if "no_subscribed" not in str(item) and "no_registered" not in str(item)
    ]
    recipients = result.get("recipient_user_ids") or _payload_users(payload)
    row["payload"] = {**payload, "open_path": payload.get("open_path") or ""}
    _write_inbox(cursor, row, list(recipients), now)
    if errors or result.get("ok") is False:
        raise RuntimeError(errors[0] if errors else "notify_failed")
    return "accepted"


def _payload_users(payload: dict) -> list[int]:
    raw = payload.get("recipient_user_ids") or []
    users = []
    for item in raw:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in users:
            users.append(uid)
    return users


def process_due_events(cursor, *, limit: int = 20, now: datetime | None = None) -> dict:
    """Claim and send due rows. The caller commits."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_outbox"):
        return {"ready": False, "processed": 0}
    stamp = _now(now)
    cursor.execute(
        """
        SELECT id, organization_id, module_key, event_key, idempotency_key, title, body,
               payload_json, status, attempt_count
        FROM notification_outbox
        WHERE status='pending' AND next_attempt_at<=%s
        ORDER BY id
        LIMIT %s
        """,
        (stamp, int(limit)),
    )
    rows = cursor.fetchall() or []
    processed = 0
    for raw in rows:
        row = dict(raw)
        if not _claim(cursor, int(row["id"]), stamp):
            continue
        row["attempt_count"] = int(row.get("attempt_count") or 0) + 1
        row["payload"] = _load_payload(row.get("payload_json"))
        try:
            if row.get("event_key") == "lost_found.item_reported":
                status = dispatch_claimed_issue(cursor, row, stamp)
                _finish(cursor, int(row["id"]), status=status, error=None, when=stamp)
            else:
                _finish(cursor, int(row["id"]), status="failed", error="unsupported_event", when=stamp)
        except Exception as exc:
            attempt = int(row["attempt_count"])
            if attempt > len(BACKOFF_MINUTES):
                _finish(cursor, int(row["id"]), status="dead", error=str(exc), when=stamp)
            else:
                delay = BACKOFF_MINUTES[attempt - 1]
                _finish(
                    cursor,
                    int(row["id"]),
                    status="pending",
                    error=str(exc),
                    when=stamp + timedelta(minutes=delay),
                )
        processed += 1
    return {"ready": True, "processed": processed}


def _load_payload(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        loaded = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def list_recent_events(cursor, organization_id: int, limit: int = 50) -> dict:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_outbox"):
        return {"ready": False, "migration": MIGRATION_FILE, "events": []}
    cursor.execute(
        """
        SELECT id, module_key, event_key, idempotency_key, title, status, attempt_count,
               last_error, next_attempt_at, created_at
        FROM notification_outbox
        WHERE organization_id=%s
        ORDER BY id DESC
        LIMIT %s
        """,
        (int(organization_id), int(limit)),
    )
    events = []
    for row in cursor.fetchall() or []:
        item = dict(row)
        item["provider_acceptance"] = "recorded on the delivery log"
        item["device_delivery"] = "unconfirmed"
        events.append(item)
    return {"ready": True, "events": events}


def inbox_for_user(cursor, organization_id: int, user_id: int, limit: int = 30) -> dict:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_inbox"):
        return {"ready": False, "unread": 0, "items": []}
    cursor.execute(
        """
        SELECT id, title, body, deep_link, read_at, opened_at, created_at
        FROM notification_inbox
        WHERE organization_id=%s AND user_id=%s
        ORDER BY id DESC
        LIMIT %s
        """,
        (int(organization_id), int(user_id), int(limit)),
    )
    items = [dict(row) for row in cursor.fetchall() or []]
    unread = sum(1 for item in items if not item.get("read_at"))
    return {"ready": True, "unread": unread, "items": items}


def mark_inbox_read(cursor, organization_id: int, user_id: int, inbox_id: int, now: datetime | None = None) -> bool:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_inbox"):
        return False
    stamp = _now(now)
    cursor.execute(
        """
        UPDATE notification_inbox
        SET read_at=COALESCE(read_at, %s), opened_at=COALESCE(opened_at, %s)
        WHERE id=%s AND organization_id=%s AND user_id=%s
        """,
        (stamp, stamp, int(inbox_id), int(organization_id), int(user_id)),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) == 1


def issue_idempotency_key(organization_id: int, item_id: Any) -> str:
    return f"lf-{int(organization_id)}-{item_id}"
