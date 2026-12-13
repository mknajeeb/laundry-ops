import { describe, expect, test, vi } from "vitest";
import {
  classifyEmploymentCategory,
  currentAssignment,
  employmentCategoryOptions,
  isVendorReceiptCategory,
  validateTryOutDates,
} from "./employmentCategory";

describe("employmentCategory", () => {
  test("classifies Try Out before Temp (TRYOUT contains TEMP)", () => {
    expect(classifyEmploymentCategory({ code: "EC_TRYOUT", name: "Try Out" })).toBe("tryout");
    expect(classifyEmploymentCategory({ code: "TRYOUT", name: "Tryout" })).toBe("tryout");
    expect(classifyEmploymentCategory({ code: "EC_TEMP", name: "Temporary / seasonal" })).toBe(
      "temp",
    );
  });

  test("does not classify Try Out as W-2 or 1099", () => {
    expect(classifyEmploymentCategory({ code: "EC_TRYOUT", name: "Try Out" })).not.toBe("w2");
    expect(classifyEmploymentCategory({ code: "EC_TRYOUT", name: "Try Out" })).not.toBe(
      "contractor_1099",
    );
  });

  test("vendor receipt categories include tryout, not W-2", () => {
    expect(isVendorReceiptCategory("tryout")).toBe(true);
    expect(isVendorReceiptCategory("temp")).toBe(true);
    expect(isVendorReceiptCategory("contractor_1099")).toBe(true);
    expect(isVendorReceiptCategory("w2")).toBe(false);
  });

  test("rejects invalid try out range", () => {
    expect(validateTryOutDates("2026-08-13", "2026-08-10")).toMatch(/earlier/);
    expect(validateTryOutDates("2026-08-10", "2026-08-13")).toBeNull();
    expect(validateTryOutDates("", "2026-08-13")).toMatch(/require/);
  });

  test("current assignment prefers covering period", () => {
    const rows = [
      {
        employment_category_id: 1,
        effective_from: "2026-08-10",
        effective_to: "2026-08-13",
        id: 1,
      },
      {
        employment_category_id: 2,
        effective_from: "2026-08-14",
        effective_to: "",
        id: 2,
      },
    ];
    expect(currentAssignment(rows, "2026-08-12").id).toBe(1);
    expect(currentAssignment(rows, "2026-08-15").id).toBe(2);
  });

  test("current assignment follows the Eastern date after UTC midnight", () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-12-13T03:30:00Z"));
      expect(currentAssignment([
        { id: 1, effective_from: "2026-12-01", effective_to: "2026-12-12" },
        { id: 2, effective_from: "2026-12-13" },
      ]).id).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("allows canonical categories and preserves only the assigned legacy value", () => {
    const catalog = [
      { id: 1, code: "EC_W2", active: 1 },
      { id: 2, code: "EC_1099", active: true },
      { id: 3, code: "WASHPRO_W2", active: 1 },
      { id: 4, code: "WPW2", active: 1 },
      { id: 5, code: "WASHPRO_1099", active: 1 },
      { id: 6, code: "XYZ", active: 0 },
      { id: 7, code: "EC_TEMP", active: "0" },
    ];
    expect(employmentCategoryOptions(catalog).map(({ id }) => id)).toEqual([1, 2]);
    expect(employmentCategoryOptions(catalog, "6").map(({ id }) => id)).toEqual([1, 2, 6]);
    expect(employmentCategoryOptions(catalog, 4).map(({ id }) => id)).toEqual([1, 2, 4]);
    expect(catalog).toHaveLength(7);
  });
});
