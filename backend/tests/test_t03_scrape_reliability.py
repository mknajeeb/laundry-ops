"""T03 scrape classification, ACA image, recovery limits, and completion dates."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

from backend.business_time import completed_at_to_et_date
from backend.rinse_aca_job_trigger import build_job_start_template
from backend.rinse_scrape_chain import recovery_hourly_limit, recovery_start_backoff
from backend.rinse_scrape_subprocess_outcome import (
    FAILURE_LOGIN_REQUIRED,
    FAILURE_PAGE_NAVIGATION_HANG,
    FAILURE_UNEXPECTED_EMPTY_TABLE,
    classify_stored_failure,
    classify_subprocess_failure,
    public_failure_message,
    scrape_alert_from_run,
)
from backend.rinse_at_vendor_module import _completion_date_et
from backend.rinse_wf_canonical_workload import _et_date
from backend.rinse_wf_missing_portal_scan_recovery import _completion_on_selected_day


def test_login_exit_is_not_navigation_hang():
    out = classify_subprocess_failure(
        returncode=3,
        last_log_lines=[
            "[portal] page.goto attempt 1/2: https://www.rinse.com/cleanertickets/",
            "Not logged in — run npm run save-session and set RINSE_STORAGE_STATE.",
        ],
    )
    assert out["failure_class"] == FAILURE_LOGIN_REQUIRED
    assert "session" in (out.get("operator_action") or "").lower()


def test_empty_table_exit_is_not_navigation_hang():
    out = classify_subprocess_failure(
        returncode=2,
        last_log_lines=[
            "[portal-diag] op=page.goto_ok attempt=1 url=https://www.rinse.com/cleanertickets/",
            "EMPTY_TABLE_CLASS=unexpected_empty_table",
            "No tickets extracted. Check auth / RINSE_TICKETS_URL / selectors.",
        ],
    )
    assert out["failure_class"] == FAILURE_UNEXPECTED_EMPTY_TABLE
    assert out["failure_class"] != FAILURE_PAGE_NAVIGATION_HANG


def test_real_navigation_failure_still_classifies():
    out = classify_subprocess_failure(
        returncode=1,
        last_log_lines=[
            "[portal-diag] op=page.goto_exhausted page=1 error=Timeout",
        ],
    )
    assert out["failure_class"] == FAILURE_PAGE_NAVIGATION_HANG


def test_public_failure_message_uses_class():
    msg = public_failure_message({"failure_class": FAILURE_LOGIN_REQUIRED}, "fallback")
    assert "login_required" in msg
    assert "Scan-events scrape subprocess failed" not in msg


def test_stored_login_failure_alerts_without_session_refresh():
    alert = scrape_alert_from_run(
        {
            "id": 13533,
            "status": "failed",
            "error_message": "Not logged in (login_required)",
            "portal_rows_count": 0,
        }
    )
    assert alert["alert"] is True
    assert alert["failure_class"] == FAILURE_LOGIN_REQUIRED
    assert "approval" in (alert.get("operator_action") or "").lower()
    assert classify_stored_failure("Unexpected empty ticket table (unexpected_empty_table)") == (
        FAILURE_UNEXPECTED_EMPTY_TABLE
    )


def test_aca_start_template_requires_image():
    tpl = build_job_start_template(
        3,
        run_type="scheduled",
        image="laundryopsacr.azurecr.io/laundryops-rinse-scheduler:test",
    )
    assert tpl["containers"][0]["image"].endswith(":test")
    assert "--organization-id" in tpl["containers"][0]["args"]


def test_recovery_backoff_after_failed_start():
    cursor = MagicMock()
    cursor.fetchone.return_value = {
        "last_successor_attempt_at": datetime(2026, 12, 27, 18, 0, 0),
        "last_successor_attempt_result": "trigger=watchdog restarted=False reason=start_failed err=ContainerAppImageRequired",
    }
    blocked = recovery_start_backoff(
        cursor,
        3,
        now_utc=datetime(2026, 12, 27, 18, 5, 0),
    )
    assert blocked is not None
    assert blocked["reason"] == "recovery_backoff"


def test_recovery_hourly_limit_blocks_restart_storm():
    cursor = MagicMock()
    cursor.fetchone.return_value = {"n": 7}
    blocked = recovery_hourly_limit(
        cursor,
        3,
        now_utc=datetime(2026, 12, 27, 18, 5, 0),
    )
    assert blocked is not None
    assert blocked["reason"] == "recovery_hourly_limit"
    assert blocked["starts_last_hour"] == 7


def test_completed_at_overnight_stays_on_et_date():
    stamp = datetime(2026, 12, 27, 4, 55, 0)
    assert completed_at_to_et_date(stamp).isoformat() == "2026-12-27"
    assert _et_date(stamp).isoformat() == "2026-12-27"
    evening = datetime(2026, 12, 26, 21, 30, 0)
    assert completed_at_to_et_date(evening).isoformat() == "2026-12-26"
    assert _completion_date_et(stamp).isoformat() == "2026-12-27"
    assert _completion_on_selected_day(stamp, stamp.date()) is True


def test_at_vendor_scan_wall_stays_on_et_date():
    from backend.rinse_at_vendor_module import _event_et_date

    overnight = datetime(2026, 12, 30, 0, 41, 0)
    afternoon = datetime(2026, 12, 30, 14, 41, 0)
    assert _event_et_date(overnight).isoformat() == "2026-12-30"
    assert _event_et_date(afternoon).isoformat() == "2026-12-30"


def test_identical_scan_metadata_skips_rewrite():
    from backend.rinse_bag_registry import scan_metadata_unchanged

    existing = {
        "user_name": "Alex",
        "purpose": "complete-cleaning",
        "last_location": "CLEAN",
        "last_scan": "1",
        "source_filename": "scan-events.csv",
        "raw_json": '{"Purpose":"complete-cleaning"}',
        "weight_lbs": 12.5,
        "weight_source": "portal",
        "weight_role": "post",
    }
    assert scan_metadata_unchanged(
        existing,
        user_name="Alex",
        purpose="complete-cleaning",
        last_location="CLEAN",
        last_scan="1",
        source_filename="scan-events.csv",
        raw_json='{"Purpose":"complete-cleaning"}',
        weight_lbs=12.5,
        weight_source="portal",
        weight_role="post",
        overwrite_weight=False,
    )
    assert not scan_metadata_unchanged(
        existing,
        user_name="Alex",
        purpose="weight-entry",
        last_location="CLEAN",
        last_scan="1",
        source_filename="scan-events.csv",
        raw_json='{"Purpose":"complete-cleaning"}',
        weight_lbs=12.5,
        weight_source="portal",
        weight_role="post",
        overwrite_weight=False,
    )
    assert scan_metadata_unchanged(
        existing,
        user_name="Alex",
        purpose="complete-cleaning",
        last_location="CLEAN",
        last_scan="1",
        source_filename="batch_confirm_999",
        raw_json='{"Purpose":"complete-cleaning"}',
        weight_lbs=12.5,
        weight_source="portal",
        weight_role="post",
        overwrite_weight=False,
    )
    assert not scan_metadata_unchanged(
        existing,
        user_name="Alex",
        purpose="complete-cleaning",
        last_location="CLEAN",
        last_scan="1",
        source_filename="scan-events.csv",
        raw_json='{"Purpose":"complete-cleaning"}',
        weight_lbs=13.0,
        weight_source="portal",
        weight_role="post",
        overwrite_weight=True,
    )


def test_scheduled_freshness_uses_live_scrape_and_scan_watermarks():
    from backend.rinse_scan_freshness import build_operator_source_freshness_watermarks

    out = build_operator_source_freshness_watermarks(
        most_recent_persisted_scan_at=datetime(2026, 12, 30, 14, 48, 0),
        last_portal_scrape_at=datetime(2026, 12, 30, 20, 11, 30),
    )
    assert out["source_freshness_available"] is True
    assert out["scan_data_through_et"] == "2026-12-30T14:48:00-05:00"
    assert out["operator_data_current_through_et"] == "2026-12-30T14:48:00-05:00"
