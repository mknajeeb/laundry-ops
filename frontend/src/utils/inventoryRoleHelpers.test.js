import { describe, expect, it } from "vitest";
import { canAccessInventoryTab, canManageInventorySettings, canShareInvoicesWithRinse } from "./inventoryRoleHelpers";

const NEW_INVOICE_GRANTS = new Set([
  "inventory.invoices.view",
  "inventory.invoices.manage",
  "inventory.rinse.manage",
  "inventory.items.delete",
]);

function has(granted) {
  return (key) => granted.has(key);
}

const ADMIN_TABS = ["dashboard", "check", "orders", "invoices", "settings"];

describe("inventory tabs survive a partial invoice grant", () => {
  it("keeps every administrator tab when only the new invoice permissions exist", () => {
    for (const tab of ADMIN_TABS) {
      expect(canAccessInventoryTab("admin", tab, has(NEW_INVOICE_GRANTS))).toBe(true);
    }
    expect(canManageInventorySettings("admin", has(NEW_INVOICE_GRANTS))).toBe(true);
  });

  it("does not give an employee administrator tabs from those same grants", () => {
    expect(canAccessInventoryTab("floor", "dashboard", has(NEW_INVOICE_GRANTS))).toBe(true);
    expect(canAccessInventoryTab("floor", "check", has(NEW_INVOICE_GRANTS))).toBe(true);
    expect(canAccessInventoryTab("floor", "invoices", has(NEW_INVOICE_GRANTS))).toBe(true);
    expect(canAccessInventoryTab("floor", "settings", has(NEW_INVOICE_GRANTS))).toBe(false);
    expect(canAccessInventoryTab("floor", "orders", has(NEW_INVOICE_GRANTS))).toBe(false);
    expect(canManageInventorySettings("floor", has(NEW_INVOICE_GRANTS))).toBe(false);
  });

  it("keeps a supervisor out of settings", () => {
    const grants = has(new Set(["inventory.invoices.view", "inventory.invoices.manage"]));
    expect(canAccessInventoryTab("supervisor", "orders", grants)).toBe(true);
    expect(canAccessInventoryTab("supervisor", "invoices", grants)).toBe(true);
    expect(canAccessInventoryTab("supervisor", "settings", grants)).toBe(false);
  });

  it("keeps a legacy allow-list denial in force", () => {
    const grants = has(new Set(["inventory.dashboard.view"]));
    expect(canAccessInventoryTab("admin", "dashboard", grants)).toBe(true);
    expect(canAccessInventoryTab("admin", "check", grants)).toBe(false);
    expect(canAccessInventoryTab("admin", "settings", grants)).toBe(false);
    expect(canManageInventorySettings("admin", grants)).toBe(false);
  });

  it("limits a Rinse account to shared invoices", () => {
    const grants = has(new Set(["inventory.rinse.view"]));
    expect(canAccessInventoryTab("rinse", "rinse", grants)).toBe(true);
    expect(canAccessInventoryTab("rinse", "dashboard", grants)).toBe(false);
    expect(canAccessInventoryTab("rinse", "invoices", grants)).toBe(false);
    expect(canAccessInventoryTab("rinse", "settings", has(new Set()))).toBe(false);
  });

  it("keeps Share off unless the Rinse grant exists, and always off for Washpro", () => {
    const granted = has(new Set(["inventory.rinse.manage"]));
    const none = has(new Set());
    expect(canShareInvoicesWithRinse(none, "veewash")).toBe(false);
    expect(canShareInvoicesWithRinse(granted, "veewash")).toBe(true);
    expect(canShareInvoicesWithRinse(granted, "washpro")).toBe(false);
    expect(canShareInvoicesWithRinse(none, "washpro")).toBe(false);
  });

  it("still opens the historical tabs when a role has no inventory permissions", () => {
    const none = has(new Set());
    for (const tab of ADMIN_TABS) {
      expect(canAccessInventoryTab("admin", tab, none)).toBe(true);
    }
    expect(canAccessInventoryTab("floor", "settings", none)).toBe(false);
    expect(canAccessInventoryTab("floor", "dashboard", none)).toBe(true);
  });
});
