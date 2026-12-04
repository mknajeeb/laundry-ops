import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildPinLauncherTiles } from "./buildPinLauncherTiles";
import { initialRushTab, orderVisibleForLanes, visibleRushTabs } from "./checkoutLanes";

const rushOf = (row) => (row.rush ? "RUSH" : "NON-RUSH");
const standardOrder = { id: 1, rush: false };
const rushOrder = { id: 2, rush: true };

describe("checkout lane visibility", () => {
  it.each([
    [false, false, [], false, false],
    [true, false, ["NON-RUSH"], true, false],
    [false, true, ["RUSH"], false, true],
    [true, true, ["ALL", "RUSH", "NON-RUSH"], true, true],
  ])(
    "grant standard=%s rush=%s shows %j",
    (allowStandard, allowRush, tabs, standardVisible, rushVisible) => {
      const access = {
        ready: true,
        allow_standard: allowStandard,
        allow_rush: allowRush,
      };
      expect(visibleRushTabs(access)).toEqual(tabs);
      expect(orderVisibleForLanes(standardOrder, access, rushOf)).toBe(standardVisible);
      expect(orderVisibleForLanes(rushOrder, access, rushOf)).toBe(rushVisible);
      expect(initialRushTab(access, "ALL")).toBe(tabs[0] || "ALL");
    },
  );

  it("hides every order until a PIN session knows its lanes", () => {
    const access = { ready: false, allow_standard: false, allow_rush: false };
    expect(visibleRushTabs(access)).toEqual([]);
    expect(orderVisibleForLanes(standardOrder, access, rushOf)).toBe(false);
    expect(orderVisibleForLanes(rushOrder, access, rushOf)).toBe(false);
  });
});

describe("PIN launcher checkout tiles", () => {
  it.each([
    [false, false, ["clock"]],
    [true, false, ["checkout", "clock"]],
    [false, true, ["rush_checkout", "clock"]],
    [true, true, ["checkout", "rush_checkout", "clock"]],
  ])("standard=%s rush=%s renders %j", (checkout, rush, ids) => {
    const tiles = buildPinLauncherTiles({
      features: {
        checkout: { allowed: checkout, label: "Checkout" },
        rush_checkout: { allowed: rush, label: "Rush Checkout" },
        inventory: { allowed: false },
      },
      featureOrder: ["inventory", "checkout", "rush_checkout"],
      attendance: { clocked_in: false },
    });
    expect(tiles.map((tile) => tile.id)).toEqual(ids);
  });
});

describe("checkout screen identity", () => {
  it("does not send a hardcoded FrontDesk employee", () => {
    const src = readFileSync(new URL("../pages/CheckoutPage.jsx", import.meta.url), "utf8");
    expect(src).not.toContain("FrontDesk");
    expect(src).toContain("checkoutOrder(activeRow.id)");
  });
});
