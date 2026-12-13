"""Persistent device registration stays with the employee, not the PIN session."""

from datetime import datetime
from pathlib import Path

from backend.push_devices import (
    MemoryDeviceStore,
    admin_device_views,
    allow_device_reconnect,
    classify_registration,
    apply_registration,
    handle_pin_push_action,
    register_device,
    retain_devices_on_pin_change,
    revoke_device,
    summarize_devices,
    sync_push_devices_for_account_change,
)
from backend.onesignal_client import external_user_id

NOW = datetime(2026, 11, 30, 19, 0, 0)
IOS = "11111111-1111-4111-8111-111111111111"
IOS_NEXT = "11111111-1111-4111-8111-111111111112"
ANDROID = "22222222-2222-4222-8222-222222222222"
INSTALL = "33333333-3333-4333-8333-333333333333"


def _register(store, *, user_id, subscription_id, platform, installation_id=INSTALL, source="pin_login", provider="confirmed", organization_id=3, employee_active=True, opted_in=True, device_class=""):
    return register_device(
        store,
        {
            "organization_id": organization_id,
            "user_id": user_id,
            "subscription_id": subscription_id,
            "installation_id": installation_id,
            "platform": platform,
            "opted_in": opted_in,
            "permission": "granted",
            "provider_sync": provider,
            "source": source,
            "now": NOW,
            "employee_active": employee_active,
            "device_class": device_class,
        },
        employee_name="Sarah Kamran" if user_id == 33 else "Jasanpreet Singh",
    )


def test_initial_iphone_and_android_registration_and_reopen():
    store = MemoryDeviceStore()
    ios = _register(store, user_id=33, subscription_id=IOS, platform="ios")
    android = _register(store, user_id=28, subscription_id=ANDROID, platform="android", installation_id=None)
    assert ios["linked"] is True and ios["notifications_enabled"] is True
    assert ios["receipt"] == "unconfirmed"
    assert android["linked"] is True
    assert store.active_subscription_ids(3, 33) == [IOS]
    assert store.active_subscription_ids(3, 28) == [ANDROID]
    again = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="pin_login")
    assert again["linked"] is True
    assert len(store.rows) == 2
    assert store.rows[IOS]["external_id"] == external_user_id(3, 33)
    assert [event["action"] for event in store.events if event["subscription_id"] == IOS] == ["linked", "verified"]


def test_lock_expiry_and_restart_keep_the_device_without_a_session(monkeypatch):
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    assert retain_devices_on_pin_change(store.list_for_user(3, 33))[0]["status"] == "active"
    restarted = MemoryDeviceStore()
    restarted.rows = {key: dict(value) for key, value in store.rows.items()}
    restarted._next = store._next
    assert restarted.active_subscription_ids(3, 33) == [IOS]
    assert "session" not in Path("backend/push_devices.py").read_text(encoding="utf-8").split("def retain_devices_on_pin_change")[1][:400]

    class Conn:
        def cursor(self, *args, **kwargs):
            raise AssertionError("expired session must not touch the registry")

    def expired(_token):
        raise ValueError("expired")

    monkeypatch.setattr("backend.employee_pin_hub.verify_hub_session_token", expired)
    body, status = handle_pin_push_action(Conn(), {"hub_token": "not-a-session"}, action="register")
    assert status == 401 and body["error"] == "session_expired"
    assert restarted.active_subscription_ids(3, 33) == [IOS]


def test_two_devices_switch_unlink_and_no_leakage():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios", device_class="shared_operational")
    _register(store, user_id=33, subscription_id=ANDROID, platform="android", installation_id="44444444-4444-4444-8444-444444444444")
    assert set(store.active_subscription_ids(3, 33)) == {IOS, ANDROID}
    moved = _register(
        store,
        user_id=28,
        subscription_id=IOS,
        platform="ios",
        organization_id=3,
        device_class="shared_operational",
    )
    assert moved["linked"] is True
    assert store.active_subscription_ids(3, 33) == [ANDROID]
    assert store.active_subscription_ids(3, 28) == [IOS]
    from backend.push_devices import revoke_device

    revoke_device(
        store,
        store.get_by_subscription(ANDROID),
        reason="unlinked",
        relink_blocked=False,
        now=NOW,
        actor_user_id=33,
    )
    assert store.active_subscription_ids(3, 33) == []
    assert store.rows[ANDROID]["revocation_reason"] == "unlinked"
    relinked = _register(store, user_id=33, subscription_id=ANDROID, platform="android", installation_id="44444444-4444-4444-8444-444444444444")
    assert relinked["linked"] is True


def test_deactivation_pin_change_and_credential_reset():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    assert sync_push_devices_for_account_change(
        store, organization_id=3, user_id=33, changed={"attendance_pin": "kept-secret"}, now=NOW
    ) == "pin_retained"
    assert store.active_subscription_ids(3, 33) == [IOS]
    assert sync_push_devices_for_account_change(
        store, organization_id=3, user_id=33, changed={"password": "new-secret"}, now=NOW
    ) == "credential_reset"
    assert store.active_subscription_ids(3, 33) == []
    silent = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="check")
    assert silent["linked"] is False
    assert silent["status"] == "credential_reset"
    restored = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="pin_login")
    assert restored["linked"] is True
    assert store.active_subscription_ids(3, 33) == [IOS]
    _register(store, user_id=28, subscription_id=ANDROID, platform="android", installation_id=None)
    assert sync_push_devices_for_account_change(
        store, organization_id=3, user_id=28, changed={"active": 0}, now=NOW
    ) == "account_deactivated"
    assert store.active_subscription_ids(3, 28) == []
    inactive = _register(store, user_id=28, subscription_id=ANDROID, platform="android", installation_id=None, employee_active=False)
    assert inactive["status"] == "inactive"
    taken = _register(store, user_id=33, subscription_id=ANDROID, platform="android", installation_id=None)
    assert taken["linked"] is False or store.rows[ANDROID]["user_id"] != 28


def test_unclassified_phone_cannot_be_taken_by_another_employee():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios", device_class="")
    held = _register(store, user_id=28, subscription_id=IOS, platform="ios", device_class="personal_employee")
    assert held["status"] == "held"
    assert store.rows[IOS]["user_id"] == 33
    assert store.rows[IOS].get("device_class") in ("", None)
    assert int(store.rows[IOS].get("detail_suppressed") or 0) == 1


def test_personal_management_phone_stays_during_another_pin():
    from backend.push_devices import suspend_shared_devices

    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios", device_class="personal_management")
    held = _register(
        store,
        user_id=28,
        subscription_id=IOS,
        platform="ios",
        installation_id=None,
        device_class="personal_employee",
    )
    assert held["status"] == "held"
    assert held["linked"] is False
    assert store.rows[IOS]["user_id"] == 33
    assert suspend_shared_devices(store, 3, 33, None, NOW)["suspended"] == 0
    assert store.active_subscription_ids(3, 33) == [IOS]


def test_shared_lock_stops_delivery_until_the_next_employee():
    from backend.push_devices import suspend_shared_devices

    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios", device_class="shared_operational")
    assert suspend_shared_devices(store, 3, 33, None, NOW)["suspended"] == 1
    assert store.active_subscription_ids(3, 33) == []
    taken = _register(
        store,
        user_id=28,
        subscription_id=IOS,
        platform="ios",
        installation_id=None,
        device_class="shared_operational",
    )
    assert taken["linked"] is True
    assert store.rows[IOS]["user_id"] == 28
    assert store.rows[IOS]["device_class"] == "shared_operational"


def test_subscription_replacement_stale_and_cross_organization():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    replaced = _register(store, user_id=33, subscription_id=IOS_NEXT, platform="ios")
    assert replaced["linked"] is True
    assert store.rows[IOS]["revocation_reason"] == "subscription_replaced"
    assert store.active_subscription_ids(3, 33) == [IOS_NEXT]
    missing = _register(store, user_id=33, subscription_id=IOS_NEXT, platform="ios", provider="missing", source="check")
    assert missing["provider_sync"] == "missing"
    assert store.active_subscription_ids(3, 33) == []
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    held = _register(store, user_id=90, subscription_id=IOS, platform="ios", organization_id=9, installation_id=None)
    assert held["status"] == "held"
    assert store.active_subscription_ids(3, 33) == [IOS]
    assert store.active_subscription_ids(9, 90) == []
    other = _register(store, user_id=28, subscription_id=ANDROID, platform="android", organization_id=4, installation_id=None)
    assert other["linked"] is True
    assert IOS not in store.active_subscription_ids(4, 28)


def test_duplicate_registration_is_idempotent_and_summary_hides_secrets():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="iphone")
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    assert len([row for row in store.rows.values() if row["subscription_id"] == IOS]) == 1
    assert store.rows[IOS]["platform"] == "ios"
    rows = store.list_for_organization(3)
    rows[0]["first_name"] = "Sarah"
    rows[0]["last_name"] = "Kamran"
    rows[0]["user_active"] = 1
    summary = summarize_devices(rows)
    assert summary[0]["employee_name"] == "Sarah Kamran"
    assert summary[0]["eligible"] is True
    assert "subscription_id" not in summary[0]
    assert "subscription_id" not in summary[0]["devices"][0]
    plain = str(summary)
    assert "0131" not in plain
    revoked = apply_registration(store.get_by_subscription(IOS), {
        "organization_id": 3,
        "user_id": 33,
        "external_id": external_user_id(3, 33),
        "subscription_id": IOS,
        "installation_id": INSTALL,
        "platform": "ios",
        "permission": "granted",
        "opted_in": True,
        "provider_sync": "confirmed",
        "source": "check",
        "now": NOW,
    })
    assert revoked["created"] is False


def test_opted_out_phone_is_not_classified_as_revoked():
    assert classify_registration({
        "status": "active",
        "opted_in": 0,
        "permission_state": "granted",
        "provider_sync": "invalid",
        "relink_blocked": 0,
    }) == {"group": "attention", "reason": "opted_out", "action": "reconnect"}
    assert classify_registration({
        "status": "active",
        "opted_in": 1,
        "permission_state": "granted",
        "provider_sync": "unavailable",
    })["group"] == "eligible"
    assert classify_registration({
        "status": "revoked",
        "opted_in": 0,
        "revocation_reason": "unlinked",
        "relink_blocked": 0,
    })["reason"] == "unlinked"
    assert classify_registration({
        "status": "revoked",
        "opted_in": 0,
        "revocation_reason": "admin_revoked",
        "relink_blocked": 1,
    })["action"] == "allow_reconnect"
    rows = [
        {"user_id": 16, "first_name": "Francis", "last_name": "Arita", "status": "active", "opted_in": 1, "platform": "ios", "provider_sync": "unavailable", "permission_state": "granted", "user_active": 1},
        {"user_id": 23, "first_name": "Super", "last_name": "Admin", "status": "active", "opted_in": 0, "platform": "ios", "provider_sync": "invalid", "permission_state": "granted", "user_active": 1},
    ]
    summary = {row["user_id"]: row for row in summarize_devices(rows)}
    assert summary[16]["eligible"] is True
    assert summary[16]["group"] == "eligible"
    assert summary[23]["eligible"] is False
    assert summary[23]["group"] == "attention"


def test_schema_and_dispatch_use_registered_subscriptions(monkeypatch):
    sql = Path("backend/sql/push_device_registrations_v1.sql").read_text(encoding="utf-8")
    assert "UNIQUE KEY uq_push_device_subscription" in sql
    assert "persistent_device_routing_active TINYINT(1) NOT NULL DEFAULT 0" in sql
    assert "notification_delivery_log" in sql
    assert "pin" not in sql.lower()
    assert not any(
        "DROP" in line and not line.strip().startswith("--")
        for line in sql.splitlines()
    )
    source = Path("backend/push_devices.py").read_text(encoding="utf-8")
    assert "retain_devices_on_pin_change" in source
    routes = Path("backend/ta_routes.py").read_text(encoding="utf-8")
    assert "sync_account_change" in routes
    hub = Path("frontend/src/pages/EmployeePinHubPage.jsx").read_text(encoding="utf-8")
    lock = hub[hub.index("const lockSession"): hub.index("const lockSession") + 500]
    assert "unlinkPinPushDevice" not in lock
    assert "unlinkPushSubscription" not in lock

    from backend.notification_service import dispatch_notification_event

    sent = []

    def send(ids, title, body, **kwargs):
        sent.append(list(ids))
        return True, None, "note-1"

    class Cursor:
        def execute(self, sql, params=None):
            self.sql = sql

        def fetchone(self):
            if "user_notification_preferences" in self.sql:
                return {"email_out": 1, "push_out": 1, "sms_out": 1, "whatsapp_out": 0}
            return {"id": 4}

        def fetchall(self):
            return []

    monkeypatch.setattr("backend.push_devices.persistent_routing_is_active", lambda *_a, **_k: True)
    monkeypatch.setattr("backend.push_devices.active_subscription_ids", lambda *_a, **_k: [IOS])
    monkeypatch.setattr("backend.onesignal_client.send_push_to_subscription_ids", send)
    result = dispatch_notification_event(
        Cursor(),
        organization_id=3,
        event_key="lost_found.item_reported",
        title="VeeWash",
        body="Issue",
        channels=["push"],
        recipient_user_ids=[33],
    )
    assert sent == [[IOS]]
    assert result["sent"]["push"] == 1


def test_registration_while_routing_off_keeps_legacy_delivery(monkeypatch):
    from backend.notification_service import dispatch_notification_event
    from backend.push_devices import persistent_routing_is_active

    store = MemoryDeviceStore()
    registered = _register(store, user_id=33, subscription_id=IOS, platform="ios")
    assert registered["linked"] is True
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: False)
    assert persistent_routing_is_active(object(), 3) is False

    external = []
    subscriptions = []

    def send_external(ids, title, body, **kwargs):
        external.append(list(ids))
        return True, None, "external-note"

    def send_subscriptions(ids, title, body, **kwargs):
        subscriptions.append(list(ids))
        return True, None, "note"

    class Cursor:
        def execute(self, sql, params=None):
            self.sql = sql

        def fetchone(self):
            if "user_notification_preferences" in self.sql:
                return {"email_out": 1, "push_out": 1, "sms_out": 1, "whatsapp_out": 0}
            return {"id": 4}

        def fetchall(self):
            return []

    monkeypatch.setattr("backend.push_devices.persistent_routing_is_active", lambda *_a, **_k: False)
    monkeypatch.setattr("backend.onesignal_client.send_push_to_external_user_ids", send_external)
    monkeypatch.setattr("backend.onesignal_client.send_push_to_subscription_ids", send_subscriptions)
    dispatch_notification_event(
        Cursor(),
        organization_id=3,
        event_key="lost_found.item_reported",
        title="VeeWash",
        body="Issue",
        channels=["push"],
        recipient_user_ids=[33],
    )
    assert external == [["lo-3-33"]]
    assert subscriptions == []
    assert store.rows[IOS]["status"] == "active"


def test_opted_out_registration_is_not_eligible():
    store = MemoryDeviceStore()
    view = _register(store, user_id=33, subscription_id=IOS, platform="ios", opted_in=False)
    assert view["linked"] is False
    assert view["notifications_enabled"] is False
    assert view["status"] == "permission"
    assert store.rows == {}
    assert store.active_subscription_ids(3, 33) == []


def test_activation_confirmation_and_deactivation_keep_registrations(monkeypatch):
    from backend.push_devices import PushDeviceError, missing_assigned_recipients, set_persistent_device_routing

    missing = missing_assigned_recipients(
        [{"user_id": 32, "employee_name": "Muhammad Najeeb", "event_keys": ["lost_found.item_reported"]}],
        set(),
    )
    assert missing[0]["employee_name"] == "Muhammad Najeeb"
    assert missing_assigned_recipients(
        [{"user_id": 33, "employee_name": "Sarah Kamran", "event_keys": []}],
        {33},
    ) == []

    class Rec:
        def __init__(self):
            self.calls = []

        def execute(self, sql, params=None):
            self.calls.append((" ".join(sql.split()), tuple(params or ())))

    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)
    rec = Rec()
    try:
        set_persistent_device_routing(
            rec,
            organization_id=3,
            active=True,
            actor_user_id=15,
            confirm_missing=False,
            now=NOW,
            missing_recipients=missing,
        )
        blocked = False
    except PushDeviceError as exc:
        blocked = exc.code == "missing_recipients"
    assert blocked
    assert rec.calls == []
    saved = set_persistent_device_routing(
        rec,
        organization_id=3,
        active=True,
        actor_user_id=15,
        confirm_missing=True,
        now=NOW,
        missing_recipients=missing,
    )
    assert saved["persistent_device_routing_active"] is True
    assert any("routing_activated" in str(params) for _sql, params in rec.calls)
    assert not any(sql.startswith("DELETE") for sql, _params in rec.calls)
    turned_off = set_persistent_device_routing(
        rec,
        organization_id=3,
        active=False,
        actor_user_id=15,
        confirm_missing=False,
        now=NOW,
        missing_recipients=missing,
    )
    assert turned_off["persistent_device_routing_active"] is False
    assert any("routing_deactivated" in str(params) for _sql, params in rec.calls)


def test_security_revoke_disables_provider_and_rollback_does_not_enable(monkeypatch):
    from backend.push_devices import revoke_device

    calls = []
    monkeypatch.setattr(
        "backend.onesignal_client.disable_subscription",
        lambda subscription_id, organization_id=None: calls.append((subscription_id, organization_id)) or "disabled",
    )
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    revoke_device(
        store,
        store.get_by_subscription(IOS),
        reason="lost_stolen",
        relink_blocked=True,
        now=NOW,
        actor_user_id=15,
    )
    assert calls == [(IOS, 3)]
    assert store.active_subscription_ids(3, 33) == []
    calls.clear()
    _register(store, user_id=28, subscription_id=ANDROID, platform="android", installation_id=None)
    revoke_device(
        store,
        store.get_by_subscription(ANDROID),
        reason="unlinked",
        relink_blocked=False,
        now=NOW,
        actor_user_id=28,
    )
    assert calls == []


def test_disabling_notifications_for_one_company_leaves_the_other_company_open(monkeypatch):
    monkeypatch.setattr(
        "backend.employee_pin_hub.verify_hub_session_token",
        lambda _token: {"organization_id": 1, "employee_id": 4},
    )
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)
    seen = {}

    class Cur:
        def execute(self, sql, params=None):
            seen["organization_id"] = params[0] if params else None

        def fetchall(self):
            if seen.get("organization_id") == 1:
                return [{"module_key": "notifications", "enabled": 0}, {"module_key": "home", "enabled": 1}]
            return [{"module_key": "notifications", "enabled": 1}]

        def close(self):
            return None

    class Conn:
        def cursor(self, dictionary=True):
            return Cur()

    blocked, status = handle_pin_push_action(Conn(), {"hub_token": "session"}, action="test")
    assert status == 403 and blocked["error"] == "module_disabled"
    assert seen["organization_id"] == 1

    monkeypatch.setattr(
        "backend.employee_pin_hub.verify_hub_session_token",
        lambda _token: {"organization_id": 3, "employee_id": 28},
    )
    monkeypatch.setattr(
        "backend.push_devices._employee_row",
        lambda *_a, **_k: {"active": 1, "first_name": "Amna", "last_name": "Khan"},
    )
    monkeypatch.setattr(
        "backend.push_devices.send_own_device_test",
        lambda *_a, **_k: {"ok": True, "status": "sent"},
    )
    allowed, allowed_status = handle_pin_push_action(Conn(), {"hub_token": "session"}, action="test")
    assert allowed_status == 200 and allowed["ok"] is True
    assert seen["organization_id"] == 3


def test_registration_uses_the_pin_session_not_a_supplied_employee(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        "backend.employee_pin_hub.verify_hub_session_token",
        lambda _token: {"organization_id": 3, "employee_id": 33},
    )
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "backend.push_devices._employee_row",
        lambda *_a, **_k: {"active": 1, "first_name": "Sarah", "last_name": "Kamran"},
    )
    monkeypatch.setattr(
        "backend.onesignal_client.verify_push_subscription",
        lambda _external_id, _subscription: "confirmed",
    )

    def capture(_store, command, *, employee_name):
        captured["command"] = command
        captured["name"] = employee_name
        return {"ok": True, "linked": True}

    monkeypatch.setattr("backend.push_devices.register_device", capture)

    class Cur:
        def execute(self, sql, params=None):
            return None

        def fetchone(self):
            return None

        def fetchall(self):
            return [{"module_key": "notifications", "enabled": 1}]

        def close(self):
            return None

    class Conn:
        def cursor(self, dictionary=True):
            return Cur()

    body, status = handle_pin_push_action(
        Conn(),
        {
            "hub_token": "session",
            "employee_id": 15,
            "organization_id": 9,
            "subscription_id": IOS,
            "opted_in": True,
            "platform": "ios",
            "source": "pin_login",
        },
        action="register",
    )
    assert status == 200 and body["ok"] is True
    assert captured["command"]["user_id"] == 33
    assert captured["command"]["organization_id"] == 3
    assert captured["name"] == "Sarah Kamran"


def test_pin_launcher_status_is_read_only_and_tenant_private(monkeypatch):
    claims = {"organization_id": 1, "employee_id": 33}
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios",
              organization_id=1, device_class="personal_employee")
    _register(store, user_id=33, subscription_id=ANDROID, platform="android",
              organization_id=3, device_class="personal_management", installation_id=None)
    _register(store, user_id=33, subscription_id=IOS_NEXT, platform="ios",
              organization_id=3, device_class="shared_operational", installation_id=None)
    original_rows = {key: dict(row) for key, row in store.rows.items()}
    original_events = list(store.events)
    monkeypatch.setattr("backend.employee_pin_hub.verify_hub_session_token", lambda _token: claims)
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)
    monkeypatch.setattr("backend.push_devices._employee_row", lambda *_a: {"first_name": "Current", "active": 1})
    monkeypatch.setattr("backend.push_devices.CursorDeviceStore", lambda _cursor: store)

    def unexpected_provider(*_args):
        raise AssertionError("Opening the launcher must not call the push provider")

    monkeypatch.setattr("backend.onesignal_client.verify_push_subscription", unexpected_provider)

    class Conn:
        def cursor(self, dictionary=True):
            return self

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [{"module_key": "notifications", "enabled": 1}]

        def close(self):
            pass

    for org_id, own, other, device_class in (
        (1, IOS, ANDROID, "personal_employee"),
        (3, ANDROID, IOS, "personal_management"),
    ):
        claims["organization_id"] = org_id
        token = {"hub_token": "fixture-session", "source": "status", "device_class": "shared_operational"}
        visible, status = handle_pin_push_action(Conn(), {**token, "subscription_id": own}, action="register")
        assert status == 200 and visible["notifications_enabled"] is True
        assert visible["device_class"] == device_class
        assert visible["last_verified_at"].endswith(" ET")
        hidden, status = handle_pin_push_action(Conn(), {**token, "subscription_id": other}, action="register")
        assert status == 200 and hidden["status"] == "held"
        assert hidden["linked"] is False and hidden["notifications_enabled"] is False
        assert hidden["device_class"] is None and hidden["last_verified_at"] is None
        assert "owner_user_id" not in hidden and "subscription_id" not in hidden
        not_shared, status = handle_pin_push_action(
            Conn(), {**token, "source": "shared_pin", "subscription_id": own}, action="register"
        )
        assert status == 200 and not_shared["linked"] is False
        preflight, status = handle_pin_push_action(
            Conn(), {**token, "source": "shared_status", "subscription_id": own}, action="register"
        )
        assert status == 200 and preflight == {"ok": True, "shared_handoff_allowed": False}

    active_shared, status = handle_pin_push_action(
        Conn(), {**token, "source": "shared_pin", "subscription_id": IOS_NEXT}, action="register"
    )
    assert status == 200 and active_shared["device_class"] == "shared_operational"
    claims["organization_id"] = 1
    cross_tenant_shared, status = handle_pin_push_action(
        Conn(), {**token, "source": "shared_pin", "subscription_id": IOS_NEXT}, action="register"
    )
    assert status == 200 and cross_tenant_shared["status"] == "held"
    for organization_id in (1, 3):
        claims["organization_id"] = organization_id
        preflight, status = handle_pin_push_action(
            Conn(), {**token, "source": "shared_status", "subscription_id": IOS_NEXT}, action="register"
        )
        assert status == 200
        assert preflight == {"ok": True, "shared_handoff_allowed": organization_id == 3}

    assert store.rows == original_rows and store.events == original_events

    claims.update(organization_id=3, employee_id=28)
    monkeypatch.setattr("backend.onesignal_client.verify_push_subscription", lambda *_args: "confirmed")
    moved, status = handle_pin_push_action(
        Conn(),
        {**token, "source": "shared_pin", "subscription_id": IOS_NEXT, "platform": "ios", "opted_in": True},
        action="register",
    )
    assert status == 200 and moved["linked"] is True
    assert store.rows[IOS_NEXT]["user_id"] == 28
    assert store.rows[IOS_NEXT]["device_class"] == "shared_operational"


def test_missing_subscription_is_diagnostic_only_and_uses_the_session(monkeypatch):
    seen = {}

    monkeypatch.setattr(
        "backend.employee_pin_hub.verify_hub_session_token",
        lambda _token: {"organization_id": 3, "employee_id": 33},
    )
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)

    def employee(_cursor, organization_id, user_id):
        seen["organization_id"] = organization_id
        seen["user_id"] = user_id
        return {"active": 1, "first_name": "Sarah", "last_name": "Kamran"}

    monkeypatch.setattr("backend.push_devices._employee_row", employee)

    class Cur:
        def execute(self, sql, params=None):
            return None

        def fetchall(self):
            return [{"module_key": "notifications", "enabled": 1}]

        def close(self):
            return None

    class Conn:
        def cursor(self, dictionary=True):
            return Cur()

    body, status = handle_pin_push_action(
        Conn(),
        {
            "hub_token": "session",
            "employee_id": 15,
            "organization_id": 9,
            "diagnostic": "subscription_pending",
        },
        action="register",
    )
    assert status == 409
    assert body["ok"] is False
    assert body["linked"] is False
    assert body["error"] == "subscription_pending"
    assert seen == {"organization_id": 3, "user_id": 33}


def test_provider_disable_failure_keeps_revoked_device_out_of_legacy_delivery(monkeypatch):
    from backend.notification_service import dispatch_notification_event
    from backend.push_devices import (
        blocked_subscription_ids_from,
        legacy_delivery_plan,
        revoke_device,
        set_persistent_device_routing,
    )

    monkeypatch.setattr("backend.onesignal_client.disable_subscription", lambda *_a, **_k: "unavailable")
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    _register(store, user_id=33, subscription_id=ANDROID, platform="android", installation_id=None)
    revoke_device(
        store,
        store.get_by_subscription(IOS),
        reason="lost_stolen",
        relink_blocked=True,
        now=NOW,
        actor_user_id=15,
    )
    assert any(event["action"] == "provider_disable_unconfirmed" for event in store.events)
    assert store.rows[IOS]["status"] == "revoked"
    assert store.rows[ANDROID]["status"] == "active"

    class Rec:
        def __init__(self):
            self.calls = []

        def execute(self, sql, params=None):
            self.calls.append(" ".join(sql.split()))

    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda *_a, **_k: True)
    rec = Rec()
    turned_off = set_persistent_device_routing(
        rec,
        organization_id=3,
        active=False,
        actor_user_id=15,
        confirm_missing=False,
        now=NOW,
        missing_recipients=[],
    )
    assert turned_off["persistent_device_routing_active"] is False
    assert not any("push_device_registrations" in sql for sql in rec.calls)
    assert store.rows[IOS]["status"] == "revoked"
    assert store.rows[ANDROID]["status"] == "active"

    blocked = blocked_subscription_ids_from(store.list_for_user(3, 33), store.events, 3, 33)
    assert blocked == [IOS]
    assert blocked_subscription_ids_from(store.list_for_user(3, 33), store.events, 9, 33) == []
    kept = legacy_delivery_plan(blocked, "ok", [IOS, ANDROID])
    assert kept["mode"] == "subscriptions"
    assert kept["subscription_ids"] == [ANDROID]
    assert legacy_delivery_plan(blocked, "unavailable", [IOS, ANDROID])["mode"] == "hold"
    assert legacy_delivery_plan([], "unavailable", [IOS])["mode"] == "external"
    assert legacy_delivery_plan(blocked, "missing", [])["mode"] == "none"

    external = []
    subscriptions = []

    def send_external(ids, title, body, **kwargs):
        external.append(list(ids))
        return True, None, "external-note"

    def send_subscriptions(ids, title, body, **kwargs):
        subscriptions.append(list(ids))
        return True, None, "note-1"

    class Cursor:
        def execute(self, sql, params=None):
            self.sql = sql

        def fetchone(self):
            if "user_notification_preferences" in self.sql:
                return {"email_out": 1, "push_out": 1, "sms_out": 1, "whatsapp_out": 0}
            return {"id": 4}

        def fetchall(self):
            return []

    monkeypatch.setattr("backend.push_devices.persistent_routing_is_active", lambda *_a, **_k: False)
    monkeypatch.setattr("backend.push_devices.blocked_subscription_ids", lambda *_a, **_k: [IOS])
    monkeypatch.setattr(
        "backend.onesignal_client.list_push_subscription_ids",
        lambda _external_id: ("ok", [IOS, ANDROID]),
    )
    monkeypatch.setattr("backend.onesignal_client.send_push_to_external_user_ids", send_external)
    monkeypatch.setattr("backend.onesignal_client.send_push_to_subscription_ids", send_subscriptions)
    delivered = dispatch_notification_event(
        Cursor(),
        organization_id=3,
        event_key="lost_found.item_reported",
        title="VeeWash",
        body="Issue",
        channels=["push"],
        recipient_user_ids=[33],
    )
    assert external == []
    assert subscriptions == [[ANDROID]]
    assert delivered["sent"]["push"] == 1

    external.clear()
    subscriptions.clear()
    monkeypatch.setattr(
        "backend.onesignal_client.list_push_subscription_ids",
        lambda _external_id: ("unavailable", []),
    )
    held = dispatch_notification_event(
        Cursor(),
        organization_id=3,
        event_key="lost_found.item_reported",
        title="VeeWash",
        body="Issue",
        channels=["push"],
        recipient_user_ids=[33],
    )
    assert external == []
    assert subscriptions == []
    assert held["sent"]["push"] == 0
    assert any("revocation_hold" in item for item in held["errors"])


def test_reassigned_device_stays_off_the_previous_employee_when_routing_is_off():
    from backend.push_devices import blocked_subscription_ids_from, legacy_delivery_plan

    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios", device_class="shared_operational")
    moved = _register(store, user_id=28, subscription_id=IOS, platform="ios", device_class="shared_operational")
    assert moved["linked"] is True
    assert store.rows[IOS]["user_id"] == 28
    assert store.rows[IOS]["status"] == "active"
    previous = blocked_subscription_ids_from(store.list_for_user(3, 33), store.events, 3, 33)
    current = blocked_subscription_ids_from(store.list_for_user(3, 28), store.events, 3, 28)
    assert previous == [IOS]
    assert current == []
    plan = legacy_delivery_plan(previous, "ok", [IOS, ANDROID])
    assert plan["mode"] == "subscriptions"
    assert plan["subscription_ids"] == [ANDROID]
    assert store.active_subscription_ids(3, 33) == []
    assert store.active_subscription_ids(3, 28) == [IOS]


def test_logging_back_in_clears_the_reassigned_block_for_that_phone():
    from backend.push_devices import blocked_subscription_ids_from

    store = MemoryDeviceStore()
    _register(store, user_id=23, subscription_id=IOS, platform="ios", device_class="shared_operational")
    _register(store, user_id=60, subscription_id=IOS, platform="ios", device_class="shared_operational")
    _register(store, user_id=23, subscription_id=IOS, platform="ios", device_class="shared_operational")
    assert store.rows[IOS]["user_id"] == 23
    assert store.rows[IOS]["status"] == "active"
    blocked = blocked_subscription_ids_from(store.list_for_user(3, 23), store.events, 3, 23)
    assert blocked == []
    still_away = blocked_subscription_ids_from(store.list_for_user(3, 60), store.events, 3, 60)
    assert still_away == [IOS]


def test_self_unlink_can_reconnect_and_opted_out_does_not_clear_it():
    from backend.push_devices import revoke_device

    store = MemoryDeviceStore()
    _register(store, user_id=23, subscription_id=IOS, platform="ios")
    revoke_device(
        store,
        store.get_by_subscription(IOS),
        reason="unlinked",
        relink_blocked=False,
        now=NOW,
        actor_user_id=23,
    )
    assert store.rows[IOS]["status"] == "revoked"
    assert store.rows[IOS]["relink_blocked"] == 0
    opted_out = _register(
        store,
        user_id=23,
        subscription_id=IOS,
        platform="ios",
        opted_in=False,
        provider="invalid",
        source="reconnect",
    )
    assert opted_out["linked"] is False
    assert opted_out["status"] == "permission"
    assert store.rows[IOS]["status"] == "revoked"
    assert store.rows[IOS]["revocation_reason"] == "unlinked"
    assert len(store.rows) == 1
    restored = _register(store, user_id=23, subscription_id=IOS, platform="ios", source="reconnect")
    assert restored["linked"] is True
    assert store.rows[IOS]["status"] == "active"
    assert store.rows[IOS]["opted_in"] == 1
    assert store.rows[IOS]["user_id"] == 23
    blocked = _register(store, user_id=23, subscription_id=ANDROID, platform="ios", installation_id=None)
    revoke_device(
        store,
        store.get_by_subscription(ANDROID),
        reason="admin_revoked",
        relink_blocked=True,
        now=NOW,
        actor_user_id=15,
    )
    refused = _register(store, user_id=23, subscription_id=ANDROID, platform="ios", installation_id=None, source="pin_login")
    assert refused["linked"] is False
    assert refused["status"] == "blocked"
    allow_device_reconnect(store, store.get_by_subscription(ANDROID), now=NOW, actor_user_id=15)
    assert _register(
        store,
        user_id=23,
        subscription_id=ANDROID,
        platform="ios",
        installation_id=None,
        source="reconnect",
    )["linked"] is True


def test_user_lookup_confirms_a_matching_opted_in_subscription():
    from backend.onesignal_client import classify_user_subscription

    jasanpreet = [
        {
            "id": IOS,
            "enabled": True,
            "notification_types": 1,
            "token": "https://web.push.apple.com/example",
            "type": "SafariPush",
        }
    ]
    sarah = [
        {
            "id": ANDROID,
            "enabled": True,
            "notification_types": 1,
            "token": "https://web.push.apple.com/example",
            "type": "SafariPush",
        },
        {
            "id": IOS_NEXT,
            "enabled": True,
            "notification_types": 1,
            "token": "https://web.push.apple.com/example",
            "type": "SafariPush",
        },
    ]
    assert classify_user_subscription(jasanpreet, IOS) == "confirmed"
    assert classify_user_subscription(jasanpreet, ANDROID) == "missing"
    assert classify_user_subscription(sarah, ANDROID) == "confirmed"
    assert classify_user_subscription(sarah, IOS_NEXT) == "confirmed"
    assert classify_user_subscription(sarah, IOS) == "missing"
    assert classify_user_subscription(
        [{**jasanpreet[0], "enabled": False}],
        IOS,
    ) == "invalid"
    assert classify_user_subscription(
        [{"id": IOS, "enabled": True, "notification_types": 1, "token": ""}],
        IOS,
    ) == "invalid"
    assert classify_user_subscription(
        [{**jasanpreet[0], "notification_types": -2}],
        IOS,
    ) == "invalid"
    source = Path("backend/onesignal_client.py").read_text(encoding="utf-8")
    assert "users/by/external_id" in source
    assert "subscriptions/{subscription_id}" not in source


def test_recheck_confirms_existing_rows_without_duplicates_or_reassignment():
    from backend.push_devices import recheck_existing_registration

    store = MemoryDeviceStore()
    _register(store, user_id=28, subscription_id=IOS, platform="ios", provider="unavailable")
    _register(
        store,
        user_id=23,
        subscription_id=ANDROID,
        platform="ios",
        provider="unavailable",
        installation_id=None,
    )
    assert len(store.rows) == 2
    recheck_existing_registration(store, store.get_by_subscription(IOS), "confirmed", NOW)
    recheck_existing_registration(store, store.get_by_subscription(ANDROID), "confirmed", NOW)
    assert len(store.rows) == 2
    assert store.rows[IOS]["user_id"] == 28
    assert store.rows[IOS]["external_id"] == external_user_id(3, 28)
    assert store.rows[IOS]["provider_sync"] == "confirmed"
    assert store.rows[ANDROID]["user_id"] == 23
    assert store.rows[ANDROID]["external_id"] == external_user_id(3, 23)
    assert store.rows[ANDROID]["provider_sync"] == "confirmed"
    kept = recheck_existing_registration(store, store.get_by_subscription(IOS), "unavailable", NOW)
    assert kept["changed"] is False
    assert store.rows[IOS]["provider_sync"] == "confirmed"
    assert store.rows[IOS]["user_id"] == 28
    assert len(store.rows) == 2


def test_unconfirmed_switch_keeps_the_previous_washpro_employee():
    store = MemoryDeviceStore()
    _register(store, user_id=4, subscription_id=IOS, platform="ios", organization_id=1)
    refused = _register(
        store,
        user_id=9,
        subscription_id=IOS,
        platform="ios",
        organization_id=1,
        provider="unavailable",
    )
    assert refused["linked"] is False
    assert refused["status"] == "failed"
    assert store.rows[IOS]["user_id"] == 4
    assert store.rows[IOS]["external_id"] == external_user_id(1, 4)
    assert store.rows[IOS]["status"] == "active"
    missing = _register(
        store,
        user_id=9,
        subscription_id=IOS,
        platform="ios",
        organization_id=1,
        provider="missing",
    )
    assert missing["linked"] is False
    assert store.rows[IOS]["user_id"] == 4
    moved = _register(
        store,
        user_id=9,
        subscription_id=IOS,
        platform="ios",
        organization_id=1,
        provider="confirmed",
    )
    assert moved["status"] == "held"
    assert moved["linked"] is False
    assert store.rows[IOS]["user_id"] == 4
    assert store.rows[IOS]["external_id"] == external_user_id(1, 4)
    assert store.active_subscription_ids(1, 4) == [IOS]
    assert store.active_subscription_ids(1, 9) == []


def test_refresh_verifies_the_same_phone_and_does_not_take_another_account():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    checked = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="refresh")
    assert checked["linked"] is True
    assert store.rows[IOS]["user_id"] == 33
    stolen = _register(store, user_id=28, subscription_id=IOS, platform="ios", source="refresh")
    assert stolen["linked"] is False
    assert store.rows[IOS]["user_id"] == 33
    assert store.rows[IOS]["status"] == "active"


def test_refresh_recovers_a_self_unlink_and_cannot_clear_an_admin_block():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    revoke_device(
        store,
        store.get_by_subscription(IOS),
        reason="unlinked",
        relink_blocked=False,
        now=NOW,
        actor_user_id=33,
    )
    restored = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="refresh")
    assert restored["linked"] is True
    assert store.rows[IOS]["relink_blocked"] == 0
    revoke_device(
        store,
        store.get_by_subscription(IOS),
        reason="admin_revoked",
        relink_blocked=True,
        now=NOW,
        actor_user_id=15,
    )
    refused = _register(store, user_id=33, subscription_id=IOS, platform="ios", source="refresh")
    assert refused["status"] == "blocked"
    assert refused["linked"] is False
    assert store.rows[IOS]["status"] == "revoked"
    assert store.rows[IOS]["relink_blocked"] == 1
    assert any(event["action"] == "revoked" and event["reason"] == "admin_revoked" for event in store.events)


def test_admin_device_details_omit_the_subscription_id():
    store = MemoryDeviceStore()
    _register(store, user_id=33, subscription_id=IOS, platform="ios")
    views = admin_device_views(store.list_for_user(3, 33))
    text = str(views)
    assert "subscription_id" not in text
    assert IOS not in text
    assert views[0]["registration_ref"] == "11111111"
    assert views[0]["platform"] == "ios"
    assert views[0]["permission_state"] == "granted"
    assert views[0]["opted_in"] is True
    assert views[0]["can_reconnect"] is False
    routes = Path("backend/notification_routes.py").read_text(encoding="utf-8")
    details = routes.split('"/auth/notifications/center/employees/', 1)[1][:900]
    assert "require_admin" in details
    assert "employee_device_details" in details
    revoke = routes.split('"/auth/notifications/management/devices/<int:registration_id>/revoke"', 1)[1].split("@app.route", 1)[0]
    assert "require_admin" in revoke
    assert 'action == "unlink"' in revoke
    assert "relink_blocked=False" in revoke
    assert "relink_blocked=True" in revoke
