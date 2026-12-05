"""HR profile saves must keep notes out of JSON columns."""

import json

from backend.hr_compliance import _notes_for_db, hr_extended_profile_update
from backend.ta_helpers import profile_save_failure, redact_profile_audit


def test_plain_notes_are_not_bound_to_work_json():
    parts, params = hr_extended_profile_update(
        {
            "preferred_name": "Gloria",
            "date_of_birth": "1980-01-02",
            "alternate_phone": None,
            "notes": "note",
        },
        {
            "emergency_contacts_json": [{"name": "A", "phone": "2125550100"}],
            "work_json": {"city": "NY"},
        },
        (
            "emergency_contacts_json",
            "work_json",
            "compliance_ack_json",
        ),
    )
    assert parts == [
        "preferred_name = %s",
        "date_of_birth = %s",
        "alternate_phone = %s",
        "notes = %s",
        "emergency_contacts_json = %s",
        "work_json = %s",
        "updated_at = NOW()",
    ]
    assert params[3] == "note"
    assert json.loads(params[4])[0]["name"] == "A"
    assert json.loads(params[5])["city"] == "NY"
    assert "note" not in params[4:]


def test_omitted_json_columns_are_left_unchanged():
    parts, params = hr_extended_profile_update(
        {"preferred_name": None, "date_of_birth": None, "alternate_phone": None, "notes": None},
        {"work_json": {"ok": True}},
        ("emergency_contacts_json", "work_json"),
    )
    assert "emergency_contacts_json = %s" not in parts
    assert parts[-2] == "work_json = %s"
    assert json.loads(params[-1]) == {"ok": True}


def test_json_array_notes_are_stored_as_text():
    stored = _notes_for_db([{"name": "Pat", "phone": "2125550199"}])
    assert isinstance(stored, str)
    assert json.loads(stored)[0]["name"] == "Pat"
    assert _notes_for_db("locker 4") == "locker 4"


def test_save_error_hides_database_text():
    from flask import Flask

    app = Flask(__name__)
    with app.app_context():
        resp, code = profile_save_failure(
            "hr",
            Exception("DataError 3140 Invalid JSON text in password column"),
        )
    assert code == 500
    body = resp.get_json()
    assert body["code"] == "profile_save_failed"
    assert body["error"] == "The HR profile could not be saved."
    assert "3140" not in body["error"]
    assert "password" not in body["error"]


def test_audit_payload_redacts_secrets():
    out = redact_profile_audit(
        {
            "password": "secret",
            "first_name": "A",
            "attendance_pin": "1234",
            "work_json": {"i9": {"ssn": "123"}, "direct_deposit": {"bank_account": "999", "bank_routing": "021"}},
        }
    )
    assert out["password"] == "<redacted>"
    assert out["attendance_pin"] == "<redacted>"
    assert out["first_name"] == "A"
    assert out["work_json"]["i9"]["ssn"] == "<redacted>"
    assert out["work_json"]["direct_deposit"]["bank_account"] == "<redacted>"
    assert out["work_json"]["direct_deposit"]["bank_routing"] == "<redacted>"
