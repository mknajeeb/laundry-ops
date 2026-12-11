"""Apply the additive notification schema.

The SQL file creates the outbox, inbox, and per-recipient delivery tables.
device_class is added only when the registration table is already present and
the column is missing. Nothing in this module drops notification history.
"""

from __future__ import annotations

from pathlib import Path

MIGRATION_FILE = Path(__file__).resolve().parents[1] / "backend" / "sql" / "notification_infra_v2.sql"
ROLLBACK_FILE = Path(__file__).resolve().parents[1] / "backend" / "sql" / "notification_infra_v2_rollback.sql"


def _statements(sql: str) -> list[str]:
    cleaned = []
    for line in sql.splitlines():
        if line.strip().startswith("--"):
            continue
        cleaned.append(line)
    chunks = []
    for chunk in "\n".join(cleaned).split(";"):
        statement = chunk.strip()
        if statement:
            chunks.append(statement)
    return chunks


def apply_notification_schema(cursor) -> dict:
    """Create missing notification tables and the device class column."""
    applied = []
    for statement in _statements(MIGRATION_FILE.read_text()):
        cursor.execute(statement)
        applied.append(statement.split()[2] if statement.upper().startswith("CREATE") else "statement")
    device_class = ensure_device_class_column(cursor)
    return {"tables": applied, "device_class_added": device_class}


def _count(row) -> int:
    if not row:
        return 0
    if isinstance(row, dict):
        return int(row.get("total") or row.get("COUNT(*)") or 0)
    return int(row[0])


def ensure_device_class_column(cursor) -> bool:
    """Persist device classification on the registration row. NULL means unset."""
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'push_device_registrations'
        """
    )
    if _count(cursor.fetchone()) == 0:
        return False
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'push_device_registrations'
          AND COLUMN_NAME = 'device_class'
        """
    )
    if _count(cursor.fetchone()) > 0:
        return False
    cursor.execute(
        "ALTER TABLE push_device_registrations ADD COLUMN device_class VARCHAR(32) NULL"
    )
    return True
