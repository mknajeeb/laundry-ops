"""Dedicated notification worker. The web app does not start this process.

Azure App Service hosting, separate from the gunicorn API:

    Startup Command: python -m backend.scripts.notification_outbox_worker
    Health check path: /health/live
    Always On: true

NOTIFICATION_WORKER_HTTP=1 answers /health/live without opening MySQL.
NOTIFICATION_OUTBOX_WORKER=1 reads the queue. NOTIFICATION_OUTBOX_DISPATCH=1 sends.
Stopping the process leaves pending rows in notification_outbox.
"""

from __future__ import annotations

import json
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.notification_outbox import (
    dispatch_enabled,
    process_due_events,
    record_worker_heartbeat,
    request_worker_stop,
    worker_enabled,
    worker_stop_requested,
)

SLEEP_SECONDS = 30
_STARTED = threading.Event()


def worker_identity() -> str:
    configured = (os.getenv("NOTIFICATION_WORKER_ID") or "").strip()
    if configured:
        return configured[:64]
    return f"notification-worker-{os.getpid()}"[:64]


def _sleep_until_stop(seconds: int) -> None:
    for _ in range(seconds):
        if worker_stop_requested():
            return
        threading.Event().wait(1)


def run_loop() -> None:
    """Drain due events until stop is requested. Each batch uses one connection."""
    from backend.db import get_db

    identity = worker_identity()
    while not worker_stop_requested():
        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            record_worker_heartbeat(cursor, worker_id=identity, status="running")
            result = process_due_events(cursor, worker_id=identity)
            if result.get("lock_conflict"):
                conn.rollback()
            else:
                conn.commit()
            print(
                f"notification_outbox processed={result.get('processed')} "
                f"ready={result.get('ready')} dispatch={result.get('dispatch', 'enabled')}"
            )
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                cursor = conn.cursor(dictionary=True)
                record_worker_heartbeat(cursor, worker_id=identity, status="error", error=str(exc))
                conn.commit()
            except Exception:
                pass
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass
        _sleep_until_stop(SLEEP_SECONDS)
    _mark_stopped(identity)


def _mark_stopped(identity: str) -> None:
    from backend.db import get_db

    conn = get_db()
    try:
        cursor = conn.cursor(dictionary=True)
        record_worker_heartbeat(cursor, worker_id=identity, status="stopped")
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] not in {"/health/live", "/health/notifications"}:
            self.send_response(404)
            self.end_headers()
            return
        body = {
            "status": "alive",
            "database_checked": False,
            "worker_enabled": worker_enabled(),
            "dispatch_enabled": dispatch_enabled(),
            "stop_requested": worker_stop_requested(),
        }
        raw = json.dumps(body).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        return


def start_health_server() -> ThreadingHTTPServer | None:
    if (os.getenv("NOTIFICATION_WORKER_HTTP") or "").strip().lower() not in {"1", "true", "yes", "on"}:
        return None
    port = int(os.getenv("PORT") or "8091")
    server = ThreadingHTTPServer(("0.0.0.0", port), _HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _wait_until_stop() -> None:
    while not worker_stop_requested():
        threading.Event().wait(1)


def main() -> None:
    """Stay up for Azure health checks. Drain the queue only when the worker flag is on.

    NOTIFICATION_WORKER_HTTP=1 binds PORT and answers /health/live without opening MySQL.
    NOTIFICATION_OUTBOX_WORKER=1 starts the drain loop. Dispatch stays a separate switch.
    """
    health = start_health_server()
    signal.signal(signal.SIGTERM, lambda *_args: request_worker_stop())
    signal.signal(signal.SIGINT, lambda *_args: request_worker_stop())
    if not worker_enabled():
        if health is None:
            print("notification outbox worker disabled")
            return
        print("notification outbox worker idle; /health/live is up and the queue is not being read")
        _wait_until_stop()
        print("notification outbox worker stopped")
        return
    _STARTED.set()
    run_loop()


if __name__ == "__main__":
    main()
