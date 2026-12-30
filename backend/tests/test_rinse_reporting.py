from backend.rinse_partner_access import rinse_partner_performance_enabled
from backend.supervisor_portal.rinse_reporting import (
    adjusted_reporting_rate,
    attach_rinse_reporting,
    preview_dataset,
    refuse_publish,
    validate_percent,
)


class _Cursor:
    def __init__(self, adjustments=None, publication=None):
        self.adjustments = adjustments or []
        self.publication = publication
        self._rows = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        if "FROM rinse_reporting_adjustments" in text:
            self._rows = list(self.adjustments)
        elif "FROM rinse_reporting_publications" in text:
            self._rows = [self.publication] if self.publication else []
        else:
            self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_percentage_changes_only_the_reporting_rate():
    assert adjusted_reporting_rate(40, 10) == 44
    assert adjusted_reporting_rate(40, -25) == 30
    assert adjusted_reporting_rate(None, 10) is None


def test_employee_adjustment_replaces_the_bulk_percent(monkeypatch):
    monkeypatch.setattr("backend.supervisor_portal.rinse_reporting.table_exists", lambda cursor, name: True)
    payload = {
        "date_et": "2026-12-29",
        "pending_session_count": 1,
        "reconciliation": {"categories": {"outside_session": 2}},
        "employees": [
            {"user_id": 19, "employee": "Jennifer", "reported_rate": 33.0, "calculated_rate": 33.0, "internal_rate": None},
            {"user_id": 7, "employee": "Amna", "reported_rate": 40.0, "calculated_rate": 41.0, "internal_rate": 38},
        ],
    }
    cursor = _Cursor(
        adjustments=[
            {"id": 1, "employee_user_id": None, "percent": 5, "reason": "Bulk"},
            {"id": 2, "employee_user_id": 19, "percent": -10, "reason": "Jennifer"},
        ]
    )
    attach_rinse_reporting(cursor, 3, __import__("datetime").date(2026, 12, 29), payload)
    jennifer, amna = payload["employees"]
    assert jennifer["reported_rate"] == 33.0
    assert jennifer["calculated_rate"] == 33.0
    assert jennifer["rinse_adjustment_percent"] == -10
    assert jennifer["rinse_reporting_rate"] == 29.7
    assert amna["reported_rate"] == 40.0
    assert amna["internal_rate"] == 38
    assert amna["rinse_adjustment_percent"] == 5
    assert amna["rinse_reporting_rate"] == 42.0
    assert payload["rinse_reporting"]["publishing_enabled"] is False
    assert payload["rinse_reporting"]["exception_count"] == 3


def test_preview_omits_payroll_and_marks_adjusted_rates(monkeypatch):
    monkeypatch.setattr("backend.supervisor_portal.rinse_reporting.table_exists", lambda cursor, name: True)
    payload = {
        "date_et": "2026-12-29",
        "employees": [
            {
                "user_id": 19,
                "employee": "Jennifer",
                "payroll_name": "Jennifer Farfan",
                "reported_rate": 33.0,
                "rinse_adjustment_percent": -10,
                "rinse_reporting_rate": 29.7,
                "rinse_reporting_adjusted": True,
                "rinse_publication_status": "draft",
                "pay_rate": 17,
            }
        ],
        "rinse_reporting": {"publication_status": "draft", "exceptions": []},
    }
    preview = preview_dataset(payload)
    assert preview["employees"][0]["employee"] == "Jennifer Farfan"
    assert preview["employees"][0]["adjusted"] is True
    assert "pay_rate" not in preview["employees"][0]
    assert preview["publishing_enabled"] is False


def test_publish_stays_disabled_and_partner_access_stays_off():
    refused = refuse_publish()
    assert refused["ok"] is False
    assert refused["publishing_enabled"] is False
    assert rinse_partner_performance_enabled() is False


def test_adjustment_requires_a_rationale():
    try:
        validate_percent({"percent": 5})
    except ValueError as exc:
        assert "rationale" in str(exc)
    else:
        raise AssertionError("missing rationale should fail")
