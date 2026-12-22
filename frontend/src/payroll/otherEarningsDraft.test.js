import { describe, expect, it } from "vitest";
import {
  DISCRETIONARY_CONFIRMATION_ERROR,
  otherEarningsDraftFromLine,
  otherEarningsSaveError,
} from "./otherEarningsDraft";

describe("draft Other Earnings fields", () => {
  it("reads the stored amount, description, and confirmation", () => {
    const draft = otherEarningsDraftFromLine({
      bonus_tip_amount: 35,
      payout_details_json: JSON.stringify({
        other_earnings_description: "Year-end bonus",
        other_earnings_discretionary_confirmed: true,
      }),
    });
    expect(draft).toEqual({
      other_earnings_amount: 35,
      other_earnings_description: "Year-end bonus",
      other_earnings_discretionary_confirmed: true,
    });
  });

  it("requires discretionary confirmation before a positive amount can save", () => {
    expect(otherEarningsSaveError(35, false)).toBe(DISCRETIONARY_CONFIRMATION_ERROR);
    expect(otherEarningsSaveError(35, true)).toBe("");
    expect(otherEarningsSaveError(0, false)).toBe("");
    expect(otherEarningsSaveError(-1, true)).toBe("Other Earnings cannot be negative.");
  });
});
