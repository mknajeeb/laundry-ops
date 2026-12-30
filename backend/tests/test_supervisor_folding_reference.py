from datetime import date, datetime

from backend.supervisor_portal.folding_reference import pair_bag_duration, reference_metrics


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
    metrics = reference_metrics([{**paired, "pounds": 20}])
    assert metrics["valid_bags"] == 0
    assert metrics["reference_only"] is True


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
