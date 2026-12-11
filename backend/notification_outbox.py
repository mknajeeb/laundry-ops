"""Durable notification events.

The business transaction inserts the row. A later claim sends it. A recipient
that the provider already accepted is not sent again when another recipient
fails. Infrastructure clocks are stored as naive UTC and shown in Eastern Time.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

BACKOFF_MINUTES = (1, 5, 15, 60, 360)
CLAIM_STALE_MINUTES = 10
PUSH_MAX_AGE = timedelta(hours=12)
GENERIC_PUSH_TITLE = "Notification"
GENERIC_PUSH_BODY = "Open the app while signed in to read this."
_STOP = threading.Event()
MIGRATION_FILE = "backend/sql/notification_infra_v2.sql"
UTC = ZoneInfo("UTC")
EASTERN = ZoneInfo("America/New_York")


def _lock_conflict(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "deadlock" in text or "lock wait timeout" in text


def dispatch_enabled() -> bool:
    """Provider sends stay off until NOTIFICATION_OUTBOX_DISPATCH is turned on."""
    return (os.getenv("NOTIFICATION_OUTBOX_DISPATCH") or "").strip().lower() in {"1", "true", "yes", "on"}


def request_worker_stop() -> None:
    """Ask the worker to finish the current event and leave the rest pending."""
    _STOP.set()


def worker_stop_requested() -> bool:
    return _STOP.is_set()


def clear_worker_stop() -> None:
    _STOP.clear()


def worker_enabled() -> bool:
    """The standalone worker stays off until NOTIFICATION_OUTBOX_WORKER is turned on."""
    return (os.getenv("NOTIFICATION_OUTBOX_WORKER") or "").strip().lower() in {"1", "true", "yes", "on"}


def _now(now: datetime | None = None) -> datetime:
    if now is not None:
        return now.replace(tzinfo=None) if now.tzinfo is not None else now
    return datetime.now(timezone.utc).replace(tzinfo=None)


def format_utc_as_eastern(value: datetime | None) -> str | None:
    """Display an infrastructure UTC timestamp in America/New_York."""
    if not isinstance(value, datetime):
        return None
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M:%S ET")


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


def _recover_abandoned(cursor, now: datetime) -> None:
    """A crashed worker leaves a claim in dispatching. Put it back on the queue."""
    cutoff = now - timedelta(minutes=CLAIM_STALE_MINUTES)
    cursor.execute(
        """
        UPDATE notification_outbox
        SET status='pending', last_error='abandoned_claim', updated_at=%s
        WHERE status='dispatching' AND updated_at IS NOT NULL AND updated_at < %s
        """,
        (now, cutoff),
    )
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_deliveries"):
        return
    cursor.execute(
        """
        UPDATE notification_deliveries
        SET status='pending', last_error='abandoned_claim', updated_at=%s
        WHERE status='sending' AND updated_at IS NOT NULL AND updated_at < %s
        """,
        (now, cutoff),
    )


def _persist_recipients(cursor, row_id: int, payload: dict) -> None:
    cursor.execute(
        "UPDATE notification_outbox SET payload_json=%s WHERE id=%s",
        (json.dumps(payload, default=str), int(row_id)),
    )


def _resolve_recipients(cursor, row: dict, payload: dict) -> list[int]:
    users = _payload_users(payload)
    if users:
        return users
    if row.get("event_key") != "lost_found.item_reported":
        return []
    from backend.lost_found import NOTIFY_EVENT_KEY, issue_reviewer_user_ids
    from backend.notification_assignments import management_dispatch_recipients
    from backend.notification_catalog import LEGACY_ROUTING

    assigned = management_dispatch_recipients(cursor, int(row["organization_id"]), NOTIFY_EVENT_KEY)
    if assigned is LEGACY_ROUTING:
        return [int(uid) for uid in issue_reviewer_user_ids(cursor, int(row["organization_id"]))]
    return [int(uid) for uid in assigned if int(uid) > 0]


def _company_open_url(organization_id: int, open_path: str) -> str | None:
    from backend.company_origins import (
        VEEWASH_WEB_ORIGIN,
        WASHPRO_WEB_ORIGIN,
        slug_for_organization,
    )

    path = str(open_path or "")
    if not path.startswith("/") or path.startswith("//"):
        return None
    slug = slug_for_organization(int(organization_id))
    if slug == "washpro":
        return WASHPRO_WEB_ORIGIN + path
    if slug == "veewash":
        return VEEWASH_WEB_ORIGIN + path
    return None


def _ensure_event_definition(cursor, organization_id: int, event_key: str) -> None:
    from backend.notification_contracts import OPERATIONAL_EVENTS
    from backend.ta_helpers import table_exists

    if event_key not in OPERATIONAL_EVENTS or not table_exists(cursor, "notification_event_definitions"):
        return
    cursor.execute(
        """
        INSERT IGNORE INTO notification_event_definitions
          (organization_id, event_key, display_name, description, is_active)
        VALUES (%s,%s,%s,%s,1)
        """,
        (
            int(organization_id),
            event_key,
            event_key,
            "Operational notification. Recipients come from the event payload.",
        ),
    )


def recipient_idempotency_key(row: dict, user_id: int) -> str:
    """Stable provider key. A retry after a crash uses this same value."""
    prefix = str(row.get("idempotency_key") or "")[:48]
    return f"{prefix}:{int(user_id)}"[:64]


def _privacy_copy(cursor, organization_id: int, user_id: int, title: str, body: str) -> tuple[str, str]:
    """Shared, unclassified, and held phones get generic lock-screen text.

    The inbox keeps the original text and only the signed-in recipient can read it.
    A phone that is personal and not held keeps the operational text.
    """
    from backend.ta_helpers import table_exists, table_has_column

    if not table_exists(cursor, "push_device_registrations"):
        return title, body
    if not table_has_column(cursor, "push_device_registrations", "device_class"):
        return title, body
    suppressed_sql = (
        "COALESCE(detail_suppressed, 0) AS detail_suppressed"
        if table_has_column(cursor, "push_device_registrations", "detail_suppressed")
        else "0 AS detail_suppressed"
    )
    cursor.execute(
        f"""
        SELECT device_class, status, {suppressed_sql}
        FROM push_device_registrations
        WHERE organization_id=%s AND user_id=%s AND status='active'
        """,
        (int(organization_id), int(user_id)),
    )
    rows = [dict(item) for item in cursor.fetchall() or []]
    if not rows:
        return title, body
    personal_clear = [
        item
        for item in rows
        if str(item.get("device_class") or "") in {"personal_employee", "personal_management"}
        and not int(item.get("detail_suppressed") or 0)
    ]
    exposed = [
        item
        for item in rows
        if str(item.get("device_class") or "") in {"", "shared_operational"}
        or int(item.get("detail_suppressed") or 0)
    ]
    if exposed or not personal_clear:
        return GENERIC_PUSH_TITLE, GENERIC_PUSH_BODY
    return title, body


def _deliver_recipient(cursor, row: dict, user_id: int) -> dict:
    """Send one recipient through the shared notification service."""
    from backend.notification_service import dispatch_notification_event

    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    _ensure_event_definition(cursor, int(row["organization_id"]), str(row.get("event_key") or ""))
    open_path = str(payload.get("open_path") or "")
    title, body = _privacy_copy(
        cursor,
        int(row["organization_id"]),
        int(user_id),
        str(row.get("title") or ""),
        str(row.get("body") or ""),
    )
    result = dispatch_notification_event(
        cursor,
        organization_id=int(row["organization_id"]),
        event_key=str(row.get("event_key") or ""),
        title=title,
        body=body,
        data={"type": row.get("event_key"), "open_path": open_path, "outbox_id": row.get("id")},
        channels=["push"],
        url=_company_open_url(int(row["organization_id"]), open_path),
        idempotency_prefix=str(row.get("idempotency_key") or "")[:48],
        recipient_user_ids=[int(user_id)],
    )
    return result or {}


def _mark_delivery(
    cursor,
    delivery_id: int,
    *,
    status: str,
    error: str | None,
    when: datetime,
    provider_id: str | None = None,
    accepted: bool = False,
) -> None:
    cursor.execute(
        """
        UPDATE notification_deliveries
        SET status=%s, last_error=%s, next_attempt_at=%s, updated_at=%s,
            provider_notification_id=COALESCE(%s, provider_notification_id),
            accepted_at=CASE WHEN %s=1 THEN %s ELSE accepted_at END
        WHERE id=%s
        """,
        (
            status,
            (error or "")[:500] or None,
            when,
            when,
            provider_id,
            1 if accepted else 0,
            when,
            int(delivery_id),
        ),
    )


def _delivery_outcome(result: dict) -> tuple[str, str | None, str | None]:
    if result.get("error") == "unknown_or_inactive_event":
        return "retry", "unknown_or_inactive_event", None
    errors = [str(item) for item in (result.get("errors") or [])]
    sent = int((result.get("sent") or {}).get("push") or 0)
    provider_ids = [str(item) for item in (result.get("provider_notification_ids") or []) if item]
    if sent and not errors:
        return "accepted", None, provider_ids[0] if provider_ids else None
    if errors and all(("no_subscribed" in item) or ("no_registered" in item) for item in errors):
        return "no_subscription", errors[0], None
    if not sent and not errors:
        return "no_subscription", "no_subscribed_devices", None
    return "retry", errors[0] if errors else "notify_failed", None


def _rollup_outbox(cursor, row_id: int, now: datetime) -> None:
    cursor.execute(
        """
        SELECT status, next_attempt_at, last_error
        FROM notification_deliveries
        WHERE outbox_id=%s
        """,
        (int(row_id),),
    )
    rows = [dict(item) for item in cursor.fetchall() or []]
    if not rows:
        _finish(cursor, row_id, status="failed", error="no_recipients", when=now)
        return
    pending = [item for item in rows if item.get("status") in {"pending", "sending"}]
    if pending:
        upcoming = [item.get("next_attempt_at") for item in pending if item.get("next_attempt_at")]
        error = next((item.get("last_error") for item in pending if item.get("last_error")), None)
        _finish(cursor, row_id, status="pending", error=error, when=min(upcoming) if upcoming else now)
        return
    dead = [item for item in rows if item.get("status") == "dead"]
    accepted = [item for item in rows if item.get("status") == "accepted"]
    if dead and accepted:
        _finish(cursor, row_id, status="partial", error="recipient_failed", when=now)
    elif dead and not accepted:
        _finish(cursor, row_id, status="dead", error="recipient_failed", when=now)
    else:
        _finish(cursor, row_id, status="accepted", error=None, when=now)


def _claim_delivery(cursor, delivery: dict, row: dict, now: datetime, worker_id: str) -> bool:
    """One worker owns the recipient. A second update matches zero rows."""
    from backend.ta_helpers import table_has_column

    key = str(delivery.get("idempotency_key") or "") or recipient_idempotency_key(row, int(delivery["user_id"]))
    assignments = ["status='sending'", "attempt_count=attempt_count+1", "updated_at=%s"]
    params: list = [now]
    if table_has_column(cursor, "notification_deliveries", "claim_owner"):
        assignments.append("claim_owner=%s")
        params.append(str(worker_id)[:64])
    if table_has_column(cursor, "notification_deliveries", "claimed_at"):
        assignments.append("claimed_at=%s")
        params.append(now)
    if table_has_column(cursor, "notification_deliveries", "idempotency_key"):
        assignments.append("idempotency_key=%s")
        params.append(key)
    params.append(int(delivery["id"]))
    cursor.execute(
        f"""
        UPDATE notification_deliveries
        SET {", ".join(assignments)}
        WHERE id=%s AND status='pending'
        """,
        tuple(params),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) == 1


def _process_recipient_events(cursor, rows: list[dict], now: datetime, worker_id: str = "api") -> int:
    from backend.tenant_entitlements import organization_module_enabled

    processed = 0
    for raw in rows:
        if worker_stop_requested():
            break
        row = dict(raw)
        if not organization_module_enabled(cursor, int(row["organization_id"]), "notifications"):
            cursor.execute(
                """
                UPDATE notification_outbox
                SET next_attempt_at=%s, last_error='module_disabled', updated_at=%s
                WHERE id=%s AND status='pending'
                """,
                (now + timedelta(minutes=15), now, int(row["id"])),
            )
            continue
        if not _claim(cursor, int(row["id"]), now):
            continue
        row["attempt_count"] = int(row.get("attempt_count") or 0) + 1
        row["payload"] = _load_payload(row.get("payload_json"))
        try:
            recipients = _resolve_recipients(cursor, row, row["payload"])
            row["payload"]["recipient_user_ids"] = recipients
            _persist_recipients(cursor, int(row["id"]), row["payload"])
            created = row.get("created_at") if isinstance(row.get("created_at"), datetime) else now
            too_old = now - created > PUSH_MAX_AGE
            for uid in recipients:
                cursor.execute(
                    """
                    INSERT IGNORE INTO notification_deliveries (
                      organization_id, outbox_id, user_id, status, attempt_count,
                      next_attempt_at, created_at
                    ) VALUES (%s,%s,%s,'pending',0,%s,%s)
                    """,
                    (int(row["organization_id"]), int(row["id"]), int(uid), now, now),
                )
            _write_inbox(cursor, row, recipients, now)
            cursor.execute(
                """
                SELECT id, user_id, status, attempt_count, last_error, next_attempt_at
                FROM notification_deliveries
                WHERE outbox_id=%s AND status='pending' AND next_attempt_at<=%s
                """,
                (int(row["id"]), now),
            )
            for delivery in [dict(item) for item in cursor.fetchall() or []]:
                if too_old and str(delivery.get("last_error") or "") != "manual_retry":
                    _mark_delivery(
                        cursor,
                        int(delivery["id"]),
                        status="expired",
                        error="push_expired_inbox_kept",
                        when=now,
                    )
                    continue
                if not _claim_delivery(cursor, delivery, row, now, worker_id):
                    continue
                attempt = int(delivery.get("attempt_count") or 0) + 1
                try:
                    outcome, error, provider_id = _delivery_outcome(
                        _deliver_recipient(cursor, row, int(delivery["user_id"]))
                    )
                except Exception as exc:
                    outcome, error, provider_id = "retry", str(exc), None
                if outcome == "accepted":
                    _mark_delivery(
                        cursor,
                        int(delivery["id"]),
                        status="accepted",
                        error=None,
                        when=now,
                        provider_id=provider_id,
                        accepted=True,
                    )
                elif outcome == "no_subscription":
                    _mark_delivery(
                        cursor,
                        int(delivery["id"]),
                        status="no_subscription",
                        error=error,
                        when=now,
                    )
                elif attempt > len(BACKOFF_MINUTES):
                    _mark_delivery(cursor, int(delivery["id"]), status="dead", error=error, when=now)
                else:
                    delay = BACKOFF_MINUTES[attempt - 1]
                    _mark_delivery(
                        cursor,
                        int(delivery["id"]),
                        status="pending",
                        error=error,
                        when=now + timedelta(minutes=delay),
                    )
            _rollup_outbox(cursor, int(row["id"]), now)
        except Exception as exc:
            attempt = int(row["attempt_count"])
            if attempt > len(BACKOFF_MINUTES):
                _finish(cursor, int(row["id"]), status="dead", error=str(exc), when=now)
            else:
                delay = BACKOFF_MINUTES[attempt - 1]
                _finish(
                    cursor,
                    int(row["id"]),
                    status="pending",
                    error=str(exc),
                    when=now + timedelta(minutes=delay),
                )
        processed += 1
    return processed


def process_due_events(cursor, *, limit: int = 20, now: datetime | None = None, worker_id: str = "api") -> dict:
    """Claim and send due rows. The caller commits."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_outbox"):
        return {"ready": False, "processed": 0}
    if not dispatch_enabled():
        return {"ready": True, "processed": 0, "dispatch": "disabled"}
    try:
        return _process_due_events(cursor, limit=limit, now=now, worker_id=worker_id)
    except Exception as exc:
        if _lock_conflict(exc):
            return {"ready": True, "processed": 0, "lock_conflict": True}
        raise


def _process_due_events(cursor, *, limit: int, now: datetime | None, worker_id: str) -> dict:
    from backend.ta_helpers import table_exists

    stamp = _now(now)
    _recover_abandoned(cursor, stamp)
    cursor.execute(
        """
        SELECT id, organization_id, module_key, event_key, idempotency_key, title, body,
               payload_json, status, attempt_count, created_at
        FROM notification_outbox
        WHERE status='pending' AND next_attempt_at<=%s
        ORDER BY id
        LIMIT %s
        """,
        (stamp, int(limit)),
    )
    rows = [dict(item) for item in cursor.fetchall() or []]
    if table_exists(cursor, "notification_deliveries"):
        processed = _process_recipient_events(cursor, rows, stamp, worker_id)
        return {"ready": True, "processed": processed}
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
        item["created_at_et"] = format_utc_as_eastern(item.get("created_at"))
        item["next_attempt_at_et"] = format_utc_as_eastern(item.get("next_attempt_at"))
        item["provider_acceptance"] = "not_accepted"
        item["provider_notification_id"] = None
        item["device_delivery"] = "unconfirmed"
        events.append(item)
    providers: dict[int, str] = {}
    if table_exists(cursor, "notification_deliveries") and events:
        cursor.execute(
            """
            SELECT outbox_id, provider_notification_id
            FROM notification_deliveries
            WHERE organization_id=%s AND provider_notification_id IS NOT NULL
            ORDER BY id
            """,
            (int(organization_id),),
        )
        for row in cursor.fetchall() or []:
            item = dict(row)
            if item.get("provider_notification_id") and item.get("outbox_id") is not None:
                providers[int(item["outbox_id"])] = str(item["provider_notification_id"])
    for item in events:
        provider_id = providers.get(int(item["id"]))
        if provider_id:
            item["provider_notification_id"] = provider_id
            item["provider_acceptance"] = "accepted"
    return {
        "ready": True,
        "dispatch": "enabled" if dispatch_enabled() else "disabled",
        "health": _queue_health(cursor, organization_id),
        "events": events,
    }


def _queue_health(cursor, organization_id: int) -> dict:
    cursor.execute(
        """
        SELECT status, COUNT(*) AS total
        FROM notification_outbox
        WHERE organization_id=%s
        GROUP BY status
        """,
        (int(organization_id),),
    )
    health = {}
    for row in cursor.fetchall() or []:
        item = dict(row)
        if "total" not in item or item.get("status") is None:
            continue
        health[str(item["status"])] = int(item["total"])
    oldest = _oldest_pending_age(cursor, organization_id)
    if oldest is not None:
        health["oldest_pending_age_seconds"] = oldest
    health["dead"] = int(health.get("dead") or 0)
    return health


def _oldest_pending_age(cursor, organization_id: int) -> int | None:
    cursor.execute(
        """
        SELECT MIN(created_at) AS oldest
        FROM notification_outbox
        WHERE organization_id=%s AND status='pending'
        """,
        (int(organization_id),),
    )
    row = cursor.fetchone() or {}
    if not isinstance(row, dict):
        return None
    oldest = row.get("oldest")
    if not isinstance(oldest, datetime):
        return None
    return max(0, int((_now() - oldest).total_seconds()))


def record_worker_heartbeat(
    cursor,
    *,
    worker_id: str,
    status: str,
    now: datetime | None = None,
    error: str | None = None,
) -> bool:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_worker_heartbeats"):
        return False
    stamp = _now(now)
    import socket

    cursor.execute(
        """
        INSERT INTO notification_worker_heartbeats (
          worker_id, hostname, pid, status, started_at, last_heartbeat_at, last_error
        ) VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          hostname=VALUES(hostname),
          pid=VALUES(pid),
          status=VALUES(status),
          last_heartbeat_at=VALUES(last_heartbeat_at),
          last_error=VALUES(last_error)
        """,
        (
            str(worker_id)[:64],
            socket.gethostname()[:128],
            os.getpid(),
            str(status)[:16],
            stamp,
            stamp,
            (error or "")[:500] or None,
        ),
    )
    return True


def requeue_failed_recipients(cursor, organization_id: int, outbox_id: int, now: datetime | None = None) -> dict:
    """Put dead or expired recipients back on the queue. Accepted recipients stay accepted."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_deliveries"):
        return {"ok": False, "error": "not_installed", "requeued": 0}
    stamp = _now(now)
    cursor.execute(
        """
        UPDATE notification_deliveries
        SET status='pending', next_attempt_at=%s, last_error='manual_retry', updated_at=%s
        WHERE organization_id=%s AND outbox_id=%s AND status IN ('dead', 'expired')
        """,
        (stamp, stamp, int(organization_id), int(outbox_id)),
    )
    moved = int(getattr(cursor, "rowcount", 0) or 0)
    if moved:
        cursor.execute(
            """
            UPDATE notification_outbox
            SET status='pending', next_attempt_at=%s, updated_at=%s
            WHERE id=%s AND organization_id=%s
            """,
            (stamp, stamp, int(outbox_id), int(organization_id)),
        )
    return {"ok": True, "requeued": moved}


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
