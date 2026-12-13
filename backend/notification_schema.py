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
    suppressed = ensure_column(
        cursor,
        "push_device_registrations",
        "detail_suppressed",
        "ALTER TABLE push_device_registrations ADD COLUMN detail_suppressed TINYINT NOT NULL DEFAULT 0",
    )
    for name, statement in (
        ("idempotency_key", "ALTER TABLE notification_deliveries ADD COLUMN idempotency_key VARCHAR(128) NULL"),
        ("claim_owner", "ALTER TABLE notification_deliveries ADD COLUMN claim_owner VARCHAR(64) NULL"),
        ("claimed_at", "ALTER TABLE notification_deliveries ADD COLUMN claimed_at DATETIME NULL"),
    ):
        ensure_column(cursor, "notification_deliveries", name, statement)
    return {"tables": applied, "device_class_added": device_class, "detail_suppressed_added": suppressed}


def _count(row) -> int:
    if not row:
        return 0
    if isinstance(row, dict):
        return int(row.get("total") or row.get("COUNT(*)") or 0)
    return int(row[0])


def ensure_column(cursor, table_name: str, column_name: str, statement: str) -> bool:
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        """,
        (table_name,),
    )
    if _count(cursor.fetchone()) == 0:
        return False
    cursor.execute(
        """
        SELECT COUNT(*) AS total
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s
        """,
        (table_name, column_name),
    )
    if _count(cursor.fetchone()) > 0:
        return False
    cursor.execute(statement)
    return True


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
