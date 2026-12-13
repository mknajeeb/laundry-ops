"""Isolation rules for the shared Laundry Ops platform."""

from __future__ import annotations

from backend.onesignal_client import scoped_external_ids, send_push_broadcast_subscribed
from backend.tenant_entitlements import (
    entitlement_enabled,
    module_key_for_path,
    new_company_module_map,
    resolve_tenant_modules,
)


def test_missing_module_is_off_once_any_row_exists():
    rows = [{"module_key": "home", "enabled": 1}]
    resolved = resolve_tenant_modules(rows, ["home", "production", "finance"])
    assert resolved["home"] is True
    assert resolved["production"] is False
    assert resolved["finance"] is False


def test_zero_entitlement_rows_keep_the_historical_map():
    resolved = resolve_tenant_modules([], ["home", "production"])
    assert resolved == {"home": True, "production": True}


def test_new_company_leaves_plant_modules_off():
    modules = new_company_module_map(
        ["home", "people", "payroll", "clock", "maintenance", "checkout", "orders", "notifications", "production", "issues"]
    )
    assert modules["home"] is True
    assert modules["payroll"] is True
    assert modules["notifications"] is True
    assert modules["production"] is False
    assert modules["issues"] is False


def test_module_gate_covers_plant_paths_and_leaves_payroll_open():
    assert module_key_for_path("/api/daily-operations/meta") == "production"
    assert module_key_for_path("/finance/daily-revenue-cost") == "finance"
    assert module_key_for_path("/rinse/bags/ABC") == "scoreboard"
    assert module_key_for_path("/issues") == "issues"
    assert module_key_for_path("/api/ta/payments") is None
    assert module_key_for_path("/api/management/rinse-wf") == "scoreboard"
    assert module_key_for_path("/api/management/rinse-hd/summary") == "scoreboard"
    assert module_key_for_path("/api/rinse/sync/both") == "scoreboard"
    assert module_key_for_path("/api/management/revenue") == "finance"
    assert module_key_for_path("/api/lost-found") == "issues"
    assert module_key_for_path("/operations-planner/v2/week") == "operations_planner"
    assert module_key_for_path("/auth/notifications/management/outbox") == "notifications"
    assert module_key_for_path("/auth/notifications/center/broadcast") == "notifications"

    washpro = [
        {"module_key": "scoreboard", "enabled": 0},
        {"module_key": "finance", "enabled": 0},
        {"module_key": "issues", "enabled": 0},
        {"module_key": "dashboard", "enabled": 1},
        {"module_key": "checkout", "enabled": 1},
    ]
    veewash = [
        {"module_key": "scoreboard", "enabled": 1},
        {"module_key": "finance", "enabled": 1},
        {"module_key": "issues", "enabled": 1},
    ]
    assert entitlement_enabled(washpro, "scoreboard") is False
    assert entitlement_enabled(washpro, "issues") is False
    assert entitlement_enabled(washpro, "checkout") is True
    assert entitlement_enabled(veewash, "scoreboard") is True
    washpro_notifications = [*washpro, {"module_key": "notifications", "enabled": 0}]
    veewash_notifications = [*veewash, {"module_key": "notifications", "enabled": 1}]
    assert entitlement_enabled(washpro_notifications, "notifications") is False
    assert entitlement_enabled(veewash_notifications, "notifications") is True
    assert entitlement_enabled(washpro, "notifications") is False
    assert entitlement_enabled(veewash, "notifications") is False
    assert entitlement_enabled([], "notifications") is True
    assert entitlement_enabled(
        [{"module_key": "notifications", "enabled": 1}],
        "notifications",
    ) is True
    assert entitlement_enabled(
        [{"module_key": "home", "enabled": 1}, {"module_key": "notifications", "enabled": 0}],
        "notifications",
    ) is False
    assert entitlement_enabled([], "scoreboard") is False
    assert entitlement_enabled([], "home") is True


def test_external_ids_cannot_mix_organizations():
    kept, err = scoped_external_ids(["lo-3-12"])
    assert kept == ["lo-3-12"] and err is None
    kept, err = scoped_external_ids(["lo-3-12", "lo-1-4"])
    assert kept == [] and err
    kept, err = scoped_external_ids(["lo-1-4"], 3)
    assert kept == [] and err
    kept, err = scoped_external_ids(["Subscribed Users"], 3)
    assert kept == [] and err


def test_segment_broadcast_is_refused_without_a_provider_call():
    ok, err = send_push_broadcast_subscribed("Hello", "Everyone")
    assert ok is False
    assert "disabled" in (err or "")


def test_washpro_push_does_not_use_the_veewash_app(monkeypatch):
    from backend.onesignal_client import push_credentials, send_push_to_external_user_ids

    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")
    monkeypatch.delenv("ONESIGNAL_WASHPRO_DISPATCH", raising=False)
    monkeypatch.setenv("ONESIGNAL_APP_ID_WASHPRO", "washpro-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY_WASHPRO", "washpro-key")
    assert push_credentials(1) == (None, None)
    assert push_credentials(3) == ("veewash-app", "veewash-key")

    captured = {}

    def fake_post(payload, **kwargs):
        captured["app_id"] = payload["app_id"]
        captured["key"] = kwargs.get("rest_key")
        return True, None, "note"

    monkeypatch.setattr("backend.onesignal_client._post_notification", fake_post)
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "true")
    assert push_credentials(1) == ("washpro-app", "washpro-key")
    assert push_credentials(3) == ("veewash-app", "veewash-key")
    ok, err, note_id = send_push_to_external_user_ids(["lo-1-4"], "Title", "Body", organization_id=1)
    assert ok is True and err is None and note_id == "note"
    assert captured == {"app_id": "washpro-app", "key": "washpro-key"}
    ok, err, _note_id = send_push_to_external_user_ids(["lo-3-12"], "Title", "Body", organization_id=3)
    assert ok is True
    assert captured["app_id"] == "veewash-app"
    refused, refuse_err, _note_id = send_push_to_external_user_ids(["lo-1-4"], "Title", "Body", organization_id=3)
    assert refused is False and refuse_err
    monkeypatch.delenv("ONESIGNAL_REST_API_KEY_WASHPRO", raising=False)
    assert push_credentials(1) == (None, None)
    assert push_credentials(3) == ("veewash-app", "veewash-key")
