"""Slot pool keeps its size when sockets die, requests fail, or close() is repeated."""

from __future__ import annotations

import gc
import threading

import pytest
from mysql.connector import errors as mysql_errors

import backend.db as db


class _Conn:
    def __init__(self, *, healthy: bool = True, reset_error: bool = False) -> None:
        self.healthy = healthy
        self.reset_error = reset_error
        self.resets = 0
        self.disconnected = False
        self.session = "dirty"

    def is_connected(self) -> bool:
        return self.healthy and not self.disconnected

    def reset_session(self) -> None:
        self.resets += 1
        if self.reset_error:
            raise mysql_errors.OperationalError("reset failed")
        self.session = "clean"

    def rollback(self) -> None:
        self.session = "clean"

    def disconnect(self) -> None:
        self.disconnected = True
        self.healthy = False

    def cursor(self):
        return self

    def execute(self, _sql: str) -> None:
        return None

    def fetchone(self):
        return (1,)

    def close(self) -> None:
        self.disconnect()


def _pool(size: int, connections: list[_Conn] | None = None) -> tuple[db.SlotPool, list[_Conn]]:
    made: list[_Conn] = []
    source = list(connections or [])

    def opener() -> _Conn:
        if source:
            conn = source.pop(0)
        else:
            conn = _Conn()
        made.append(conn)
        return conn

    return db.SlotPool(size, opener=opener), made


def test_checkout_return_cycle_does_not_grow_or_shrink():
    pool, made = _pool(2)
    for _ in range(50):
        first = pool.acquire()
        second = pool.acquire()
        assert pool.snapshot()["checked_out"] == 2
        first.close()
        second.close()
        first.close()
    snap = pool.snapshot()
    assert snap["available"] == 2
    assert snap["checked_out"] == 0
    assert snap["opens"] == 2
    assert snap["double_returns"] == 50
    assert len(made) == 2
    assert all(conn.resets == 50 for conn in made)


def test_request_exception_returns_the_slot():
    pool, _made = _pool(1)
    with pytest.raises(RuntimeError, match="boom"):
        with pool.acquire():
            raise RuntimeError("boom")
    assert pool.snapshot()["available"] == 1
    again = pool.acquire()
    again.close()
    assert pool.snapshot()["opens"] == 1


def test_stale_socket_is_replaced_once_per_slot():
    stale = _Conn(healthy=False)
    pool, made = _pool(1, [_Conn()])
    pool._slots[0].connection = stale
    conn = pool.acquire()
    conn.close()
    snap = pool.snapshot()
    assert snap["replacements"] == 1
    assert snap["discards"] == 1
    assert snap["opens"] == 1
    assert stale.disconnected is True
    assert snap["available"] == 1
    again = pool.acquire()
    again.close()
    assert pool.snapshot()["opens"] == 1


def test_failed_replacement_then_recovery_without_new_pool():
    calls = {"n": 0}

    def opener() -> _Conn:
        calls["n"] += 1
        if calls["n"] == 1:
            raise mysql_errors.OperationalError("gone away")
        return _Conn()

    pool = db.SlotPool(1, opener=opener)
    with pytest.raises(mysql_errors.OperationalError):
        pool.acquire()
    assert pool.snapshot()["checked_out"] == 0
    assert pool.snapshot()["available"] == 1
    conn = pool.acquire()
    conn.close()
    assert calls["n"] == 2
    assert pool.snapshot()["opens"] == 1
    assert pool.snapshot()["available"] == 1


def test_reset_failure_discards_and_next_checkout_replaces():
    bad = _Conn(reset_error=True)
    pool, made = _pool(1, [_Conn()])
    pool._slots[0].connection = bad
    # First acquire sees a healthy connection and does not open.
    conn = pool.acquire()
    assert pool.snapshot()["opens"] == 0
    conn.close()
    assert bad.disconnected is True
    assert pool.snapshot()["discards"] == 1
    replacement = pool.acquire()
    replacement.close()
    assert pool.snapshot()["opens"] == 1
    assert made[0].session == "clean"


def test_abandoned_wrapper_returns_the_slot():
    pool, _made = _pool(1)
    conn = pool.acquire()
    assert pool.snapshot()["available"] == 0
    del conn
    gc.collect()
    assert pool.snapshot()["available"] == 1
    assert pool.snapshot()["abandoned"] == 1
    again = pool.acquire()
    again.close()
    assert pool.snapshot()["available"] == 1


def test_busy_pool_recovers_when_a_connection_is_returned(monkeypatch):
    pool, _made = _pool(1)
    held = pool.acquire()
    monkeypatch.setenv("MYSQL_POOL_ACQUIRE_TIMEOUT", "0")
    monkeypatch.setattr(db, "_ensure_pool", lambda: pool)
    with pytest.raises(db.DatabasePoolBusy):
        db.get_db()
    held.close()
    recovered = db.get_db()
    recovered.close()
    assert pool.snapshot()["available"] == 1
    assert pool.snapshot()["opens"] == 1


def test_concurrent_checkouts_never_exceed_pool_size():
    pool, _made = _pool(3)
    holding = threading.Barrier(3)
    errors: list[BaseException] = []

    def worker() -> None:
        conn = None
        try:
            conn = pool.acquire()
            holding.wait(timeout=2)
        except BaseException as exc:
            errors.append(exc)
        finally:
            if conn is not None:
                conn.close()

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    snap = pool.snapshot()
    assert snap["available"] == 3
    assert snap["checked_out"] == 0
    assert snap["opens"] == 3


def test_new_pool_after_worker_restart_is_independent():
    first, _ = _pool(2)
    held = first.acquire()
    assert first.snapshot()["available"] == 1
    second, _made = _pool(2)
    assert second.snapshot()["available"] == 2
    conn = second.acquire()
    conn.close()
    held.close()
    assert first.snapshot()["available"] == 2
    assert second.snapshot()["opens"] == 1


def test_folder_job_style_failure_returns_connection():
    """Background jobs must not keep a slot after an exception."""
    pool, _made = _pool(1)

    def job() -> None:
        conn = pool.acquire()
        try:
            raise RuntimeError("approve failed")
        finally:
            conn.close()

    with pytest.raises(RuntimeError):
        job()
    assert pool.snapshot()["available"] == 1
    assert pool.snapshot()["checked_out"] == 0


def test_depth_low_and_sustained_failure_are_logged(monkeypatch, caplog):
    pool, _made = _pool(1)
    held = pool.acquire()
    monkeypatch.setenv("MYSQL_POOL_ACQUIRE_TIMEOUT", "0")
    monkeypatch.setattr(db, "_ensure_pool", lambda: pool)
    with caplog.at_level("ERROR", logger="backend.db"):
        with pytest.raises(db.DatabasePoolBusy):
            db.get_db()
        with pytest.raises(db.DatabasePoolBusy):
            db.get_db()
        with pytest.raises(db.DatabasePoolBusy):
            db.get_db()
    assert "mysql_pool_depth_low" in caplog.text
    assert "mysql_pool_exhausted" in caplog.text
    assert "mysql_pool_checkout_failures_sustained" in caplog.text
    held.close()
    assert pool.snapshot()["available"] == 1
