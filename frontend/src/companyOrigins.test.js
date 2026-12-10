import { afterEach, describe, expect, it, vi } from "vitest";
import {
  VEEWASH_ONESIGNAL_APP_ID,
  VEEWASH_WEB_ORIGIN,
  WASHPRO_ONESIGNAL_APP_ID,
  WASHPRO_WEB_ORIGIN,
  companyAbsoluteUrl,
  dedicatedEmployeeSlug,
  dedicatedHostEntry,
  legacyWashproPinRedirectTarget,
  onesignalAppIdForOrigin,
  veewashEmployeeEntry,
  washproHostEntry,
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

  it("opens the Washpro host on its own PIN app and does not borrow the VeeWash OneSignal app", () => {
    const host = { origin: WASHPRO_WEB_ORIGIN, pathname: "/", search: "" };
    expect(washproHostEntry(host)).toBe("/pin/washpro");
    expect(washproHostEntry({ origin: WASHPRO_WEB_ORIGIN, pathname: "/pin/veewash", search: "" })).toBe(
      "/pin/washpro",
    );
    expect(washproHostEntry({ origin: WASHPRO_WEB_ORIGIN, pathname: "/login/washpro", search: "" })).toBe("");
    expect(washproHostEntry({ origin: VEEWASH_WEB_ORIGIN, pathname: "/pin/washpro", search: "" })).toBe("");
    vi.stubEnv("VITE_ONESIGNAL_APP_ID_WASHPRO", "");
    expect(onesignalAppIdForOrigin(VEEWASH_ONESIGNAL_APP_ID, WASHPRO_WEB_ORIGIN)).toBe("");
    vi.stubEnv("VITE_ONESIGNAL_APP_ID_WASHPRO", WASHPRO_ONESIGNAL_APP_ID);
    expect(onesignalAppIdForOrigin(VEEWASH_ONESIGNAL_APP_ID, WASHPRO_WEB_ORIGIN)).toBe(WASHPRO_ONESIGNAL_APP_ID);
    expect(onesignalAppIdForOrigin(VEEWASH_ONESIGNAL_APP_ID, VEEWASH_WEB_ORIGIN)).toBe(VEEWASH_ONESIGNAL_APP_ID);
  });

  it("binds the Washpro host to Washpro login, PIN, and attendance", () => {
    const origin = WASHPRO_WEB_ORIGIN;
    expect(washproHostEntry({ origin, pathname: "/", search: "" })).toBe("/pin/washpro");
    expect(washproHostEntry({ origin, pathname: "/pin", search: "" })).toBe("/pin/washpro");
    expect(washproHostEntry({ origin, pathname: "/login", search: "" })).toBe("/login/washpro");
    expect(washproHostEntry({ origin, pathname: "/attendance", search: "" })).toBe("/attendance/washpro");
    expect(washproHostEntry({ origin, pathname: "/pin/veewash", search: "" })).toBe("/pin/washpro");
    expect(washproHostEntry({ origin, pathname: "/login/veewash", search: "" })).toBe("/login/washpro");
    expect(washproHostEntry({ origin, pathname: "/attendance/veewash", search: "" })).toBe(
      "/attendance/washpro",
    );
    expect(washproHostEntry({ origin, pathname: "/attendance/washmate", search: "" })).toBe(
      "/attendance/washpro",
    );
    expect(washproHostEntry({ origin, pathname: "/login/platform", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/login/washpro", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/attendance/washpro", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/pin/washpro", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/management", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/employees", search: "" })).toBe("");
    expect(washproHostEntry({ origin, pathname: "/", search: "" }, { signedIn: true })).toBe("");
    expect(dedicatedEmployeeSlug(origin, "/attendance")).toBe("washpro");
  });

  it("locks bare VeeWash employee routes and leaves the legacy Washpro bookmark", () => {
    const origin = VEEWASH_WEB_ORIGIN;
    expect(veewashEmployeeEntry({ origin, pathname: "/attendance", search: "" })).toBe("/attendance/veewash");
    expect(veewashEmployeeEntry({ origin, pathname: "/pin", search: "" })).toBe("/pin/veewash");
    expect(veewashEmployeeEntry({ origin, pathname: "/pin/washpro", search: "" })).toBe("");
    expect(veewashEmployeeEntry({ origin, pathname: "/login/washpro", search: "" })).toBe("");
    expect(veewashEmployeeEntry({ origin, pathname: "/attendance/washpro", search: "" })).toBe("");
    expect(veewashEmployeeEntry({ origin, pathname: "/login", search: "" })).toBe("");
    expect(dedicatedHostEntry({ origin, pathname: "/attendance", search: "" })).toBe("/attendance/veewash");
    expect(dedicatedEmployeeSlug(origin, "/attendance")).toBe("veewash");
    expect(dedicatedEmployeeSlug(origin, "/attendance/washpro")).toBe("");
  });
});
