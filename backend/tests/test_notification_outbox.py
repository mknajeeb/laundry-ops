"""Outbox durability, inbox authentication, and the disabled broadcast."""

from datetime import datetime

from backend.employee_pin_hub import issue_hub_session_token
from backend.notification_center import DISPATCH_ENABLED, dispatch_broadcast
from backend.notification_outbox import (
    BACKOFF_MINUTES,
    enqueue_event,
    issue_idempotency_key,
    process_due_events,
)


NOW = datetime(2026, 12, 10, 15, 0, 0)


class MemoryCursor:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.writes = []
        self.rowcount = 0
        self.sql = ""
        self.params = None

    def execute(self, sql, params=None):
        self.sql = " ".join(str(sql).split())
        self.params = params
        self.writes.append((self.sql, params))
        self.rowcount = 1 if self.sql.upper().startswith("UPDATE") else 0

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return None

    def close(self):
        return None


def test_broadcast_stays_disabled():
    assert DISPATCH_ENABLED is False
    refused = dispatch_broadcast({"organization_id": 1, "title": "Everyone"})
    assert refused["ok"] is False
    assert refused["error"] == "dispatch_disabled"
    assert refused["sent"] == 0


def test_outbox_without_tables_does_not_dispatch(monkeypatch):
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_args, **_kwargs: False)
    assert process_due_events(object()) == {"ready": False, "processed": 0}
    assert issue_idempotency_key(1, 81) == "lf-1-81"


def test_enqueue_uses_one_idempotency_key(monkeypatch):
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_args, **_kwargs: True)
    cursor = MemoryCursor()
    assert enqueue_event(
        cursor,
        organization_id=3,
        module_key="issues",
        event_key="lost_found.item_reported",
        idempotency_key="lf-3-79",
        title="Issue reported",
        body="Bag 79",
        payload={"id": 79},
        now=NOW,
    )
    sql, params = next(item for item in cursor.writes if "INSERT IGNORE" in item[0])
    assert "INSERT IGNORE" in sql
    assert params[0] == 3
    assert params[3] == "lf-3-79"


def test_provider_failure_retries_then_stops(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    monkeypatch.setattr(
        "backend.ta_helpers.table_exists",
        lambda _cursor, name: name == "notification_outbox",
    )

    def fail(_cursor, _row, _now):
        raise RuntimeError("provider down")

    monkeypatch.setattr("backend.notification_outbox.dispatch_claimed_issue", fail)
    cursor = MemoryCursor([
        {
            "id": 4,
            "organization_id": 1,
            "module_key": "issues",
            "event_key": "lost_found.item_reported",
            "idempotency_key": "lf-1-79",
            "title": "Issue",
            "body": "Bag",
            "payload_json": "{}",
            "status": "pending",
            "attempt_count": 0,
        }
    ])
    result = process_due_events(cursor, now=NOW)
    assert result == {"ready": True, "processed": 1}
    retry = [params for sql, params in cursor.writes if "SET status=%s" in sql][-1]
    assert retry[0] == "pending"
    assert "provider down" in retry[1]
    assert retry[2] == NOW.replace(minute=NOW.minute + BACKOFF_MINUTES[0])

    cursor.rows[0]["attempt_count"] = len(BACKOFF_MINUTES)
    cursor.writes.clear()
    process_due_events(cursor, now=NOW)
    dead = [params for sql, params in cursor.writes if "SET status=%s" in sql][-1]
    assert dead[0] == "dead"


def test_rollback_file_does_not_drop_notification_history():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / "backend" / "sql" / "notification_infra_v2_rollback.sql").read_text().lower()
    assert "drop table" not in text
    assert "notification_outbox_dispatch=0" in text


def test_company_notification_links_do_not_cross_origins():
    from backend.notification_outbox import _company_open_url

    assert _company_open_url(1, "/pin").startswith("https://brave-ground-0020c3210.8.azurestaticapps.net/pin")
    assert _company_open_url(3, "/pin").startswith("https://zealous-bay-0fb502610.4.azurestaticapps.net/pin")
    assert _company_open_url(9, "/pin") is None


def test_a_stored_event_is_not_also_sent_immediately(monkeypatch):
    from backend.app import app
    from backend.lost_found import schedule_found_item_notification

    calls = []
    monkeypatch.setattr(
        "backend.notification_outbox.process_due_events",
        lambda *_args, **_kwargs: calls.append("outbox"),
    )
    monkeypatch.setattr(
        "backend.lost_found.notify_found_item",
        lambda *_args, **_kwargs: calls.append("immediate"),
    )

    class ImmediateThread:
        def __init__(self, target=None, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    class Conn:
        def cursor(self, dictionary=True):
            return object()

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr("backend.lost_found.threading.Thread", ImmediateThread)
    monkeypatch.setattr("backend.db.get_db", lambda: Conn())
    with app.app_context():
        schedule_found_item_notification(1, {"id": 4, "outbox_enqueued": True})
        schedule_found_item_notification(1, {"id": 5, "outbox_enqueued": False})
    assert calls == ["outbox", "immediate"]


def test_dispatch_and_worker_stay_off_until_configured(monkeypatch):
    from backend.notification_outbox import dispatch_enabled, worker_enabled
    from backend.scripts.notification_outbox_worker import main

    monkeypatch.delenv("NOTIFICATION_OUTBOX_DISPATCH", raising=False)
    monkeypatch.delenv("NOTIFICATION_OUTBOX_WORKER", raising=False)
    monkeypatch.delenv("NOTIFICATION_WORKER_HTTP", raising=False)
    assert dispatch_enabled() is False
    assert worker_enabled() is False
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_args, **_kwargs: True)
    cursor = MemoryCursor([{"id": 1, "status": "pending"}])
    assert process_due_events(cursor, now=NOW)["dispatch"] == "disabled"
    assert cursor.writes == []
    main()


def test_authenticated_inbox_and_management_diagnostics(monkeypatch):
    from backend.app import app

    class Cursor(MemoryCursor):
        def __init__(self, role="ADMIN"):
            super().__init__()
            self.role = role
            self.enabled_notifications = {1, 3}

        def fetchone(self):
            if "auth_sessions" in self.sql:
                return {
                    "session_id": 1,
                    "user_id": 9,
                    "token": "admin-token",
                    "expires_at": None,
                    "revoked": 0,
                    "username": "admin",
                    "display_name": "Admin",
                    "active": 1,
                    "organization_id": 1,
                    "organization_slug": "washpro",
                    "organization_name": "Washpro",
                    "organization_logo_url": None,
                }
            return None

        def fetchall(self):
            if "FROM tenant_entitlements" in self.sql:
                org = self.writes[-1][1][0]
                return [{"module_key": "notifications", "enabled": 1}] if org in self.enabled_notifications else []
            if "user_roles" in self.sql:
                return [{"code": self.role}]
            if "notification_inbox" in self.sql:
                return [{
                    "id": 8,
                    "title": "Issue reported",
                    "body": "Bag 79",
                    "deep_link": "/pin/issues",
                    "read_at": None,
                    "opened_at": None,
                    "created_at": NOW,
                }]
            if "notification_outbox" in self.sql:
                return [{
                    "id": 4,
                    "module_key": "issues",
                    "event_key": "lost_found.item_reported",
                    "idempotency_key": "lf-1-79",
                    "title": "Issue reported",
                    "status": "pending",
                    "attempt_count": 1,
                    "last_error": None,
                    "next_attempt_at": NOW,
                    "created_at": NOW,
                }]
            return []

    cursor = Cursor()

    class Conn:
        def cursor(self, dictionary=True):
            return cursor

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr("backend.app.get_db", lambda: Conn())
    monkeypatch.setattr("backend.app.table_exists", lambda _cursor, name: name == "organizations")
    monkeypatch.setattr(
        "backend.app.table_has_column",
        lambda _cursor, table, col: table == "users" and col == "organization_id",
    )
    monkeypatch.setattr(
        "backend.ta_helpers.table_exists",
        lambda _cursor, name: name in {"notification_inbox", "notification_outbox", "tenant_entitlements"},
    )

    app.config["SECRET_KEY"] = app.config.get("SECRET_KEY") or "notification-infra-test"
    client = app.test_client()
    with app.app_context():
        token = issue_hub_session_token(organization_id=3, employee_id=28)
    hidden = client.get("/api/public/attendance/notification-inbox")
    assert hidden.status_code == 401

    expired = client.get("/api/public/attendance/notification-inbox?hub_token=not-a-session")
    assert expired.status_code == 401

    cursor.enabled_notifications.remove(3)
    disabled = client.get(f"/api/public/attendance/notification-inbox?hub_token={token}")
    assert disabled.status_code == 403
    cursor.enabled_notifications.add(3)
    inbox = client.get(f"/api/public/attendance/notification-inbox?hub_token={token}")
    assert inbox.status_code == 200
    body = inbox.get_json()
    assert body["ok"] is True
    assert body["unread"] == 1
    assert body["items"][0]["title"] == "Issue reported"
    select = [params for sql, params in cursor.writes if "FROM notification_inbox" in sql][-1]
    assert select[0] == 3 and select[1] == 28

    marked = client.post(
        "/api/public/attendance/notification-inbox",
        json={"hub_token": token, "id": 8},
    )
    assert marked.status_code == 200
    update = [params for sql, params in cursor.writes if "UPDATE notification_inbox" in sql][-1]
    assert update[2:] == (8, 3, 28)

    anonymous = client.get("/auth/notifications/management/outbox")
    assert anonymous.status_code == 401

    cursor.role = "EMPLOYEE"
    forbidden = client.get(
        "/auth/notifications/management/outbox",
        headers={"Authorization": "Bearer admin-token"},
    )
    assert forbidden.status_code == 403

    cursor.role = "ADMIN"
    diagnostics = client.get(
        "/auth/notifications/management/outbox",
        headers={"Authorization": "Bearer admin-token"},
    )
    assert diagnostics.status_code == 200
    events = diagnostics.get_json()["events"]
    assert events[0]["idempotency_key"] == "lf-1-79"
    assert events[0]["device_delivery"] == "unconfirmed"
    scoped = [params for sql, params in cursor.writes if "FROM notification_outbox" in sql][-1]
    assert scoped[0] == 1

    blast = client.post(
        "/auth/notifications/center/broadcast",
        json={"title": "Everyone", "body": "Now"},
        headers={"Authorization": "Bearer admin-token"},
    )
    assert blast.status_code == 403
    assert blast.get_json()["error"] == "dispatch_disabled"
