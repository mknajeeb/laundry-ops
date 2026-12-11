"""Drain pending notification events. This process is not started by the web app.

Run it only after backend/sql/notification_infra_v2.sql has been applied and
NOTIFICATION_OUTBOX_WORKER=1. Dispatch also requires NOTIFICATION_OUTBOX_DISPATCH=1.
It does not send broadcasts.
"""

from __future__ import annotations

import time

from backend.db import get_db
from backend.notification_outbox import process_due_events, worker_enabled


def main() -> None:
    if not worker_enabled():
        print("notification outbox worker disabled")
        return
    while True:
        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            result = process_due_events(cursor)
            if result.get("lock_conflict"):
                conn.rollback()
            else:
                conn.commit()
            print(f"notification_outbox processed={result.get('processed')} ready={result.get('ready')}")
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass
        time.sleep(30)


if __name__ == "__main__":
    main()
