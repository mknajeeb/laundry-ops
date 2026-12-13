"""Disposable inventory checks on the local Operations Planner MySQL.

Uses 127.0.0.1:3307 database inventory_v2_test only.
Refuses Azure and the laundryapp database. Does not read production .env for the connection.

    python3 -m backend.scripts.inventory_v2_isolated
"""

from __future__ import annotations

import subprocess
import sys
import threading
from decimal import Decimal
from pathlib import Path

import mysql.connector

HOST = "127.0.0.1"
PORT = 3307
USER = "root"
DATABASE = "inventory_v2_test"

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    mark = "PASS" if ok else "FAIL"
    print(f"{mark}  {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def connect(database: str | None = DATABASE):
    if "azure" in HOST or DATABASE == "laundryapp":
        raise SystemExit("Refusing a production database target")
    return mysql.connector.connect(
        host=HOST, port=PORT, user=USER, database=database, autocommit=False,
    )


def prepare() -> None:
    root = connect(database=None)
    cur = root.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {DATABASE}")
    cur.execute(f"CREATE DATABASE {DATABASE} CHARACTER SET utf8mb4")
    root.commit()
    cur.close()
    root.close()
    conn = connect()
    cur = conn.cursor()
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
        (1, 'washpro', 'Washpro Test'),
        (3, 'veewash', 'VeeWash Test')
        """
    )
    conn.commit()
    cur.close()
    conn.close()


def on_hand(cur, org_id: int, sku: str) -> Decimal:
    cur.execute(
        "SELECT on_hand_qty FROM inventory_items WHERE organization_id = %s AND sku = %s",
        (org_id, sku),
    )
    row = cur.fetchone()
    if not row:
        raise AssertionError(f"missing {sku} in org {org_id}")
    return Decimal(str(row["on_hand_qty"]))


def item_id(cur, org_id: int, sku: str) -> int:
    cur.execute(
        "SELECT id FROM inventory_items WHERE organization_id = %s AND sku = %s",
        (org_id, sku),
    )
    return int(cur.fetchone()["id"])


def _race(workers: list) -> tuple[list, list]:
    barrier = threading.Barrier(len(workers))
    results: list = []
    errors: list = []
    lock = threading.Lock()

    def run(fn):
        try:
            barrier.wait(timeout=15)
            value = fn()
            with lock:
                results.append(value)
        except Exception as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=run, args=(fn,)) for fn in workers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(40)
    return results, errors


def _session():
    conn = connect()
    cur = conn.cursor(dictionary=True)
    cur.execute("SET innodb_lock_wait_timeout = 8")
    return conn, cur


def concurrent_checks() -> None:
    from backend.inventory_module import StockCheckConflictError, save_item, save_stock_check_draft, submit_stock_check
    from backend.inventory_v3 import record_rinse_payment, save_purchase_document

    conn, cur = _session()
    tide = item_id(cur, 1, "LC004")
    before = on_hand(cur, 1, "LC004")
    cur.execute("SELECT category_id, item_name, unit_label, sku FROM inventory_items WHERE id = %s", (tide,))
    profile = cur.fetchone()
    conn.commit()
    cur.close()
    conn.close()

    def receive(number: str):
        for attempt in range(2):
            conn, cur = _session()
            try:
                save_purchase_document(cur, 1, {
                    "vendor_name": "Race",
                    "vendor_invoice_number": number,
                    "receive_now": True,
                    "idempotency_key": number,
                    "lines": [{"item_id": tide, "qty_ordered": 1, "unit_cost": 1}],
                }, 1, "Manager")
                conn.commit()
                return
            except mysql.connector.Error as exc:
                conn.rollback()
                if getattr(exc, "errno", None) != 1213 or attempt == 1:
                    raise
            finally:
                cur.close()
                conn.close()

    _, receive_errors = _race([lambda: receive("RACE-A"), lambda: receive("RACE-B")])
    conn, cur = _session()
    after = on_hand(cur, 1, "LC004")
    check("two simultaneous receipts add both quantities", after == before + Decimal("2") and not receive_errors, f"{before} -> {after} {receive_errors}")

    save_stock_check_draft(cur, 1, {
        "check_type": "QUICK",
        "lines": [{"item_id": tide, "counted_qty": float(after), "previous_on_hand": float(after)}],
    }, 1, "Ana")
    conn.commit()

    def submit_same():
        conn, cur = _session()
        try:
            submit_stock_check(cur, 1, {"check_type": "QUICK", "lines": [{"item_id": tide, "counted_qty": float(after), "previous_on_hand": float(after)}]}, 1, "Ana")
            conn.commit()
            return "ok"
        finally:
            cur.close()
            conn.close()

    _, submit_errors = _race([submit_same, submit_same])
    cur.close()
    conn.close()
    conn, cur = _session()
    counted = on_hand(cur, 1, "LC004")
    conflicts = [err for err in submit_errors if isinstance(err, StockCheckConflictError)]
    check("a second stock submit conflicts instead of applying twice", counted == after and len(conflicts) == 1, f"on hand {counted} expected {after} errors {submit_errors}")

    order = save_purchase_document(cur, 1, {
        "vendor_name": "Race",
        "vendor_invoice_number": "RACE-PART",
        "receive_now": False,
        "idempotency_key": "race-part",
        "lines": [{"item_id": tide, "qty_ordered": 4, "unit_cost": 1, "qty_received": 0}],
    }, 1, "Manager")
    conn.commit()
    stock_before_partial = on_hand(cur, 1, "LC004")

    def edit_received(qty: int):
        conn, cur = _session()
        try:
            save_purchase_document(cur, 1, {
                "id": order["id"],
                "vendor_name": "Race",
                "vendor_invoice_number": "RACE-PART",
                "lines": [{"item_id": tide, "qty_ordered": 4, "unit_cost": 1, "qty_received": qty}],
            }, 1, "Manager")
            conn.commit()
        finally:
            cur.close()
            conn.close()

    _, edit_errors = _race([lambda: edit_received(1), lambda: edit_received(4)])
    cur.close()
    conn.close()
    conn, cur = _session()
    cur.execute("SELECT qty_received FROM inventory_order_lines WHERE order_id = %s", (order["id"],))
    received_now = Decimal(str(cur.fetchone()["qty_received"]))
    stock_after_partial = on_hand(cur, 1, "LC004")
    check(
        "partial and final receipt leave stock equal to the winning receipt",
        received_now in (Decimal("1"), Decimal("4"))
        and stock_after_partial == stock_before_partial + received_now
        and not edit_errors,
        f"received {received_now} stock {stock_before_partial} -> {stock_after_partial} {edit_errors}",
    )

    def rename(name: str):
        conn, cur = _session()
        try:
            save_item(cur, 1, {
                "id": tide,
                "name": name,
                "category_id": profile["category_id"],
                "unit": profile["unit_label"],
                "sku": profile["sku"],
                "on_hand_qty": 0,
            })
            conn.commit()
        finally:
            cur.close()
            conn.close()

    held = on_hand(cur, 1, "LC004")
    _, rename_errors = _race([lambda: rename("Oxi Race A"), lambda: rename("Oxi Race B")])
    cur.close()
    conn.close()
    conn, cur = _session()
    cur.execute("SELECT item_name, on_hand_qty FROM inventory_items WHERE id = %s", (tide,))
    renamed = cur.fetchone()
    cur.execute("SELECT COUNT(*) AS c FROM inventory_items WHERE organization_id = 1 AND sku = 'LC004'")
    sku_count = cur.fetchone()["c"]
    check(
        "two catalog edits keep one row and do not reset stock",
        sku_count == 1 and Decimal(str(renamed["on_hand_qty"])) == held and renamed["item_name"] in ("Oxi Race A", "Oxi Race B") and not rename_errors,
        str(renamed) + str(rename_errors),
    )
    cur.execute("UPDATE inventory_items SET item_name = %s WHERE id = %s", (profile["item_name"], tide))

    paid = save_purchase_document(cur, 3, {
        "vendor_name": "Race",
        "vendor_invoice_number": "RACE-PAY",
        "receive_now": True,
        "idempotency_key": "race-pay",
        "lines": [{"item_id": item_id(cur, 3, "LC002"), "qty_ordered": 1, "unit_cost": 1, "rinse_eligible": True}],
    }, 1, "Admin")
    from backend.inventory_v3 import share_invoice_with_rinse
    share_invoice_with_rinse(cur, 3, paid["id"], "Admin", claim_amount=40)
    conn.commit()

    def pay(reference: str, amount: int):
        conn, cur = _session()
        try:
            record_rinse_payment(cur, 3, {
                "method": "BANK_TRANSFER",
                "amount": amount,
                "reference": reference,
                "payment_date": "2026-12-05",
                "allocations": [{"order_id": paid["id"], "amount": amount}],
            }, 1, "Admin")
            conn.commit()
        finally:
            cur.close()
            conn.close()

    _, pay_errors = _race([lambda: pay("PAY-A", 15), lambda: pay("PAY-B", 15)])
    from backend.inventory_v3 import rinse_summary
    paid_summary = rinse_summary(cur, 3)
    check("two reimbursements both post when they fit the claim", not pay_errors, str(pay_errors))
    _, over_errors = _race([lambda: pay("PAY-C", 20), lambda: pay("PAY-D", 20)])
    check("a reimbursement that would exceed the claim is rejected", len(over_errors) >= 1, str(over_errors))
    cur.close()
    conn.close()


def _write_schema_sql() -> None:
    tables = [
        "inventory_categories", "inventory_vendors", "inventory_items", "inventory_item_vendors",
        "inventory_stock_checks", "inventory_stock_check_lines", "inventory_orders", "inventory_order_lines",
        "inventory_adjustments", "inventory_settings", "inventory_shopping_overrides",
        "inventory_migration_runs", "inventory_rinse_submissions", "inventory_rinse_submission_invoices",
        "inventory_rinse_payments", "inventory_rinse_allocations",
    ]
    dump = subprocess.check_output(
        [
            "mysqldump", "--no-data", "--skip-comments", "--skip-add-drop-table",
            "--set-gtid-purged=OFF", "--protocol=TCP",
            "-h", HOST, "-P", str(PORT), "-u", USER, DATABASE, *tables,
        ],
        text=True,
    )
    header = """-- Inventory schema shape verified on a disposable database.
-- This file is the target shape. Do not replay these CREATE statements on a
-- database that already has inventory tables.
--
-- Deploy procedure (schema only, no catalog data):
--   1. Point the app at the target database.
--   2. From the release commit, run:
--        python3 -c "from backend.scripts.inventory_v2_schema import apply; apply()"
--   3. Confirm the command prints schema_ready and does not print catalog_applied.
-- Catalog rows change only when an administrator uses Settings → Apply catalog.
--
-- Rollback:
--   Application: deploy the previous release commit. Deleting the inventory-v2
--   branch is not a rollback.
--   Schema: new columns and tables are additive. The previous application ignores
--   them. Do not DROP columns or tables after any stock movement, receipt,
--   adjustment, or reimbursement has been written.
--   Catalog: restoring renamed items requires the pre-apply snapshot of
--   inventory_items and inventory_categories. Clearing catalog_v3_applied lets
--   Apply catalog run again; it does not undo a rename or a balance.
--   Stock already received stays in inventory_adjustments. Reverse it with an
--   authorized adjustment, not by deleting rows.

"""
    path = Path(__file__).resolve().parents[1] / "sql" / "inventory_v3.sql"
    path.write_text(header + dump)
    print(f"wrote {path}")


def main() -> int:
    from backend.inventory_module import (
        apply_inventory_schema,
        create_bag_sale,
        get_bag_price,
        list_reorder_suggestions,
        save_bag_price,
        submit_stock_check,
    )
    from backend.inventory_v3 import (
        catalog_preview,
        create_rinse_submission,
        maybe_migrate_catalog,
        record_rinse_payment,
        rinse_summary,
        save_purchase_document,
        share_invoice_with_rinse,
    )
    from backend.business_time import business_today

    print(f"business date {business_today().isoformat()} America/New_York")
    prepare()
    conn = connect()
    cur = conn.cursor(dictionary=True)
    apply_inventory_schema(cur)
    conn.commit()

    cur.execute("SELECT COUNT(*) AS c FROM inventory_categories")
    check("schema tables exist before any catalog apply", cur.fetchone()["c"] == 0)

    # Historical row that must survive catalog mapping.
    cur.execute(
        """
        INSERT INTO inventory_items
        (organization_id, item_name, category, unit_label, on_hand_qty, active, created_at, updated_at)
        VALUES (1, 'Tide Scented', 'SUPPLY', 'bottle', 8, 1, NOW(), NOW())
        """
    )
    tide_old = int(cur.lastrowid)
    cur.execute(
        """
        INSERT INTO inventory_adjustments
        (organization_id, item_id, adjustment_type, qty_change, reason, created_by_name, created_at)
        VALUES (1, %s, 'ADJUSTMENT', 8, 'Opening balance', 'Seed', NOW())
        """,
        (tide_old,),
    )
    cur.execute(
        """
        INSERT INTO inventory_items
        (organization_id, item_name, category, unit_label, on_hand_qty, active, created_at, updated_at)
        VALUES (1, 'Aura Detergent', 'SUPPLY', 'drum', 3, 1, NOW(), NOW())
        """
    )
    cur.execute(
        """
        INSERT INTO inventory_items
        (organization_id, item_name, category, unit_label, on_hand_qty, active, created_at, updated_at)
        VALUES (1, 'Poly Bags 40 inch', 'SUPPLY', 'roll', 2, 1, NOW(), NOW())
        """
    )
    conn.commit()

    preview = catalog_preview(cur, 1)
    mapped = [r for r in preview["rows"] if r["action"] == "map_preserve_balance"]
    check("preview maps Tide and keeps balance 8", any(r["existing"].startswith("Tide") and r["balance"] == 8 for r in mapped))
    check("preview does not merge 40 inch poly bags", any(r["action"] == "review_keep_separate" for r in preview["rows"]))
    check("preview has not been applied", preview.get("applied") is False)
    adds = {r["sku"] for r in preview["add"]}
    check("Washpro preview does not add VeeWash-only bleach", "LC006" not in adds)
    check("Washpro preview adds dryer sheets", "LC005" in adds)

    first = maybe_migrate_catalog(cur, 1, force=True)
    conn.commit()
    check("first catalog apply returns a summary", bool(first and first.get("items_added") is not None))
    check("Tide balance preserved", on_hand(cur, 1, "LC001") == Decimal("8"))
    check("Aura became Drop Off and kept 3", on_hand(cur, 1, "LC007") == Decimal("3"))
    cur.execute("SELECT purchase_unit FROM inventory_items WHERE organization_id = 1 AND sku = 'LC007'")
    check("Drop Off purchase unit is Drum", (cur.fetchone() or {}).get("purchase_unit") == "Drum")
    cur.execute("SELECT item_name, sku FROM inventory_items WHERE organization_id = 1 AND item_name LIKE %s", ("%40 inch%",))
    poly = cur.fetchone()
    check("40 inch poly bag kept its own row", poly and not poly.get("sku"))
    cur.execute("SELECT COUNT(*) AS c FROM inventory_adjustments WHERE item_id = %s", (tide_old,))
    check("historical adjustment still points at Tide", cur.fetchone()["c"] == 1)

    second = maybe_migrate_catalog(cur, 1, force=True)
    conn.commit()
    cur.execute("SELECT sku, COUNT(*) AS c FROM inventory_items WHERE organization_id = 1 AND sku IS NOT NULL AND sku <> '' GROUP BY sku HAVING c > 1")
    dupes = cur.fetchall()
    check("second catalog apply creates no duplicate SKUs", not dupes, str(dupes))
    check("second apply added nothing new", second and second.get("items_added") == [])

    maybe_migrate_catalog(cur, 3, force=True)
    conn.commit()
    cur.execute("SELECT id FROM inventory_items WHERE organization_id = 3 AND sku = 'LC001'")
    check("VeeWash has its own Tide row", cur.fetchone() is not None)
    cur.execute("SELECT id FROM inventory_items WHERE organization_id = 3 AND sku = 'LC005'")
    check("dryer sheets stay off VeeWash", cur.fetchone() is None)

    # Thresholds so the shopping list can be calculated without inventing catalog costs.
    for org, sku, reorder, target in ((1, "LC001", 6, 12), (3, "LC001", 6, 12), (1, "LC002", 2, 6)):
        cur.execute(
            """
            UPDATE inventory_items
            SET reorder_threshold = %s, target_stock = %s, balance_confirmed = 1, pack_size = 1
            WHERE organization_id = %s AND sku = %s
            """,
            (reorder, target, org, sku),
        )
    # Downy starts uncounted at 0. Tide is a known 8.
    cur.execute(
        "UPDATE inventory_items SET balance_confirmed = NULL, on_hand_qty = 0, last_count_date = NULL WHERE organization_id = 1 AND sku = 'LC002'"
    )
    conn.commit()

    from backend.inventory_module import list_items
    rows = {r["sku"]: r for r in list_items(cur, 1, active_only=True)}
    check("zero confirmed stock is not the same as not counted", rows["LC001"]["stock_status"] != "NOT_COUNTED")
    check("Downy with no count is Not Counted", rows["LC002"]["stock_status"] == "NOT_COUNTED")

    tide = item_id(cur, 1, "LC001")
    downy = item_id(cur, 1, "LC002")
    quick_only = item_id(cur, 1, "LC004")
    cur.execute("UPDATE inventory_items SET include_quick_check = 1, reorder_threshold = 1, target_stock = 4, balance_confirmed = 1, on_hand_qty = 1 WHERE id = %s", (quick_only,))
    conn.commit()

    full = submit_stock_check(cur, 1, {
        "check_type": "FULL",
        "oneshot": True,
        "allow_incomplete": True,
        "lines": [
            {"item_id": tide, "counted_qty": 3, "previous_on_hand": 8},
            {"item_id": downy, "counted_qty": 0, "previous_on_hand": 0},
        ],
    }, 1, "Manager Quinn")
    conn.commit()
    check("full check sets Tide to the counted 3", on_hand(cur, 1, "LC001") == Decimal("3"))
    check("full check can record a real zero", on_hand(cur, 1, "LC002") == Decimal("0"))
    check("full check returns items to order", (full.get("items_to_order") or 0) > 0)

    before_quick = on_hand(cur, 1, "LC001")
    submit_stock_check(cur, 1, {
        "check_type": "QUICK",
        "oneshot": True,
        "lines": [{"item_id": quick_only, "counted_qty": 1, "previous_on_hand": 1}],
    }, 1, "Floor Ana")
    conn.commit()
    check("quick check does not reset Tide", on_hand(cur, 1, "LC001") == before_quick)

    suggestions = {r["sku"]: r for r in list_reorder_suggestions(cur, 1) if r.get("sku")}
    # target 12 - on hand 3 = 9, no incoming
    check("Tide suggestion is target minus on hand", suggestions["LC001"]["suggested_purchase_qty"] == 9)

    # Advance order for 4 bottles does not increase stock, and reduces the suggestion.
    ordered = save_purchase_document(cur, 1, {
        "vendor_name": "BJ's",
        "vendor_invoice_number": "PO-1",
        "receive_now": False,
        "idempotency_key": "po-1",
        "lines": [{"item_id": tide, "qty_ordered": 4, "unit_cost": 10}],
    }, 1, "Manager Quinn")
    conn.commit()
    check("purchase order does not increase stock", on_hand(cur, 1, "LC001") == Decimal("3"))
    suggestions = {r["sku"]: r for r in list_reorder_suggestions(cur, 1) if r.get("sku")}
    check("outstanding order reduces the suggestion", suggestions.get("LC001", {}).get("suggested_purchase_qty") == 5, str(suggestions.get("LC001")))

    replay = save_purchase_document(cur, 1, {
        "idempotency_key": "po-1",
        "receive_now": True,
        "lines": [{"item_id": tide, "qty_ordered": 4, "unit_cost": 10}],
    }, 1, "Manager Quinn")
    conn.commit()
    check("retrying the same purchase key does not receive twice", replay.get("idempotent") is True and on_hand(cur, 1, "LC001") == Decimal("3"))

    try:
        save_purchase_document(cur, 1, {
            "vendor_name": "BJ's",
            "vendor_invoice_number": "PO-1",
            "receive_now": False,
            "lines": [{"item_id": tide, "qty_ordered": 1, "unit_cost": 10}],
        }, 1, "Manager Quinn")
        dup_blocked = False
    except ValueError as exc:
        dup_blocked = "already recorded" in str(exc)
    check("duplicate vendor invoice number is rejected", dup_blocked)

    dryer = item_id(cur, 1, "LC005")
    before_dryer = on_hand(cur, 1, "LC005")
    partial = save_purchase_document(cur, 1, {
        "vendor_name": "Target",
        "vendor_invoice_number": "TGT-20",
        "receive_now": False,
        "idempotency_key": "tgt-20",
        "lines": [{"item_id": dryer, "qty_ordered": 4, "unit_cost": 6, "qty_received": 1}],
    }, 1, "Manager Quinn")
    conn.commit()
    check("partial receipt increases stock only by the received quantity", on_hand(cur, 1, "LC005") == before_dryer + Decimal("1"))
    save_purchase_document(cur, 1, {
        "id": partial["id"],
        "vendor_name": "Target",
        "vendor_invoice_number": "TGT-20",
        "lines": [{"item_id": dryer, "qty_ordered": 4, "unit_cost": 6, "qty_received": 4}],
    }, 1, "Manager Quinn")
    conn.commit()
    check("a later receipt adds only the newly received quantity", on_hand(cur, 1, "LC005") == before_dryer + Decimal("4"))

    # Direct purchase, tax once, eligible and non-eligible lines.
    direct = save_purchase_document(cur, 3, {
        "vendor_name": "BJ's",
        "vendor_invoice_number": "BJS-100",
        "receive_now": True,
        "idempotency_key": "bjs-100",
        "tax": 2.50,
        "shipping_charge": 0,
        "discount": 1,
        "allow_cross_company": True,
        "lines": [
            {
                "item_id": item_id(cur, 3, "LC001"),
                "qty_ordered": 10,
                "unit_cost": 5,
                "rinse_eligible": True,
                "allocations": [
                    {"organization_id": 3, "qty": 6},
                    {"organization_id": 1, "qty": 4},
                ],
            },
            {"item_id": item_id(cur, 3, "LC003"), "qty_ordered": 2, "unit_cost": 4, "rinse_eligible": False},
        ],
    }, 1, "Manager Quinn")
    conn.commit()
    check("mixed receipt adds 6 Tide at VeeWash", on_hand(cur, 3, "LC001") == Decimal("6"))
    check("mixed receipt adds 4 Tide at Washpro", on_hand(cur, 1, "LC001") == Decimal("7"))
    cur.execute("SELECT grand_total, tax, discount FROM inventory_orders WHERE id = %s", (direct["id"],))
    money = cur.fetchone()
    # 10*5 + 2*4 = 58, tax 2.50, discount 1 → 59.50
    check("invoice tax and discount are applied once", Decimal(str(money["grand_total"])) == Decimal("59.50"), str(money))
    cur.execute("SELECT COUNT(*) AS c FROM inventory_orders WHERE vendor_invoice_number = 'BJS-100'")
    check("mixed purchase is one invoice", cur.fetchone()["c"] == 1)
    cur.execute(
        """
        SELECT a.organization_id, i.sku, a.qty_change
        FROM inventory_adjustments a
        JOIN inventory_items i ON i.id = a.item_id
        WHERE a.reference_id = %s AND a.adjustment_type = 'ORDER_RECEIVE'
        ORDER BY i.sku, a.organization_id
        """,
        (direct["id"],),
    )
    moves = [(r["sku"], r["organization_id"], Decimal(str(r["qty_change"]))) for r in cur.fetchall()]
    check(
        "Tide stock movements are split by company and Ultra Clean stays at VeeWash",
        ("LC001", 1, Decimal("4")) in moves and ("LC001", 3, Decimal("6")) in moves and ("LC003", 3, Decimal("2")) in moves,
        str(moves),
    )

    try:
        save_purchase_document(cur, 3, {
            "receive_now": True,
            "allow_cross_company": False,
            "lines": [{
                "item_id": item_id(cur, 3, "LC001"),
                "qty_ordered": 2,
                "unit_cost": 1,
                "allocations": [
                    {"organization_id": 3, "qty": 1},
                    {"organization_id": 1, "qty": 1},
                ],
            }],
        }, 1, "Supervisor")
        cross_blocked = False
    except ValueError as exc:
        cross_blocked = "administrator" in str(exc).lower()
    check("cross-company receiving requires an administrator", cross_blocked)

    try:
        share_invoice_with_rinse(cur, 1, ordered["id"], "Admin")
        washpro_share = False
    except ValueError as exc:
        washpro_share = "Washpro" in str(exc)
    check("Washpro invoices cannot be shared with Rinse", washpro_share)

    share_invoice_with_rinse(cur, 3, direct["id"], "Admin", claim_amount=50)
    conn.commit()
    from backend.inventory_v3 import rinse_shared_view
    shared = rinse_shared_view(cur, 3)
    check("Rinse view includes only the shared VeeWash invoice", len(shared["invoices"]) == 1)
    washpro_view = rinse_shared_view(cur, 1)
    check("Rinse view of Washpro is empty", washpro_view["invoices"] == [])

    sub = create_rinse_submission(cur, 3, {"invoice_ids": [direct["id"]], "claims": {str(direct["id"]): 50}}, 1, "Admin")
    conn.commit()
    check("submission total is the claim", Decimal(str(sub["total_claim"])) == Decimal("50"))
    record_rinse_payment(cur, 3, {
        "method": "SETTLEMENT_CREDIT",
        "amount": 20,
        "reference": "SET-1",
        "payment_date": business_today().isoformat(),
        "allocations": [{"order_id": direct["id"], "amount": 20}],
    }, 1, "Admin")
    record_rinse_payment(cur, 3, {
        "method": "BANK_TRANSFER",
        "amount": 15,
        "reference": "ACH-2",
        "payment_date": business_today().isoformat(),
        "allocations": [{"order_id": direct["id"], "amount": 15}],
    }, 1, "Admin")
    conn.commit()
    summary = rinse_summary(cur, 3)
    check("outstanding reimbursement is claim minus payments", Decimal(str(summary["outstanding"])) == Decimal("15"), str(summary))

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS bag_sales (
          id INT AUTO_INCREMENT PRIMARY KEY,
          sale_date DATE NULL,
          customer_name VARCHAR(150) NULL,
          sale_type VARCHAR(40) NULL,
          qty INT NOT NULL,
          amount_paid VARCHAR(40) NULL,
          entered_by VARCHAR(150) NULL,
          created_at DATETIME NOT NULL
        )
        """
    )
    save_bag_price(cur, 1, 10, "Admin")
    sale = create_bag_sale(cur, 1, {"qty": 2, "customer_name": "Walk up", "amount_paid": "20", "entered_by": "Front Desk"})
    conn.commit()
    price = get_bag_price(cur, 1)
    check("retail bag price and sale still save", Decimal(str(price["bag_default_price"])) == Decimal("10") and sale.get("status") == "sale_saved")

    cur.execute("SHOW TABLES")
    tables = sorted(r[list(r)[0]] if not isinstance(r, dict) else list(r.values())[0] for r in cur.fetchall())
    print("tables", ", ".join(tables))
    cur.close()
    conn.close()
    concurrent_checks()
    if not FAILURES:
        _write_schema_sql()
    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nALL CHECKS PASSED")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
