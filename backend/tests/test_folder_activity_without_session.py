"""Completed folding activity stays visible when no work session was recorded."""

from datetime import date

from backend.management_wf_folder_fold_attribution import (
    enrich_folder_performance_bags_with_oi_fold_attribution,
)


def test_named_fold_without_an_order_window_stays_on_review_and_is_not_approved():
    bags = [
        {
            "bag_id": "4342DICUEU",
            "productivity_employee_name": "Muhammad Umar (Veewash)",
            "canonical_completion_employee": "Muhammad Umar (Veewash)",
            "pre_weight_lbs": 16,
            "effective_status": "completed",
            "productivity_credit_eligible": 1,
        },
        {
            "bag_id": "NOEMPLOYEE",
            "pre_weight_lbs": 10,
            "effective_status": "completed",
        },
    ]
    out = enrich_folder_performance_bags_with_oi_fold_attribution(
        None,
        3,
        date(2026, 12, 9),
        bags,
        preloaded_ois={},
        preloaded_timelines={},
        preloaded_next_anchors={},
    )
    assert [row["bag_id"] for row in out] == ["4342DICUEU"]
    kept = out[0]
    assert kept["effective_employee"] == "Muhammad Umar (Veewash)"
    assert kept["missing_fold_evidence"] is True
    assert kept["review_required"] is True
    assert kept["folder_fold_qualified"] is False
    assert "performance_hours" not in kept


def test_presence_lookup_filters_by_bag_on_the_org_bag_index():
    from pathlib import Path

    lookup = Path("backend/rinse_settled_bulk_only_weight.py").read_text(encoding="utf-8")
    schema = Path("backend/rinse_cleaner_ticket_presence.py").read_text(encoding="utf-8")
    assert "JOIN LATERAL" not in lookup
    assert "AND bag_id = %s" in lookup
    assert "ORDER BY observed_at DESC, id DESC" in lookup
    assert "idx_presence_run_rows_org_bag_obs" in schema
