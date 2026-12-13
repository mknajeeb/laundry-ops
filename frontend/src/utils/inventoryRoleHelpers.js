/** Inventory role tiers + tab-level permission helpers.

The role tier is the access an existing role already has when it holds no
legacy Inventory allow-list grant. New invoice and Rinse permissions add a
capability. They do not replace the tier. A legacy allow-list grant does:
tabs it does not name stay closed. The backend inventory_access module is
authoritative for the same actions.
*/

export const INVENTORY_TAB_KEYS = ["dashboard", "check", "orders", "invoices", "settings", "reports", "rinse"];

export const INVENTORY_TAB_VIEW_PERMS = {
  dashboard: "inventory.dashboard.view",
  check: "inventory.check.view",
  orders: "inventory.orders.view",
  invoices: "inventory.invoices.view",
  reports: "inventory.reports.view",
  settings: "inventory.settings.view",
  rinse: "inventory.rinse.view",
};

export const LEGACY_INVENTORY_ALLOWLIST = [
  "inventory.dashboard.view",
  "inventory.check.view",
  "inventory.check.create",
  "inventory.orders.view",
  "inventory.orders.create",
  "inventory.orders.update",
  "inventory.reports.view",
  "inventory.settings.view",
  "inventory.settings.manage",
  "inventory.view",
  "inventory.create",
  "inventory.update",
  "inventory.delete",
];

const TIER_TABS = {
  floor: ["dashboard", "check"],
  supervisor: ["dashboard", "check", "orders", "invoices", "reports"],
  admin: ["dashboard", "check", "orders", "invoices", "reports", "settings"],
  rinse: ["rinse"],
};

export function getInventoryRoleTier(user) {
  const roles = new Set((user?.roles || []).map((r) => String(r).toUpperCase()));
  if (roles.has("ADMIN") || roles.has("SUPER_ADMIN") || roles.has("PLATFORM_ADMIN")) {
    return "admin";
  }
  if (roles.has("OPS")) {
    return "supervisor";
  }
  if (roles.has("RINSE") && !roles.has("FRONT_DESK")) {
    return "rinse";
  }
  return "floor";
}

function asPerm(hasPerm) {
  return typeof hasPerm === "function" ? hasPerm : () => false;
}

function onLegacyAllowList(hasPerm) {
  return LEGACY_INVENTORY_ALLOWLIST.some((key) => hasPerm(key));
}

function explicitTabGrant(tabKey, hasPerm) {
  const viewPerm = INVENTORY_TAB_VIEW_PERMS[tabKey];
  if (viewPerm && hasPerm(viewPerm)) return true;
  if (tabKey === "settings" && hasPerm("inventory.settings.manage")) return true;
  if (tabKey === "invoices" && (hasPerm("inventory.orders.view") || hasPerm("inventory.invoices.manage"))) return true;
  if (tabKey === "orders" && (hasPerm("inventory.orders.create") || hasPerm("inventory.orders.update"))) return true;
  if (tabKey === "check" && hasPerm("inventory.check.create")) return true;
  if (tabKey === "rinse" && hasPerm("inventory.rinse.manage")) return true;
  return false;
}

/** Role tier, plus any explicit grant. A partial invoice grant does not hide the tier. */
export function canAccessInventoryTab(tier, tabKey, hasPerm) {
  const perm = asPerm(hasPerm);
  if (explicitTabGrant(tabKey, perm)) return true;
  if (onLegacyAllowList(perm)) return false;
  return (TIER_TABS[tier] || TIER_TABS.floor).includes(tabKey);
}

/** Sharing is a separate grant. Washpro stays closed even when that grant exists. */
export function canShareInvoicesWithRinse(hasPerm, organizationSlug) {
  const perm = asPerm(hasPerm);
  if (String(organizationSlug || "").toLowerCase() === "washpro") return false;
  return perm("inventory.rinse.manage");
}

export function canManageInventorySettings(tier, hasPerm) {
  const perm = asPerm(hasPerm);
  if (perm("inventory.settings.manage") || perm("inventory.create") || perm("inventory.update")) return true;
  if (onLegacyAllowList(perm)) return false;
  return tier === "admin";
}

export const ORDER_STATUS_COLORS = {
  DRAFT: "default",
  ORDERED: "info",
  PARTIALLY_RECEIVED: "warning",
  RECEIVED: "success",
  CANCELLED: "error",
};

export const VARIANCE_REASON_LABELS = {
  DAMAGED: "Damaged",
  USED: "Used",
  MISSING: "Missing",
  COUNT_CORRECTION: "Count correction",
  OTHER: "Other",
};

export const ADJUSTMENT_REASON_LABELS = {
  DAMAGED: "Damaged",
  LOST: "Lost",
  EMPLOYEE_USE: "Employee use",
  CUSTOMER_USE: "Customer use",
  CORRECTION: "Correction",
  TRANSFER: "Transfer",
  OTHER: "Other",
};

export const STATUS_LEVEL_LABELS = {
  OK: "OK",
  LOW: "Low",
  OUT: "Out",
};

export const TRACKING_MODE_LABELS = {
  QUANTITY: "Count quantity",
  STATUS: "Status only (OK / Low / Out)",
};

export const STOCK_CHECK_QUICK_NOTES = [
  "Opened new box",
  "Damaged",
  "Missing",
  "Received today",
];
