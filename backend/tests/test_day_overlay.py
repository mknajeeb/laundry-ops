from backend.supervisor_portal.day_overlay import overlay_session_decision
from backend.supervisor_portal.service import assemble_supervisor_day
from datetime import date


def _session(session_id, status, hours, pounds, bags):
    return {
        "session_id": session_id,
        "start_time": "2026-12-29 08:00:00",
        "end_time": "2026-12-29 10:00:00",
        "publication_status": status,
        "orders_completed": bags,
        "performance_hours": hours,
        "session_hours": hours,
        "total_pre_lbs": pounds,
        "lbs_per_hour": round(pounds / hours, 4),
        "orders": [{"bag_id": f"{session_id}-BAG", "pre_lbs": pounds}],
        "publication": {"status": status},
    }


def _day():
    folder = {
        "employees": [
            {
                "employee": "Amna",
                "user_id": 21,
                "sessions": [
                    _session("S1", "APPROVED", 2, 80, 1),
                    _session("S2", "UNAPPROVED", 1, 40, 1),
                ],
            }
        ]
    }
    completed = [
        {"bag_id": "S1-BAG", "pounds": 80, "completion_at": "2026-12-29 09:00:00"},
        {"bag_id": "S2-BAG", "pounds": 40, "completion_at": "2026-12-29 10:30:00"},
    ]
    payload = assemble_supervisor_day(
        selected_date=date(2026, 12, 29),
        completed=completed,
        day=folder,
        adjustments=[],
        auto_approval_threshold=40,
    )
    payload["adjustments"] = []
    payload["rinse_reporting"] = {"publication_status": "draft"}
    for employee in payload["employees"]:
        employee["rinse_adjustment_percent"] = 0
        employee["payroll_name"] = "Amna Yousaf"
    return payload


def test_approve_overlay_moves_pending_session_into_approved_totals():
    day = _day()
    assert day["pending_session_count"] == 1
    updated = overlay_session_decision(day, "S2", "approve")
    session = updated["employees"][0]["sessions"][1]
    assert session["publication_status"] == "APPROVED"
    assert updated["pending_session_count"] == 0
    assert updated["approved_productivity"]["approved_bags"] == 2
    assert updated["employees"][0]["reported_rate"] == 40
    assert updated["employees"][0]["payroll_name"] == "Amna Yousaf"
    assert updated["rinse_reporting"]["publishing_enabled"] is False


def test_exclude_overlay_keeps_completed_bags_and_drops_approved_rate():
    day = _day()
    updated = overlay_session_decision(day, "S1", "exclude")
    assert updated["approved_productivity"]["excluded_bags"] == 1
    assert updated["volume"]["completed_bags"] == 2
    assert updated["employees"][0]["sessions"][0]["publication_status"] == "EXCLUDED"
