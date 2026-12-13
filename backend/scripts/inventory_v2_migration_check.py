"""Replay a pre-V2 inventory shape and apply the explicit migration twice.

Uses 127.0.0.1:3307 database inventory_v2_migration only.
Refuses Azure and laundryapp. Does not read production .env.

    python3 -m backend.scripts.inventory_v2_migration_check
"""

from __future__ import annotations

import sys
from decimal import Decimal

import mysql.connector

from backend.inventory_module import apply_inventory_schema
from backend.inventory_v3 import (
    maybe_migrate_catalog,
    register_inventory_v3_permission_definitions,
    require_inventory_v3_schema,
)

HOST = "127.0.0.1"
PORT = 3307
USER = "root"
DATABASE = "inventory_v2_migration"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS" if ok else "FAIL"), name, detail)
    if not ok:
        FAILURES.append(name)


def connect(database: str | None = DATABASE):
    if "azure" in HOST or DATABASE == "laundryapp":
        raise SystemExit("Refusing a production database target")
    return mysql.connector.connect(host=HOST, port=PORT, user=USER, database=database, autocommit=False)


def main() -> int:
    root = connect(None)
    cur = root.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {DATABASE}")
    cur.execute(f"CREATE DATABASE {DATABASE} CHARACTER SET utf8mb4")
    root.commit()
    cur.close()
    root.close()

    conn = connect()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        """
        CREATE TABLE organizations (
          id INT PRIMARY KEY,
          slug VARCHAR(64) NOT NULL,
          name VARCHAR(128) NOT NULL,
          active TINYINT NOT NULL DEFAULT 1
        )
        """
    )
    cur.execute(
        """
        INSERT INTO organizations (id, slug, name) VALUES
        (1, 'washpro', 'Washpro'),
        (3, 'veewash', 'VeeWash'),
        (9, 'future-plant', 'Future Plant')
        """
    )
    cur.execute(
        """
        CREATE TABLE inventory_categories (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          name VARCHAR(100) NOT NULL,
          sort_order INT NOT NULL DEFAULT 0,
          is_active TINYINT NOT NULL DEFAULT 1,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          UNIQUE KEY uq_inv_cat_org_name (organization_id, name)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE inventory_vendors (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          name VARCHAR(150) NOT NULL,
          notes VARCHAR(500) NULL,
          is_active TINYINT NOT NULL DEFAULT 1,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE inventory_items (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          item_name VARCHAR(150) NOT NULL,
          category VARCHAR(20) NOT NULL DEFAULT 'SUPPLY',
          vendor_name VARCHAR(150) NULL,
          unit_label VARCHAR(50) NOT NULL DEFAULT 'unit',
          reorder_threshold DECIMAL(10,2) NOT NULL DEFAULT 0,
          on_hand_qty DECIMAL(10,2) NOT NULL DEFAULT 0,
          active TINYINT NOT NULL DEFAULT 1,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE inventory_orders (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          vendor_name VARCHAR(150) NULL,
          status VARCHAR(20) NOT NULL DEFAULT 'RECEIVED',
          grand_total DECIMAL(12,2) NOT NULL DEFAULT 0,
          ordered_by_name VARCHAR(150) NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE inventory_order_lines (
          id INT AUTO_INCREMENT PRIMARY KEY,
          order_id INT NOT NULL,
          item_id INT NOT NULL,
          qty_ordered DECIMAL(10,2) NOT NULL DEFAULT 0,
          qty_received DECIMAL(10,2) NOT NULL DEFAULT 0,
          unit_cost DECIMAL(12,4) NOT NULL DEFAULT 0
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE permissions (
          id INT AUTO_INCREMENT PRIMARY KEY,
          perm_key VARCHAR(80) NOT NULL,
          description VARCHAR(255) NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE role_permissions (
          role_id INT NOT NULL,
          permission_id INT NOT NULL
        )
        """
    )
    cur.execute("INSERT INTO inventory_categories (organization_id, name) VALUES (3, 'Laundry Chemicals & Consumables'), (1, 'Laundry Chemicals & Consumables')")
    cur.execute("INSERT INTO inventory_vendors (organization_id, name) VALUES (3, 'BJ''s'), (1, 'BJ''s')")
    cur.execute(
        """
        INSERT INTO inventory_items (organization_id, item_name, on_hand_qty, unit_label) VALUES
        (3, 'Tide – Scented', 8, 'Bottle'),
        (3, '40 inch poly bag', 12, 'Case'),
        (3, 'Drop Off Detergent', 3, 'Drum'),
        (1, 'Tide – Scented', 5, 'Bottle'),
        (1, 'Dryer Sheets – Scented', 4, 'Box')
        """
    )
    cur.execute(
        """
        INSERT INTO inventory_orders (organization_id, vendor_name, status, grand_total, ordered_by_name)
        VALUES (3, 'BJ''s', 'RECEIVED', 40.00, 'Existing buyer')
        """
    )
    cur.execute("INSERT INTO inventory_order_lines (order_id, item_id, qty_ordered, qty_received, unit_cost) VALUES (1, 1, 4, 4, 10)")
    conn.commit()

    before = _fingerprint(cur)
    apply_inventory_schema(cur)
    conn.commit()
    require_inventory_v3_schema(cur)
    after_first = _fingerprint(cur)
    check("existing balances survive the first schema apply", before == after_first, str(after_first))
    cur.execute("SELECT COUNT(*) AS c FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'inventory_items' AND column_name = 'balance_confirmed'")
    check("balance_confirmed column is present", int(cur.fetchone()["c"]) == 1)
    apply_inventory_schema(cur)
    conn.commit()
    after_second = _fingerprint(cur)
    check("running the schema migration again changes nothing", after_first == after_second)

    cur.execute("SELECT COUNT(*) AS c FROM role_permissions")
    grants_before = int(cur.fetchone()["c"])
    register_inventory_v3_permission_definitions(cur)
    conn.commit()
    register_inventory_v3_permission_definitions(cur)
    conn.commit()
    cur.execute("SELECT COUNT(*) AS c FROM role_permissions")
    grants_after = int(cur.fetchone()["c"])
    check("permission definitions do not grant roles", grants_before == 0 and grants_after == 0, f"{grants_before}->{grants_after}")

    first = maybe_migrate_catalog(cur, 3, force=True)
    conn.commit()
    cur.execute("SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = 3")
    veewash_count = int(cur.fetchone()["c"])
    second = maybe_migrate_catalog(cur, 3, force=True)
    conn.commit()
    cur.execute("SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = 3")
    veewash_again = int(cur.fetchone()["c"])
    check("catalog apply does not duplicate VeeWash products", veewash_count == veewash_again, f"{veewash_count} -> {veewash_again}")
    cur.execute("SELECT on_hand_qty FROM inventory_items WHERE organization_id = 3 AND item_name = 'Tide – Scented'")
    tide = cur.fetchone()
    check("Tide balance remains 8 after catalog apply", tide and Decimal(str(tide["on_hand_qty"])) == Decimal("8"), str(tide))
    cur.execute("SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = 3 AND item_name = '40 inch poly bag'")
    check("40 inch poly bag remains its own product", int(cur.fetchone()["c"]) == 1)
    cur.execute("SELECT id, grand_total, ordered_by_name FROM inventory_orders WHERE organization_id = 3")
    order = cur.fetchone()
    check(
        "existing VeeWash invoice remains readable",
        order and Decimal(str(order["grand_total"])) == Decimal("40.00") and order["ordered_by_name"] == "Existing buyer",
        str(order),
    )
    cur.execute("SELECT on_hand_qty FROM inventory_items WHERE organization_id = 1 AND item_name = 'Dryer Sheets – Scented'")
    sheets = cur.fetchone()
    check("Washpro dryer sheets stay on Washpro", sheets and Decimal(str(sheets["on_hand_qty"])) == Decimal("4"), str(sheets))
    cur.execute("SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = 9")
    check("future company does not inherit a catalog", int(cur.fetchone()["c"]) == 0)
    check("catalog summary was returned", isinstance(first, dict) and second is not None)
    cur.close()
    conn.close()
    print("ALL CHECKS PASSED" if not FAILURES else f"{len(FAILURES)} failed")
    return 1 if FAILURES else 0


def _fingerprint(cur) -> list[tuple]:
    cur.execute(
        """
        SELECT organization_id, item_name, on_hand_qty
        FROM inventory_items
        ORDER BY organization_id, item_name
        """
    )
    return [(int(r["organization_id"]), r["item_name"], str(r["on_hand_qty"])) for r in cur.fetchall()]


if __name__ == "__main__":
    sys.exit(main())
