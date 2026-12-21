"""Offline tests for the read-only and bounded-execution safeguards of the W7 harness.

No database is contacted. A scripted cursor stands in for the server.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[2] / "scripts" / "w7_perf_equivalence"
sys.path.insert(0, str(HARNESS))

import harness_lib as H  # noqa: E402


class ScriptedCursor:
    """Records statements and answers the read-back like a server would."""

    def __init__(self, read_only=1, bound=None):
        self.statements: list[str] = []
        self._read_only = read_only
        self._bound = bound

    def execute(self, sql, params=None, *a, **k):
        self.statements.append(" ".join(str(sql).split()))
        if "MAX_EXECUTION_TIME=" in self.statements[-1] and self._bound is None:
            self._bound = int(self.statements[-1].split("=")[1])

    def fetchone(self):
        return {"ro": self._read_only, "met": self._bound}


def test_session_is_made_read_only_and_bounded_and_verified():
    cur = ScriptedCursor()
    proof = H.apply_session_safeguards(cur)
    assert cur.statements[0] == "SET SESSION TRANSACTION READ ONLY"
    assert cur.statements[1] == f"SET SESSION MAX_EXECUTION_TIME={H.DEFAULT_MAX_STATEMENT_MS}"
    assert proof == {"transaction_read_only": 1, "max_execution_time_ms": H.DEFAULT_MAX_STATEMENT_MS}


def test_harness_aborts_if_the_server_did_not_apply_read_only():
    with pytest.raises(H.ReadOnlyViolation):
        H.apply_session_safeguards(ScriptedCursor(read_only=0))


def test_harness_aborts_if_the_server_did_not_apply_the_time_bound():
    with pytest.raises(H.ReadOnlyViolation):
        H.apply_session_safeguards(ScriptedCursor(bound=0))


def test_statement_bound_cannot_be_raised_above_the_hard_cap(monkeypatch):
    monkeypatch.setenv("W7_MAX_STATEMENT_MS", "999999999")
    assert H.max_statement_ms() == H.HARD_CAP_STATEMENT_MS
    monkeypatch.setenv("W7_MAX_STATEMENT_MS", "not-a-number")
    assert H.max_statement_ms() == H.DEFAULT_MAX_STATEMENT_MS
    monkeypatch.setenv("W7_MAX_STATEMENT_MS", "5")
    assert H.max_statement_ms() == 1_000


def test_default_bound_is_tighter_than_the_old_two_minutes():
    assert H.DEFAULT_MAX_STATEMENT_MS == 30_000 < 120_000


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 1",
        "DELETE FROM t",
        "CREATE TEMPORARY TABLE x (a int)",
        "SET SESSION TRANSACTION READ WRITE",
        "ALTER TABLE t ADD COLUMN b int",
        "CALL something()",
    ],
)
def test_client_guard_still_blocks_anything_that_is_not_a_read(sql):
    tracer = H.Tracer(ScriptedCursor())
    with pytest.raises(H.ReadOnlyViolation):
        tracer.execute(sql)


@pytest.mark.parametrize("sql", ["SELECT 1", "SHOW STATUS", "WITH a AS (SELECT 1) SELECT * FROM a", "EXPLAIN SELECT 1"])
def test_client_guard_allows_reads(sql):
    H.Tracer(ScriptedCursor()).execute(sql)


def test_perf_runner_caps_repeats(monkeypatch):
    import run_perf

    monkeypatch.setattr(sys, "argv", ["run_perf.py", "--org", "3", "--jobs", "day:2026-11-16", "--repeats", "9", "--out", "/tmp/x.json"])
    with pytest.raises(SystemExit) as caught:
        run_perf.main()
    assert caught.value.code == 2  # rejected by argparse before any connection is made
