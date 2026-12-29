from backend.supervisor_portal.day_roster import _productivity_status
from backend.supervisor_portal.employee_identity import user_id_for_rinse_name


def test_rinse_name_resolves_only_through_the_map():
    maps = {
        "by_rinse": {"rinse folder": 17},
        "ambiguous_rinse": [],
    }
    assert user_id_for_rinse_name(maps, "Rinse Folder") == 17
    assert user_id_for_rinse_name(maps, "Payroll Name") is None


def test_ambiguous_rinse_name_is_not_merged():
    maps = {
        "by_rinse": {"shared name": 17},
        "ambiguous_rinse": ["shared name"],
    }
    assert user_id_for_rinse_name(maps, "Shared Name") is None


def test_missing_rate_is_not_treated_as_finalized():
    assert _productivity_status({"reported_rate": None, "pending_bags": 2}) == "pending"
    assert _productivity_status({"reported_rate": None}) == "metrics_not_available"
    assert _productivity_status({"reported_rate": 24.5}) == "finalized"
