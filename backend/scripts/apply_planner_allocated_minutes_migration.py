"""Apply or roll back the planner allocated-minutes column.

Dry-run is the default and does not change the database.

  python backend/scripts/apply_planner_allocated_minutes_migration.py
  python backend/scripts/apply_planner_allocated_minutes_migration.py --apply
  python backend/scripts/apply_planner_allocated_minutes_migration.py --rollback

Run --apply before starting a Planner revision that reads estimated_minutes.
Do not use --rollback after managers have saved duration-only minutes.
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


def _load_env() -> None:
    for env_path in (ROOT / ".env", Path("/Users/kamisb./laundry_app/.env")):
        if not env_path.exists():
            continue
        for line in env_path.read_text().splitlines():
            if not line or line.strip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.apply and args.rollback:
        print(json.dumps({"error": "Choose apply or rollback."}))
        return 2
    _load_env()
    import mysql.connector

    from backend.planner_allocated_minutes_migration import (
        allocated_minutes_ready,
        apply_allocated_minutes_migration,
        rollback_allocated_minutes_migration,
    )

    conn = mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        port=int(os.getenv("MYSQL_PORT") or 3306),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.getenv("MYSQL_DATABASE") or "laundryapp",
    )
    cursor = conn.cursor(dictionary=True)
    try:
        before = allocated_minutes_ready(cursor)
        if args.apply:
            result = apply_allocated_minutes_migration(cursor)
            conn.commit()
        elif args.rollback:
            result = rollback_allocated_minutes_migration(cursor)
            conn.commit()
        else:
            result = {"dry_run": True, "column_present": before}
        result["column_present"] = allocated_minutes_ready(cursor)
        print(json.dumps(result))
        return 0
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
