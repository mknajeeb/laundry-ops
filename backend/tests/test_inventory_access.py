"""Inventory access stays with the role tier when only new invoice permissions exist."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.inventory_access import (
    ADDITIVE_INVENTORY_PERMISSIONS,
    inventory_action_allowed,
    inventory_request_action,
    inventory_role_tier,
)
from backend.inventory_v3 import apply_inventory_v3_schema, register_inventory_v3_permission_definitions
from backend.tenant_entitlements import entitlement_enabled, module_key_for_path

NEW_INVOICE_GRANTS = {
    "inventory.invoices.view",
    "inventory.invoices.manage",
    "inventory.rinse.manage",
    "inventory.items.delete",
}

ADMIN_TABS = (
    "dashboard.view",
    "check.view",
    "check.submit",
    "orders.view",
    "orders.manage",
    "invoices.view",
    "invoices.manage",
    "reports.view",
    "settings.view",
    "settings.manage",
)


class InventoryPermissionMatrixTests(unittest.TestCase):
    def test_new_invoice_grants_do_not_remove_admin_access(self):
        for action in ADMIN_TABS:
            self.assertTrue(
                inventory_action_allowed(["ADMIN"], NEW_INVOICE_GRANTS, action),
                action,
            )

    def test_same_grants_do_not_promote_a_floor_employee(self):
        invoice_only = {"inventory.invoices.view", "inventory.invoices.manage"}
        self.assertTrue(inventory_action_allowed(["FRONT_DESK"], invoice_only, "check.submit"))
        self.assertTrue(inventory_action_allowed(["FRONT_DESK"], invoice_only, "invoices.view"))
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], invoice_only, "settings.manage"))
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], invoice_only, "orders.manage"))
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], invoice_only, "rinse.manage"))
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], set(), "invoices.view"))
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], {"inventory.items.delete"}, "settings.manage"))

    def test_supervisor_keeps_operations_and_not_settings(self):
        grants = {"inventory.invoices.view", "inventory.invoices.manage"}
        self.assertTrue(inventory_action_allowed(["OPS"], grants, "orders.manage"))
        self.assertTrue(inventory_action_allowed(["OPS"], grants, "reports.view"))
        self.assertFalse(inventory_action_allowed(["OPS"], grants, "settings.manage"))
        self.assertFalse(inventory_action_allowed(["OPS"], grants, "rinse.manage"))

    def test_legacy_allowlist_still_denies_unnamed_actions(self):
        granted = {"inventory.dashboard.view"}
        self.assertTrue(inventory_action_allowed(["ADMIN"], granted, "dashboard.view"))
        self.assertFalse(inventory_action_allowed(["ADMIN"], granted, "settings.manage"))
        self.assertFalse(inventory_action_allowed(["ADMIN"], granted, "orders.manage"))
        self.assertFalse(inventory_action_allowed(["ADMIN"], granted, "check.submit"))

    def test_explicit_denial_beats_role_tier(self):
        self.assertFalse(
            inventory_action_allowed(["ADMIN"], set(), "settings.manage", denied={"settings.manage"})
        )

    def test_rinse_sees_shared_invoices_and_not_stock(self):
        self.assertEqual(inventory_role_tier(["RINSE"]), "rinse")
        self.assertTrue(inventory_action_allowed(["RINSE"], {"inventory.rinse.view"}, "rinse.view"))
        self.assertFalse(inventory_action_allowed(["RINSE"], {"inventory.rinse.view"}, "dashboard.view"))
        self.assertFalse(inventory_action_allowed(["RINSE"], {"inventory.rinse.view"}, "rinse.manage"))
        self.assertEqual(
            inventory_request_action("GET", "/inventory/orders/5/files/shared.pdf"),
            ("invoices.view", "rinse.view"),
        )
        self.assertTrue(
            inventory_action_allowed(
                ["RINSE"],
                set(),
                inventory_request_action("GET", "/inventory/rinse/shared"),
            )
        )
        self.assertFalse(
            inventory_action_allowed(
                ["RINSE"],
                set(),
                inventory_request_action("POST", "/inventory/rinse/payments"),
            )
        )

    def test_direct_urls_follow_the_action_not_the_tab(self):
        self.assertEqual(inventory_request_action("POST", "/inventory/orders"), "orders.manage")
        self.assertFalse(inventory_action_allowed(["FRONT_DESK"], set(), "orders.manage"))
        self.assertEqual(inventory_request_action("PUT", "/inventory/settings/variance-threshold"), "settings.manage")
        self.assertTrue(inventory_action_allowed(["ADMIN"], set(), "settings.manage"))

    def test_sharing_requires_the_rinse_grant(self):
        self.assertFalse(inventory_action_allowed(["ADMIN"], set(), "rinse.manage"))
        self.assertFalse(inventory_action_allowed(["ADMIN"], set(), "rinse.view"))
        self.assertTrue(
            inventory_action_allowed(["ADMIN"], {"inventory.rinse.manage"}, "rinse.manage")
        )
        self.assertEqual(
            inventory_request_action("POST", "/inventory/invoices/9/share"),
            "rinse.manage",
        )
        self.assertEqual(
            inventory_request_action("PUT", "/inventory/invoices/9/claim"),
            "rinse.manage",
        )
        self.assertFalse(
            inventory_action_allowed(
                ["ADMIN"],
                set(),
                inventory_request_action("POST", "/inventory/invoices/9/share"),
            )
        )

    def test_platform_admin_matches_company_admin(self):
        self.assertEqual(inventory_role_tier(["PLATFORM_ADMIN"]), "admin")
        self.assertTrue(inventory_action_allowed(["SUPER_ADMIN"], set(), "settings.manage"))

    def test_company_inventory_entitlement_stays_independent(self):
        self.assertEqual(module_key_for_path("/inventory/orders/4"), "inventory")
        self.assertTrue(entitlement_enabled([], "inventory"))
        self.assertFalse(entitlement_enabled([{"module_key": "checkout", "enabled": 1}], "inventory"))
        self.assertFalse(entitlement_enabled([{"module_key": "inventory", "enabled": 0}], "inventory"))
        self.assertTrue(entitlement_enabled([{"module_key": "inventory", "enabled": 1}], "inventory"))
        washpro = [{"module_key": "inventory", "enabled": 1}, {"module_key": "checkout", "enabled": 1}]
        veewash = [{"module_key": "inventory", "enabled": 0}, {"module_key": "checkout", "enabled": 1}]
        self.assertTrue(entitlement_enabled(washpro, "inventory"))
        self.assertFalse(entitlement_enabled(veewash, "inventory"))
        self.assertTrue(entitlement_enabled(veewash, "checkout"))
        self.assertEqual(module_key_for_path("/inventory"), "inventory")
        self.assertEqual(module_key_for_path("/inventory/rinse/shared"), "inventory")
        self.assertEqual(module_key_for_path("/checkout"), "checkout")

    def test_new_permission_names_are_not_an_allowlist(self):
        self.assertTrue(NEW_INVOICE_GRANTS <= ADDITIVE_INVENTORY_PERMISSIONS)


class InventoryPermissionMigrationTests(unittest.TestCase):
    def test_schema_migration_does_not_register_permissions(self):
        self.assertNotIn("ensure_v3_permissions", apply_inventory_v3_schema.__code__.co_names)
        self.assertNotIn("register_inventory_v3_permission_definitions", apply_inventory_v3_schema.__code__.co_names)

    @patch("backend.inventory_v3._column_exists", return_value=True)
    @patch("backend.inventory_v3.table_exists", return_value=True)
    def test_permission_migration_inserts_definitions_without_grants(self, _tables, _columns):
        class Cursor:
            def __init__(self):
                self.statements = []

            def execute(self, sql, params=None):
                self.statements.append(" ".join(str(sql).split()))

        cursor = Cursor()
        first = register_inventory_v3_permission_definitions(cursor)
        second = register_inventory_v3_permission_definitions(cursor)
        text = "\n".join(cursor.statements).lower()
        self.assertEqual(first["role_grants"], 0)
        self.assertEqual(second["role_grants"], 0)
        self.assertEqual(first["definitions"], second["definitions"])
        self.assertNotIn("role_permissions", text)
        self.assertIn("insert ignore into permissions", text)
        self.assertEqual(text.count("insert ignore into permissions"), 10)


if __name__ == "__main__":
    unittest.main()
