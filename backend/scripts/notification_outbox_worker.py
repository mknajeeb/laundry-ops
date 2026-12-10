"""Drain pending notification events. This process is not started by the web app.

Run it only after backend/sql/notification_outbox_v1.sql has been applied and reviewed.
It does not send broadcasts.
"""

from __future__ import annotations

import time

from backend.db import get_db
from backend.notification_outbox import process_due_events


def main() -> None:
    while True:
        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            result = process_due_events(cursor)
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
