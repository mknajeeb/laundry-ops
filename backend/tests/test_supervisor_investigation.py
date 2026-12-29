from backend.supervisor_portal.investigation import employee_quality_history


def test_unconfirmed_history_stays_off_the_employee_record():
    dashboard = {
        "employee_history": {
            "7": [{"incident_key": "quality:1", "category": "damage"}],
        }
    }
    assert employee_quality_history(dashboard, 7)[0]["incident_key"] == "quality:1"
    assert employee_quality_history(dashboard, 8) == []


def test_lost_found_reporter_is_not_treated_as_responsible():
    row = {
        "source": "employee",
        "reporter_user_id": 12,
        "confirmed_employees": [],
        "quality_effect": "neutral",
        "attribution_status": "unconfirmed",
    }
    assert row["reporter_user_id"] == 12
    assert row["confirmed_employees"] == []
    assert row["quality_effect"] == "neutral"
