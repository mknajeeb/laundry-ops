"""Inventory v3 operations on the existing inventory tables.

Shopping lists, invoice restocking, Rinse reimbursement, and the standard
catalog all extend inventory_items / inventory_orders / inventory_stock_checks.
They do not create a second inventory ledger.
"""

from __future__ import annotations

import csv
import io
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.business_time import business_today
from backend.inventory_catalog import (
    CATALOG,
    CATALOG_BY_SKU,
    STANDARD_CATEGORIES,
    catalog_presence,
    group_shopping,
    match_existing_item,
    resolve_company_slug,
    shopping_plaintext,
    suggest_reorder,
)
from backend.inventory_constants import (
    ORDER_CANCELLED,
    ORDER_ORDERED,
    ORDER_PARTIALLY_RECEIVED,
    ORDER_RECEIVED,
)
from backend.ta_helpers import table_exists

CATALOG_MIGRATION_KEY = "catalog_v3_applied"
MONEY = Decimal("0.01")


def _column_exists(cursor, table: str, column: str) -> bool:
    from backend.inventory_module import _column_exists as exists

    return exists(cursor, table, column)


def _add_col(cursor, table: str, column: str, ddl: str) -> None:
    if table_exists(cursor, table) and not _column_exists(cursor, table, column):
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


class InventorySchemaNotReady(RuntimeError):
    """Inventory V2 code is running before the explicit schema migration."""


def require_inventory_v3_schema(cursor) -> None:
    """Confirm the migration already ran. Does not change the database."""
    from backend.ta_helpers import table_exists as _table_exists

    ready = (
        _table_exists(cursor, "inventory_items")
        and _column_exists(cursor, "inventory_items", "balance_confirmed")
        and _table_exists(cursor, "inventory_rinse_submissions")
    )
    if not ready:
        raise InventorySchemaNotReady("Inventory schema has not been applied")


def ensure_v3_schema(cursor) -> None:
    """Request path. Never adds tables, columns, grants, catalog rows, or entitlements."""
    require_inventory_v3_schema(cursor)


def apply_inventory_v3_schema(cursor) -> None:
    """Explicit migration. Additive columns and child tables only."""
    from backend.ta_helpers import invalidate_table_schema

    for name in (
        "inventory_categories",
        "inventory_items",
        "inventory_stock_checks",
        "inventory_orders",
        "inventory_order_lines",
        "inventory_shopping_overrides",
    ):
        invalidate_table_schema(name)
    if table_exists(cursor, "inventory_categories"):
        _add_col(cursor, "inventory_categories", "short_label", "VARCHAR(40) NULL")
    if table_exists(cursor, "inventory_items"):
        for col, ddl in (
            ("inventory_type", "VARCHAR(20) NOT NULL DEFAULT 'CONSUMABLE'"),
            ("purchase_unit", "VARCHAR(50) NULL"),
            ("stock_unit", "VARCHAR(50) NULL"),
            ("include_quick_check", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("rinse_eligible", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("status_low_qty", "DECIMAL(10,2) NOT NULL DEFAULT 0"),
            ("status_out_qty", "DECIMAL(10,2) NOT NULL DEFAULT 0"),
            ("allow_partial", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("catalog_status", "VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'"),
            ("proposed_vendor", "VARCHAR(150) NULL"),
            ("balance_confirmed", "TINYINT(1) NULL"),
            ("company_scope", "VARCHAR(20) NULL"),
        ):
            _add_col(cursor, "inventory_items", col, ddl)
    if table_exists(cursor, "inventory_stock_checks"):
        _add_col(cursor, "inventory_stock_checks", "check_type", "VARCHAR(10) NOT NULL DEFAULT 'FULL'")
        _add_col(cursor, "inventory_stock_checks", "items_checked", "INT NULL")
        _add_col(cursor, "inventory_stock_checks", "items_low", "INT NULL")
        _add_col(cursor, "inventory_stock_checks", "items_out", "INT NULL")
        _add_col(cursor, "inventory_stock_checks", "items_to_order", "INT NULL")
    if table_exists(cursor, "inventory_orders"):
        for col, ddl in (
            ("vendor_invoice_number", "VARCHAR(80) NULL"),
            ("invoice_date", "DATE NULL"),
            ("purchase_date", "DATE NULL"),
            ("internal_number", "VARCHAR(40) NULL"),
            ("idempotency_key", "VARCHAR(80) NULL"),
            ("receipt_status", "VARCHAR(30) NULL"),
            ("vendor_payment_status", "VARCHAR(30) NOT NULL DEFAULT 'UNPAID'"),
            ("rinse_status", "VARCHAR(30) NOT NULL DEFAULT 'NOT_ELIGIBLE'"),
            ("rinse_claim_amount", "DECIMAL(12,2) NOT NULL DEFAULT 0"),
            ("rinse_shared", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("rinse_shared_at", "DATETIME NULL"),
            ("rinse_shared_by", "VARCHAR(150) NULL"),
            ("attachment_json", "MEDIUMTEXT NULL"),
            ("shared_attachment_json", "MEDIUMTEXT NULL"),
            ("purchased_by_name", "VARCHAR(150) NULL"),
            ("source_type", "VARCHAR(30) NOT NULL DEFAULT 'PURCHASE'"),
            ("rounding_adjustment", "DECIMAL(12,2) NOT NULL DEFAULT 0"),
            ("rinse_declined", "TINYINT(1) NOT NULL DEFAULT 0"),
        ):
            _add_col(cursor, "inventory_orders", col, ddl)
        _ensure_index(cursor, "inventory_orders", "uq_inv_order_idem", "UNIQUE KEY uq_inv_order_idem (organization_id, idempotency_key)")
    if table_exists(cursor, "inventory_order_lines"):
        for col, ddl in (
            ("pack_size", "DECIMAL(10,2) NOT NULL DEFAULT 1"),
            ("purchase_unit", "VARCHAR(50) NULL"),
            ("receiving_organization_id", "INT NULL"),
            ("rinse_eligible", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("claim_amount", "DECIMAL(12,2) NOT NULL DEFAULT 0"),
            ("is_non_stock", "TINYINT(1) NOT NULL DEFAULT 0"),
            ("expense_label", "VARCHAR(150) NULL"),
        ):
            _add_col(cursor, "inventory_order_lines", col, ddl)
    _ensure_child_tables(cursor)
    if table_exists(cursor, "inventory_shopping_overrides"):
        _add_col(cursor, "inventory_shopping_overrides", "vendor_id", "INT NULL")


def _ensure_index(cursor, table: str, index_name: str, ddl: str) -> None:
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM information_schema.statistics
        WHERE table_schema = DATABASE() AND table_name = %s AND index_name = %s
        """,
        (table, index_name),
    )
    if int((cursor.fetchone() or {}).get("c") or 0) == 0:
        try:
            cursor.execute(f"ALTER TABLE {table} ADD {ddl}")
        except Exception:
            pass


def _ensure_child_tables(cursor) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_item_vendors (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          item_id INT NOT NULL,
          vendor_id INT NOT NULL,
          is_default TINYINT(1) NOT NULL DEFAULT 0,
          purchase_unit VARCHAR(50) NULL,
          pack_size DECIMAL(10,2) NULL,
          unit_cost DECIMAL(12,4) NULL,
          UNIQUE KEY uq_inv_item_vendor (item_id, vendor_id),
          INDEX idx_inv_iv_org (organization_id, item_id)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_shopping_overrides (
          organization_id INT NOT NULL,
          item_id INT NOT NULL,
          purchase_qty DECIMAL(10,2) NULL,
          updated_by VARCHAR(150) NULL,
          updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (organization_id, item_id)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_migration_runs (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          migration_key VARCHAR(40) NOT NULL,
          summary_json MEDIUMTEXT NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          INDEX idx_inv_mig_org (organization_id, migration_key)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_rinse_submissions (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          submission_number VARCHAR(40) NOT NULL,
          submitted_at DATETIME NOT NULL,
          submitted_by_user_id INT NULL,
          submitted_by_name VARCHAR(150) NOT NULL,
          total_claim DECIMAL(12,2) NOT NULL DEFAULT 0,
          notes VARCHAR(500) NULL,
          attachment_json MEDIUMTEXT NULL,
          status VARCHAR(20) NOT NULL DEFAULT 'SUBMITTED',
          UNIQUE KEY uq_rinse_sub_num (organization_id, submission_number)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_rinse_submission_invoices (
          id INT AUTO_INCREMENT PRIMARY KEY,
          submission_id INT NOT NULL,
          order_id INT NOT NULL,
          claim_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
          UNIQUE KEY uq_rinse_sub_order (submission_id, order_id),
          INDEX idx_rinse_sub_order (order_id)
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_rinse_payments (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          payment_date DATE NOT NULL,
          reference VARCHAR(80) NULL,
          settlement_reference VARCHAR(80) NULL,
          method VARCHAR(40) NOT NULL,
          amount DECIMAL(12,2) NOT NULL,
          notes VARCHAR(500) NULL,
          attachment_json MEDIUMTEXT NULL,
          created_by_user_id INT NULL,
          created_by_name VARCHAR(150) NULL,
          created_at DATETIME NOT NULL,
          reversed_at DATETIME NULL,
          reversal_of_id INT NULL
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_rinse_allocations (
          id INT AUTO_INCREMENT PRIMARY KEY,
          payment_id INT NOT NULL,
          order_id INT NOT NULL,
          amount DECIMAL(12,2) NOT NULL,
          created_at DATETIME NOT NULL,
          reversed_at DATETIME NULL,
          INDEX idx_rinse_alloc_order (order_id),
          INDEX idx_rinse_alloc_payment (payment_id)
        ) ENGINE=InnoDB
        """
    )


def register_inventory_v3_permission_definitions(cursor) -> dict:
    """Insert Inventory V2 permission definitions. Does not grant them to any role."""
    if not table_exists(cursor, "permissions"):
        return {"definitions": 0, "role_grants": 0}
    keys = [
        ("inventory.invoices.view", "View inventory invoices", "invoices", "view", 1551),
        ("inventory.invoices.manage", "Record and correct inventory invoices", "invoices", "manage", 1552),
        ("inventory.rinse.view", "View invoices explicitly shared with Rinse", "rinse", "view", 1561),
        ("inventory.rinse.manage", "Share invoices and record Rinse reimbursements", "rinse", "manage", 1562),
        ("inventory.items.delete", "Delete unused inventory items", "settings", "delete", 1543),
    ]
    for perm_key, description, section, action, sort_order in keys:
        cursor.execute(
            "INSERT IGNORE INTO permissions (perm_key, description) VALUES (%s, %s)",
            (perm_key, description),
        )
        if _column_exists(cursor, "permissions", "route_key"):
            cursor.execute(
                """
                UPDATE permissions
                SET route_key = 'inventory', route_label = 'Inventory',
                    section_key = %s, section_label = %s,
                    action_key = %s, sort_order = %s
                WHERE perm_key = %s
                """,
                (section, section.replace("_", " ").title(), action, sort_order, perm_key),
            )
    return {"definitions": len(keys), "role_grants": 0}


def ensure_v3_permissions(cursor) -> None:
    """Definitions only. Kept so an old caller cannot grant roles as a side effect."""
    register_inventory_v3_permission_definitions(cursor)


def _seed_notification_events(cursor) -> None:
    if not table_exists(cursor, "notification_event_definitions") or not table_exists(cursor, "organizations"):
        return
    cursor.execute("SELECT id FROM organizations WHERE active = 1 OR active IS NULL")
    org_ids = [int(r["id"]) for r in (cursor.fetchall() or []) if r.get("id")]
    events = [
        ("inventory.stock_check.full", "Full stock check completed"),
        ("inventory.stock_check.quick", "Quick stock check completed"),
        ("inventory.purchase.received", "Inventory purchase received"),
        ("inventory.rinse.submitted", "Invoices submitted to Rinse"),
        ("inventory.rinse.paid", "Rinse reimbursement recorded"),
    ]
    for org_id in org_ids:
        for key, label in events:
            cursor.execute(
                """
                INSERT IGNORE INTO notification_event_definitions
                (organization_id, event_key, display_name, description, is_active)
                VALUES (%s, %s, %s, %s, 1)
                """,
                (org_id, key, label, "Inventory module notification. Assign recipients in Notifications."),
            )


def notify_inventory_event(cursor, org_id: int, event_key: str, title: str, body: str) -> None:
    try:
        from backend.notification_service import dispatch_notification_event

        dispatch_notification_event(
            cursor,
            organization_id=int(org_id),
            event_key=event_key,
            title=title,
            body=body,
            data={"event_key": event_key},
        )
    except Exception:
        return


RINSE_SHARING_SETTING = "inventory.rinse_sharing"


def rinse_sharing_decision(slug: str | None, setting: str | None) -> bool:
    """Company rule for Rinse invoice sharing.

    Washpro stays closed even when the setting is on. VeeWash stays open when
    the setting has not been stored. Any other company, including an unknown
    slug, stays closed until ``inventory.rinse_sharing`` is explicitly on.
    The setting does not grant Rinse access to stock, purchases, or costs.
    """
    if (slug or "") == "washpro":
        return False
    text = str(setting or "").strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return (slug or "") == "veewash"


def rinse_sharing_allowed(cursor, org_id: int) -> bool:
    """Read ``inventory.rinse_sharing`` for one organization. Does not write it."""
    slug = org_slug(cursor, org_id)
    setting = None
    try:
        from backend.inventory_module import get_org_setting

        setting = get_org_setting(cursor, int(org_id), RINSE_SHARING_SETTING, None)
    except Exception:
        setting = None
    return rinse_sharing_decision(slug, setting)


def org_slug(cursor, org_id: int) -> str | None:
    slug = None
    if table_exists(cursor, "organizations"):
        cursor.execute("SELECT slug FROM organizations WHERE id = %s LIMIT 1", (int(org_id),))
        row = cursor.fetchone() or {}
        slug = row.get("slug")
    return resolve_company_slug(org_id, slug)


def maybe_migrate_catalog(cursor, org_id: int, *, force: bool = False) -> dict | None:
    from backend.inventory_module import get_org_setting, save_org_setting

    ensure_v3_schema(cursor)
    if not force and get_org_setting(cursor, org_id, CATALOG_MIGRATION_KEY) == "1":
        return None
    summary = migrate_catalog(cursor, org_id)
    save_org_setting(cursor, org_id, CATALOG_MIGRATION_KEY, "1", updated_by="catalog_v3")
    if table_exists(cursor, "inventory_migration_runs"):
        cursor.execute(
            """
            INSERT INTO inventory_migration_runs (organization_id, migration_key, summary_json, created_at)
            VALUES (%s, %s, %s, NOW())
            """,
            (org_id, CATALOG_MIGRATION_KEY, json.dumps(summary)[:60000]),
        )
    return summary


def migrate_catalog(cursor, org_id: int) -> dict:
    """Repeatable catalog migration. Does not zero balances or delete history."""
    from backend.inventory_module import get_org_setting

    ensure_v3_schema(cursor)
    slug = org_slug(cursor, org_id)
    summary = {
        "organization_id": org_id,
        "company": slug,
        "categories_created": [],
        "categories_retired": [],
        "items_mapped": [],
        "items_added": [],
        "items_for_review": [],
        "duplicate_candidates": [],
        "balances_preserved": True,
        "historical_records_preserved": True,
    }
    cat_ids = _upsert_categories(cursor, org_id, summary)
    _reassign_existing_items(cursor, org_id, slug, cat_ids, summary)
    if slug in ("washpro", "veewash"):
        _insert_missing_skus(cursor, org_id, slug, cat_ids, summary)
    _retire_empty_old_categories(cursor, org_id, summary)
    _ = get_org_setting  # imported for callers that patch settings on this module path
    return summary


def _upsert_categories(cursor, org_id: int, summary: dict) -> dict[str, int]:
    ids: dict[str, int] = {}
    for cat in STANDARD_CATEGORIES:
        cursor.execute(
            """
            INSERT INTO inventory_categories (organization_id, name, sort_order, is_active, short_label, created_at)
            VALUES (%s, %s, %s, 1, %s, NOW())
            ON DUPLICATE KEY UPDATE
              sort_order = VALUES(sort_order),
              short_label = VALUES(short_label),
              is_active = 1
            """,
            (org_id, cat["name"], cat["sort_order"], cat["short_label"]),
        )
        cursor.execute(
            "SELECT id FROM inventory_categories WHERE organization_id = %s AND name = %s LIMIT 1",
            (org_id, cat["name"]),
        )
        row = cursor.fetchone()
        if row:
            ids[cat["name"]] = int(row["id"])
            if cursor.rowcount:
                summary["categories_created"].append(cat["name"])
    return ids


def _vendor_id(cursor, org_id: int, name: str, *, proposed: bool) -> int | None:
    if not name:
        return None
    cursor.execute(
        "SELECT id FROM inventory_vendors WHERE organization_id = %s AND name = %s LIMIT 1",
        (org_id, name),
    )
    row = cursor.fetchone()
    if row:
        return int(row["id"])
    notes = "Proposed — unconfirmed" if proposed else None
    cursor.execute(
        """
        INSERT INTO inventory_vendors (organization_id, name, notes, is_active, created_at)
        VALUES (%s, %s, %s, 1, NOW())
        """,
        (org_id, name, notes),
    )
    return int(cursor.lastrowid)


def _reassign_existing_items(cursor, org_id: int, slug: str | None, cat_ids: dict[str, int], summary: dict) -> None:
    cursor.execute(
        """
        SELECT id, item_name, sku, category_id, vendor_name, default_vendor_id, notes,
               on_hand_qty, track_retail_sale, active
        FROM inventory_items
        WHERE organization_id = %s
        """,
        (org_id,),
    )
    rows = cursor.fetchall() or []
    sku_owners: dict[str, int] = {}
    for row in rows:
        sku = (row.get("sku") or "").strip().upper()
        if sku:
            sku_owners.setdefault(sku, int(row["id"]))
    for row in rows:
        name = row.get("item_name") or ""
        existing_sku = (row.get("sku") or "").strip().upper()
        if existing_sku in CATALOG_BY_SKU:
            summary["items_mapped"].append({
                "id": row["id"],
                "existing": name,
                "sku": existing_sku,
                "action": "already_mapped",
                "balance": _num(row.get("on_hand_qty")),
            })
            continue
        match = match_existing_item(name)
        notes = row.get("notes") or ""
        if match.get("action") == "review":
            cat_id = cat_ids.get(match.get("category") or "")
            extra = match.get("reason") or "Needs review"
            if extra not in notes:
                notes = (notes + "\n" + extra).strip()
            if cat_id and not row.get("track_retail_sale"):
                cursor.execute(
                    """
                    UPDATE inventory_items
                    SET category_id = %s, catalog_status = 'REVIEW', notes = %s, updated_at = NOW()
                    WHERE id = %s AND organization_id = %s
                    """,
                    (cat_id, notes[:500], row["id"], org_id),
                )
            summary["items_for_review"].append({
                "id": row["id"],
                "existing": name,
                "balance": _num(row.get("on_hand_qty")),
                "reason": extra,
                "action": "kept_separate",
            })
            continue
        if match.get("action") != "map":
            if row.get("track_retail_sale"):
                summary["items_for_review"].append({
                    "id": row["id"],
                    "existing": name,
                    "balance": _num(row.get("on_hand_qty")),
                    "reason": "Retail item left unchanged.",
                    "action": "retail_preserved",
                })
            else:
                summary["items_for_review"].append({
                    "id": row["id"],
                    "existing": name,
                    "balance": _num(row.get("on_hand_qty")),
                    "reason": "No confident catalog match.",
                    "action": "unmatched",
                })
            continue
        sku = match["sku"]
        if sku in sku_owners and sku_owners[sku] != int(row["id"]):
            summary["duplicate_candidates"].append({
                "existing_id": row["id"],
                "existing": name,
                "sku": sku,
                "other_id": sku_owners[sku],
                "balance": _num(row.get("on_hand_qty")),
            })
            continue
        entry = CATALOG_BY_SKU[sku]
        cat_id = cat_ids.get(entry["category"])
        if name.strip() != entry["name"] and f"Previously: {name}" not in notes:
            notes = (notes + f"\nPreviously: {name}").strip()
        vendor_id = row.get("default_vendor_id")
        proposed = None
        if not vendor_id and entry["vendors"] and entry["vendor_confirmed"]:
            vendor_id = _vendor_id(cursor, org_id, entry["vendors"][0], proposed=False)
        elif entry["vendors"] and not entry["vendor_confirmed"]:
            proposed = entry["vendors"][0]
        cursor.execute(
            """
            UPDATE inventory_items
            SET sku = %s, item_name = %s, category_id = COALESCE(%s, category_id),
                purchase_unit = COALESCE(purchase_unit, %s),
                stock_unit = COALESCE(stock_unit, %s),
                pack_size = CASE WHEN pack_size IS NULL OR pack_size = 0 THEN COALESCE(%s, pack_size) ELSE pack_size END,
                default_vendor_id = COALESCE(default_vendor_id, %s),
                proposed_vendor = COALESCE(proposed_vendor, %s),
                company_scope = COALESCE(company_scope, %s),
                catalog_status = CASE
                    WHEN %s = 0 THEN 'REVIEW' ELSE COALESCE(NULLIF(catalog_status, ''), 'ACTIVE') END,
                notes = %s,
                updated_at = NOW()
            WHERE id = %s AND organization_id = %s
            """,
            (
                sku, entry["name"], cat_id, entry["purchase_unit"], entry["stock_unit"],
                entry["pack_size"], vendor_id, proposed, entry["company"],
                1 if entry["company_confirmed"] and entry["vendor_confirmed"] else 0,
                notes[:500], row["id"], org_id,
            ),
        )
        sku_owners[sku] = int(row["id"])
        summary["items_mapped"].append({
            "id": row["id"],
            "existing": name,
            "proposed": entry["name"],
            "sku": sku,
            "category": entry["category"],
            "balance": _num(row.get("on_hand_qty")),
            "action": "mapped_preserve_balance",
        })


def _insert_missing_skus(cursor, org_id: int, slug: str, cat_ids: dict[str, int], summary: dict) -> None:
    for entry in CATALOG:
        presence = catalog_presence(entry, slug)
        if presence == "skip":
            continue
        cursor.execute(
            "SELECT id FROM inventory_items WHERE organization_id = %s AND sku = %s LIMIT 1",
            (org_id, entry["sku"]),
        )
        if cursor.fetchone():
            continue
        active = 1 if presence == "active" else 0
        vendor_id = None
        proposed = None
        if entry["vendors"]:
            if entry["vendor_confirmed"] and presence == "active":
                vendor_id = _vendor_id(cursor, org_id, entry["vendors"][0], proposed=False)
            else:
                proposed = entry["vendors"][0]
        cat_id = cat_ids.get(entry["category"])
        notes = None
        if presence == "review":
            notes = "Catalog proposal — confirm company, vendor, pack size, and thresholds before use."
        cursor.execute(
            """
            INSERT INTO inventory_items
            (organization_id, item_name, category, category_id, default_vendor_id, vendor_name, unit_label,
             sku, pack_size, purchase_unit, stock_unit, inventory_type, reorder_threshold, target_stock,
             suggested_order_qty, default_unit_cost, on_hand_qty, track_weekly_check, track_retail_sale,
             tracking_mode, active, notes, catalog_status, proposed_vendor, company_scope, balance_confirmed,
             include_quick_check, rinse_eligible, created_at, updated_at)
            VALUES
            (%s, %s, 'SUPPLY', %s, %s, %s, %s,
             %s, %s, %s, %s, %s, 0, 0,
             0, 0, 0, %s, 0,
             'QUANTITY', %s, %s, %s, %s, %s, NULL,
             0, 0, NOW(), NOW())
            """,
            (
                org_id, entry["name"], cat_id, vendor_id, entry["vendors"][0] if vendor_id else None,
                entry["stock_unit"] or "unit",
                entry["sku"], entry["pack_size"] if entry["pack_size"] is not None else 0,
                entry["purchase_unit"], entry["stock_unit"], entry["inventory_type"],
                1 if active else 0, active, notes,
                "ACTIVE" if presence == "active" else "REVIEW",
                proposed, entry["company"],
            ),
        )
        new_id = int(cursor.lastrowid)
        if len(entry["vendors"]) > 1 and vendor_id:
            for alt in entry["vendors"][1:]:
                alt_id = _vendor_id(cursor, org_id, alt, proposed=not entry["vendor_confirmed"])
                if alt_id:
                    cursor.execute(
                        """
                        INSERT IGNORE INTO inventory_item_vendors
                        (organization_id, item_id, vendor_id, is_default)
                        VALUES (%s, %s, %s, 0)
                        """,
                        (org_id, new_id, alt_id),
                    )
        row = {
            "id": new_id,
            "sku": entry["sku"],
            "name": entry["name"],
            "presence": presence,
            "balance": None,
            "action": "added_uncounted" if presence == "active" else "added_for_review",
        }
        summary["items_added"].append(row)
        if presence == "review":
            summary["items_for_review"].append(row)


def _retire_empty_old_categories(cursor, org_id: int, summary: dict) -> None:
    cursor.execute(
        """
        SELECT c.id, c.name, COUNT(i.id) AS items
        FROM inventory_categories c
        LEFT JOIN inventory_items i ON i.category_id = c.id AND i.organization_id = c.organization_id
        WHERE c.organization_id = %s
        GROUP BY c.id, c.name
        """,
        (org_id,),
    )
    standard = {c["name"] for c in STANDARD_CATEGORIES}
    for row in cursor.fetchall() or []:
        if row["name"] in standard:
            continue
        if int(row.get("items") or 0) == 0:
            cursor.execute(
                "UPDATE inventory_categories SET is_active = 0, updated_at = NOW() WHERE id = %s",
                (row["id"],),
            )
            summary["categories_retired"].append(row["name"])
        else:
            summary["items_for_review"].append({
                "category": row["name"],
                "items": int(row["items"]),
                "reason": "Old category still has items, so it was left active.",
                "action": "category_retained",
            })


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


def attach_item_vendors(cursor, org_id: int, items: list[dict]) -> list[dict]:
    if not items or not table_exists(cursor, "inventory_item_vendors"):
        return items
    cursor.execute(
        """
        SELECT iv.item_id, iv.vendor_id, iv.purchase_unit, iv.pack_size, iv.unit_cost, v.name AS vendor_name
        FROM inventory_item_vendors iv
        JOIN inventory_vendors v ON v.id = iv.vendor_id
        WHERE iv.organization_id = %s
        ORDER BY v.name
        """,
        (org_id,),
    )
    grouped: dict[int, list] = {}
    for row in cursor.fetchall() or []:
        grouped.setdefault(int(row["item_id"]), []).append({
            "vendor_id": int(row["vendor_id"]),
            "vendor_name": row.get("vendor_name"),
            "purchase_unit": row.get("purchase_unit"),
            "pack_size": float(row["pack_size"]) if row.get("pack_size") is not None else None,
            "unit_cost": float(row["unit_cost"]) if row.get("unit_cost") is not None else None,
        })
    for item in items:
        item["vendor_options"] = grouped.get(int(item["id"]), [])
    return items


def catalog_preview(cursor, org_id: int) -> dict:
    """Reconciliation only. Does not insert, rename, or retire anything."""
    slug = org_slug(cursor, org_id)
    cursor.execute(
        """
        SELECT id, item_name, sku, on_hand_qty, vendor_name
        FROM inventory_items
        WHERE organization_id = %s
        ORDER BY item_name
        """,
        (org_id,),
    )
    from backend.inventory_catalog import plan_catalog

    plan = plan_catalog(cursor.fetchall() or [], slug)
    plan["applied"] = False
    return plan


def build_shopping_list(cursor, org_id: int) -> dict:
    from backend.inventory_module import list_items

    ensure_v3_schema(cursor)
    items = list_items(cursor, org_id, active_only=True)
    incoming = _incoming_stock(cursor, org_id)
    overrides = _overrides(cursor, org_id)
    rows = []
    for item in items:
        override = overrides.get(int(item["id"])) or {}
        priced = dict(item)
        if override.get("vendor_id"):
            priced["default_vendor_id"] = int(override["vendor_id"])
            cursor.execute(
                "SELECT name FROM inventory_vendors WHERE id = %s AND organization_id = %s",
                (int(override["vendor_id"]), org_id),
            )
            vendor_row = cursor.fetchone() or {}
            if vendor_row.get("name"):
                priced["vendor_name"] = vendor_row["name"]
                priced["default_vendor_name"] = vendor_row["name"]
        row = suggest_reorder(
            priced,
            Decimal(str(incoming.get(int(item["id"]), 0))),
            Decimal(str(override["qty"])) if override.get("qty") is not None else None,
        )
        if row:
            rows.append(row)
    actionable = [r for r in rows if (r.get("suggested_purchase_qty") or 0) > 0]
    return {
        "items": rows,
        "flat": rows,
        "by_vendor": group_shopping(rows, "vendor"),
        "by_category": group_shopping(rows, "category"),
        "needs_purchase": len(actionable),
        "needs_configuration": sum(1 for r in rows if r.get("needs_configuration")),
        "text": shopping_plaintext(group_shopping(rows, "vendor")),
    }


def _incoming_stock(cursor, org_id: int) -> dict[int, float]:
    if not table_exists(cursor, "inventory_order_lines"):
        return {}
    pack = "COALESCE(ol.pack_size, 1)" if _column_exists(cursor, "inventory_order_lines", "pack_size") else "1"
    nonstock = "AND COALESCE(ol.is_non_stock, 0) = 0" if _column_exists(cursor, "inventory_order_lines", "is_non_stock") else ""
    cursor.execute(
        f"""
        SELECT ol.item_id,
               SUM((ol.qty_ordered - ol.qty_received) * {pack}) AS incoming
        FROM inventory_order_lines ol
        JOIN inventory_orders o ON o.id = ol.order_id
        WHERE o.organization_id = %s
          AND o.status IN (%s, %s)
          {nonstock}
        GROUP BY ol.item_id
        """,
        (org_id, ORDER_ORDERED, ORDER_PARTIALLY_RECEIVED),
    )
    out = {}
    for row in cursor.fetchall() or []:
        out[int(row["item_id"])] = float(row.get("incoming") or 0)
    return out


def _overrides(cursor, org_id: int) -> dict[int, dict]:
    if not table_exists(cursor, "inventory_shopping_overrides"):
        return {}
    vendor_sql = ", vendor_id" if _column_exists(cursor, "inventory_shopping_overrides", "vendor_id") else ""
    cursor.execute(
        f"SELECT item_id, purchase_qty{vendor_sql} FROM inventory_shopping_overrides WHERE organization_id = %s",
        (org_id,),
    )
    out = {}
    for row in cursor.fetchall() or []:
        out[int(row["item_id"])] = {
            "qty": None if row.get("purchase_qty") is None else float(row["purchase_qty"]),
            "vendor_id": row.get("vendor_id"),
        }
    return out


def save_shopping_override(cursor, org_id: int, item_id: int, purchase_qty: float | None, user_name: str, vendor_id: int | None = None) -> dict:
    ensure_v3_schema(cursor)
    if purchase_qty is None:
        cursor.execute(
            "DELETE FROM inventory_shopping_overrides WHERE organization_id = %s AND item_id = %s",
            (org_id, item_id),
        )
    else:
        if purchase_qty < 0:
            raise ValueError("Purchase quantity cannot be negative")
        if _column_exists(cursor, "inventory_shopping_overrides", "vendor_id"):
            cursor.execute(
                """
                INSERT INTO inventory_shopping_overrides
                (organization_id, item_id, purchase_qty, vendor_id, updated_by, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON DUPLICATE KEY UPDATE purchase_qty = VALUES(purchase_qty), vendor_id = VALUES(vendor_id),
                    updated_by = VALUES(updated_by), updated_at = NOW()
                """,
                (org_id, item_id, purchase_qty, vendor_id, user_name),
            )
        else:
            cursor.execute(
                """
                INSERT INTO inventory_shopping_overrides (organization_id, item_id, purchase_qty, updated_by, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON DUPLICATE KEY UPDATE purchase_qty = VALUES(purchase_qty), updated_by = VALUES(updated_by), updated_at = NOW()
                """,
                (org_id, item_id, purchase_qty, user_name),
            )
    return {"item_id": item_id, "purchase_qty": purchase_qty, "vendor_id": vendor_id}


def save_quick_check_selection(cursor, org_id: int, item_ids: list[int]) -> dict:
    ensure_v3_schema(cursor)
    wanted = {int(i) for i in item_ids}
    cursor.execute("SELECT id FROM inventory_items WHERE organization_id = %s AND active = TRUE", (org_id,))
    all_ids = [int(r["id"]) for r in (cursor.fetchall() or [])]
    for item_id in all_ids:
        cursor.execute(
            "UPDATE inventory_items SET include_quick_check = %s, updated_at = NOW() WHERE id = %s AND organization_id = %s",
            (1 if item_id in wanted else 0, item_id, org_id),
        )
    return {"selected": len(wanted)}


def upload_root() -> Path:
    raw = (os.getenv("INVENTORY_UPLOAD_DIR") or "").strip()
    path = Path(raw) if raw else Path(__file__).resolve().parent / "data" / "inventory_files"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_invoice_file(org_id: int, order_id: int, filename: str, content: bytes, content_type: str) -> dict:
    ext = Path(filename or "").suffix.lower()
    allowed = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}
    if ext not in allowed:
        raise ValueError("Upload a PDF or image of the invoice")
    if len(content) > 15 * 1024 * 1024:
        raise ValueError("File is larger than 15 MB")
    stored = f"{uuid.uuid4().hex}{ext}"
    folder = upload_root() / str(int(org_id)) / str(int(order_id))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored).write_bytes(content)
    return {
        "id": stored,
        "name": Path(filename).name[:180],
        "content_type": content_type or "application/octet-stream",
    }


def invoice_file_path(org_id: int, order_id: int, file_id: str) -> Path:
    safe = Path(file_id).name
    path = upload_root() / str(int(org_id)) / str(int(order_id)) / safe
    if not path.is_file():
        raise ValueError("File not found")
    return path


VENDOR_REQUIRED = "Choose a vendor before saving this purchase"
COST_REQUIRED = "Enter a unit cost for each item"
ZERO_COST_CONFIRM = "Confirm that a zero unit cost is intentional"
ZERO_COST_REASON = "Enter a reason for the zero unit cost"


def purchase_is_final(data: dict) -> bool:
    """A draft may stay incomplete. Ordering, receiving, or restocking may not."""
    if data.get("receive_now"):
        return True
    status = str(data.get("status") or "").strip().upper()
    return status != "DRAFT"


def purchase_has_vendor(data: dict) -> bool:
    vendor_id = data.get("vendor_id")
    if vendor_id not in (None, "", 0, "0"):
        return True
    return bool(str(data.get("vendor_name") or "").strip())


def require_purchase_vendor(data: dict) -> None:
    if purchase_is_final(data) and not purchase_has_vendor(data):
        raise ValueError(VENDOR_REQUIRED)


def resolved_unit_cost(raw: dict, *, finalized: bool) -> Decimal:
    """Blank is missing. Zero is a free item and needs an explicit reason."""
    present = "unit_cost" in raw and raw.get("unit_cost") not in (None, "")
    if not present:
        if finalized:
            raise ValueError(COST_REQUIRED)
        return Decimal("0.00")
    try:
        cost = Decimal(str(raw.get("unit_cost"))).quantize(MONEY)
    except Exception as exc:
        raise ValueError(COST_REQUIRED) from exc
    if cost < 0:
        raise ValueError("Unit cost cannot be negative")
    if cost == 0 and finalized:
        confirmed = raw.get("zero_cost_confirmed") or raw.get("confirm_zero_cost")
        if not confirmed:
            raise ValueError(ZERO_COST_CONFIRM)
        reason = str(raw.get("zero_cost_reason") or "").strip()
        if len(reason) < 3:
            raise ValueError(ZERO_COST_REASON)
    return cost


def attachment_should_publish(already_shared: bool, shared_flag: bool, internal: bool) -> bool:
    """Internal files stay on the company record. A shared invoice publishes the rest immediately."""
    if internal:
        return False
    return bool(already_shared or shared_flag)


def attach_invoice_file(cursor, org_id: int, order_id: int, meta: dict, *, shared: bool = False, internal: bool = False) -> dict:
    cursor.execute(
        """
        SELECT attachment_json, shared_attachment_json, rinse_shared
        FROM inventory_orders WHERE id = %s AND organization_id = %s
        """,
        (order_id, org_id),
    )
    row = cursor.fetchone()
    if not row:
        raise ValueError("Invoice not found")
    stored = {**meta, "internal": bool(internal)}
    try:
        files = json.loads(row.get("attachment_json") or "[]")
    except Exception:
        files = []
    if not isinstance(files, list):
        files = []
    files.append(stored)
    cursor.execute(
        "UPDATE inventory_orders SET attachment_json = %s, updated_at = NOW() WHERE id = %s AND organization_id = %s",
        (json.dumps(files), order_id, org_id),
    )
    if attachment_should_publish(bool(row.get("rinse_shared")), shared, internal):
        try:
            shared_files = json.loads(row.get("shared_attachment_json") or "[]")
        except Exception:
            shared_files = []
        if not isinstance(shared_files, list):
            shared_files = []
        file_id = Path(str(stored.get("id") or "")).name
        if file_id and file_id not in {Path(str(item.get("id") or "")).name for item in shared_files if isinstance(item, dict)}:
            shared_files.append({key: stored[key] for key in ("id", "name", "content_type") if key in stored})
            cursor.execute(
                """
                UPDATE inventory_orders
                SET shared_attachment_json = %s, updated_at = NOW()
                WHERE id = %s AND organization_id = %s
                """,
                (json.dumps(shared_files), order_id, org_id),
            )
    return {"files": files}


def _money(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0)).quantize(MONEY)
    except Exception:
        return Decimal("0.00")


def save_purchase_document(cursor, org_id: int, data: dict, user_id: int | None, user_name: str) -> dict:
    """Create or update a purchase/invoice and apply only the newly received quantity."""
    from backend.inventory_module import _calc_order_totals, get_item

    ensure_v3_schema(cursor)
    idem = (data.get("idempotency_key") or "").strip() or None
    if idem and not data.get("id"):
        cursor.execute(
            """
            SELECT id, status, internal_number FROM inventory_orders
            WHERE organization_id = %s AND idempotency_key = %s LIMIT 1
            """,
            (org_id, idem),
        )
        existing = cursor.fetchone()
        if existing:
            return {"id": existing["id"], "status": existing.get("status"), "internal_number": existing.get("internal_number"), "idempotent": True}

    require_purchase_vendor(data)
    finalized = purchase_is_final(data)
    vendor_invoice = (data.get("vendor_invoice_number") or "").strip() or None
    vendor_id = data.get("vendor_id") or None
    if vendor_invoice and not data.get("allow_duplicate_invoice") and not data.get("id"):
        if vendor_id:
            cursor.execute(
                """
                SELECT id FROM inventory_orders
                WHERE organization_id = %s AND vendor_id = %s AND vendor_invoice_number = %s
                  AND status <> %s
                LIMIT 1
                """,
                (org_id, vendor_id, vendor_invoice, ORDER_CANCELLED),
            )
        else:
            cursor.execute(
                """
                SELECT id FROM inventory_orders
                WHERE organization_id = %s AND vendor_id IS NULL AND vendor_invoice_number = %s
                  AND status <> %s
                LIMIT 1
                """,
                (org_id, vendor_invoice, ORDER_CANCELLED),
            )
        dup = cursor.fetchone()
        if dup:
            raise ValueError(f"Vendor invoice {vendor_invoice} is already recorded (#{dup['id']})")

    from backend.inventory_catalog import expand_company_allocations

    lines_in, needs_cross = expand_company_allocations(data.get("lines") or [], org_id)
    if needs_cross and not data.get("allow_cross_company"):
        raise ValueError("Splitting a receipt across companies requires an administrator")
    if not lines_in:
        raise ValueError("Add at least one line")

    receive_now = bool(data.get("receive_now"))
    prepared = []
    for raw in lines_in:
        is_non_stock = bool(raw.get("is_non_stock"))
        item_id = raw.get("item_id")
        if is_non_stock:
            item_id = _nonstock_item_id(cursor, org_id)
        elif not item_id:
            raise ValueError("Each stock line needs an item")
        else:
            item = get_item(cursor, org_id, int(item_id))
            if not item:
                raise ValueError("Item is not in this company")
        qty = Decimal(str(raw.get("qty_ordered") or raw.get("qty") or 0))
        if qty <= 0:
            raise ValueError("Quantity must be greater than zero")
        received = Decimal(str(raw.get("qty_received") if raw.get("qty_received") is not None else (qty if receive_now else 0)))
        if received < 0 or received > qty:
            raise ValueError("Received quantity cannot exceed the purchased quantity")
        pack = Decimal(str(raw.get("pack_size") or 1))
        if pack <= 0:
            pack = Decimal("1")
        receiving_org = int(raw.get("receiving_organization_id") or org_id)
        if receiving_org != int(org_id) and not data.get("allow_cross_company"):
            raise ValueError("Cross-company receiving requires an administrator")
        unit_cost = resolved_unit_cost(raw, finalized=finalized)
        note = (raw.get("notes") or "").strip()
        if unit_cost == 0 and finalized:
            reason = str(raw.get("zero_cost_reason") or "").strip()
            note = f"[zero cost] {reason}" + (f" — {note}" if note else "")
        prepared.append({
            "item_id": int(item_id),
            "qty_ordered": qty,
            "qty_received": received,
            "unit_cost": unit_cost,
            "pack_size": pack,
            "purchase_unit": (raw.get("purchase_unit") or "").strip() or None,
            "receiving_organization_id": receiving_org,
            "rinse_eligible": 1 if raw.get("rinse_eligible") else 0,
            "claim_amount": _money(raw.get("claim_amount")),
            "is_non_stock": 1 if is_non_stock else 0,
            "expense_label": (raw.get("expense_label") or "").strip() or None,
            "notes": note or None,
            "sku": (raw.get("sku") or None),
        })

    totals = _calc_order_totals(
        [{"qty_ordered": float(ln["qty_ordered"]), "unit_cost": float(ln["unit_cost"])} for ln in prepared],
        data,
    )
    rounding = _money(data.get("rounding_adjustment"))
    grand = (_money(totals["grand_total"]) + rounding).quantize(MONEY)
    received_any = any(ln["qty_received"] > 0 for ln in prepared)
    received_all = all(ln["qty_received"] >= ln["qty_ordered"] for ln in prepared)
    if received_all and received_any:
        status = ORDER_RECEIVED
        receipt_status = "RECEIVED"
    elif received_any:
        status = ORDER_PARTIALLY_RECEIVED
        receipt_status = "PARTIALLY_RECEIVED"
    else:
        status = ORDER_ORDERED if data.get("status") != "DRAFT" else "DRAFT"
        receipt_status = "PENDING"

    vendor_name = (data.get("vendor_name") or "").strip() or None
    if vendor_id:
        cursor.execute("SELECT name FROM inventory_vendors WHERE id = %s AND organization_id = %s", (vendor_id, org_id))
        vrow = cursor.fetchone()
        if vrow:
            vendor_name = vrow["name"]
    today = business_today().isoformat()
    order_date = data.get("order_date") or data.get("purchase_date") or today
    invoice_date = data.get("invoice_date") or order_date
    order_id = data.get("id")
    if order_id:
        _apply_purchase_edit(cursor, org_id, int(order_id), prepared, user_id, user_name)
        cursor.execute(
            """
            UPDATE inventory_orders
            SET vendor_id = %s, vendor_name = %s, order_date = %s, invoice_date = %s, purchase_date = %s,
                vendor_invoice_number = %s, status = %s, receipt_status = %s,
                subtotal = %s, tax = %s, shipping_charge = %s, additional_charge = %s, discount = %s,
                rounding_adjustment = %s, grand_total = %s, notes = %s, source_type = %s,
                purchased_by_name = COALESCE(%s, purchased_by_name), updated_at = NOW()
            WHERE id = %s AND organization_id = %s
            """,
            (
                vendor_id, vendor_name, order_date, invoice_date, data.get("purchase_date") or order_date,
                vendor_invoice, status, receipt_status,
                totals["subtotal"], totals["tax"], totals["shipping_charge"], totals["additional_charge"],
                totals["discount"], float(rounding), float(grand),
                (data.get("notes") or "").strip() or None,
                (data.get("source_type") or "PURCHASE").upper(),
                data.get("purchased_by_name") or user_name,
                int(order_id), org_id,
            ),
        )
        oid = int(order_id)
    else:
        cursor.execute(
            """
            INSERT INTO inventory_orders
            (organization_id, vendor_id, vendor_name, order_date, expected_date, invoice_date, purchase_date,
             vendor_invoice_number, status, receipt_status, subtotal, tax, shipping_charge, additional_charge,
             discount, rounding_adjustment, grand_total, ordered_by_user_id, ordered_by_name, purchased_by_name,
             notes, idempotency_key, source_type, vendor_payment_status, rinse_status, created_at, updated_at)
            VALUES
            (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'UNPAID', 'NOT_ELIGIBLE', NOW(), NOW())
            """,
            (
                org_id, vendor_id, vendor_name, order_date, data.get("expected_date") or None,
                invoice_date, data.get("purchase_date") or order_date, vendor_invoice, status, receipt_status,
                totals["subtotal"], totals["tax"], totals["shipping_charge"], totals["additional_charge"],
                totals["discount"], float(rounding), float(grand), user_id, user_name,
                data.get("purchased_by_name") or user_name,
                (data.get("notes") or "").strip() or None, idem,
                (data.get("source_type") or "PURCHASE").upper(),
            ),
        )
        oid = int(cursor.lastrowid)
        internal = f"INV-{oid:05d}"
        cursor.execute("UPDATE inventory_orders SET internal_number = %s WHERE id = %s", (internal, oid))
        for ln in prepared:
            cursor.execute(
                """
                INSERT INTO inventory_order_lines
                (order_id, item_id, qty_ordered, qty_received, unit_cost, line_total, notes,
                 pack_size, purchase_unit, receiving_organization_id, rinse_eligible, claim_amount,
                 is_non_stock, expense_label)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    oid, ln["item_id"], float(ln["qty_ordered"]), float(ln["qty_received"]),
                    float(ln["unit_cost"]), float((ln["qty_ordered"] * ln["unit_cost"]).quantize(MONEY)),
                    ln["notes"], float(ln["pack_size"]), ln["purchase_unit"], ln["receiving_organization_id"],
                    ln["rinse_eligible"], float(ln["claim_amount"]), ln["is_non_stock"], ln["expense_label"],
                ),
            )
            _apply_receipt_delta(cursor, org_id, ln, Decimal("0"), ln["qty_received"], oid, user_id, user_name, data.get("order_date") or today)
        if received_any:
            cursor.execute(
                """
                UPDATE inventory_orders
                SET received_date = %s, received_by_user_id = %s, received_by_name = %s
                WHERE id = %s
                """,
                (data.get("received_date") or today, user_id, data.get("received_by_name") or user_name, oid),
            )
    _refresh_rinse_status(cursor, org_id, oid)
    cursor.execute("SELECT internal_number, status, receipt_status, grand_total FROM inventory_orders WHERE id = %s", (oid,))
    saved = cursor.fetchone() or {}
    return {
        "id": oid,
        "status": saved.get("status") or status,
        "receipt_status": saved.get("receipt_status") or receipt_status,
        "internal_number": saved.get("internal_number"),
        "grand_total": float(saved.get("grand_total") or grand),
        "idempotent": False,
    }


def _apply_purchase_edit(cursor, org_id: int, order_id: int, prepared: list[dict], user_id, user_name: str) -> None:
    cursor.execute(
        "SELECT id, status FROM inventory_orders WHERE id = %s AND organization_id = %s FOR UPDATE",
        (order_id, org_id),
    )
    order = cursor.fetchone()
    if not order:
        raise ValueError("Invoice not found")
    if order.get("status") == ORDER_CANCELLED:
        raise ValueError("Cancelled invoices cannot be edited")
    cursor.execute("SELECT * FROM inventory_order_lines WHERE order_id = %s FOR UPDATE", (order_id,))
    old_lines = cursor.fetchall() or []
    old_by_item = {}
    for ln in old_lines:
        old_by_item.setdefault(int(ln["item_id"]), Decimal("0"))
        old_by_item[int(ln["item_id"])] += Decimal(str(ln.get("qty_received") or 0))
    cursor.execute("DELETE FROM inventory_order_lines WHERE order_id = %s", (order_id,))
    new_received: dict[int, Decimal] = {}
    for ln in prepared:
        new_received[ln["item_id"]] = new_received.get(ln["item_id"], Decimal("0")) + ln["qty_received"]
        cursor.execute(
            """
            INSERT INTO inventory_order_lines
            (order_id, item_id, qty_ordered, qty_received, unit_cost, line_total, notes,
             pack_size, purchase_unit, receiving_organization_id, rinse_eligible, claim_amount,
             is_non_stock, expense_label)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                order_id, ln["item_id"], float(ln["qty_ordered"]), float(ln["qty_received"]),
                float(ln["unit_cost"]), float((ln["qty_ordered"] * ln["unit_cost"]).quantize(MONEY)),
                ln["notes"], float(ln["pack_size"]), ln["purchase_unit"], ln["receiving_organization_id"],
                ln["rinse_eligible"], float(ln["claim_amount"]), ln["is_non_stock"], ln["expense_label"],
            ),
        )
    item_ids = set(old_by_item) | set(new_received)
    for item_id in item_ids:
        before = old_by_item.get(item_id, Decimal("0"))
        after = new_received.get(item_id, Decimal("0"))
        match = next((ln for ln in prepared if ln["item_id"] == item_id), None)
        pack = match["pack_size"] if match else Decimal("1")
        dummy = match or {
            "item_id": item_id,
            "pack_size": pack,
            "is_non_stock": 0,
            "receiving_organization_id": org_id,
            "unit_cost": Decimal("0"),
        }
        _apply_receipt_delta(cursor, org_id, dummy, before, after, order_id, user_id, user_name, business_today().isoformat())


def _apply_receipt_delta(cursor, org_id: int, line: dict, before: Decimal, after: Decimal, order_id: int, user_id, user_name: str, received_date: str) -> None:
    if line.get("is_non_stock"):
        return
    delta_purchase = after - before
    if delta_purchase == 0:
        return
    pack = line.get("pack_size") or Decimal("1")
    stock_delta = delta_purchase * Decimal(str(pack))
    target_org = int(line.get("receiving_organization_id") or org_id)
    item_id = int(line["item_id"])
    if target_org != int(org_id):
        cursor.execute("SELECT sku FROM inventory_items WHERE id = %s AND organization_id = %s", (item_id, org_id))
        sku_row = cursor.fetchone() or {}
        sku = sku_row.get("sku")
        if not sku:
            raise ValueError("Cross-company lines need a SKU so the other company balance can be updated")
        cursor.execute(
            "SELECT id, on_hand_qty FROM inventory_items WHERE organization_id = %s AND sku = %s LIMIT 1 FOR UPDATE",
            (target_org, sku),
        )
        sibling = cursor.fetchone()
        if not sibling:
            raise ValueError(f"SKU {sku} is not in the receiving company")
        item_id = int(sibling["id"])
        current = Decimal(str(sibling.get("on_hand_qty") or 0))
        org_for_item = target_org
    else:
        cursor.execute(
            "SELECT on_hand_qty FROM inventory_items WHERE id = %s AND organization_id = %s FOR UPDATE",
            (item_id, org_id),
        )
        current_row = cursor.fetchone() or {}
        current = Decimal(str(current_row.get("on_hand_qty") or 0))
        org_for_item = org_id
    new_qty = current + stock_delta
    if new_qty < 0:
        new_qty = Decimal("0")
    cursor.execute(
        """
        UPDATE inventory_items
        SET on_hand_qty = %s, balance_confirmed = 1, last_purchase_date = %s, updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (float(new_qty), received_date, item_id, org_for_item),
    )
    from backend.inventory_module import _refresh_item_average_cost

    if org_for_item == int(org_id):
        _refresh_item_average_cost(cursor, org_id, item_id)
    cursor.execute(
        """
        INSERT INTO inventory_adjustments
        (organization_id, item_id, adjustment_type, qty_change, reason, reason_code,
         reference_type, reference_id, created_by_user_id, created_by_name, created_at)
        VALUES (%s, %s, 'ORDER_RECEIVE', %s, %s, 'CORRECTION', 'order', %s, %s, %s, NOW())
        """,
        (org_for_item, item_id, float(stock_delta), f"Invoice #{order_id}", order_id, user_id, user_name),
    )


def _nonstock_item_id(cursor, org_id: int) -> int:
    cursor.execute(
        "SELECT id FROM inventory_items WHERE organization_id = %s AND sku = 'NONSTOCK' LIMIT 1",
        (org_id,),
    )
    row = cursor.fetchone()
    if row:
        return int(row["id"])
    cursor.execute(
        """
        INSERT INTO inventory_items
        (organization_id, item_name, category, unit_label, sku, on_hand_qty, track_weekly_check,
         active, notes, created_at, updated_at)
        VALUES (%s, 'Non-inventory expense', 'SUPPLY', 'unit', 'NONSTOCK', 0, 0, 0,
                'System line for receipt expenses that are not stocked', NOW(), NOW())
        """,
        (org_id,),
    )
    return int(cursor.lastrowid)


def list_invoices(cursor, org_id: int, *, vendor_id=None, status=None, rinse_status=None, search=None, date_from=None, date_to=None, shared_only=False, limit=200) -> list[dict]:
    ensure_v3_schema(cursor)
    sql = """
        SELECT o.*, COALESCE(o.vendor_name, v.name) AS vendor_label
        FROM inventory_orders o
        LEFT JOIN inventory_vendors v ON v.id = o.vendor_id
        WHERE o.organization_id = %s
    """
    params: list[Any] = [org_id]
    if shared_only:
        sql += " AND o.rinse_shared = 1"
    if vendor_id:
        sql += " AND o.vendor_id = %s"
        params.append(int(vendor_id))
    if status:
        sql += " AND (o.receipt_status = %s OR o.status = %s)"
        params.extend([status, status])
    if rinse_status:
        sql += " AND o.rinse_status = %s"
        params.append(rinse_status)
    if date_from:
        sql += " AND COALESCE(o.invoice_date, o.order_date) >= %s"
        params.append(date_from)
    if date_to:
        sql += " AND COALESCE(o.invoice_date, o.order_date) <= %s"
        params.append(date_to)
    if search:
        sql += " AND (o.internal_number LIKE %s OR o.vendor_invoice_number LIKE %s OR o.vendor_name LIKE %s)"
        q = f"%{search.strip()}%"
        params.extend([q, q, q])
    sql += " ORDER BY COALESCE(o.invoice_date, o.order_date) DESC, o.id DESC LIMIT %s"
    params.append(int(limit))
    cursor.execute(sql, tuple(params))
    rows = []
    for row in cursor.fetchall() or []:
        rows.append(_invoice_summary(cursor, org_id, row))
    return rows


def _invoice_summary(cursor, org_id: int, row: dict) -> dict:
    order_id = int(row["id"])
    reimbursed = _reimbursed_amount(cursor, order_id)
    claim = _money(row.get("rinse_claim_amount"))
    outstanding = claim - reimbursed
    if outstanding < 0:
        outstanding = Decimal("0.00")
    files = _json_list(row.get("attachment_json"))
    return {
        "id": order_id,
        "internal_number": row.get("internal_number") or f"INV-{order_id:05d}",
        "vendor": row.get("vendor_label") or row.get("vendor_name"),
        "vendor_id": row.get("vendor_id"),
        "vendor_invoice_number": row.get("vendor_invoice_number"),
        "invoice_date": _iso(row.get("invoice_date") or row.get("order_date")),
        "order_date": _iso(row.get("order_date")),
        "company_organization_id": org_id,
        "grand_total": float(_money(row.get("grand_total"))),
        "subtotal": float(_money(row.get("subtotal"))),
        "tax": float(_money(row.get("tax"))),
        "receipt_status": row.get("receipt_status") or _receipt_from_order_status(row.get("status")),
        "vendor_payment_status": row.get("vendor_payment_status") or "UNPAID",
        "rinse_status": row.get("rinse_status") or "NOT_ELIGIBLE",
        "rinse_shared": bool(row.get("rinse_shared")),
        "rinse_claim_amount": float(claim),
        "amount_reimbursed": float(reimbursed),
        "outstanding_amount": float(outstanding),
        "has_attachment": bool(files),
        "status": row.get("status"),
        "source_type": row.get("source_type") or "PURCHASE",
        "notes": row.get("notes"),
    }


def _receipt_from_order_status(status: str | None) -> str:
    if status == ORDER_RECEIVED:
        return "RECEIVED"
    if status == ORDER_PARTIALLY_RECEIVED:
        return "PARTIALLY_RECEIVED"
    if status == ORDER_CANCELLED:
        return "CANCELLED"
    return "PENDING"


def _json_list(raw: Any) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)[:10]


def _reimbursed_amount(cursor, order_id: int) -> Decimal:
    if not table_exists(cursor, "inventory_rinse_allocations"):
        return Decimal("0.00")
    cursor.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS total
        FROM inventory_rinse_allocations
        WHERE order_id = %s AND reversed_at IS NULL
        """,
        (order_id,),
    )
    return _money((cursor.fetchone() or {}).get("total"))


def _claimed_on_open_submissions(cursor, order_id: int) -> Decimal:
    cursor.execute(
        """
        SELECT COALESCE(SUM(si.claim_amount), 0) AS total
        FROM inventory_rinse_submission_invoices si
        JOIN inventory_rinse_submissions s ON s.id = si.submission_id
        WHERE si.order_id = %s AND s.status <> 'VOIDED'
        """,
        (order_id,),
    )
    return _money((cursor.fetchone() or {}).get("total"))


def set_rinse_claim(cursor, org_id: int, order_id: int, amount: float, eligible: bool) -> dict:
    ensure_v3_schema(cursor)
    claim = _money(amount if eligible else 0)
    cursor.execute(
        """
        UPDATE inventory_orders
        SET rinse_claim_amount = %s, updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (float(claim), order_id, org_id),
    )
    _refresh_rinse_status(cursor, org_id, order_id)
    return {"id": order_id, "rinse_claim_amount": float(claim)}


def _refresh_rinse_status(cursor, org_id: int, order_id: int) -> None:
    cursor.execute(
        "SELECT rinse_claim_amount, rinse_declined, rinse_shared FROM inventory_orders WHERE id = %s AND organization_id = %s",
        (order_id, org_id),
    )
    row = cursor.fetchone()
    if not row:
        return
    if row.get("rinse_declined"):
        status = "DECLINED"
    else:
        claim = _money(row.get("rinse_claim_amount"))
        paid = _reimbursed_amount(cursor, order_id)
        submitted = _claimed_on_open_submissions(cursor, order_id)
        if claim <= 0:
            status = "NOT_ELIGIBLE"
        elif paid >= claim and claim > 0:
            status = "PAID"
        elif paid > 0:
            status = "PARTIALLY_PAID"
        elif submitted > 0:
            status = "SUBMITTED"
        else:
            status = "NOT_SUBMITTED"
    cursor.execute(
        "UPDATE inventory_orders SET rinse_status = %s WHERE id = %s",
        (status, order_id),
    )


def _stored_attachments(raw) -> list[dict]:
    try:
        files = json.loads(raw or "[]")
    except Exception:
        files = []
    return [item for item in files if isinstance(item, dict) and item.get("id")] if isinstance(files, list) else []


def merge_shared_invoice_files(private_raw, shared_raw) -> list[dict]:
    """Publish shareable file ids. Internal-only files and prices stay out."""
    shared = []
    seen = set()
    for source in (shared_raw, private_raw):
        for item in _stored_attachments(source):
            if item.get("internal"):
                continue
            file_id = Path(str(item["id"])).name
            if not file_id or file_id in seen:
                continue
            seen.add(file_id)
            shared.append({"id": file_id, "name": str(item.get("name") or "invoice")[:180]})
    return shared


def rinse_may_download_file(rinse_shared, shared_raw, file_id: str) -> bool:
    """A Rinse user may open only a basename that was explicitly shared."""
    if not rinse_shared:
        return False
    safe = Path(str(file_id or "")).name
    if not safe or safe != str(file_id or "") or safe in {".", ".."}:
        return False
    return safe in {item["id"] for item in shared_attachment_names(shared_raw)}


def publish_shared_invoice_files(cursor, org_id: int, order_id: int) -> list[dict]:
    cursor.execute(
        """
        SELECT attachment_json, shared_attachment_json
        FROM inventory_orders WHERE id = %s AND organization_id = %s
        """,
        (order_id, org_id),
    )
    row = cursor.fetchone()
    if not row:
        raise ValueError("Invoice not found")
    shared = merge_shared_invoice_files(row.get("attachment_json"), row.get("shared_attachment_json"))
    cursor.execute(
        """
        UPDATE inventory_orders
        SET shared_attachment_json = %s, updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (json.dumps(shared), order_id, org_id),
    )
    return shared


def share_invoice_with_rinse(cursor, org_id: int, order_id: int, user_name: str, *, claim_amount: float | None = None) -> dict:
    if not rinse_sharing_allowed(cursor, org_id):
        raise ValueError("Washpro invoices are not shared with Rinse")
    cursor.execute(
        "SELECT id, rinse_claim_amount FROM inventory_orders WHERE id = %s AND organization_id = %s",
        (order_id, org_id),
    )
    row = cursor.fetchone()
    if not row:
        raise ValueError("Invoice not found")
    if claim_amount is not None:
        set_rinse_claim(cursor, org_id, order_id, claim_amount, True)
    cursor.execute(
        """
        UPDATE inventory_orders
        SET rinse_shared = 1, rinse_shared_at = NOW(), rinse_shared_by = %s, updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (user_name, order_id, org_id),
    )
    publish_shared_invoice_files(cursor, org_id, order_id)
    _refresh_rinse_status(cursor, org_id, order_id)
    return {"id": order_id, "rinse_shared": True}


def create_rinse_submission(cursor, org_id: int, data: dict, user_id: int | None, user_name: str) -> dict:
    ensure_v3_schema(cursor)
    if not rinse_sharing_allowed(cursor, org_id):
        raise ValueError("Washpro invoices are not submitted to Rinse")
    invoice_ids = [int(i) for i in (data.get("invoice_ids") or data.get("order_ids") or [])]
    if not invoice_ids:
        raise ValueError("Select at least one invoice")
    claims = data.get("claims") or {}
    total = Decimal("0.00")
    staged = []
    for order_id in invoice_ids:
        cursor.execute(
            """
            SELECT id, rinse_claim_amount, grand_total, internal_number, vendor_invoice_number
            FROM inventory_orders
            WHERE id = %s AND organization_id = %s
            """,
            (order_id, org_id),
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError(f"Invoice {order_id} was not found")
        requested = claims.get(str(order_id), claims.get(order_id, row.get("rinse_claim_amount")))
        amount = _money(requested)
        if amount <= 0:
            raise ValueError(f"Invoice {row.get('internal_number') or order_id} has no claim amount")
        already = _claimed_on_open_submissions(cursor, order_id)
        if already + amount > _money(row.get("rinse_claim_amount") or amount) + MONEY:
            # Allow the first claim to define eligibility when the stored claim is 0.
            if _money(row.get("rinse_claim_amount")) <= 0 and already == 0:
                cursor.execute(
                    "UPDATE inventory_orders SET rinse_claim_amount = %s WHERE id = %s",
                    (float(amount), order_id),
                )
            elif already + amount > _money(row.get("rinse_claim_amount")) + MONEY:
                raise ValueError(f"Invoice {row.get('internal_number') or order_id} is already claimed")
        staged.append((order_id, amount))
        total += amount
    cursor.execute("SELECT COUNT(*) AS c FROM inventory_rinse_submissions WHERE organization_id = %s", (org_id,))
    seq = int((cursor.fetchone() or {}).get("c") or 0) + 1
    number = f"RS-{business_today().strftime('%Y%m%d')}-{seq:03d}"
    cursor.execute(
        """
        INSERT INTO inventory_rinse_submissions
        (organization_id, submission_number, submitted_at, submitted_by_user_id, submitted_by_name, total_claim, notes, status)
        VALUES (%s, %s, NOW(), %s, %s, %s, %s, 'SUBMITTED')
        """,
        (org_id, number, user_id, user_name, float(total), (data.get("notes") or "").strip() or None),
    )
    submission_id = int(cursor.lastrowid)
    for order_id, amount in staged:
        cursor.execute(
            """
            INSERT INTO inventory_rinse_submission_invoices (submission_id, order_id, claim_amount)
            VALUES (%s, %s, %s)
            """,
            (submission_id, order_id, float(amount)),
        )
        cursor.execute(
            "UPDATE inventory_orders SET rinse_shared = 1, rinse_shared_at = COALESCE(rinse_shared_at, NOW()) WHERE id = %s",
            (order_id,),
        )
        publish_shared_invoice_files(cursor, org_id, order_id)
        _refresh_rinse_status(cursor, org_id, order_id)
    try:
        notify_inventory_event(
            cursor, org_id, "inventory.rinse.submitted",
            "Invoices submitted for reimbursement",
            f"{number}: {len(staged)} invoices, claim ${total}.",
        )
    except Exception:
        pass
    return {"id": submission_id, "submission_number": number, "total_claim": float(total), "invoices": len(staged)}


def record_rinse_payment(cursor, org_id: int, data: dict, user_id: int | None, user_name: str) -> dict:
    ensure_v3_schema(cursor)
    method = (data.get("method") or "").strip().upper().replace(" ", "_")
    allowed = {"BANK_TRANSFER", "CHECK", "SETTLEMENT_CREDIT", "OTHER"}
    if method not in allowed:
        raise ValueError("Payment method must be bank transfer, check, settlement credit, or other")
    allocations = data.get("allocations") or []
    if not allocations:
        raise ValueError("Allocate the payment to at least one invoice")
    total = Decimal("0.00")
    clean = []
    for raw in allocations:
        order_id = int(raw["order_id"])
        amount = _money(raw.get("amount"))
        if amount <= 0:
            continue
        cursor.execute(
            "SELECT id, rinse_claim_amount, internal_number FROM inventory_orders WHERE id = %s AND organization_id = %s FOR UPDATE",
            (order_id, org_id),
        )
        order = cursor.fetchone()
        if not order:
            raise ValueError("Invoice not found")
        claim = _money(order.get("rinse_claim_amount"))
        already = _reimbursed_amount(cursor, order_id)
        if not data.get("allow_overage") and already + amount > claim + MONEY:
            raise ValueError(
                f"{order.get('internal_number') or order_id} would exceed the eligible balance"
            )
        clean.append((order_id, amount))
        total += amount
    if not clean:
        raise ValueError("Enter an allocation amount")
    payment_total = _money(data.get("amount") if data.get("amount") not in (None, "") else total)
    if payment_total != total:
        raise ValueError("Allocated amounts must equal the payment total")
    cursor.execute(
        """
        INSERT INTO inventory_rinse_payments
        (organization_id, payment_date, reference, settlement_reference, method, amount, notes,
         created_by_user_id, created_by_name, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """,
        (
            org_id, data.get("payment_date") or business_today().isoformat(),
            (data.get("reference") or "").strip() or None,
            (data.get("settlement_reference") or "").strip() or None,
            method, float(total), (data.get("notes") or "").strip() or None, user_id, user_name,
        ),
    )
    payment_id = int(cursor.lastrowid)
    for order_id, amount in clean:
        cursor.execute(
            """
            INSERT INTO inventory_rinse_allocations (payment_id, order_id, amount, created_at)
            VALUES (%s, %s, %s, NOW())
            """,
            (payment_id, order_id, float(amount)),
        )
        _refresh_rinse_status(cursor, org_id, order_id)
    try:
        notify_inventory_event(
            cursor, org_id, "inventory.rinse.paid",
            "Rinse reimbursement recorded",
            f"${total} via {method.replace('_', ' ').title()} ({data.get('reference') or 'no reference'}).",
        )
    except Exception:
        pass
    return {"id": payment_id, "amount": float(total), "allocations": len(clean)}


def reverse_rinse_payment(cursor, org_id: int, payment_id: int, user_name: str, reason: str) -> dict:
    cursor.execute(
        "SELECT * FROM inventory_rinse_payments WHERE id = %s AND organization_id = %s",
        (payment_id, org_id),
    )
    payment = cursor.fetchone()
    if not payment:
        raise ValueError("Payment not found")
    if payment.get("reversed_at"):
        raise ValueError("Payment is already reversed")
    cursor.execute(
        "SELECT order_id FROM inventory_rinse_allocations WHERE payment_id = %s AND reversed_at IS NULL",
        (payment_id,),
    )
    order_ids = [int(r["order_id"]) for r in (cursor.fetchall() or [])]
    cursor.execute(
        "UPDATE inventory_rinse_allocations SET reversed_at = NOW() WHERE payment_id = %s AND reversed_at IS NULL",
        (payment_id,),
    )
    cursor.execute(
        "UPDATE inventory_rinse_payments SET reversed_at = NOW(), notes = CONCAT(COALESCE(notes, ''), %s) WHERE id = %s",
        (f"\nReversed by {user_name}: {reason or 'correction'}"[:500], payment_id),
    )
    for order_id in order_ids:
        _refresh_rinse_status(cursor, org_id, order_id)
    return {"id": payment_id, "reversed": True}


def shared_attachment_names(raw) -> list[dict]:
    """File id and display name only. Internal prices and private files stay out."""
    try:
        files = json.loads(raw or "[]")
    except Exception:
        files = []
    visible = []
    for item in files if isinstance(files, list) else []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        visible.append({"id": Path(str(item["id"])).name, "name": str(item.get("name") or "invoice")[:180]})
    return visible


def rinse_shared_view(cursor, org_id: int) -> dict:
    """Restricted payload for a Rinse user. No settings, stock, unit cost, or Washpro invoices."""
    if not rinse_sharing_allowed(cursor, org_id):
        return {"invoices": [], "summary": _empty_rinse_summary()}
    invoices = list_invoices(cursor, org_id, shared_only=True, limit=300)
    cursor.execute(
        "SELECT id, shared_attachment_json FROM inventory_orders WHERE organization_id = %s AND rinse_shared = 1",
        (org_id,),
    )
    files_by_id = {
        int(row["id"]): shared_attachment_names(row.get("shared_attachment_json"))
        for row in (cursor.fetchall() or [])
    }
    visible = []
    for row in invoices:
        files = files_by_id.get(int(row["id"]), [])
        visible.append({
            "id": row["id"],
            "internal_number": row["internal_number"],
            "vendor": row["vendor"],
            "vendor_invoice_number": row["vendor_invoice_number"],
            "invoice_date": row["invoice_date"],
            "claimed_amount": row["rinse_claim_amount"],
            "reimbursement_status": row["rinse_status"],
            "amount_reimbursed": row["amount_reimbursed"],
            "outstanding_amount": row["outstanding_amount"],
            "has_attachment": bool(files),
            "attachments": files,
        })
    return {"invoices": visible, "summary": rinse_summary(cursor, org_id, shared_only=True)}


def rinse_summary(cursor, org_id: int, *, shared_only: bool = False) -> dict:
    invoices = list_invoices(cursor, org_id, shared_only=shared_only, limit=1000)
    buckets = {"eligible": Decimal("0"), "not_submitted": Decimal("0"), "submitted": Decimal("0"), "reimbursed": Decimal("0"), "outstanding": Decimal("0"), "declined": Decimal("0")}
    for row in invoices:
        claim = Decimal(str(row.get("rinse_claim_amount") or 0))
        paid = Decimal(str(row.get("amount_reimbursed") or 0))
        status = row.get("rinse_status")
        if status == "NOT_ELIGIBLE":
            continue
        buckets["eligible"] += claim
        buckets["reimbursed"] += paid
        buckets["outstanding"] += Decimal(str(row.get("outstanding_amount") or 0))
        if status == "NOT_SUBMITTED":
            buckets["not_submitted"] += claim
        elif status == "SUBMITTED":
            buckets["submitted"] += claim
        elif status == "DECLINED":
            buckets["declined"] += claim
    return {k: float(v) for k, v in buckets.items()}


def _empty_rinse_summary() -> dict:
    return {k: 0.0 for k in ("eligible", "not_submitted", "submitted", "reimbursed", "outstanding", "declined")}


def delete_item_if_unused(cursor, org_id: int, item_id: int) -> dict:
    cursor.execute(
        "SELECT id, item_name FROM inventory_items WHERE id = %s AND organization_id = %s",
        (item_id, org_id),
    )
    item = cursor.fetchone()
    if not item:
        raise ValueError("Item not found")
    blockers = []
    for table, label in (
        ("inventory_adjustments", "stock movements"),
        ("inventory_stock_check_lines", "stock checks"),
        ("inventory_order_lines", "purchases"),
    ):
        if not table_exists(cursor, table):
            continue
        cursor.execute(f"SELECT COUNT(*) AS c FROM {table} WHERE item_id = %s", (item_id,))
        count = int((cursor.fetchone() or {}).get("c") or 0)
        if count:
            blockers.append(f"{count} {label}")
    if blockers:
        raise ValueError(
            "This item has history (" + ", ".join(blockers) + "). Deactivate it, or merge it into the item you want to keep."
        )
    cursor.execute("DELETE FROM inventory_item_vendors WHERE item_id = %s", (item_id,))
    cursor.execute("DELETE FROM inventory_items WHERE id = %s AND organization_id = %s", (item_id, org_id))
    return {"deleted": True, "id": item_id}


def merge_items(cursor, org_id: int, source_id: int, target_id: int, user_name: str) -> dict:
    if int(source_id) == int(target_id):
        raise ValueError("Choose two different items")
    cursor.execute(
        "SELECT id, item_name, on_hand_qty, balance_confirmed FROM inventory_items WHERE organization_id = %s AND id IN (%s, %s)",
        (org_id, source_id, target_id),
    )
    rows = {int(r["id"]): r for r in (cursor.fetchall() or [])}
    if source_id not in rows or target_id not in rows:
        raise ValueError("Both items must belong to this company")
    for table in ("inventory_stock_check_lines", "inventory_order_lines", "inventory_adjustments"):
        if table_exists(cursor, table):
            cursor.execute(f"UPDATE {table} SET item_id = %s WHERE item_id = %s", (target_id, source_id))
    source_qty = Decimal(str(rows[source_id].get("on_hand_qty") or 0))
    target_qty = Decimal(str(rows[target_id].get("on_hand_qty") or 0))
    confirmed = rows[source_id].get("balance_confirmed") or rows[target_id].get("balance_confirmed")
    cursor.execute(
        """
        UPDATE inventory_items
        SET on_hand_qty = %s, balance_confirmed = %s, active = TRUE, updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (float(source_qty + target_qty), 1 if confirmed else None, target_id, org_id),
    )
    cursor.execute(
        """
        UPDATE inventory_items
        SET active = FALSE, on_hand_qty = 0, notes = CONCAT(COALESCE(notes, ''), %s), updated_at = NOW()
        WHERE id = %s AND organization_id = %s
        """,
        (f"\nMerged into item {target_id} by {user_name}.", source_id, org_id),
    )
    return {"source_id": source_id, "target_id": target_id, "on_hand": float(source_qty + target_qty)}


def delete_category_if_unused(cursor, org_id: int, category_id: int) -> dict:
    cursor.execute(
        "SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = %s AND category_id = %s",
        (org_id, category_id),
    )
    count = int((cursor.fetchone() or {}).get("c") or 0)
    if count:
        raise ValueError(f"Reassign {count} items before deleting this category")
    cursor.execute(
        "DELETE FROM inventory_categories WHERE id = %s AND organization_id = %s",
        (category_id, org_id),
    )
    return {"deleted": True}


def export_report_csv(cursor, org_id: int, report: str, date_from: str | None = None, date_to: str | None = None) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    report = (report or "current").lower()
    if report == "current":
        from backend.inventory_module import list_items

        writer.writerow(["Company org", "Category", "Item", "SKU", "Current stock", "Unit", "Reorder threshold", "Target", "Last counted", "Status"])
        for item in list_items(cursor, org_id, active_only=False):
            writer.writerow([
                org_id, item.get("category_name"), item.get("name"), item.get("sku"),
                item.get("current_on_hand"), item.get("stock_unit") or item.get("unit"),
                item.get("reorder_level"), item.get("target_stock"), item.get("last_count_date"),
                item.get("stock_status"),
            ])
    elif report == "shopping":
        data = build_shopping_list(cursor, org_id)
        writer.writerow(["Vendor", "Category", "Item", "Current", "Incoming", "Suggested purchase", "Unit", "Status", "Needs configuration"])
        for row in data["items"]:
            writer.writerow([
                row.get("vendor"), row.get("category"), row.get("name"), row.get("current_stock"),
                row.get("incoming_stock"), row.get("suggested_purchase_qty"), row.get("purchase_unit"),
                row.get("status"), "yes" if row.get("needs_configuration") else "",
            ])
    elif report == "checks":
        writer.writerow(["Type", "Date", "Submitted", "Employee", "Checked", "Low", "Out", "To order"])
        cursor.execute(
            """
            SELECT check_type, check_date, submitted_at, checked_by_name, items_checked, items_low, items_out, items_to_order
            FROM inventory_stock_checks
            WHERE organization_id = %s AND status = 'SUBMITTED'
            ORDER BY submitted_at DESC LIMIT 200
            """,
            (org_id,),
        )
        for row in cursor.fetchall() or []:
            writer.writerow([row.get("check_type"), _iso(row.get("check_date")), row.get("submitted_at"), row.get("checked_by_name"), row.get("items_checked"), row.get("items_low"), row.get("items_out"), row.get("items_to_order")])
    elif report == "purchases":
        writer.writerow(["Date", "Invoice", "Vendor", "Vendor invoice", "Item", "Qty", "Unit cost", "Line total", "Company org"])
        cursor.execute(
            """
            SELECT o.order_date, o.internal_number, o.vendor_name, o.vendor_invoice_number,
                   i.item_name, ol.qty_ordered, ol.unit_cost, ol.line_total, o.organization_id
            FROM inventory_order_lines ol
            JOIN inventory_orders o ON o.id = ol.order_id
            JOIN inventory_items i ON i.id = ol.item_id
            WHERE o.organization_id = %s AND o.status <> 'CANCELLED'
            ORDER BY o.order_date DESC, o.id DESC
            LIMIT 2000
            """,
            (org_id,),
        )
        for row in cursor.fetchall() or []:
            writer.writerow([_iso(row.get("order_date")), row.get("internal_number"), row.get("vendor_name"), row.get("vendor_invoice_number"), row.get("item_name"), row.get("qty_ordered"), row.get("unit_cost"), row.get("line_total"), row.get("organization_id")])
    elif report == "rinse":
        writer.writerow(["Invoice", "Vendor invoice", "Invoice total", "Eligible", "Reimbursed", "Outstanding", "Status"])
        for row in list_invoices(cursor, org_id, limit=1000):
            writer.writerow([row["internal_number"], row["vendor_invoice_number"], row["grand_total"], row["rinse_claim_amount"], row["amount_reimbursed"], row["outstanding_amount"], row["rinse_status"]])
    else:
        raise ValueError("Unknown report")
    return buffer.getvalue()


def dashboard_extensions(cursor, org_id: int) -> dict:
    """Extra dashboard numbers. Failures stay empty so the core dashboard still loads."""
    out = {
        "rinse_not_submitted": 0.0,
        "rinse_awaiting": 0.0,
        "last_full_check": None,
        "last_quick_check": None,
        "pending_deliveries": [],
        "recent_purchases": [],
    }
    try:
        from backend.inventory_module import get_latest_stock_check

        out["last_full_check"] = get_latest_stock_check(cursor, org_id, check_type="FULL")
        out["last_quick_check"] = get_latest_stock_check(cursor, org_id, check_type="QUICK")
    except Exception:
        pass
    try:
        summary = rinse_summary(cursor, org_id)
        out["rinse_not_submitted"] = summary.get("not_submitted") or 0
        out["rinse_awaiting"] = (summary.get("submitted") or 0) + (summary.get("outstanding") or 0) - (summary.get("not_submitted") or 0)
        if out["rinse_awaiting"] < 0:
            out["rinse_awaiting"] = summary.get("outstanding") or 0
    except Exception:
        pass
    return out
