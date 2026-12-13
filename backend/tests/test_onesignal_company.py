"""Each company must dispatch on its own OneSignal application."""

from backend.notification_routes import company_notification_brand
from backend.onesignal_client import (
    WASHPRO_ONESIGNAL_APP_ID,
    company_for_organization,
    push_credentials,
    send_push_to_external_user_ids,
)


def test_notification_brand_comes_from_the_company_record():
    assert company_notification_brand("Washpro") == "Washpro"
    assert company_notification_brand("VeeWash") == "VeeWash"
    assert company_notification_brand("  ") == "Notification"
    assert "VeeWash" not in company_notification_brand(None)


def test_washpro_does_not_send_on_the_veewash_app(monkeypatch):
    monkeypatch.setenv("ONESIGNAL_WASHPRO_ORG_IDS", "1")
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "1")
    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")
    monkeypatch.setenv("ONESIGNAL_APP_ID_WASHPRO", "washpro-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY_WASHPRO", "washpro-key")

    assert company_for_organization(1) == "washpro"
    assert company_for_organization(3) == "veewash"
    assert push_credentials(1)[0] == "washpro-app"
    assert push_credentials(3)[0] == "veewash-app"
    assert push_credentials(1)[0] != push_credentials(3)[0]


def test_washpro_dispatch_stays_off_until_enabled(monkeypatch):
    monkeypatch.setenv("ONESIGNAL_WASHPRO_ORG_IDS", "1")
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "0")
    monkeypatch.setenv("ONESIGNAL_APP_ID_WASHPRO", WASHPRO_ONESIGNAL_APP_ID)
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY_WASHPRO", "washpro-key")
    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")
    assert push_credentials(1) == (None, None)
    assert push_credentials(3) == ("veewash-app", "veewash-key")


def test_missing_washpro_credentials_do_not_fall_back(monkeypatch):
    monkeypatch.setenv("ONESIGNAL_WASHPRO_ORG_IDS", "1")
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "1")
    monkeypatch.delenv("ONESIGNAL_APP_ID_WASHPRO", raising=False)
    monkeypatch.delenv("ONESIGNAL_REST_API_KEY_WASHPRO", raising=False)
    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")

    assert push_credentials(1) == (None, None)
    assert push_credentials(3)[0] == "veewash-app"


def test_a_mismatched_washpro_app_id_does_not_send(monkeypatch):
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "true")
    monkeypatch.setenv("ONESIGNAL_APP_ID_WASHPRO", "not-the-washpro-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY_WASHPRO", "washpro-key")
    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    assert push_credentials(1) == (None, None)
    ok, err, note_id = send_push_to_external_user_ids(["lo-1-4"], "Title", "Body", organization_id=1)
    assert note_id is None
    assert ok is False
    assert "WASHPRO" in (err or "")
    assert push_credentials(3) == (None, None)


def test_an_unconfigured_company_does_not_inherit_credentials(monkeypatch):
    monkeypatch.setenv("ONESIGNAL_WASHPRO_ORG_IDS", "1")
    monkeypatch.setenv("ONESIGNAL_VEEWASH_ORG_IDS", "3")
    monkeypatch.setenv("ONESIGNAL_APP_ID", "veewash-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY", "veewash-key")
    monkeypatch.setenv("ONESIGNAL_APP_ID_WASHPRO", "washpro-app")
    monkeypatch.setenv("ONESIGNAL_REST_API_KEY_WASHPRO", "washpro-key")
    monkeypatch.setenv("ONESIGNAL_WASHPRO_DISPATCH", "1")

    assert company_for_organization(9) == ""
    assert company_for_organization(None) == ""
    assert push_credentials(9) == (None, None)
    assert push_credentials(1)[0] == "washpro-app"
    assert push_credentials(3)[0] == "veewash-app"
