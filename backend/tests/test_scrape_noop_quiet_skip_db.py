"""Gated no-op scraper path: Quiet still reads tenant schedule from DB."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def test_quiet_once_reads_tenant_schedule_then_skips(monkeypatch):
    from backend.jobs import run_scheduled_rinse_scrape as job
    from backend.rinse_scrape_schedule import default_schedule_config

    db_calls: list[int] = []

    class FakeCursor:
        def close(self):
            return None

    class FakeConn:
        def cursor(self, **_k):
            return FakeCursor()

        def commit(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr(
        "backend.release_revision.load_release_revision_stamps",
        lambda: {"runtime_revision": "test"},
    )
    monkeypatch.setattr(
        "backend.rinse_scheduled_scrape.parse_scheduled_org_ids",
        lambda: [3],
    )
    monkeypatch.setattr(
        "backend.rinse_scrape_schedule.load_schedule_config",
        lambda *_a, **_k: default_schedule_config(),
    )
    monkeypatch.setattr(
        "backend.rinse_scrape_schedule.get_last_completed_tick_key",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        "backend.rinse_scrape_schedule.evaluate_schedule",
        lambda *a, **k: __import__(
            "backend.rinse_scrape_schedule", fromlist=["ScheduleDecision"]
        ).ScheduleDecision(
            mode="QUIET",
            now_et=datetime(2026, 9, 17, 23, 0, tzinfo=ET),
            scrape_due=False,
            reason="quiet_expected_idle",
            quiet_suppresses_automatic_start=True,
            recovery_start_permitted=False,
            config=default_schedule_config(),
        ),
    )
    monkeypatch.setattr(
        "backend.jobs.run_scheduled_rinse_scrape._wf_maintenance_gate_allows_run",
        lambda conn, args: (True, {"reason": "ok"}),
    )

    def _get_db():
        db_calls.append(1)
        return FakeConn()

    monkeypatch.setattr("backend.db.get_db", _get_db)
    assert job.main(["--once"]) == 0
    assert db_calls == [1]


def test_active_once_still_opens_db(monkeypatch):
    from backend.jobs import run_scheduled_rinse_scrape as job
    from backend.rinse_scrape_schedule import default_schedule_config, ScheduleDecision

    db_calls: list[int] = []

    class FakeCursor:
        def close(self):
            return None

    class FakeConn:
        def cursor(self, **_k):
            return FakeCursor()

        def commit(self):
            return None

        def close(self):
            return None

    monkeypatch.setattr(
        "backend.release_revision.load_release_revision_stamps",
        lambda: {"runtime_revision": "test"},
    )
    monkeypatch.setattr(
        "backend.rinse_scheduled_scrape.parse_scheduled_org_ids",
        lambda: [3],
    )
    monkeypatch.setattr(
        "backend.rinse_scrape_schedule.load_schedule_config",
        lambda *_a, **_k: default_schedule_config(),
    )

    def _get_db():
        db_calls.append(1)
        return FakeConn()

    monkeypatch.setattr("backend.db.get_db", _get_db)
    monkeypatch.setattr(
        "backend.jobs.run_scheduled_rinse_scrape._schedule_gate_allows_run",
        lambda conn, args: (
            False,
            {
                "reason": "tick_already_completed",
                "mode": "ACTIVE",
                "tick_key": "2026-09-17 07:00",
            },
        ),
    )
    monkeypatch.setattr(
        "backend.jobs.run_scheduled_rinse_scrape._wf_maintenance_gate_allows_run",
        lambda conn, args: (True, {"reason": "ok"}),
    )
    assert job.main(["--once"]) == 0
    assert db_calls == [1]
