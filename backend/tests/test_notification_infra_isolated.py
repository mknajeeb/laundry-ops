"""Notification durability against local MySQL on 127.0.0.1:3307.

This does not connect to Azure and does not read production credentials.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

import mysql.connector
import pytest

from backend.notification_contracts import enqueue_operational_event
from backend.notification_outbox import (
    enqueue_event,
    inbox_for_user,
    list_recent_events,
    process_due_events,
    requeue_failed_recipients,
)
from backend.notification_schema import apply_notification_schema
from backend.push_devices import CursorDeviceStore, register_device, suspend_shared_devices

HOST = "127.0.0.1"
PORT = 3307
DATABASE = "notification_infra_v2_test"
NOW = datetime(2026, 12, 10, 15, 0, 0)
MANAGER_SUB = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
SHARED_SUB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
SECOND_SUB = "cccccccc-cccc-4ccc-8ccc-ccccccccccc3"
WASHPRO_SUB = "dddddddd-dddd-4ddd-8ddd-ddddddddddd4"
VEEWASH_SUB = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee5"
INSTALL = "ffffffff-ffff-4fff-8fff-ffffffffffff"

TABLES = (
    "notification_deliveries",
    "notification_inbox",
    "notification_outbox",
    "notification_worker_heartbeats",
    "notification_test_business",
    "push_device_registration_events",
    "push_device_registrations",
    "user_notification_preferences",
    "notification_event_definitions",
    "tenant_entitlements",
)


def _admin():
    if HOST != "127.0.0.1" or PORT != 3307:
        raise RuntimeError("isolated notification test refused a non-local database")
    return mysql.connector.connect(host=HOST, port=PORT, user="root", connection_timeout=5)


def _connect():
    if HOST != "127.0.0.1" or PORT != 3307:
        raise RuntimeError("isolated notification test refused a non-local database")
    return mysql.connector.connect(
        host=HOST,
        port=PORT,
        user="root",
        database=DATABASE,
        autocommit=False,
        connection_timeout=5,
    )


def _available():
    try:
        conn = _admin()
    except Exception:
        return False
    conn.close()
    return True


pytestmark = pytest.mark.skipif(not _available(), reason="isolated MySQL on 127.0.0.1:3307 is not running")


def _prepare() -> None:
    admin = _admin()
    cursor = admin.cursor()
    cursor.execute(f"CREATE DATABASE IF NOT EXISTS {DATABASE}")
    admin.commit()
    cursor.close()
    admin.close()
    conn = _connect()
    cursor = conn.cursor()
    for name in TABLES:
        cursor.execute(f"DROP TABLE IF EXISTS {name}")
    cursor.execute(
        """
        CREATE TABLE push_device_registrations (
          id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          user_id INT NOT NULL,
          external_id VARCHAR(64) NOT NULL,
          subscription_id VARCHAR(64) NOT NULL,
          installation_id VARCHAR(64) NULL,
          platform VARCHAR(32) NULL,
          permission_state VARCHAR(32) NULL,
          opted_in TINYINT NOT NULL DEFAULT 0,
          provider_sync VARCHAR(32) NULL,
          status VARCHAR(32) NOT NULL,
          relink_blocked TINYINT NOT NULL DEFAULT 0,
          registered_at DATETIME NULL,
          last_verified_at DATETIME NULL,
          revoked_at DATETIME NULL,
          revocation_reason VARCHAR(64) NULL,
          updated_at DATETIME NULL,
          UNIQUE KEY uq_push_subscription (subscription_id)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE push_device_registration_events (
          id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          user_id INT NULL,
          subscription_id VARCHAR(64) NOT NULL,
          action VARCHAR(32) NOT NULL,
          reason VARCHAR(64) NULL,
          actor_user_id INT NULL,
          created_at DATETIME NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE user_notification_preferences (
          user_id INT NOT NULL PRIMARY KEY,
          email_out TINYINT NOT NULL DEFAULT 1,
          push_out TINYINT NOT NULL DEFAULT 1,
          whatsapp_out TINYINT NOT NULL DEFAULT 0
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE notification_event_definitions (
          id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          event_key VARCHAR(64) NOT NULL,
          display_name VARCHAR(128) NOT NULL,
          description VARCHAR(500) NULL,
          is_active TINYINT NOT NULL DEFAULT 1,
          UNIQUE KEY uq_notification_event (organization_id, event_key)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE tenant_entitlements (
          organization_id INT NOT NULL,
          module_key VARCHAR(64) NOT NULL,
          enabled TINYINT NOT NULL,
          PRIMARY KEY (organization_id, module_key)
        )
        """
    )
    cursor.execute("CREATE TABLE notification_test_business (id INT NOT NULL PRIMARY KEY)")
    cursor.execute(
        "INSERT INTO tenant_entitlements (organization_id, module_key, enabled) VALUES (1,'notifications',1)"
    )
    cursor.execute(
        "INSERT INTO tenant_entitlements (organization_id, module_key, enabled) VALUES (3,'notifications',1)"
    )
    cursor.execute(
        "INSERT INTO tenant_entitlements (organization_id, module_key, enabled) VALUES (9,'dashboard',1)"
    )
    apply_notification_schema(cursor)
    conn.commit()
    cursor.close()
    conn.close()


@pytest.fixture(scope="module", autouse=True)
def _schema():
    _prepare()


@pytest.fixture
def db():
    from backend.notification_outbox import clear_worker_stop

    clear_worker_stop()
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    for name in TABLES:
        if name == "tenant_entitlements":
            continue
        cursor.execute(f"DELETE FROM {name}")
    conn.commit()
    yield conn, cursor
    conn.close()


def _register(cursor, **overrides):
    command = {
        "organization_id": 1,
        "user_id": 50,
        "subscription_id": MANAGER_SUB,
        "installation_id": INSTALL,
        "platform": "ios",
        "permission": "granted",
        "opted_in": True,
        "provider_sync": "confirmed",
        "source": "pin_login",
        "device_class": "personal_management",
        "now": NOW,
        "employee_active": True,
    }
    command.update(overrides)
    return register_device(CursorDeviceStore(cursor), command, employee_name="Employee")


def _enqueue(cursor, *, organization_id=1, key="tasks-1", users=(10, 11), created=None):
    assert enqueue_event(
        cursor,
        organization_id=organization_id,
        module_key="tasks",
        event_key="tasks.assigned",
        idempotency_key=key,
        title="Task assigned",
        body="Fold line",
        payload={"recipient_user_ids": list(users), "open_path": "/pin"},
        now=created or NOW,
    )


def _status_map(cursor, outbox_id):
    cursor.execute(
        """
        SELECT user_id, status, provider_notification_id
        FROM notification_deliveries
        WHERE outbox_id=%s
        ORDER BY user_id
        """,
        (int(outbox_id),),
    )
    return {
        int(row["user_id"]): (row["status"], row["provider_notification_id"])
        for row in cursor.fetchall()
    }


def test_device_class_is_stored_and_a_personal_management_phone_is_held(db):
    conn, cursor = db
    first = _register(cursor)
    assert first["linked"] is True
    assert first["device_class"] == "personal_management"
    held = _register(cursor, user_id=60, source="pin_login")
    conn.commit()
    assert held["status"] == "held"
    assert held["linked"] is False
    cursor.execute(
        "SELECT user_id, device_class, status FROM push_device_registrations WHERE subscription_id=%s",
        (MANAGER_SUB,),
    )
    row = cursor.fetchone()
    assert int(row["user_id"]) == 50
    assert row["device_class"] == "personal_management"
    assert row["status"] == "active"


def test_shared_lock_suspends_only_the_shared_phone(db):
    conn, cursor = db
    _register(cursor, subscription_id=SHARED_SUB, installation_id=None, device_class="shared_operational", user_id=50)
    _register(cursor, device_class="personal_management")
    conn.commit()
    result = suspend_shared_devices(CursorDeviceStore(cursor), 1, 50, None, NOW)
    conn.commit()
    assert result["suspended"] == 1
    cursor.execute(
        "SELECT subscription_id, status FROM push_device_registrations WHERE user_id=50 ORDER BY subscription_id"
    )
    rows = {row["subscription_id"]: row["status"] for row in cursor.fetchall()}
    assert rows[SHARED_SUB] == "suspended"
    assert rows[MANAGER_SUB] == "active"


def test_shared_phone_moves_and_keeps_the_previous_inbox_private(db):
    conn, cursor = db
    _register(
        cursor,
        subscription_id=SHARED_SUB,
        installation_id=None,
        device_class="shared_operational",
        user_id=50,
    )
    moved = _register(
        cursor,
        subscription_id=SHARED_SUB,
        installation_id=None,
        device_class="shared_operational",
        user_id=60,
    )
    conn.commit()
    assert moved["linked"] is True
    cursor.execute(
        "SELECT user_id, device_class FROM push_device_registrations WHERE subscription_id=%s",
        (SHARED_SUB,),
    )
    row = cursor.fetchone()
    assert int(row["user_id"]) == 60
    assert row["device_class"] == "shared_operational"
    cursor.execute(
        """
        INSERT INTO notification_outbox (
          organization_id, module_key, event_key, idempotency_key, title, body,
          payload_json, status, attempt_count, next_attempt_at, created_at
        ) VALUES (1,'tasks','tasks.assigned','private-50','Private','Earlier','{}','accepted',1,%s,%s)
        """,
        (NOW, NOW),
    )
    outbox_id = int(cursor.lastrowid)
    cursor.execute(
        """
        INSERT INTO notification_inbox (
          organization_id, user_id, outbox_id, title, body, deep_link, created_at
        ) VALUES (1,50,%s,'Private','Earlier','/pin',%s)
        """,
        (outbox_id, NOW),
    )
    conn.commit()
    assert inbox_for_user(cursor, 1, 60)["unread"] == 0
    assert inbox_for_user(cursor, 1, 50)["items"][0]["title"] == "Private"


def test_two_companies_and_two_phones_stay_separate(db):
    conn, cursor = db
    _register(cursor, organization_id=1, user_id=50, subscription_id=WASHPRO_SUB, device_class="personal_employee")
    _register(
        cursor,
        organization_id=3,
        user_id=50,
        subscription_id=VEEWASH_SUB,
        installation_id=None,
        device_class="personal_employee",
    )
    _register(
        cursor,
        organization_id=1,
        user_id=50,
        subscription_id=SECOND_SUB,
        installation_id=None,
        device_class="personal_employee",
    )
    conn.commit()
    cursor.execute(
        """
        SELECT organization_id, subscription_id, status
        FROM push_device_registrations
        WHERE user_id=50
        ORDER BY subscription_id
        """
    )
    rows = cursor.fetchall()
    assert len(rows) == 3
    assert {row["subscription_id"] for row in rows} == {WASHPRO_SUB, VEEWASH_SUB, SECOND_SUB}
    assert all(row["status"] == "active" for row in rows)


def test_a_business_rollback_removes_the_notification_event(db):
    conn, cursor = db
    cursor.execute("INSERT INTO notification_test_business (id) VALUES (7)")
    _enqueue(cursor, key="rollback-1")
    conn.rollback()
    cursor.execute("SELECT COUNT(*) AS total FROM notification_test_business")
    assert int(cursor.fetchone()["total"]) == 0
    cursor.execute("SELECT COUNT(*) AS total FROM notification_outbox WHERE idempotency_key='rollback-1'")
    assert int(cursor.fetchone()["total"]) == 0


def test_dispatch_switch_keeps_a_stored_event_unsent(db, monkeypatch):
    conn, cursor = db
    monkeypatch.delenv("NOTIFICATION_OUTBOX_DISPATCH", raising=False)
    _enqueue(cursor, key="held-1")
    conn.commit()
    result = process_due_events(cursor, now=NOW)
    assert result["dispatch"] == "disabled"
    cursor.execute("SELECT status FROM notification_outbox WHERE idempotency_key='held-1'")
    assert cursor.fetchone()["status"] == "pending"


def test_one_worker_claim_and_a_failed_recipient_is_not_resent_to_the_success(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    calls = []
    lock = threading.Lock()

    def deliver(_cursor, _row, user_id):
        with lock:
            calls.append(int(user_id))
        if int(user_id) == 11:
            return {"sent": {"push": 0}, "errors": ["push:11:timeout"], "provider_notification_ids": []}
        return {"sent": {"push": 1}, "errors": [], "provider_notification_ids": ["os-10"]}

    monkeypatch.setattr("backend.notification_outbox._deliver_recipient", deliver)
    _enqueue(cursor, key="split-1")
    conn.commit()
    barrier = threading.Barrier(2)
    errors = []

    def worker():
        local = _connect()
        local_cursor = local.cursor(dictionary=True)
        try:
            barrier.wait(timeout=5)
            result = process_due_events(local_cursor, now=NOW)
            if result.get("lock_conflict"):
                local.rollback()
            else:
                local.commit()
        except Exception as exc:
            errors.append(exc)
            local.rollback()
        finally:
            local.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert calls.count(10) == 1
    assert calls.count(11) == 1
    cursor.execute("SELECT id FROM notification_outbox WHERE idempotency_key='split-1'")
    outbox_id = int(cursor.fetchone()["id"])
    assert _status_map(cursor, outbox_id)[10] == ("accepted", "os-10")
    assert _status_map(cursor, outbox_id)[11][0] == "pending"
    process_due_events(cursor, now=NOW + timedelta(minutes=1))
    conn.commit()
    assert calls.count(10) == 1
    assert calls.count(11) == 2


def test_abandoned_claim_is_recovered_and_old_pushes_stay_in_the_inbox(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    calls = []
    monkeypatch.setattr(
        "backend.notification_outbox._deliver_recipient",
        lambda _cursor, _row, user_id: calls.append(int(user_id))
        or {"sent": {"push": 1}, "errors": [], "provider_notification_ids": ["os-recovered"]},
    )
    _enqueue(cursor, key="crash-1", users=(10,))
    cursor.execute(
        """
        UPDATE notification_outbox
        SET status='dispatching', updated_at=%s
        WHERE idempotency_key='crash-1'
        """,
        (NOW - timedelta(minutes=30),),
    )
    conn.commit()
    process_due_events(cursor, now=NOW)
    conn.commit()
    assert calls == [10]
    cursor.execute("SELECT status FROM notification_outbox WHERE idempotency_key='crash-1'")
    assert cursor.fetchone()["status"] == "accepted"

    calls.clear()
    _enqueue(cursor, key="stale-1", users=(12,), created=NOW - timedelta(hours=13))
    cursor.execute(
        "UPDATE notification_outbox SET created_at=%s WHERE idempotency_key='stale-1'",
        (NOW - timedelta(hours=13),),
    )
    process_due_events(cursor, now=NOW)
    conn.commit()
    assert calls == []
    inbox = inbox_for_user(cursor, 1, 12)
    assert inbox["unread"] == 1
    cursor.execute(
        """
        SELECT d.status
        FROM notification_deliveries d
        JOIN notification_outbox o ON o.id = d.outbox_id
        WHERE o.idempotency_key='stale-1'
        """
    )
    assert cursor.fetchone()["status"] == "expired"


def test_manual_retry_leaves_an_accepted_recipient_alone(db):
    conn, cursor = db
    _enqueue(cursor, key="retry-1")
    conn.commit()
    cursor.execute("SELECT id FROM notification_outbox WHERE idempotency_key='retry-1'")
    outbox_id = int(cursor.fetchone()["id"])
    for user_id, status, provider in ((10, "accepted", "os-10"), (11, "dead", None)):
        cursor.execute(
            """
            INSERT INTO notification_deliveries (
              organization_id, outbox_id, user_id, status, attempt_count,
              provider_notification_id, next_attempt_at, accepted_at, created_at
            ) VALUES (1,%s,%s,%s,1,%s,%s,%s,%s)
            """,
            (outbox_id, user_id, status, provider, NOW, NOW if status == "accepted" else None, NOW),
        )
    result = requeue_failed_recipients(cursor, 1, outbox_id, now=NOW)
    conn.commit()
    assert result["requeued"] == 1
    assert _status_map(cursor, outbox_id)[10] == ("accepted", "os-10")
    assert _status_map(cursor, outbox_id)[11] == ("pending", None)


def test_company_and_recipient_inbox_isolation(db):
    conn, cursor = db
    _enqueue(cursor, organization_id=1, key="washpro-event", users=(10,))
    _enqueue(cursor, organization_id=3, key="veewash-event", users=(10,))
    conn.commit()
    cursor.execute("SELECT id, organization_id FROM notification_outbox")
    ids = {int(row["organization_id"]): int(row["id"]) for row in cursor.fetchall()}
    for org, outbox_id in ids.items():
        cursor.execute(
            """
            INSERT INTO notification_inbox (
              organization_id, user_id, outbox_id, title, body, deep_link, created_at
            ) VALUES (%s,10,%s,'Task','Fold','/pin',%s)
            """,
            (org, outbox_id, NOW),
        )
    conn.commit()
    washpro = list_recent_events(cursor, 1)
    assert {item["idempotency_key"] for item in washpro["events"]} == {"washpro-event"}
    assert washpro["events"][0]["created_at_et"].endswith("ET")
    assert inbox_for_user(cursor, 1, 10)["unread"] == 1
    assert inbox_for_user(cursor, 1, 99)["unread"] == 0
    assert inbox_for_user(cursor, 3, 10)["items"][0]["title"] == "Task"
    assert all(item["idempotency_key"] != "washpro-event" for item in list_recent_events(cursor, 3)["events"])


def test_future_event_contract_respects_each_company_entitlement(db):
    conn, cursor = db
    assert enqueue_operational_event(
        cursor,
        organization_id=1,
        event_key="inventory.low_stock",
        idempotency_key="stock-1",
        title="Low stock",
        body="Tide",
        recipient_user_ids=[10],
        open_path="/pin",
        now=NOW,
    )
    assert enqueue_operational_event(
        cursor,
        organization_id=9,
        event_key="inventory.low_stock",
        idempotency_key="stock-9",
        title="Low stock",
        body="Tide",
        recipient_user_ids=[10],
        now=NOW,
    ) is False
    assert enqueue_operational_event(
        cursor,
        organization_id=1,
        event_key="not.a.real.event",
        idempotency_key="nope",
        title="No",
        body="No",
        recipient_user_ids=[10],
        now=NOW,
    ) is False
    conn.commit()
    cursor.execute("SELECT organization_id FROM notification_outbox")
    assert [int(row["organization_id"]) for row in cursor.fetchall()] == [1]


def test_an_employee_without_a_subscription_still_gets_the_inbox(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    monkeypatch.setattr(
        "backend.notification_outbox._deliver_recipient",
        lambda *_args: {
            "sent": {"push": 0},
            "errors": ["push:8:no_registered_device"],
            "provider_notification_ids": [],
        },
    )
    _enqueue(cursor, key="inbox-only", users=(8,))
    process_due_events(cursor, now=NOW)
    conn.commit()
    assert inbox_for_user(cursor, 1, 8)["unread"] == 1
    cursor.execute(
        """
        SELECT d.status
        FROM notification_deliveries d
        JOIN notification_outbox o ON o.id = d.outbox_id
        WHERE o.idempotency_key='inbox-only'
        """
    )
    assert cursor.fetchone()["status"] == "no_subscription"


def test_real_dispatch_records_provider_acceptance_without_calling_onesignal(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    monkeypatch.setenv("ONESIGNAL_APP_ID", "test-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "test-key")

    def fake_send(*_args, **_kwargs):
        return True, None, "provider-77"

    monkeypatch.setattr("backend.onesignal_client.send_push_to_external_user_ids", fake_send)
    _enqueue(cursor, key="provider-1", users=(8,))
    process_due_events(cursor, now=NOW)
    conn.commit()
    cursor.execute(
        """
        SELECT d.status, d.provider_notification_id, i.user_id
        FROM notification_deliveries d
        JOIN notification_inbox i ON i.outbox_id = d.outbox_id AND i.user_id = d.user_id
        JOIN notification_outbox o ON o.id = d.outbox_id
        WHERE o.idempotency_key='provider-1'
        """
    )
    row = cursor.fetchone()
    assert row["status"] == "accepted"
    assert row["provider_notification_id"] == "provider-77"
    assert int(row["user_id"]) == 8
    listed = list_recent_events(cursor, 1)
    assert listed["events"][0]["provider_notification_id"] == "provider-77"
    assert listed["events"][0]["device_delivery"] == "unconfirmed"


def test_stopping_the_worker_leaves_the_remaining_event_pending(db, monkeypatch):
    from backend.notification_outbox import clear_worker_stop, request_worker_stop

    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    sent = {"count": 0}

    def deliver(*_args):
        sent["count"] += 1
        request_worker_stop()
        return {"sent": {"push": 1}, "errors": [], "provider_notification_ids": ["os-stop"]}

    monkeypatch.setattr("backend.notification_outbox._deliver_recipient", deliver)
    _enqueue(cursor, key="stop-1", users=(10,))
    _enqueue(cursor, key="stop-2", users=(10,))
    conn.commit()
    process_due_events(cursor, now=NOW)
    conn.commit()
    cursor.execute(
        "SELECT idempotency_key, status FROM notification_outbox WHERE idempotency_key IN ('stop-1','stop-2')"
    )
    statuses = {row["idempotency_key"]: row["status"] for row in cursor.fetchall()}
    assert statuses["stop-1"] == "accepted"
    assert statuses["stop-2"] == "pending"
    assert sent["count"] == 1
    clear_worker_stop()
    process_due_events(cursor, now=NOW)
    conn.commit()
    cursor.execute("SELECT status FROM notification_outbox WHERE idempotency_key='stop-2'")
    assert cursor.fetchone()["status"] == "accepted"


def test_a_crash_after_acceptance_retries_with_the_same_provider_key(db, monkeypatch):
    from backend.notification_outbox import recipient_idempotency_key

    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    seen = {}

    def deliver(_cursor, row, user_id):
        key = recipient_idempotency_key(row, int(user_id))
        if key in seen:
            return seen[key]
        seen[key] = {"sent": {"push": 1}, "errors": [], "provider_notification_ids": ["os-once"]}
        return seen[key]

    monkeypatch.setattr("backend.notification_outbox._deliver_recipient", deliver)
    _enqueue(cursor, key="crash-key", users=(10,))
    conn.commit()
    process_due_events(cursor, now=NOW)
    conn.rollback()
    process_due_events(cursor, now=NOW)
    conn.commit()
    assert list(seen) == ["crash-key:10"]
    cursor.execute(
        """
        SELECT d.idempotency_key, d.provider_notification_id
        FROM notification_deliveries d
        JOIN notification_outbox o ON o.id = d.outbox_id
        WHERE o.idempotency_key='crash-key'
        """
    )
    row = cursor.fetchone()
    assert row["idempotency_key"] == "crash-key:10"
    assert row["provider_notification_id"] == "os-once"


def test_many_workers_dispatch_each_recipient_once(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    inflight = set()
    alerts = {}
    lock = threading.Lock()

    def deliver(_cursor, row, user_id):
        key = f"{row['idempotency_key']}:{int(user_id)}"
        with lock:
            assert key not in inflight
            inflight.add(key)
        try:
            threading.Event().wait(0.02)
            with lock:
                alerts.setdefault(key, f"os-{len(alerts) + 1}")
                note = alerts[key]
            return {"sent": {"push": 1}, "errors": [], "provider_notification_ids": [note]}
        finally:
            with lock:
                inflight.discard(key)

    monkeypatch.setattr("backend.notification_outbox._deliver_recipient", deliver)
    for index in range(8):
        _enqueue(cursor, key=f"stress-{index}", users=(10, 11))
    conn.commit()
    barrier = threading.Barrier(4)
    errors = []

    def worker():
        local = _connect()
        local_cursor = local.cursor(dictionary=True)
        try:
            barrier.wait(timeout=5)
            result = process_due_events(local_cursor, limit=20, now=NOW)
            if result.get("lock_conflict"):
                local.rollback()
            else:
                local.commit()
        except Exception as exc:
            errors.append(exc)
            local.rollback()
        finally:
            local.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert errors == []
    for _ in range(4):
        result = process_due_events(cursor, limit=20, now=NOW)
        if result.get("lock_conflict"):
            conn.rollback()
        else:
            conn.commit()
    assert len(alerts) == 16
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM notification_deliveries
        WHERE status='accepted' AND provider_notification_id IS NOT NULL
        """
    )
    assert int(cursor.fetchone()["total"]) == 16


def test_a_fresh_claim_is_not_stolen_and_a_disabled_company_is_not_sent(db, monkeypatch):
    conn, cursor = db
    monkeypatch.setenv("NOTIFICATION_OUTBOX_DISPATCH", "1")
    calls = []
    monkeypatch.setattr(
        "backend.notification_outbox._deliver_recipient",
        lambda *_args: calls.append("sent") or {"sent": {"push": 1}, "errors": [], "provider_notification_ids": ["os"]},
    )
    _enqueue(cursor, key="owned-1", users=(10,))
    conn.commit()
    cursor.execute("SELECT id FROM notification_outbox WHERE idempotency_key='owned-1'")
    outbox_id = int(cursor.fetchone()["id"])
    cursor.execute(
        """
        INSERT INTO notification_deliveries (
          organization_id, outbox_id, user_id, status, attempt_count, claim_owner,
          next_attempt_at, created_at, updated_at
        ) VALUES (1,%s,10,'sending',1,'worker-a',%s,%s,%s)
        """,
        (outbox_id, NOW, NOW, NOW),
    )
    process_due_events(cursor, now=NOW, worker_id="worker-b")
    conn.commit()
    assert calls == []
    cursor.execute("UPDATE tenant_entitlements SET enabled=0 WHERE organization_id=1 AND module_key='notifications'")
    _enqueue(cursor, key="paused-1", users=(12,))
    process_due_events(cursor, now=NOW)
    conn.commit()
    cursor.execute("SELECT status, last_error FROM notification_outbox WHERE idempotency_key='paused-1'")
    paused = cursor.fetchone()
    assert paused["status"] == "pending"
    assert paused["last_error"] == "module_disabled"
    assert calls == []
    cursor.execute("UPDATE tenant_entitlements SET enabled=1 WHERE organization_id=1 AND module_key='notifications'")
    conn.commit()


def test_shared_and_unclassified_phones_get_generic_push_text(db):
    from backend.notification_outbox import GENERIC_PUSH_BODY, _privacy_copy

    conn, cursor = db
    cursor.execute(
        """
        INSERT INTO push_device_registrations (
          organization_id, user_id, external_id, subscription_id, platform, opted_in,
          provider_sync, status, relink_blocked, device_class, detail_suppressed, updated_at
        ) VALUES
          (1,10,'lo-1-10','aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa10','ios',1,'confirmed','active',0,'shared_operational',0,%s),
          (1,11,'lo-1-11','aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa11','ios',1,'confirmed','active',0,'personal_employee',0,%s),
          (1,12,'lo-1-12','aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa12','ios',1,'confirmed','active',0,NULL,0,%s)
        """,
        (NOW, NOW, NOW),
    )
    conn.commit()
    assert _privacy_copy(cursor, 1, 10, "Bag 79 is missing", "Ticket photo")[1] == GENERIC_PUSH_BODY
    assert _privacy_copy(cursor, 1, 11, "Bag 79 is missing", "Ticket photo") == ("Bag 79 is missing", "Ticket photo")
    assert _privacy_copy(cursor, 1, 12, "Bag 79 is missing", "Ticket photo")[0] == "Notification"


def test_migration_can_be_applied_twice_and_the_worker_can_heartbeat(db):
    from backend.notification_outbox import record_worker_heartbeat
    from backend.notification_schema import apply_notification_schema

    conn, cursor = db
    first = apply_notification_schema(cursor)
    second = apply_notification_schema(cursor)
    conn.commit()
    assert first["device_class_added"] is False
    assert second["device_class_added"] is False
    assert record_worker_heartbeat(cursor, worker_id="worker-test", status="running", now=NOW)
    conn.commit()
    cursor.execute("SELECT status FROM notification_worker_heartbeats WHERE worker_id='worker-test'")
    assert cursor.fetchone()["status"] == "running"
    record_worker_heartbeat(cursor, worker_id="worker-test", status="stopped", now=NOW)
    conn.commit()
    cursor.execute("SELECT status FROM notification_worker_heartbeats WHERE worker_id='worker-test'")
    assert cursor.fetchone()["status"] == "stopped"
