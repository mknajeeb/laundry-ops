"""Release gates for the December 10 People save and notification failures.

A green build or a healthy /health response is not approval to ship.
"""

from datetime import datetime
from pathlib import Path

from backend.employee_mobile_pin_access import (
    PEOPLE_MOBILE_PIN_ACCESS_KEYS,
    mobile_pin_access_grants_from_body,
)
from backend.push_devices import (
    MemoryDeviceStore,
    blocked_subscription_ids_from,
    legacy_delivery_plan,
    register_device,
)

PHONE = "266c8207-0000-4000-8000-000000000001"
OTHER = "5eb2f9b1-0000-4000-8000-000000000002"


def _register(store, user_id, subscription_id, device_class=""):
    return register_device(
        store,
        {
            "organization_id": 3,
            "user_id": user_id,
            "subscription_id": subscription_id,
            "installation_id": "33333333-3333-4333-8333-333333333333",
            "platform": "ios",
            "opted_in": True,
            "permission": "granted",
            "provider_sync": "confirmed",
            "source": "pin_login",
            "now": datetime(2026, 12, 10, 10, 14, 0),
            "employee_active": True,
            "device_class": device_class,
        },
        employee_name="employee",
    )


def test_inherited_allow_and_deny_survive_a_mobile_pin_save():
    base = {key: False for key in PEOPLE_MOBILE_PIN_ACCESS_KEYS}
    inherited = mobile_pin_access_grants_from_body({**base, "issues": None})
    allow = mobile_pin_access_grants_from_body({**base, "issues": True})
    deny = mobile_pin_access_grants_from_body({**base, "issues": False})
    untouched = mobile_pin_access_grants_from_body(base)
    assert inherited["issues"] is None
    assert allow["issues"] is True
    assert deny["issues"] is False
    assert "issues" not in untouched


def test_mobile_pin_grants_do_not_carry_other_people_sections():
    grants = mobile_pin_access_grants_from_body(
        {key: True for key in PEOPLE_MOBILE_PIN_ACCESS_KEYS} | {"issues": True, "roles": ["ADMIN"]}
    )
    assert "roles" not in grants
    assert set(grants) == set(PEOPLE_MOBILE_PIN_ACCESS_KEYS) | {"issues"}


def test_shared_phone_returns_to_the_signed_in_employee_and_stays_off_the_previous_one():
    store = MemoryDeviceStore()
    _register(store, 23, PHONE, "shared_operational")
    _register(store, 60, PHONE, "shared_operational")
    _register(store, 23, PHONE, "shared_operational")
    assert store.rows[PHONE]["user_id"] == 23
    assert store.rows[PHONE]["device_class"] == "shared_operational"
    assert store.rows[PHONE]["status"] == "active"
    current = blocked_subscription_ids_from(store.list_for_user(3, 23), store.events, 3, 23)
    previous = blocked_subscription_ids_from(store.list_for_user(3, 60), store.events, 3, 60)
    assert current == []
    assert previous == [PHONE]
    plan = legacy_delivery_plan(previous, "ok", [PHONE, OTHER])
    assert plan["mode"] == "subscriptions"
    assert plan["subscription_ids"] == [OTHER]
    clear = legacy_delivery_plan(current, "ok", [PHONE, OTHER])
    assert clear["mode"] == "external"


def test_personal_phone_stays_with_its_owner():
    store = MemoryDeviceStore()
    _register(store, 23, PHONE, "personal_employee")
    held = _register(store, 60, PHONE, "personal_employee")
    assert held["status"] == "held"
    assert held["linked"] is False
    assert store.rows[PHONE]["user_id"] == 23
    assert store.rows[PHONE]["device_class"] == "personal_employee"


def test_unclassified_phone_does_not_transfer_ownership():
    store = MemoryDeviceStore()
    _register(store, 23, PHONE, "")
    held = _register(store, 60, PHONE, "personal_employee")
    assert held["status"] == "held"
    assert held["linked"] is False
    assert store.rows[PHONE]["user_id"] == 23
    assert store.rows[PHONE].get("device_class") in ("", None)


def test_current_owner_can_classify_an_unclassified_phone():
    store = MemoryDeviceStore()
    second = "266c8207-0000-4000-8000-000000000003"
    _register(store, 23, PHONE, "")
    personal = _register(store, 23, PHONE, "personal_employee")
    assert personal["linked"] is True
    assert store.rows[PHONE]["user_id"] == 23
    assert store.rows[PHONE]["device_class"] == "personal_employee"
    _register(store, 23, second, "")
    shared = _register(store, 23, second, "shared_operational")
    assert shared["linked"] is True
    assert store.rows[second]["user_id"] == 23
    assert store.rows[second]["device_class"] == "shared_operational"
    blocked = _register(store, 60, PHONE, "shared_operational")
    assert blocked["status"] == "held"
    assert store.rows[PHONE]["user_id"] == 23
    assert store.rows[PHONE]["device_class"] == "personal_employee"


def test_another_company_device_does_not_change_this_company_plan():
    rows = [
        {
            "organization_id": 1,
            "user_id": 23,
            "subscription_id": PHONE,
            "status": "revoked",
        }
    ]
    assert blocked_subscription_ids_from(rows, [], 3, 23) == []


def test_unknown_provider_list_holds_instead_of_sending_to_a_blocked_phone():
    plan = legacy_delivery_plan([PHONE], "unknown", None)
    assert plan["mode"] == "hold"
    assert plan["subscription_ids"] == []


def test_release_workflows_require_these_gates():
    api = Path(".github/workflows/main_laundryops-api.yml").read_text(encoding="utf-8")
    swa = Path(".github/workflows/azure-static-web-apps-zealous-bay-0fb502610.yml").read_text(
        encoding="utf-8"
    )
    assert "test_employee_break_report_release_gate.py" in api
    assert "test_people_and_notification_release_gate.py" in api
    assert "test_push_devices.py" in api
    assert "employeeReleaseGates.test.js" in swa
    assert "peopleSaveReleaseGate.test.js" in swa
