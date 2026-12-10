"""Missing-session employees stay in review and do not get an approval record."""

from datetime import date

from backend.management_wf_lifecycle_bulk import load_shared_bag_timelines
from backend.rinse_performance_folder_publisher import (
    approve_folder_employee_day,
    attach_publication_status_to_day,
    exclude_folder_employee_day,
    include_folder_employee_day,
)
from backend.supervisor_portal.service import assemble_supervisor_day


DAY = date(2026, 12, 9)
UMAR = {
    "employee": "Muhammad Umar",
    "user_id": 66,
    "missing_session": True,
    "sessions": [],
    "review_orders_completed": 3,
    "review_total_pre_lbs": 63.40,
    "orders_completed": 0,
    "total_pre_lbs": 0,
    "performance_hours": None,
    "session_hours": None,
    "lbs_per_hour": None,
}


def _day():
    return {
        "selected_date_et": DAY.isoformat(),
        "employees": [dict(UMAR)],
        "sessions": [],
        "summary": {
            "orders_completed": 186,
            "total_pre_lbs": 4335.30,
            "total_hours": 103.7734,
        },
    }


def test_missing_session_exclude_does_not_write_a_record(monkeypatch):
    monkeypatch.setattr(
        "backend.rinse_performance_folder_publisher.build_day_folder_performance",
        lambda *a, **k: _day(),
    )
    called = {"n": 0}

    def _exclude(*a, **k):
        called["n"] += 1
        return {"ok": True}

    monkeypatch.setattr(
        "backend.rinse_performance_approvals.exclude_session_publication",
        _exclude,
    )
    out = exclude_folder_employee_day(
        object(), 3, selected_date_et=DAY, employee_user_id=66, employee_name="Muhammad Umar"
    )
    assert out["ok"] is False
    assert out["status"] == "missing_session_not_excludable"
    assert out["day_publication_status"] == "MISSING_SESSION"
    assert called["n"] == 0


def test_missing_session_approve_and_include_do_not_succeed(monkeypatch):
    monkeypatch.setattr(
        "backend.rinse_performance_folder_publisher.build_day_folder_performance",
        lambda *a, **k: _day(),
    )
    approved = approve_folder_employee_day(
        object(), 3, selected_date_et=DAY, employee_user_id=66, employee_name="Muhammad Umar"
    )
    assert approved["ok"] is False
    assert approved["status"] == "missing_session_not_approvable"
    included = include_folder_employee_day(
        object(), 3, employee_user_id=66, employee_name="Muhammad Umar", session_ids=[]
    )
    assert included["ok"] is False
    assert included["status"] == "session_ids_required"


def test_attach_keeps_review_production_out_of_approved_totals(monkeypatch):
    day = _day()

    def _map(cursor, organization_id, *, role_key, session_ids):
        assert session_ids == []
        return {}

    monkeypatch.setattr(
        "backend.rinse_performance_folder_publisher.approval_status_map",
        _map,
    )
    monkeypatch.setattr(
        "backend.rinse_performance_employee_day.apply_publication_and_day_metrics",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "backend.rinse_performance_folder_publisher.get_folder_benchmark",
        lambda *a, **k: 0,
    )
    attach_publication_status_to_day(object(), 3, day)
    emp = day["employees"][0]
    assert emp["day_publication_status"] == "MISSING_SESSION"
    assert emp["review_orders_completed"] == 3
    assert emp["review_total_pre_lbs"] == 63.40
    assert emp["orders_completed"] == 0
    assert emp["performance_hours"] is None
    assert day["summary"]["orders_completed"] == 186
    assert day["summary"]["total_pre_lbs"] == 4335.30


def test_supervisor_shows_review_production_without_approved_hours():
    day = _day()
    day["employees"][0]["day_publication_status"] = "MISSING_SESSION"
    payload = assemble_supervisor_day(
        selected_date=DAY,
        completed=[],
        day=day,
        adjustments=[],
        auto_approval_threshold=100,
        scoring_target=None,
        auto_approve_enabled=False,
    )
    emp = payload["employees"][0]
    assert emp["employee"] == "Muhammad Umar"
    assert emp["missing_session"] is True
    assert emp["review_bags"] == 3
    assert emp["review_pounds"] == 63.40
    assert emp["bags"] == 0
    assert emp["eligible_hours"] in (None, 0)
    assert emp["reported_rate"] is None
    assert emp["excluded"] is False


def test_shared_timeline_query_uses_the_epoch_fence(monkeypatch):
    captured = {}

    class Cur:
        def execute(self, sql, params=None):
            captured["sql"] = sql
            captured["params"] = params

        def fetchall(self):
            return []

    monkeypatch.setattr(
        "backend.management_wf_lifecycle_bulk.table_exists",
        lambda cursor, name: True,
    )
    monkeypatch.setattr(
        "backend.wf_ops_reset_epoch.epoch_sql_predicate",
        lambda cursor, organization_id, column="scanned_at_parsed": (
            f" AND `{column}` >= %s",
            (date(2026, 1, 1),),
        ),
    )
    load_shared_bag_timelines(Cur(), 3, ["ABCD"])
    assert "scanned_at_parsed IS NOT NULL" in captured["sql"]
    assert "`scanned_at_parsed` >= %s" in captured["sql"]
    assert captured["params"][-1] == date(2026, 1, 1)


def test_timeline_keeps_the_cycle_boundary_and_drops_the_next_cycle(monkeypatch):
    from datetime import datetime

    boundary = datetime(2026, 12, 3, 8, 0, 0)
    later = datetime(2026, 12, 8, 9, 0, 0)
    kept = {
        "bag_id": "ABCD",
        "purpose": "weight-entry",
        "scanned_at_parsed": boundary,
        "id": 1,
    }
    dropped = {
        "bag_id": "ABCD",
        "purpose": "weight-entry",
        "scanned_at_parsed": later,
        "id": 2,
    }

    class Cur:
        def __init__(self):
            self.sql = ""
            self.params = ()

        def execute(self, sql, params=None):
            self.sql = sql
            self.params = params

        def fetchall(self):
            return [kept, dropped]

    monkeypatch.setattr(
        "backend.management_wf_lifecycle_bulk.table_exists",
        lambda cursor, name: True,
    )
    monkeypatch.setattr(
        "backend.wf_ops_reset_epoch.epoch_sql_predicate",
        lambda cursor, organization_id, column="scanned_at_parsed": ("", ()),
    )
    cursor = Cur()
    timelines = load_shared_bag_timelines(
        cursor, 3, ["ABCD"], not_after_by_bag={"ABCD": boundary}
    )
    assert "scanned_at_parsed <= %s" in cursor.sql
    assert cursor.params[-1] == boundary
    assert timelines["ABCD"] == [kept]
