"""Register Inventory V2 permission definitions. Does not grant them.

Refuses a production host unless INVENTORY_PERMISSIONS_CONFIRM=yes.
Does not change role_permissions, balances, entitlements, or the catalog.
"""

from __future__ import annotations

import os

import mysql.connector

from backend.inventory_v3 import register_inventory_v3_permission_definitions


def apply() -> None:
    host = os.environ.get("MYSQL_HOST", "")
    database = os.environ.get("MYSQL_DATABASE", "")
    if not host or not database:
        raise SystemExit("MYSQL_HOST and MYSQL_DATABASE are required")
    if database == "laundryapp" or "azure" in host:
        if os.environ.get("INVENTORY_PERMISSIONS_CONFIRM") != "yes":
            raise SystemExit("Refusing production. Permissions were not changed.")
    conn = mysql.connector.connect(
        host=host,
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=database,
    )
    cursor = conn.cursor(dictionary=True)
    before = _grant_count(cursor)
    result = register_inventory_v3_permission_definitions(cursor)
    conn.commit()
    after = _grant_count(cursor)
    cursor.close()
    conn.close()
    if after != before or result.get("role_grants") != 0:
        raise SystemExit("permission_migration_changed_role_grants")
    print("permission_definitions_ready")
    print(f"definitions={result.get('definitions')}")
    print("role_grants_not_changed")
    print("catalog_not_applied")


def _grant_count(cursor) -> int:
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "role_permissions") or not table_exists(cursor, "permissions"):
        return 0
    cursor.execute(
        """
        SELECT COUNT(*) AS c
        FROM role_permissions rp
        JOIN permissions p ON p.id = rp.permission_id
        WHERE p.perm_key LIKE 'inventory.%'
        """
    )
    return int((cursor.fetchone() or {}).get("c") or 0)


if __name__ == "__main__":
    apply()
