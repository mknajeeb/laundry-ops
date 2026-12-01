from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Optional

from dotenv import load_dotenv
from mysql.connector import errors as mysql_errors
from mysql.connector import pooling

load_dotenv()

logger = logging.getLogger(__name__)

# mysql.connector caps pool_size at 32 (CNX_POOL_MAXSIZE).
_MAX_POOL = getattr(pooling, "CNX_POOL_MAXSIZE", 32)

_pool: Optional["SlotPool"] = None
_pool_lock = threading.Lock()
_pool_size_resolved: int = 0

# Floor kept high enough for parallel PIN/branding/dashboard tabs on one worker,
# but low enough that workers × pool_size leaves MySQL headroom (max_connections=171).
_MIN_POOL = 4
_DEFAULT_POOL = 8
_DEFAULT_CONNECT_TIMEOUT_SEC = 8
# Wait for a free pooled connection. Separate from the TCP/auth handshake timeout.
_DEFAULT_POOL_ACQUIRE_TIMEOUT_SEC = 5.0
_MAX_POOL_ACQUIRE_TIMEOUT_SEC = 30.0

# Client-facing text only. Server logs keep the pool diagnostics.
DATABASE_BUSY_MESSAGE = "Service temporarily busy. Please try again in a moment."


class DatabasePoolBusy(Exception):
    """Pool checkout exceeded MYSQL_POOL_ACQUIRE_TIMEOUT.

    ``str(self)`` is safe to show to a client. The MySQL ``PoolError`` is
    chained as ``__cause__`` for server logs and must not be copied into
    the HTTP body.
    """

    def __init__(self) -> None:
        super().__init__(DATABASE_BUSY_MESSAGE)


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def resolve_pool_size(raw: str | None = None) -> int:
    """Clamp configured pool size into a safe range for App Service + shared MySQL."""
    if raw is None:
        raw = os.getenv("MYSQL_POOL_SIZE")
    try:
        size = int(str(raw).strip()) if raw not in (None, "") else _DEFAULT_POOL
    except (TypeError, ValueError):
        size = _DEFAULT_POOL
    return max(_MIN_POOL, min(size, _MAX_POOL))


def resolve_connect_timeout_sec() -> int:
    """Seconds for establishing a MySQL TCP/auth handshake (not query duration)."""
    return max(1, min(60, _env_int("MYSQL_CONNECT_TIMEOUT", _DEFAULT_CONNECT_TIMEOUT_SEC)))


def resolve_pool_acquire_timeout_sec() -> float:
    """Max seconds to wait for a free connection already in this process pool.

    mysql.connector pops the pool queue with ``block=False`` (no wait). This
    bound is applied by ``get_db()`` and is independent of
    ``MYSQL_CONNECT_TIMEOUT``, which only limits the TCP/auth handshake
    (including reconnect of a dead pooled socket).
    """
    raw = (os.getenv("MYSQL_POOL_ACQUIRE_TIMEOUT") or "").strip()
    if not raw:
        value = _DEFAULT_POOL_ACQUIRE_TIMEOUT_SEC
    else:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = _DEFAULT_POOL_ACQUIRE_TIMEOUT_SEC
    if value < 0:
        return 0.0
    return min(value, _MAX_POOL_ACQUIRE_TIMEOUT_SEC)


def _connection_kwargs() -> dict[str, Any]:
    """Shared connect kwargs for the pool and for direct connects (scripts)."""
    host = os.getenv("MYSQL_HOST") or os.getenv("DB_HOST") or "mkncentralussrv1.mysql.database.azure.com"
    user = os.getenv("MYSQL_USER") or os.getenv("DB_USER") or "kamsee"
    password = os.getenv("MYSQL_PASSWORD") or os.getenv("DB_PASSWORD")
    database = os.getenv("MYSQL_DATABASE") or os.getenv("DB_NAME") or "laundryapp"
    port = int(os.getenv("MYSQL_PORT") or os.getenv("DB_PORT") or "3306")

    if not password:
        raise RuntimeError(
            "Set MYSQL_PASSWORD or DB_PASSWORD in a .env file in the project root."
        )

    kwargs: dict[str, Any] = {
        "host": host,
        "user": user,
        "password": password,
        "database": database,
        "port": port,
        # Fail fast on connect storms instead of holding a gunicorn worker indefinitely.
        "connection_timeout": resolve_connect_timeout_sec(),
    }
    ssl_ca = os.getenv("MYSQL_SSL_CA")
    if ssl_ca:
        kwargs["ssl_ca"] = ssl_ca
        kwargs["ssl_disabled"] = False
    elif os.getenv("MYSQL_SSL_REQUIRED", "").strip().lower() in {"1", "true", "yes"}:
        kwargs["ssl_disabled"] = False
    return kwargs


def configured_pool_size() -> int:
    """Pool slots per process. Does not open connections.

    Alias of the production resolver so Folder day builds share the same
    default (8), floor (4), and ceiling as the API pool.
    """
    return resolve_pool_size()


def _safe_detail(exc: BaseException) -> str:
    text = str(exc).replace("\n", " ")
    if "password" in text.lower():
        return type(exc).__name__
    return text[:200]


def _disconnect(cnx: Any) -> None:
    try:
        cnx.disconnect()
    except Exception:
        try:
            cnx.close()
        except Exception:
            pass


def _is_healthy(cnx: Any) -> bool:
    try:
        checker = getattr(cnx, "is_connected", None)
        if checker is None:
            return True
        return bool(checker())
    except Exception:
        return False


def _open_connection() -> Any:
    from mysql.connector import connect

    return connect(**_connection_kwargs())


class _Slot:
    def __init__(self) -> None:
        self.connection: Any = None
        self.checked_out = False
        self.token = 0


class SlotPool:
    """Fixed slots. A lost socket frees its slot; it never shrinks the pool.

    mysql.connector's pool is a queue whose max size is also its only record of
    how many connections exist. ``Queue.get()`` plus a failed ``close()`` /
    ``add_connection()``, or a wrapper that is garbage-collected without
    ``close()``, deletes that item forever. ``PooledMySQLConnection`` has no
    destructor that puts the socket back, and ``get_connection()`` puts a
    socket back only for ``InterfaceError``. After ``pool_size`` losses the
    worker answers every later checkout with ``PoolError`` until the process
    restarts.

    This pool's size is the number of slots. Checkout marks one slot busy.
    Return marks that same slot free exactly once. A dead socket is dropped
    and the next checkout of that slot opens one replacement, so live
    connections never exceed ``pool_size``.
    """

    def __init__(self, size: int, opener: Any = None) -> None:
        self.pool_size = size
        self._opener = opener or _open_connection
        self._slots = [_Slot() for _ in range(size)]
        self._lock = threading.Lock()
        self.discards = 0
        self.replacements = 0
        self.opens = 0
        self.reconnect_failures = 0
        self.checkout_failures = 0
        self.consecutive_failures = 0
        self.double_returns = 0
        self.abandoned = 0
        self._depth_low_logged = False
        self._sustained_logged = False

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            checked_out = sum(1 for slot in self._slots if slot.checked_out)
            open_connections = sum(1 for slot in self._slots if slot.connection is not None)
            return {
                "available": self.pool_size - checked_out,
                "checked_out": checked_out,
                "open_connections": open_connections,
                "discards": self.discards,
                "replacements": self.replacements,
                "opens": self.opens,
                "reconnect_failures": self.reconnect_failures,
                "checkout_failures": self.checkout_failures,
                "consecutive_failures": self.consecutive_failures,
                "double_returns": self.double_returns,
                "abandoned": self.abandoned,
            }

    def acquire(self) -> "_PooledConnection":
        slot = self._take_slot()
        try:
            cnx = self._ensure_live(slot)
        except mysql_errors.Error:
            self._abort_slot(slot)
            with self._lock:
                self.reconnect_failures += 1
                self.consecutive_failures += 1
                self._log_sustained_locked()
            raise
        except Exception as exc:
            self._abort_slot(slot)
            with self._lock:
                self.reconnect_failures += 1
                self.consecutive_failures += 1
                self._log_sustained_locked()
            raise mysql_errors.OperationalError(_safe_detail(exc)) from exc
        with self._lock:
            self.consecutive_failures = 0
            self._sustained_logged = False
            available = self.pool_size - sum(1 for item in self._slots if item.checked_out)
            checked_out = self.pool_size - available
        logger.info(
            "mysql_pool_checkout available=%s checked_out=%s pool_size=%s",
            available,
            checked_out,
            self.pool_size,
        )
        return _PooledConnection(self, slot, slot.token, cnx)

    def release(
        self,
        slot: _Slot,
        token: int,
        cnx: Any,
        *,
        discard: bool,
        reason: str,
    ) -> None:
        with self._lock:
            if slot.token != token or not slot.checked_out:
                self.double_returns += 1
                logger.warning(
                    "mysql_pool_double_return pool_size=%s double_returns=%s",
                    self.pool_size,
                    self.double_returns,
                )
                return
            slot.checked_out = False
            if discard:
                slot.connection = None
                self.discards += 1
                available = self.pool_size - sum(1 for item in self._slots if item.checked_out)
                logger.error(
                    "mysql_pool_discard reason=%s available=%s checked_out=%s pool_size=%s discards=%s",
                    reason,
                    available,
                    self.pool_size - available,
                    self.pool_size,
                    self.discards,
                )
            else:
                slot.connection = cnx
                available = self.pool_size - sum(1 for item in self._slots if item.checked_out)
                logger.info(
                    "mysql_pool_return available=%s checked_out=%s pool_size=%s",
                    available,
                    self.pool_size - available,
                    self.pool_size,
                )
            if available > 0:
                self._depth_low_logged = False
        if discard:
            _disconnect(cnx)

    def note_checkout_failure(self) -> None:
        with self._lock:
            self.checkout_failures += 1
            self.consecutive_failures += 1
            self._log_sustained_locked()

    def _log_sustained_locked(self) -> None:
        if self.consecutive_failures >= 3 and not self._sustained_logged:
            self._sustained_logged = True
            logger.error(
                "mysql_pool_checkout_failures_sustained count=%s pool_size=%s",
                self.consecutive_failures,
                self.pool_size,
            )

    def _take_slot(self) -> _Slot:
        with self._lock:
            for slot in self._slots:
                if not slot.checked_out:
                    slot.checked_out = True
                    slot.token += 1
                    return slot
            if not self._depth_low_logged:
                self._depth_low_logged = True
                logger.error(
                    "mysql_pool_depth_low available=0 checked_out=%s pool_size=%s",
                    self.pool_size,
                    self.pool_size,
                )
            raise mysql_errors.PoolError("Failed getting connection; pool exhausted")

    def _abort_slot(self, slot: _Slot) -> None:
        with self._lock:
            slot.checked_out = False
            slot.connection = None
            self._depth_low_logged = False

    def _ensure_live(self, slot: _Slot) -> Any:
        current = slot.connection
        if current is not None and _is_healthy(current):
            return current
        replaced = current is not None
        if current is not None:
            _disconnect(current)
            with self._lock:
                slot.connection = None
                self.discards += 1
            logger.error(
                "mysql_pool_discard reason=stale pool_size=%s discards=%s",
                self.pool_size,
                self.discards,
            )
        fresh = self._opener()
        with self._lock:
            slot.connection = fresh
            self.opens += 1
            if replaced:
                self.replacements += 1
                logger.error(
                    "mysql_pool_replaced pool_size=%s replacements=%s opens=%s",
                    self.pool_size,
                    self.replacements,
                    self.opens,
                )
        return fresh


class _PooledConnection:
    """One checkout. ``close()`` returns the slot once. A dropped wrapper does too."""

    def __init__(self, pool: SlotPool, slot: _Slot, token: int, cnx: Any) -> None:
        self._pool = pool
        self._slot = slot
        self._token = token
        self._cnx = cnx
        self._closed = False
        self._abandoned = False
        self._close_lock = threading.Lock()

    def __getattr__(self, name: str) -> Any:
        cnx = self._cnx
        if cnx is None:
            raise mysql_errors.OperationalError("Connection already returned to the pool")
        return getattr(cnx, name)

    def __enter__(self) -> "_PooledConnection":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                self._pool.release(
                    self._slot,
                    self._token,
                    None,
                    discard=False,
                    reason="double_return",
                )
                return
            self._closed = True
            cnx = self._cnx
            self._cnx = None
            abandoned = self._abandoned
        if abandoned:
            with self._pool._lock:
                self._pool.abandoned += 1
            logger.error(
                "mysql_pool_abandoned pool_size=%s abandoned=%s",
                self._pool.pool_size,
                self._pool.abandoned,
            )
        discard = False
        reason = "return"
        if cnx is None or not _is_healthy(cnx):
            discard = True
            reason = "closed_unhealthy"
        else:
            try:
                reset = getattr(cnx, "reset_session", None)
                if reset is not None:
                    reset()
                else:
                    rollback = getattr(cnx, "rollback", None)
                    if rollback is not None:
                        rollback()
            except Exception:
                discard = True
                reason = "reset_failed"
                logger.warning(
                    "mysql_pool_reset_failed pool_size=%s",
                    self._pool.pool_size,
                )
        self._pool.release(self._slot, self._token, cnx, discard=discard, reason=reason)

    def __del__(self) -> None:
        if self._closed:
            return
        self._abandoned = True
        try:
            self.close()
        except Exception:
            return


def _ensure_pool() -> SlotPool:
    global _pool, _pool_size_resolved
    with _pool_lock:
        if _pool is None:
            pool_size = resolve_pool_size()
            _pool_size_resolved = pool_size
            _pool = SlotPool(pool_size)
            logger.info(
                "mysql_pool_initialized pool_size=%s connect_timeout=%s acquire_timeout=%s available=%s",
                pool_size,
                resolve_connect_timeout_sec(),
                resolve_pool_acquire_timeout_sec(),
                pool_size,
            )
        return _pool


def pool_config_snapshot() -> dict[str, Any]:
    """Read-only snapshot for diagnostics (does not open a connection)."""
    base: dict[str, Any] = {
        "pool_initialized": _pool is not None,
        "pool_size": _pool_size_resolved or resolve_pool_size(),
        "connect_timeout_sec": resolve_connect_timeout_sec(),
        "pool_acquire_timeout_sec": resolve_pool_acquire_timeout_sec(),
        "pool_min": _MIN_POOL,
        "pool_max_cap": _MAX_POOL,
        "pool_default": _DEFAULT_POOL,
        "available": None,
        "checked_out": 0,
        "open_connections": 0,
        "discards": 0,
        "replacements": 0,
        "opens": 0,
        "reconnect_failures": 0,
        "checkout_failures": 0,
        "consecutive_failures": 0,
        "double_returns": 0,
        "abandoned": 0,
    }
    if _pool is not None:
        base.update(_pool.snapshot())
    return base


def get_db() -> Any:
    """
    Return a pooled MySQL connection. Caller must close() when done.

    ``close()`` returns the slot immediately. A second ``close()`` does not
    take a second slot. If the caller drops the connection without ``close()``,
    the wrapper destructor returns the slot and discards the socket so the
    pool cannot shrink.

    When every slot is checked out, wait up to ``MYSQL_POOL_ACQUIRE_TIMEOUT``
    seconds (default 5), then raise ``DatabasePoolBusy``. A dead socket is
    replaced inside its own slot and does not raise the pool above
    ``MYSQL_POOL_SIZE``.
    """
    timeout = resolve_pool_acquire_timeout_sec()
    deadline = time.monotonic() + timeout
    pool = _ensure_pool()
    while True:
        try:
            conn = pool.acquire()
        except mysql_errors.PoolError as exc:
            pool.note_checkout_failure()
            if time.monotonic() >= deadline:
                snap = pool.snapshot()
                logger.error(
                    "mysql_pool_exhausted pool_size=%s available=%s checked_out=%s acquire_timeout_sec=%s connect_timeout_sec=%s error=%s detail=%s",
                    pool.pool_size,
                    snap["available"],
                    snap["checked_out"],
                    timeout,
                    resolve_connect_timeout_sec(),
                    type(exc).__name__,
                    _safe_detail(exc),
                )
                raise DatabasePoolBusy() from exc
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            continue
        except mysql_errors.Error as exc:
            if time.monotonic() >= deadline:
                snap = pool.snapshot()
                logger.error(
                    "mysql_pool_reconnect_failed pool_size=%s available=%s acquire_timeout_sec=%s connect_timeout_sec=%s error=%s detail=%s",
                    pool.pool_size,
                    snap["available"],
                    timeout,
                    resolve_connect_timeout_sec(),
                    type(exc).__name__,
                    _safe_detail(exc),
                )
                raise DatabasePoolBusy() from exc
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            continue
        return conn
