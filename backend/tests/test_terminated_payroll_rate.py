"""Terminated workers keep historical payroll rates without becoming schedulable."""

from unittest.mock import MagicMock, patch

from backend.payroll_list_lookup_cache import _bulk_schedule_rates
from backend.payroll_schedule import _open_employment_clause


def test_time_record_rate_lookup_reads_inactive_worker_profile():
    cursor = MagicMock()
    cursor.fetchall.return_value = [
        {"user_id": 35, "default_hourly_rate": 17.0},
        {"user_id": 17, "default_hourly_rate": 17.0},
    ]
    with patch("backend.payroll_list_lookup_cache.table_exists", return_value=True):
        rates = _bulk_schedule_rates(cursor, 3, [35, 17])
    assert rates[35] == 17.0
    assert rates[17] == 17.0
    sql = cursor.execute.call_args.args[0]
    assert "payroll_worker_profiles" in sql
    assert "active=1" not in sql.replace(" ", "")


def test_scheduling_eligibility_still_requires_an_active_profile():
    cursor = MagicMock()
    with patch("backend.payroll_schedule.table_has_column", return_value=True), patch(
        "backend.payroll_schedule.table_exists", return_value=True
    ), patch("backend.business_time.business_today", return_value=__import__("datetime").date(2026, 12, 22)):
        clause, _params = _open_employment_clause(cursor)
    assert "pwp.active = 1" in clause
