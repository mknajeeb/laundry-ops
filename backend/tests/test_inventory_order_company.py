"""Ordinary purchase orders stay inside the signed-in company.

Administrator splits remain on the purchase document path. These tests do not
touch production orders, receipts, or balances.
"""

from __future__ import annotations

import inspect
import unittest
from decimal import Decimal
from unittest.mock import patch

from backend.inventory_module import manual_adjustment, receive_order, save_order
from backend.inventory_v3 import save_purchase_document
from backend.inventory_v3_routes import register_inventory_v3_routes


class _Cursor:
    def __init__(self):
        self.writes = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        if text[:6].upper() in {"INSERT", "UPDATE", "DELETE"}:
            self.writes.append(text)

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def _owns(org_id, item_id):
    return (org_id == 1 and item_id == 10) or (org_id == 3 and item_id == 30)


class OrdinaryOrderCompanyTests(unittest.TestCase):
    def _attempt(self, org_id, item_ids):
        self.cursor = _Cursor()
        with patch("backend.inventory_module.ensure_inventory_tables"), patch(
            "backend.inventory_module.get_item",
            side_effect=lambda _cursor, company, item_id: {"id": item_id} if _owns(company, item_id) else None,
        ):
            save_order(self.cursor, org_id, {
                "vendor_name": "Amazon",
                "status": "ORDERED",
                "lines": [
                    {"item_id": item_id, "qty_ordered": 1, "unit_cost": 2}
                    for item_id in item_ids
                ],
            }, 1, "Tester")

    def test_a_foreign_item_is_rejected_before_any_order_write(self):
        for buyer, foreign_item in ((1, 30), (3, 10)):
            with self.subTest(buyer=buyer):
                with self.assertRaisesRegex(ValueError, "Item is not in this company"):
                    self._attempt(buyer, [foreign_item])
                self.assertEqual(self.cursor.writes, [])

    def test_a_mixed_order_does_not_keep_the_valid_line(self):
        with self.assertRaisesRegex(ValueError, "Item is not in this company"):
            self._attempt(1, [10, 30])
        self.assertEqual(self.cursor.writes, [])

    def test_purchase_route_discards_a_client_split_flag(self):
        source = inspect.getsource(register_inventory_v3_routes)
        assignment = source.split('data["allow_cross_company"]', 1)[1][:80]
        self.assertIn("_is_admin(_roles(me))", assignment)
        self.assertNotIn("data.get", assignment)


class IsolatedCompanyFlowTests(unittest.TestCase):
    """Runs against the local inventory lab and rolls the transaction back."""

    def setUp(self):
        try:
            import mysql.connector
            self.conn = mysql.connector.connect(
                host="127.0.0.1", port=3307, user="root", database="inventory_v2_test",
                connection_timeout=3, autocommit=False,
            )
        except Exception as exc:
            self.skipTest(f"isolated inventory lab unavailable: {exc}")
        self.cur = self.conn.cursor(dictionary=True)
        self.cur.execute("SELECT id FROM inventory_items WHERE organization_id=1 AND sku='LC001' LIMIT 1")
        self.washpro = self.cur.fetchone()
        self.cur.execute("SELECT id FROM inventory_items WHERE organization_id=3 AND sku='LC001' LIMIT 1")
        self.veewash = self.cur.fetchone()
        if not self.washpro or not self.veewash:
            self.skipTest("lab is missing Tide in one of the companies")

    def tearDown(self):
        if getattr(self, "conn", None) is not None:
            self.conn.rollback()
            self.cur.close()
            self.conn.close()

    def _on_hand(self, item_id):
        self.cur.execute("SELECT on_hand_qty FROM inventory_items WHERE id=%s", (item_id,))
        return Decimal(str(self.cur.fetchone()["on_hand_qty"]))

    def _order_count(self):
        self.cur.execute("SELECT COUNT(*) AS c FROM inventory_orders")
        return int(self.cur.fetchone()["c"])

    def test_each_company_can_order_its_own_product_and_receive_only_its_stock(self):
        for org_id, item in ((1, self.washpro), (3, self.veewash)):
            with self.subTest(org_id=org_id):
                before = self._on_hand(item["id"])
                other = self.veewash if org_id == 1 else self.washpro
                other_before = self._on_hand(other["id"])
                saved = save_order(self.cur, org_id, {
                    "vendor_name": "BJ's",
                    "status": "ORDERED",
                    "lines": [{"item_id": item["id"], "qty_ordered": 2, "unit_cost": 3}],
                }, 1, "Isolation test")
                received = receive_order(self.cur, org_id, saved["id"], {}, 1, "Isolation test")
                self.assertEqual(received["status"], "RECEIVED")
                self.assertEqual(self._on_hand(item["id"]), before + Decimal("2"))
                self.assertEqual(self._on_hand(other["id"]), other_before)

    def test_foreign_and_mixed_lines_create_no_order(self):
        before = self._order_count()
        cases = [
            (1, [self.veewash["id"]]),
            (3, [self.washpro["id"]]),
            (1, [self.washpro["id"], self.veewash["id"]]),
            (3, [self.veewash["id"], self.washpro["id"]]),
        ]
        for org_id, item_ids in cases:
            with self.subTest(org_id=org_id, items=item_ids):
                with self.assertRaisesRegex(ValueError, "Item is not in this company"):
                    save_order(self.cur, org_id, {
                        "vendor_name": "BJ's",
                        "status": "ORDERED",
                        "lines": [
                            {"item_id": item_id, "qty_ordered": 1, "unit_cost": 2}
                            for item_id in item_ids
                        ],
                    }, 1, "Isolation test")
                self.assertEqual(self._order_count(), before)

    def test_adjustment_and_unauthorised_receipt_stay_in_company(self):
        washpro_before = self._on_hand(self.washpro["id"])
        veewash_before = self._on_hand(self.veewash["id"])
        with self.assertRaisesRegex(ValueError, "Item not found"):
            manual_adjustment(self.cur, 1, {
                "item_id": self.veewash["id"], "qty_change": 4, "reason_code": "CORRECTION",
            }, 1, "Isolation test")
        with self.assertRaisesRegex(ValueError, "Item not found"):
            manual_adjustment(self.cur, 3, {
                "item_id": self.washpro["id"], "qty_change": 4, "reason_code": "CORRECTION",
            }, 1, "Isolation test")
        self.cur.execute(
            """
            INSERT INTO inventory_orders
            (organization_id, vendor_name, status, subtotal, tax, shipping_charge, additional_charge,
             discount, grand_total, ordered_by_name, created_at, updated_at)
            VALUES (1, 'BJ''s', 'ORDERED', 2, 0, 0, 0, 0, 2, 'Isolation test', NOW(), NOW())
            """
        )
        order_id = self.cur.lastrowid
        self.cur.execute(
            """
            INSERT INTO inventory_order_lines
            (order_id, item_id, qty_ordered, qty_received, unit_cost, line_total)
            VALUES (%s, %s, 1, 0, 2, 2)
            """,
            (order_id, self.veewash["id"]),
        )
        with self.assertRaisesRegex(ValueError, "No new quantities to receive"):
            receive_order(self.cur, 1, order_id, {}, 1, "Isolation test")
        self.assertEqual(self._on_hand(self.washpro["id"]), washpro_before)
        self.assertEqual(self._on_hand(self.veewash["id"]), veewash_before)

    def test_split_flag_cannot_be_bypassed_and_an_admin_split_still_posts_both_balances(self):
        with self.assertRaisesRegex(ValueError, "administrator"):
            save_purchase_document(self.cur, 1, {
                "vendor_name": "BJ's",
                "status": "ORDERED",
                "allow_cross_company": False,
                "lines": [{
                    "item_id": self.washpro["id"],
                    "qty_ordered": 2,
                    "unit_cost": 4,
                    "receiving_organization_id": 3,
                }],
            }, 1, "Isolation test")
        with self.assertRaisesRegex(ValueError, "Item is not in this company"):
            save_purchase_document(self.cur, 1, {
                "vendor_name": "BJ's",
                "status": "ORDERED",
                "allow_cross_company": True,
                "lines": [{"item_id": self.veewash["id"], "qty_ordered": 1, "unit_cost": 4}],
            }, 1, "Isolation test")
        washpro_before = self._on_hand(self.washpro["id"])
        veewash_before = self._on_hand(self.veewash["id"])
        saved = save_purchase_document(self.cur, 1, {
            "vendor_name": "BJ's",
            "receive_now": True,
            "allow_cross_company": True,
            "lines": [{
                "item_id": self.washpro["id"],
                "qty_ordered": 2,
                "unit_cost": 4,
                "allocations": [
                    {"organization_id": 1, "qty": 1},
                    {"organization_id": 3, "qty": 1},
                ],
            }],
        }, 1, "Isolation test")
        self.assertEqual(saved["status"], "RECEIVED")
        self.assertEqual(self._on_hand(self.washpro["id"]), washpro_before + Decimal("1"))
        self.assertEqual(self._on_hand(self.veewash["id"]), veewash_before + Decimal("1"))


if __name__ == "__main__":
    unittest.main()
