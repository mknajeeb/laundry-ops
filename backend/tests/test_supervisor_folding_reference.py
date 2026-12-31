from datetime import date, datetime

from backend.rinse_folding_exception_rules import parse_exception_rules_payload
from backend.supervisor_portal.folding_reference import (
    _apply_minutes_per_pound,
    _apply_net_durations,
    _mark_overlaps,
    pair_bag_duration,
    reference_metrics,
)


_EVENT_ID = 0


def _event(purpose, stamp, rack=None):
    global _EVENT_ID
    _EVENT_ID += 1
    parsed = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    return {"id": _EVENT_ID, "scan_index": _EVENT_ID, "bag_id": "BAG1", "purpose": purpose, "rack": rack, "scanned_at_parsed": parsed}


def test_pairs_folder_start_with_the_first_clean_scan():
    paired = pair_bag_duration(
        [
            _event("complete-cleaning", "2026-12-29 17:05:00", "Folding-10-VW"),
            _event("move-bag", "2026-12-29 17:18:00", "VeeWash Clean"),
        ],
        min_seconds=600,
        max_seconds=14400,
        selected_date=date(2026, 12, 29),
        bag_id="BAG1",
    )
    assert paired["valid"] is True
    assert paired["duration_seconds"] == 780
    assert paired["flags"] == []


def test_missing_start_is_not_invented():
    paired = pair_bag_duration(
        [_event("move-bag", "2026-12-29 17:18:00", "VeeWash Clean")],
        min_seconds=600,
        max_seconds=14400,
        selected_date=date(2026, 12, 29),
        bag_id="BAG1",
    )
    assert paired["start_at"] is None
    assert paired["valid"] is False
    assert "missing_start" in paired["flags"]


def test_short_duration_is_flagged_and_left_out_of_reference_totals():
    paired = pair_bag_duration(
        [
            _event("garments-reviewed", "2026-12-29 10:00:00"),
            _event("move-bag", "2026-12-29 10:04:00", "VeeWash Clean"),
        ],
        min_seconds=600,
        max_seconds=14400,
        selected_date=date(2026, 12, 29),
        bag_id="BAG1",
    )
    assert "implausible" in paired["flags"]
    assert paired["threshold_violation"]["bound"] == "minimum"
    assert paired["threshold_violation"]["threshold_minutes"] == 10
    assert paired["threshold_violation"]["basis"] == "absolute_duration"
    metrics = reference_metrics([{**paired, "pounds": 20}])
    assert metrics["valid_bags"] == 0
    assert metrics["reference_only"] is True
    assert metrics["average_minutes_per_pound"] is None


def test_weighted_minutes_per_pound_uses_valid_bags_only():
    metrics = reference_metrics([
        {"valid": True, "pounds": 10, "duration_seconds": 600, "flags": []},
        {"valid": True, "pounds": 30, "duration_seconds": 1800, "flags": []},
        {"valid": False, "pounds": 50, "duration_seconds": 120, "flags": ["implausible"]},
    ])
    assert metrics["valid_bags"] == 2
    assert metrics["valid_pounds"] == 40
    assert metrics["elapsed_minutes"] == 40
    assert metrics["weighted_minutes_per_pound"] == 1
    assert metrics["reference_lbs_per_hour"] == 60
    assert metrics["excluded_bags"] == 1
    assert metrics["average_bag_speed"] == 60
    assert metrics["average_minutes_per_bag"] == 20
    assert metrics["average_minutes_per_pound"] == 1
    assert metrics["aggregate_scan_speed"] == 60
    assert metrics["aggregate_bag_duration_speed"] == 60
    assert metrics["labor_scan_speed"] is None


def test_overlapping_bags_keep_individual_rates_and_labor_speed_counts_time_once():
    rows = [
        {"bag_id": "A", "employee": "Ada", "valid": True, "pounds": 20, "duration_seconds": 3600, "start_at": "2026-12-31 10:00:00", "completion_at": "2026-12-31 11:00:00", "flags": []},
        {"bag_id": "B", "employee": "Ada", "valid": True, "pounds": 20, "duration_seconds": 3600, "start_at": "2026-12-31 10:30:00", "completion_at": "2026-12-31 11:30:00", "flags": []},
    ]
    metrics = reference_metrics(rows)
    assert metrics["average_bag_speed"] == 20
    assert metrics["aggregate_bag_duration_speed"] == 20
    assert metrics["labor_scan_speed"] == 26.67
    assert metrics["labor_minutes"] == 90


def test_minutes_per_pound_rules_stay_off_until_enabled():
    rules = parse_exception_rules_payload({})
    assert rules.rule_min_minutes_per_pound_enabled is False
    assert rules.rule_max_minutes_per_pound_enabled is False
    row = {"valid": True, "pounds": 35.8, "duration_seconds": 660, "flags": [], "threshold_violation": None}
    _apply_minutes_per_pound(row, rules)
    assert row["valid"] is True
    assert row["flags"] == []
    enabled = parse_exception_rules_payload({"rule_min_minutes_per_pound_enabled": True, "min_minutes_per_pound": 0.4})
    _apply_minutes_per_pound(row, enabled)
    assert row["valid"] is False
    assert row["threshold_violation"]["basis"] == "minutes_per_pound"
    assert row["threshold_violation"]["bound"] == "minimum"


def test_net_duration_deducts_overlapping_non_folding_time_once(monkeypatch):
    start = datetime(2026, 12, 31, 12, 55, 0)
    end = datetime(2026, 12, 31, 13, 40, 0)
    rows = [{
        "bag_id": "A9ZS74ZCER",
        "employee": "Aserisa Salazar",
        "duration_seconds": 2700,
        "start_at": "2026-12-31 12:55:00",
        "completion_at": "2026-12-31 13:40:00",
        "valid": True,
        "flags": [],
    }]
    monkeypatch.setattr(
        "backend.supervisor_portal.folding_reference.load_identity_maps",
        lambda cursor, org: {"by_rinse": {"aserisa salazar": 9}, "by_user": {9: ["Aserisa Salazar"]}, "ambiguous_rinse": []},
    )
    monkeypatch.setattr(
        "backend.supervisor_portal.folding_reference.user_id_for_rinse_name",
        lambda maps, name: 9,
    )
    monkeypatch.setattr(
        "backend.management_wf_folder_performance.load_day_job_segments_by_user",
        lambda *args, **kwargs: {9: [{"shift_session_id": 1}]},
    )
    monkeypatch.setattr(
        "backend.management_wf_folder_performance._load_non_folding_intervals",
        lambda *args, **kwargs: {9: [
            (datetime(2026, 12, 31, 13, 0, 0), datetime(2026, 12, 31, 13, 20, 0)),
            (datetime(2026, 12, 31, 13, 10, 0), datetime(2026, 12, 31, 13, 27, 37)),
        ]},
    )
    _apply_net_durations(None, 3, date(2026, 12, 31), rows)
    assert rows[0]["raw_duration_seconds"] == 2700
    assert rows[0]["duration_seconds"] == 2700
    assert rows[0]["non_folding_deduction_seconds"] == 1657
    assert rows[0]["net_duration_seconds"] == 1043
    assert rows[0]["valid"] is True


def test_earlier_cycle_scans_are_not_used_for_the_selected_day():
    paired = pair_bag_duration(
        [
            _event("complete-cleaning", "2026-10-20 15:38:00", "Folding-1-VW"),
            _event("move-bag", "2026-10-20 15:56:00", "VeeWash Clean"),
            _event("sent-to-vendor", "2026-12-28 08:00:00"),
            _event("complete-cleaning", "2026-12-29 10:00:00", "Folding-2-VW"),
            _event("move-bag", "2026-12-29 10:18:00", "VeeWash Clean"),
        ],
        min_seconds=600,
        max_seconds=14400,
        selected_date=date(2026, 12, 29),
        bag_id="BAG1",
    )
    assert paired["start_at"] == "2026-12-29 10:00:00"
    assert paired["completion_at"] == "2026-12-29 10:18:00"
    assert paired["duration_seconds"] == 1080


def test_overlap_compares_only_distinct_bags_for_the_same_employee():
    rows = [
        {"bag_id": "A", "employee": "Evelin", "valid": True, "start_at": "2026-12-31 08:58:00", "completion_at": "2026-12-31 09:34:00", "flags": [], "overlap_with": []},
        {"bag_id": "B", "employee": "Evelin", "valid": True, "start_at": "2026-12-31 09:36:00", "completion_at": "2026-12-31 10:05:00", "flags": [], "overlap_with": []},
        {"bag_id": "C", "employee": "Evelin", "valid": True, "start_at": "2026-12-31 10:06:00", "completion_at": "2026-12-31 10:22:00", "flags": [], "overlap_with": []},
        {"bag_id": "D", "employee": "Ada", "valid": True, "start_at": "2026-12-31 09:00:00", "completion_at": "2026-12-31 09:40:00", "flags": [], "overlap_with": []},
        {"bag_id": "E", "employee": "Evelin", "valid": True, "start_at": "2026-12-31 10:20:00", "completion_at": "2026-12-31 10:40:00", "flags": [], "overlap_with": []},
    ]
    _mark_overlaps(rows)
    assert rows[0]["flags"] == []
    assert rows[1]["flags"] == []
    assert "overlapping" in rows[2]["flags"]
    assert rows[3]["flags"] == []
    assert rows[2]["overlap_with"][0]["bag_id"] == "E"
    assert rows[2]["overlap_with"][0]["overlap_seconds"] == 120


def test_missing_completion_does_not_invent_a_verified_end():
    paired = pair_bag_duration(
        [_event("garments-reviewed", "2026-12-31 13:11:00")],
        min_seconds=600,
        max_seconds=14400,
        selected_date=date(2026, 12, 31),
        bag_id="4MZZ7YATUT",
    )
    assert paired["start_at"] == "2026-12-31 13:11:00"
    assert paired["completion_at"] is None
    assert paired["verified_completion"] is False
    assert "missing_completion" in paired["flags"]
    metrics = reference_metrics([{**paired, "pounds": 20.9}])
    assert metrics["valid_bags"] == 0
    assert metrics["excluded_bags"] == 1
