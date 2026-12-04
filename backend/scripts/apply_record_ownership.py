"""Backup, apply, and verify checkout and attendance organization ownership.

Dry-run is the default and does not change the database. ``--apply`` writes a
private backup, checks that backup, then adds the nullable columns and fills
only rows whose organization is proven.

Rollback is ``--rollback``. It drops the new columns and leaves every other
column, including payroll, unchanged.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.record_ownership import (  # noqa: E402
    backfill_attendance_organization,
    backfill_checkout_organization,
)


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


def _column_exists(cursor, table, column):
    cursor.execute(f"SHOW COLUMNS FROM {table} LIKE %s", (column,))
    return cursor.fetchone() is not None


def _count(cursor, sql, params=()):
    cursor.execute(sql, params)
    row = cursor.fetchone()
    return int(list(row.values())[0] if isinstance(row, dict) else row[0])


def _ownership_counts(cursor):
    checkout_total = _count(cursor, "SELECT COUNT(*) FROM checkout_log")
    attendance_total = _count(cursor, "SELECT COUNT(*) FROM attendance_events")
    checkout_proven = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM checkout_log c
        JOIN orders_staging o ON o.id = c.order_id
        WHERE o.organization_id IS NOT NULL
        """,
    )
    checkout_unknown = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM checkout_log c
        LEFT JOIN orders_staging o ON o.id = c.order_id
        LEFT JOIN orders_final f ON f.id = c.order_id
        WHERE o.id IS NULL AND f.id IS NULL
        """,
    )
    attendance_proven = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM attendance_events a
        JOIN users u ON u.id = a.employee_id
        WHERE u.organization_id IS NOT NULL
        """,
    )
    attendance_unknown = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM attendance_events a
        LEFT JOIN users u ON u.id = a.employee_id
        WHERE u.id IS NULL
        """,
    )
    return {
        "checkout_total": checkout_total,
        "checkout_proven": checkout_proven,
        "checkout_unknown": checkout_unknown,
        "attendance_total": attendance_total,
        "attendance_proven": attendance_proven,
        "attendance_unknown": attendance_unknown,
        "checkout_column": _column_exists(cursor, "checkout_log", "organization_id"),
        "attendance_column": _column_exists(cursor, "attendance_events", "organization_id"),
    }


def _write_backup(cursor, destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    os.chmod(destination, 0o700)
    manifest = {"tables": {}}
    for table in ("checkout_log", "attendance_events"):
        cursor.execute(f"SELECT * FROM {table} ORDER BY id")
        rows = cursor.fetchall()
        columns = list(cursor.column_names)
        target = destination / f"{table}.jsonl"
        with target.open("w") as handle:
            for row in rows:
                handle.write(json.dumps(dict(zip(columns, row)), default=str) + "\n")
        os.chmod(target, 0o600)
        ids = [int(dict(zip(columns, row))["id"]) for row in rows]
        manifest["tables"][table] = {
            "rows": len(rows),
            "min_id": min(ids) if ids else None,
            "max_id": max(ids) if ids else None,
            "id_sum": sum(ids) if ids else 0,
        }
    manifest_path = destination / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    os.chmod(manifest_path, 0o600)
    for table, expected in manifest["tables"].items():
        seen = 0
        id_sum = 0
        with (destination / f"{table}.jsonl").open() as handle:
            for line in handle:
                seen += 1
                id_sum += int(json.loads(line)["id"])
        if seen != expected["rows"] or id_sum != expected["id_sum"]:
            raise RuntimeError(f"Backup verification failed for {table}")
    return manifest


def _add_column(cursor, table, constraint):
    if _column_exists(cursor, table, "organization_id"):
        return
    cursor.execute(
        f"""
        ALTER TABLE {table}
          ADD COLUMN organization_id INT NULL,
          ADD INDEX idx_{table}_organization (organization_id)
        """
    )
    cursor.execute(
        f"""
        ALTER TABLE {table}
          ADD CONSTRAINT {constraint}
          FOREIGN KEY (organization_id) REFERENCES organizations(id)
        """
    )


def _drop_column(cursor, table, constraint):
    if not _column_exists(cursor, table, "organization_id"):
        return
    cursor.execute(
        """
        SELECT CONSTRAINT_NAME
        FROM information_schema.TABLE_CONSTRAINTS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = %s
          AND CONSTRAINT_NAME = %s
        """,
        (table, constraint),
    )
    if cursor.fetchone():
        cursor.execute(f"ALTER TABLE {table} DROP FOREIGN KEY {constraint}")
    cursor.execute(f"ALTER TABLE {table} DROP INDEX idx_{table}_organization")
    cursor.execute(f"ALTER TABLE {table} DROP COLUMN organization_id")


def _verify_applied(cursor, before):
    after = _ownership_counts(cursor)
    if after["checkout_total"] != before["checkout_total"]:
        raise RuntimeError("checkout_log row count changed")
    if after["attendance_total"] != before["attendance_total"]:
        raise RuntimeError("attendance_events row count changed")
    mismatched_checkout = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM checkout_log c
        JOIN orders_staging o ON o.id = c.order_id
        WHERE c.organization_id IS NOT NULL
          AND c.organization_id <> o.organization_id
        """,
    )
    if mismatched_checkout:
        raise RuntimeError("checkout organization does not match its order")
    unknown_assigned = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM checkout_log c
        LEFT JOIN orders_staging o ON o.id = c.order_id
        LEFT JOIN orders_final f ON f.id = c.order_id
        WHERE o.id IS NULL AND f.id IS NULL AND c.organization_id IS NOT NULL
        """,
    )
    if unknown_assigned:
        raise RuntimeError("an unmatched checkout row was assigned an organization")
    deleted_employee_assigned = _count(
        cursor,
        """
        SELECT COUNT(*)
        FROM attendance_events a
        LEFT JOIN users u ON u.id = a.employee_id
        WHERE u.id IS NULL AND a.organization_id IS NOT NULL
        """,
    )
    if deleted_employee_assigned:
        raise RuntimeError("an attendance row for a missing employee was assigned")
    return after


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.apply and args.rollback:
        raise SystemExit("Choose either --apply or --rollback")
    _load_env()
    conn = _connect()
    cursor = conn.cursor()
    try:
        before = _ownership_counts(cursor)
        print(json.dumps({"mode": "plan", **before}, sort_keys=True))
        if not args.apply and not args.rollback:
            return
        if args.rollback:
            _drop_column(cursor, "checkout_log", "fk_checkout_log_organization")
            _drop_column(cursor, "attendance_events", "fk_attendance_events_organization")
            conn.commit()
            print(json.dumps({"mode": "rolled_back", **_ownership_counts(cursor)}, sort_keys=True))
            return
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        backup_dir = Path(f"/tmp/record-ownership-backup-{stamp}")
        manifest = _write_backup(cursor, backup_dir)
        print(json.dumps({"backup": str(backup_dir), "verified": manifest["tables"]}, sort_keys=True))
        try:
            _add_column(cursor, "checkout_log", "fk_checkout_log_organization")
            _add_column(cursor, "attendance_events", "fk_attendance_events_organization")
            checkout = backfill_checkout_organization(cursor)
            attendance = backfill_attendance_organization(cursor)
            after = _verify_applied(cursor, before)
            conn.commit()
        except Exception:
            conn.rollback()
            _drop_column(cursor, "checkout_log", "fk_checkout_log_organization")
            _drop_column(cursor, "attendance_events", "fk_attendance_events_organization")
            conn.commit()
            raise
        print(json.dumps({
            "mode": "applied",
            "checkout_backfill": checkout,
            "attendance_backfill": attendance,
            **after,
        }, sort_keys=True))
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    main()
