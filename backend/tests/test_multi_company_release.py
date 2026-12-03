"""Isolation rules for the shared Laundry Ops platform."""

from __future__ import annotations

from backend.onesignal_client import scoped_external_ids, send_push_broadcast_subscribed
from backend.tenant_entitlements import (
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
