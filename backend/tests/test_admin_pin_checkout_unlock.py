"""Administrator PIN launcher must open granted modules with the hub session.

A raw PIN still cannot mint an administrator session.
"""

from unittest.mock import MagicMock

from backend.app import app
from backend.employee_mobile_pin_access import admin_may_open_pin_module


def _client():
    return app.test_client()


def _patch_hub_unlock(monkeypatch, *, roles):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchone.return_value = {
        "id": 5,
        "username": "Muhammad",
        "display_name": "Muhammad Najeeb",
        "active": 1,
        "organization_id": 1,
        "organization_slug": "washpro",
        "organization_name": "Washpro",
        "organization_logo_url": None,
    }
    monkeypatch.setattr("backend.app.get_db", lambda: conn)
    monkeypatch.setattr("backend.app.payroll_profiles_active", lambda _conn: True)
    monkeypatch.setattr("backend.app.table_has_column", lambda *_a, **_k: True)
    monkeypatch.setattr("backend.app.table_exists", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "backend.app._org_logo_select_sql",
        lambda _cursor: "NULL AS organization_logo_url",
    )
    monkeypatch.setattr("backend.app.fetch_user_roles", lambda *_a, **_k: list(roles))
    monkeypatch.setattr(
        "backend.employee_pin_hub.verify_hub_session_token",
        lambda _token: {"employee_id": 5, "organization_id": 1},
    )
    monkeypatch.setattr(
        "backend.employee_mobile_pin_access.assert_optional_pin_hub_module",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "backend.checkout_accountability.tag_pin_unlock_session",
        lambda *_a, **_k: None,
    )
    return conn


def test_named_modules_are_the_only_admin_hub_sessions():
    assert admin_may_open_pin_module("checkout") is True
    assert admin_may_open_pin_module("inventory") is True
    assert admin_may_open_pin_module("team_status") is True
    assert admin_may_open_pin_module("") is False
    assert admin_may_open_pin_module("clock") is False


def test_admin_hub_session_opens_checkout(monkeypatch):
    _patch_hub_unlock(
        monkeypatch,
        roles=["ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"],
    )
    resp = _client().post(
        "/auth/attendance-pin-unlock",
        json={
            "organization_slug": "washpro",
            "hub_token": "already-authenticated-hub",
            "pin_hub_module": "checkout",
        },
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["token"]
    assert body["user"]["id"] == 5
    assert "ADMIN" in body["user"]["roles"]
    assert body["user"]["organization_slug"] == "washpro"


def test_admin_hub_session_without_a_module_stays_rejected(monkeypatch):
    _patch_hub_unlock(monkeypatch, roles=["ADMIN"])
    resp = _client().post(
        "/auth/attendance-pin-unlock",
        json={
            "organization_slug": "washpro",
            "hub_token": "already-authenticated-hub",
        },
    )
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "Invalid PIN"


def test_admin_raw_pin_cannot_mint_a_session(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        {
            "id": 5,
            "username": "Muhammad",
            "display_name": "Muhammad Najeeb",
            "active": 1,
            "organization_id": 1,
            "organization_slug": "washpro",
            "organization_name": "Washpro",
            "attendance_pin_hash": "hash",
        }
    ]
    monkeypatch.setattr("backend.app.get_db", lambda: conn)
    monkeypatch.setattr("backend.app.payroll_profiles_active", lambda _conn: True)
    monkeypatch.setattr("backend.app.table_has_column", lambda *_a, **_k: True)
    monkeypatch.setattr("backend.app.table_exists", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "backend.app._org_logo_select_sql",
        lambda _cursor: "NULL AS organization_logo_url",
    )
    monkeypatch.setattr(
        "backend.app.fetch_user_roles",
        lambda *_a, **_k: ["ADMIN", "SUPER_ADMIN"],
    )
    monkeypatch.setattr("backend.app.verify_password", lambda *_a, **_k: True)

    resp = _client().post(
        "/auth/attendance-pin-unlock",
        json={"organization_slug": "washpro", "pin": "1234", "pin_hub_module": "checkout"},
    )
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "Invalid PIN"
