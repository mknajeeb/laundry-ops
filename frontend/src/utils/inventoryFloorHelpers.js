/** Floor inventory workflow helpers — presentation + filtering only. */

import { isPinHubAppSessionActive, loadPinHubAppSession } from "./pinHubSession";

export const FLOOR_STOCK_MODES = ["count", "low", "out", "recount"];

export const FLOOR_QUICK_NOTES = [
  { label: "Opened", value: "Opened new box" },
  { label: "Damaged", value: "Damaged" },
  { label: "Missing", value: "Missing" },
  { label: "Received", value: "Received today" },
];

/**
 * Floor Count shell from PIN Stock / shared-device entry — not viewport width.
 * Manager direct /inventory (no pin-hub app session) keeps tabs + Dashboard.
 */
export function isFloorInventoryWorkflow({ pinHubApp } = {}) {
  const hub = pinHubApp !== undefined ? pinHubApp : loadPinHubAppSession();
  return Boolean(hub) || isPinHubAppSessionActive();
}

export function itemIsStatusTracked(item) {
  return String(item?.tracking_mode || "QUANTITY").toUpperCase() === "STATUS";
}

export function itemCurrentQty(item) {
  return Number(item?.current_on_hand ?? item?.on_hand_qty ?? 0);
}

export function itemIsLow(item) {
  if (!item || item.is_active === false) return false;
  if (itemIsStatusTracked(item)) {
    const s = String(item.status_level || "OK").toUpperCase();
    return s === "LOW";
  }
  const current = itemCurrentQty(item);
  const reorder = Number(item.reorder_level ?? item.reorder_threshold ?? 0);
  return current > 0 && current <= reorder;
}

export function itemIsOut(item) {
  if (!item || item.is_active === false) return false;
  if (item.stock_status === "NOT_COUNTED" || item.balance_confirmed === false || item.balance_confirmed === 0) return false;
  if (itemIsStatusTracked(item)) {
    return String(item.status_level || "").toUpperCase() === "OUT";
  }
  if (item.stock_status === "OUT") return true;
  if (item.balance_confirmed == null && item.stock_status == null && itemCurrentQty(item) <= 0 && !item.last_count_date) {
    return itemCurrentQty(item) <= 0 && item.balance_confirmed !== 0;
  }
  return itemCurrentQty(item) <= 0 && item.stock_status !== "NOT_COUNTED";
}

export function itemNeedsRecountUnresolved(item, draftRecounts = {}) {
  if (!item) return false;
  if (draftRecounts[item.id]) return true;
  return Boolean(item.needs_recount);
}

/** Items due for today's stock check (existing due-today / weekly rules). */
export function stockCheckDueItems(items, checkType = "FULL") {
  const quick = String(checkType || "FULL").toUpperCase() === "QUICK";
  return (items || []).filter((i) => {
    if (i.is_active === false) return false;
    if (quick) return Boolean(i.include_quick_check);
    if (typeof i.due_for_check_today === "boolean") return i.due_for_check_today;
    return i.track_weekly_check !== false;
  });
}

export function filterFloorStockItems(items, mode, { search = "", draftRecounts = {}, checkType = "FULL" } = {}) {
  let list = mode === "count" ? stockCheckDueItems(items, checkType) : (items || []).filter((i) => i.is_active !== false);

  if (mode === "low") list = list.filter(itemIsLow);
  else if (mode === "out") list = list.filter(itemIsOut);
  else if (mode === "recount") list = list.filter((i) => itemNeedsRecountUnresolved(i, draftRecounts));

  const q = String(search || "").trim().toLowerCase();
  if (!q) return list;
  return list.filter(
    (i) =>
      (i.name || i.item_name || "").toLowerCase().includes(q) ||
      (i.category_name || "").toLowerCase().includes(q) ||
      (i.sku || "").toLowerCase().includes(q) ||
      (i.barcode || "").toLowerCase().includes(q),
  );
}

export function itemIsDone(item, counts, statuses, recounts) {
  if (recounts[item.id]) return true;
  if (itemIsStatusTracked(item)) return Boolean(statuses[item.id]);
  return counts[item.id] !== "" && counts[item.id] != null;
}

export function stockCheckProgress(items, counts, statuses, recounts, checkType = "FULL") {
  const list = stockCheckDueItems(items, checkType);
  const total = list.length;
  const done = list.filter((i) => itemIsDone(i, counts, statuses, recounts)).length;
  return { done, total };
}

export function emptyFloorFilterMessage(mode, locale) {
  const es = locale === "es";
  if (mode === "low") return es ? "No hay artículos bajos" : "No low items";
  if (mode === "out") return es ? "No hay artículos agotados" : "No out-of-stock items";
  if (mode === "recount") return es ? "No hay reconteos pendientes" : "No recounts needed";
  return es ? "No hay artículos" : "No stock items";
}

export function compactQtyDiff(entered, current) {
  if (entered === "" || entered == null) return null;
  const n = Number(entered);
  if (!Number.isFinite(n)) return null;
  const c = Number(current) || 0;
  const d = n - c;
  if (d === 0) return null;
  return d;
}
