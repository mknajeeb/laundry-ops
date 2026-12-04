"""Apply checkout identity columns before traffic uses them.

Idempotent. Adds nullable identity columns and default-off PIN lane columns.
Does not update checkout employee names, tag existing sessions, assign PINs,
or turn a grant on. A second run only reads the catalog.

Usage:
  python backend/scripts/apply_checkout_identity_schema.py
  python backend/scripts/apply_checkout_identity_schema.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_env():
    for env_path in (ROOT / ".env", Path("/Users/kamisb./laundry_app/.env")):
        if not env_path.exists():
            continue
        for line in env_path.read_text().splitlines():
            if not line or line.strip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return


def _connect():
    import mysql.connector

    return mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
        port=int(os.getenv("MYSQL_PORT") or 3306),
        autocommit=False,
    )


def _one(cursor, sql, params=()):
    cursor.execute(sql, params)
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()))
    return row[0]


def _column(cursor, table, column):
    cursor.execute(
        """
        SELECT COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = %s
          AND COLUMN_NAME = %s
        """,
        (table, column),
    )
    row = cursor.fetchone()
    if not row:
        return None
    if isinstance(row, dict):
        return {
            "type": row["COLUMN_TYPE"],
            "nullable": row["IS_NULLABLE"],
            "default": row["COLUMN_DEFAULT"],
        }
    return {"type": row[0], "nullable": row[1], "default": row[2]}


def _report(cursor):
    live = _one(
        cursor,
        """
        SELECT COUNT(*)
        FROM auth_sessions
        WHERE revoked = 0 AND expires_at > UTC_TIMESTAMP()
        """,
    )
    max_remaining = _one(
        cursor,
        """
        SELECT TIMESTAMPDIFF(SECOND, UTC_TIMESTAMP(), MAX(expires_at))
        FROM auth_sessions
        WHERE revoked = 0 AND expires_at > UTC_TIMESTAMP()
        """,
    )
    longest_granted = _one(
        cursor,
        """
        SELECT MAX(TIMESTAMPDIFF(SECOND, created_at, expires_at))
        FROM auth_sessions
        WHERE revoked = 0 AND expires_at > UTC_TIMESTAMP() AND created_at IS NOT NULL
        """,
    )
    luna_live = _one(
        cursor,
        """
        SELECT COUNT(*)
        FROM auth_sessions s
        JOIN users u ON u.id = s.user_id
        WHERE LOWER(u.username) = 'luna'
          AND s.revoked = 0
          AND s.expires_at > UTC_TIMESTAMP()
        """,
    )
    report = {
        "live_sessions": int(live or 0),
        "max_remaining_seconds": None if max_remaining is None else int(max_remaining),
        "longest_granted_lifetime_seconds": None
        if longest_granted is None
        else int(longest_granted),
        "luna_live_sessions": int(luna_live or 0),
        "checkout_rows": int(_one(cursor, "SELECT COUNT(*) FROM checkout_log") or 0),
        "historical_frontdesk_rows": int(
            _one(
                cursor,
                "SELECT COUNT(*) FROM checkout_log WHERE employee = 'FrontDesk'",
            )
            or 0
        ),
        "checked_out_by": _column(cursor, "checkout_log", "checked_out_by"),
        "history_checked_out_by": _column(cursor, "checkout_history_checkouts", "checked_out_by"),
        "pin_hub_module": _column(cursor, "auth_sessions", "pin_hub_module"),
        "allow_checkout": _column(cursor, "employee_mobile_pin_access", "allow_checkout"),
        "allow_rush_checkout": _column(cursor, "employee_mobile_pin_access", "allow_rush_checkout"),
    }
    if report["pin_hub_module"]:
        report["tagged_sessions"] = int(
            _one(
                cursor,
                "SELECT COUNT(*) FROM auth_sessions WHERE pin_hub_module IS NOT NULL",
            )
            or 0
        )
        report["luna_live_untagged"] = int(
            _one(
                cursor,
                """
                SELECT COUNT(*)
                FROM auth_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE LOWER(u.username) = 'luna'
                  AND s.revoked = 0
                  AND s.expires_at > UTC_TIMESTAMP()
                  AND s.pin_hub_module IS NULL
                """,
            )
            or 0
        )
    if report["checked_out_by"]:
        report["identity_filled_rows"] = int(
            _one(
                cursor,
                "SELECT COUNT(*) FROM checkout_log WHERE checked_out_by IS NOT NULL",
            )
            or 0
        )
    if report["allow_checkout"]:
        report["checkout_grants_on"] = int(
            _one(
                cursor,
                "SELECT COUNT(*) FROM employee_mobile_pin_access WHERE allow_checkout <> 0",
            )
            or 0
        )
        report["rush_grants_on"] = int(
            _one(
                cursor,
                "SELECT COUNT(*) FROM employee_mobile_pin_access WHERE allow_rush_checkout <> 0",
            )
            or 0
        )
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    _load_env()
    conn = _connect()
    cursor = conn.cursor()
    try:
        before = _report(cursor)
        print(json.dumps({"mode": "before", **before}, default=str, sort_keys=True))
        if not args.apply:
            return
        from backend.checkout_accountability import ensure_checkout_identity_schema
        from backend.employee_mobile_pin_access import ensure_checkout_lane_permission_columns

        ensure_checkout_identity_schema(cursor)
        ensure_checkout_lane_permission_columns(cursor)
        ensure_checkout_identity_schema(cursor)
        ensure_checkout_lane_permission_columns(cursor)
        conn.commit()
        after = _report(cursor)
        print(json.dumps({"mode": "after", **after}, default=str, sort_keys=True))
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    main()
