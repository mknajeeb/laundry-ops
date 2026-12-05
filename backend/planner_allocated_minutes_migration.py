"""Explicit migration for planned task minutes.

Planner reads and writes do not add this column. Apply it before the
application revision that depends on ``estimated_minutes``.
NULL keeps its meaning: the assignment never stored a duration.
"""

from __future__ import annotations

import re
from typing import Any

from backend.ta_helpers import table_exists

TABLE = "planned_weekly_schedule_responsibilities"
COLUMN = "estimated_minutes"
_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


def _table_name(table: str | None) -> str:
    name = str(table or TABLE)
    if not _IDENT.match(name):
        raise ValueError("Unsafe table name")
    return name


def allocated_minutes_ready(cursor, *, table: str | None = None) -> bool:
    name = _table_name(table)
    if not table_exists(cursor, name):
        return False
    cursor.execute(f"SHOW COLUMNS FROM {name} LIKE %s", (COLUMN,))
    row = cursor.fetchone()
    if not row:
        return False
    field = row.get("Field") if isinstance(row, dict) else row[0]
    return str(field or "").lower() == COLUMN


def apply_allocated_minutes_migration(cursor, *, table: str | None = None) -> dict[str, Any]:
    """Add the nullable column when it is absent. Does not update any row."""
    name = _table_name(table)
    if not table_exists(cursor, name):
        return {"applied": False, "already_present": False, "reason": "table_missing", "table": name}
    if allocated_minutes_ready(cursor, table=name):
        return {"applied": False, "already_present": True, "table": name, "column": COLUMN}
    cursor.execute(
        f"ALTER TABLE {name} ADD COLUMN {COLUMN} INT NULL DEFAULT NULL"
    )
    return {"applied": True, "already_present": False, "table": name, "column": COLUMN}


def rollback_allocated_minutes_migration(cursor, *, table: str | None = None) -> dict[str, Any]:
    """Drop the column. Assignment rows stay. Saved minute values on that column are removed."""
    name = _table_name(table)
    if not table_exists(cursor, name) or not allocated_minutes_ready(cursor, table=name):
        return {"rolled_back": False, "already_absent": True, "table": name}
    cursor.execute(f"ALTER TABLE {name} DROP COLUMN {COLUMN}")
    return {"rolled_back": True, "already_absent": False, "table": name}
