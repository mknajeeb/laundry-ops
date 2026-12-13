"""Apply inventory schema only. Does not migrate catalog data.

Refuses a production host unless INVENTORY_SCHEMA_CONFIRM=yes.
Never call this against production without that confirmation, and never from a test.
"""

from __future__ import annotations

import os

import mysql.connector

from backend.inventory_module import apply_inventory_schema


def apply() -> None:
    host = os.environ.get("MYSQL_HOST", "")
    database = os.environ.get("MYSQL_DATABASE", "")
    if not host or not database:
        raise SystemExit("MYSQL_HOST and MYSQL_DATABASE are required")
    if database == "laundryapp" or "azure" in host:
        if os.environ.get("INVENTORY_SCHEMA_CONFIRM") != "yes":
            raise SystemExit("Refusing production. Schema was not changed.")
    conn = mysql.connector.connect(
        host=host,
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=database,
    )
    cursor = conn.cursor(dictionary=True)
    apply_inventory_schema(cursor)
    conn.commit()
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = 'inventory_items' AND column_name = 'balance_confirmed'
        """
    )
    ready = int((cursor.fetchone() or {}).get("c") or 0) == 1
    cursor.close()
    conn.close()
    if not ready:
        raise SystemExit("schema_not_ready")
    print("schema_ready")
    print("permissions_not_changed")
    print("catalog_not_applied")


if __name__ == "__main__":
    apply()
