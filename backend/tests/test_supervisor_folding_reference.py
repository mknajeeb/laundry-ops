from datetime import date, datetime

from backend.supervisor_portal.folding_reference import _mark_overlaps, pair_bag_duration, reference_metrics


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
