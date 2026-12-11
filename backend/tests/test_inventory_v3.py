"""Inventory v3 catalog rules and reorder math. No database."""

from __future__ import annotations

import json
import unittest
from decimal import Decimal

from backend.inventory_v3 import (
    COST_REQUIRED,
    VENDOR_REQUIRED,
    ZERO_COST_CONFIRM,
    ZERO_COST_REASON,
    attachment_should_publish,
    merge_shared_invoice_files,
    purchase_is_final,
    require_purchase_vendor,
    resolved_unit_cost,
    rinse_may_download_file,
    rinse_sharing_decision,
)
from backend.inventory_catalog import (
    CATALOG,
    catalog_presence,
    expand_company_allocations,
    match_existing_item,
    plan_catalog,
    purchase_units_for_gap,
    resolve_company_slug,
    suggest_reorder,
)


class CatalogRulesTests(unittest.TestCase):
    def test_catalog_has_54_skus(self):
        self.assertEqual(len(CATALOG), 54)
        self.assertEqual(len({row["sku"] for row in CATALOG}), 54)

    def test_company_activation_does_not_cross_assign(self):
        bleach = next(row for row in CATALOG if row["sku"] == "LC006")
        sheets = next(row for row in CATALOG if row["sku"] == "LC005")
        tide = next(row for row in CATALOG if row["sku"] == "LC001")
        dropoff = next(row for row in CATALOG if row["sku"] == "LC007")
        self.assertEqual(catalog_presence(bleach, "veewash"), "active")
        self.assertEqual(catalog_presence(bleach, "washpro"), "skip")
        self.assertEqual(catalog_presence(sheets, "washpro"), "active")
        self.assertEqual(catalog_presence(sheets, "veewash"), "skip")
        self.assertEqual(catalog_presence(tide, "washpro"), "active")
        self.assertEqual(catalog_presence(tide, "veewash"), "active")
        self.assertEqual(catalog_presence(dropoff, "veewash"), "review")
        self.assertEqual(catalog_presence(tide, None), "skip")

    def test_slug_resolution(self):
        self.assertEqual(resolve_company_slug(1, None), "washpro")
        self.assertEqual(resolve_company_slug(3, None), "veewash")
        self.assertEqual(resolve_company_slug(9, "veewash"), "veewash")
        self.assertIsNone(resolve_company_slug(9, "other"))

    def test_poly_and_paper_are_not_silently_merged(self):
        poly = match_existing_item("Poly Bags 40 inch")
        paper = match_existing_item("Printer Paper")
        self.assertEqual(poly["action"], "review")
        self.assertEqual(paper["action"], "review")
        self.assertNotIn("sku", poly)

    def test_aura_maps_to_drop_off_and_keeps_a_sku(self):
        self.assertEqual(match_existing_item("Aura Detergent")["sku"], "LC007")
        self.assertEqual(match_existing_item("Aura Hypoallergenic Softener")["sku"], "LC010")


class ReorderMathTests(unittest.TestCase):
    def test_pack_rounding_never_goes_negative(self):
        self.assertEqual(purchase_units_for_gap(Decimal("8"), Decimal("3")), Decimal("3"))
        self.assertEqual(purchase_units_for_gap(Decimal("0"), Decimal("4")), Decimal("0"))
        self.assertEqual(purchase_units_for_gap(Decimal("-2"), Decimal("4")), Decimal("0"))
        self.assertIsNone(purchase_units_for_gap(Decimal("4"), None))

    def test_quantity_suggestion_subtracts_incoming_and_uses_pack(self):
        row = suggest_reorder({
            "id": 1,
            "name": "Tide – Scented",
            "tracking_mode": "QUANTITY",
            "stock_status": "LOW",
            "balance_confirmed": 1,
            "current_on_hand": 3,
            "reorder_level": 4,
            "target_stock": 12,
            "pack_size": 1,
            "purchase_unit": "Bottle",
            "vendor_name": "BJ's",
        }, Decimal("0"))
        self.assertEqual(row["suggested_purchase_qty"], 9)
        self.assertEqual(row["status"], "LOW")

        covered = suggest_reorder({
            "id": 1,
            "name": "Tide – Scented",
            "tracking_mode": "QUANTITY",
            "stock_status": "LOW",
            "balance_confirmed": 1,
            "current_on_hand": 3,
            "reorder_level": 4,
            "target_stock": 12,
            "pack_size": 1,
            "vendor_name": "BJ's",
        }, Decimal("9"))
        self.assertIsNone(covered)

    def test_not_counted_is_not_an_order(self):
        row = suggest_reorder({
            "id": 2,
            "name": "New item",
            "tracking_mode": "QUANTITY",
            "stock_status": "NOT_COUNTED",
            "balance_confirmed": None,
            "current_on_hand": 0,
            "reorder_level": 1,
            "target_stock": 5,
            "pack_size": 1,
            "vendor_name": "BJ's",
        })
        self.assertIsNone(row)

    def test_status_item_uses_configured_qty(self):
        low = suggest_reorder({
            "id": 3,
            "name": "Soap",
            "tracking_mode": "STATUS",
            "status_level": "LOW",
            "status_low_qty": 2,
            "vendor_name": "BJ's",
        })
        self.assertEqual(low["suggested_purchase_qty"], 2)
        ok = suggest_reorder({
            "id": 3,
            "name": "Soap",
            "tracking_mode": "STATUS",
            "status_level": "OK",
            "status_low_qty": 2,
            "vendor_name": "BJ's",
        })
        self.assertIsNone(ok)

    def test_missing_target_is_flagged_not_invented(self):
        row = suggest_reorder({
            "id": 4,
            "name": "Gloves",
            "tracking_mode": "QUANTITY",
            "stock_status": "OUT",
            "balance_confirmed": 1,
            "current_on_hand": 0,
            "reorder_level": 1,
            "target_stock": 0,
            "pack_size": 1,
            "vendor_name": "Costco",
        })
        self.assertIsNone(row["suggested_purchase_qty"])
        self.assertIn("missing_target", row["config_flags"])


class CatalogPlanTests(unittest.TestCase):
    def test_repeat_plan_does_not_add_duplicate_skus(self):
        first = plan_catalog([
            {"item_name": "Aura Detergent", "on_hand_qty": 4, "sku": None},
            {"item_name": "Poly Bags 40 inch", "on_hand_qty": 2},
        ], "veewash")
        added = {row["sku"] for row in first["add"]}
        self.assertIn("LC001", added)
        self.assertIn("LC006", added)
        self.assertNotIn("LC005", added)
        self.assertTrue(any(row["action"] == "map_preserve_balance" and row["balance"] == 4 for row in first["rows"]))
        self.assertTrue(any(row["action"] == "review_keep_separate" for row in first["rows"]))
        second_existing = [{"item_name": row["proposed"], "sku": row["sku"], "on_hand_qty": 0} for row in first["add"]]
        second_existing.append({"item_name": "Drop Off Detergent", "sku": "LC007", "on_hand_qty": 4})
        second = plan_catalog(second_existing, "veewash")
        self.assertEqual(second["add"], [])

    def test_drop_off_uses_drums_and_stays_unconfirmed(self):
        entry = next(row for row in CATALOG if row["sku"] == "LC007")
        self.assertEqual(entry["purchase_unit"], "Drum")
        self.assertEqual(entry["vendors"], ["Drop Off"])
        plan = plan_catalog([], "veewash")
        drop = next(row for row in plan["add"] if row["sku"] == "LC007")
        self.assertEqual(drop["action"], "add_for_review")
        self.assertIn("Company", drop["confirmation"])

    def test_mixed_company_split_keeps_one_purchase_total(self):
        lines, cross = expand_company_allocations([
            {
                "item_id": 10,
                "qty_ordered": 10,
                "unit_cost": 24.99,
                "allocations": [
                    {"organization_id": 3, "qty": 6},
                    {"organization_id": 1, "qty": 4},
                ],
            }
        ], 3)
        self.assertTrue(cross)
        self.assertEqual(sum(line["qty_ordered"] for line in lines), 10)
        self.assertEqual(lines[0]["receiving_organization_id"], 3)
        self.assertEqual(lines[1]["receiving_organization_id"], 1)
        self.assertNotIn("default_vendor_id", lines[0])

    def test_allocation_must_match_purchased_quantity(self):
        with self.assertRaises(ValueError):
            expand_company_allocations([
                {"item_id": 1, "qty_ordered": 10, "allocations": [{"organization_id": 3, "qty": 6}]},
            ], 3)


class RinseInvoiceFileTests(unittest.TestCase):
    def test_share_publishes_invoice_names_only(self):
        private = '[{"id":"abc.pdf","name":"Tide.pdf","unit_cost":12.5}]'
        shared = merge_shared_invoice_files(private, "[]")
        self.assertEqual(shared, [{"id": "abc.pdf", "name": "Tide.pdf"}])

    def test_rinse_sharing_keeps_veewash_and_blocks_everyone_else(self):
        self.assertTrue(rinse_sharing_decision("veewash", None))
        self.assertFalse(rinse_sharing_decision("washpro", None))
        self.assertFalse(rinse_sharing_decision("washpro", "1"))
        self.assertFalse(rinse_sharing_decision("future-plant", None))
        self.assertFalse(rinse_sharing_decision(None, None))
        self.assertTrue(rinse_sharing_decision("future-plant", "1"))
        self.assertFalse(rinse_sharing_decision("veewash", "0"))

    def test_private_file_stays_closed_until_it_is_shared(self):
        private = '[{"id":"private.pdf","name":"private.pdf"}]'
        shared = '[{"id":"shared.pdf","name":"shared.pdf"}]'
        self.assertFalse(rinse_may_download_file(1, shared, "private.pdf"))
        self.assertFalse(rinse_may_download_file(0, shared, "shared.pdf"))
        self.assertFalse(rinse_may_download_file(1, shared, "../shared.pdf"))
        self.assertTrue(rinse_may_download_file(1, shared, "shared.pdf"))
        published = merge_shared_invoice_files(private, shared)
        self.assertEqual([item["id"] for item in published], ["shared.pdf", "private.pdf"])
        self.assertTrue(rinse_may_download_file(1, json.dumps(published), "private.pdf"))

    def test_internal_file_is_not_published_to_rinse(self):
        private = '[{"id":"secret.pdf","name":"secret.pdf","internal":true},{"id":"receipt.png","name":"receipt.png"}]'
        published = merge_shared_invoice_files(private, "[]")
        self.assertEqual([item["id"] for item in published], ["receipt.png"])
        self.assertFalse(rinse_may_download_file(1, json.dumps(published), "secret.pdf"))

    def test_a_shared_invoice_publishes_a_new_receipt_without_another_share(self):
        self.assertTrue(attachment_should_publish(True, False, False))
        self.assertFalse(attachment_should_publish(True, False, True))
        self.assertFalse(attachment_should_publish(False, False, False))
        self.assertTrue(attachment_should_publish(False, True, False))


class PurchaseValidationTests(unittest.TestCase):
    def test_a_draft_may_omit_vendor_and_cost(self):
        self.assertFalse(purchase_is_final({"status": "DRAFT"}))
        require_purchase_vendor({"status": "DRAFT"})
        self.assertEqual(resolved_unit_cost({}, finalized=False), Decimal("0.00"))

    def test_final_purchase_requires_a_vendor_and_a_real_cost(self):
        self.assertTrue(purchase_is_final({}))
        self.assertTrue(purchase_is_final({"receive_now": True, "status": "DRAFT"}))
        with self.assertRaises(ValueError) as missing_vendor:
            require_purchase_vendor({"status": "ORDERED"})
        self.assertEqual(str(missing_vendor.exception), VENDOR_REQUIRED)
        require_purchase_vendor({"status": "ORDERED", "vendor_name": "BJ's"})
        with self.assertRaises(ValueError) as missing_cost:
            resolved_unit_cost({}, finalized=True)
        self.assertEqual(str(missing_cost.exception), COST_REQUIRED)
        with self.assertRaises(ValueError) as unconfirmed:
            resolved_unit_cost({"unit_cost": 0}, finalized=True)
        self.assertEqual(str(unconfirmed.exception), ZERO_COST_CONFIRM)
        with self.assertRaises(ValueError) as missing_reason:
            resolved_unit_cost({"unit_cost": "0", "zero_cost_confirmed": True, "zero_cost_reason": "x"}, finalized=True)
        self.assertEqual(str(missing_reason.exception), ZERO_COST_REASON)
        free = resolved_unit_cost(
            {"unit_cost": "0.00", "zero_cost_confirmed": True, "zero_cost_reason": "Vendor sample"},
            finalized=True,
        )
        self.assertEqual(free, Decimal("0.00"))
        self.assertEqual(resolved_unit_cost({"unit_cost": "1.50"}, finalized=True), Decimal("1.50"))
        self.assertEqual(Decimal("4") * resolved_unit_cost({"unit_cost": "10"}, finalized=True), Decimal("40.00"))


if __name__ == "__main__":
    unittest.main()
