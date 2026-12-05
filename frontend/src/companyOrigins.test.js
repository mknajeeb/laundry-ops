import { afterEach, describe, expect, it, vi } from "vitest";
import {
  VEEWASH_WEB_ORIGIN,
  WASHPRO_WEB_ORIGIN,
  companyAbsoluteUrl,
  legacyWashproPinRedirectTarget,
} from "./companyOrigins";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("company web origins", () => {
  it("keeps Washpro on the current site until cutover", () => {
    vi.stubEnv("VITE_WASHPRO_ORIGIN_CUTOVER", "");
    expect(companyAbsoluteUrl("washpro", "/pin/washpro", VEEWASH_WEB_ORIGIN)).toBe(
      `${VEEWASH_WEB_ORIGIN}/pin/washpro`,
    );
    expect(companyAbsoluteUrl("veewash", "/pin/veewash", VEEWASH_WEB_ORIGIN)).toBe(
      `${VEEWASH_WEB_ORIGIN}/pin/veewash`,
    );
  });

  it("moves only the Washpro PIN link after cutover", () => {
    vi.stubEnv("VITE_WASHPRO_ORIGIN_CUTOVER", "true");
    expect(companyAbsoluteUrl("washpro", "/pin/washpro", VEEWASH_WEB_ORIGIN)).toBe(
      `${WASHPRO_WEB_ORIGIN}/pin/washpro`,
    );
    expect(companyAbsoluteUrl("veewash", "/pin/veewash", VEEWASH_WEB_ORIGIN)).toBe(
      `${VEEWASH_WEB_ORIGIN}/pin/veewash`,
    );
  });

  it("does not redirect VeeWash or the new Washpro origin", () => {
    vi.stubEnv("VITE_WASHPRO_ORIGIN_CUTOVER", "true");
    const oldPin = {
      origin: VEEWASH_WEB_ORIGIN,
      pathname: "/pin/washpro",
      search: "?next=%2Fpin-issues",
    };
    expect(legacyWashproPinRedirectTarget(oldPin)).toBe(
      `${WASHPRO_WEB_ORIGIN}/pin/washpro?next=%2Fpin-issues`,
    );
    expect(
      legacyWashproPinRedirectTarget({
        origin: VEEWASH_WEB_ORIGIN,
        pathname: "/pin/veewash",
        search: "",
      }),
    ).toBe("");
    expect(
      legacyWashproPinRedirectTarget({
        origin: WASHPRO_WEB_ORIGIN,
        pathname: "/pin/washpro",
        search: "",
      }),
    ).toBe("");
    vi.stubEnv("VITE_WASHPRO_ORIGIN_CUTOVER", "");
    expect(legacyWashproPinRedirectTarget(oldPin)).toBe("");
  });
});
