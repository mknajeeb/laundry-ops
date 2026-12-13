import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VEEWASH_WEB_ORIGIN, WASHPRO_WEB_ORIGIN, onesignalAppIdForOrigin } from "../companyOrigins";
import { TRANSLATIONS } from "../i18n/translations";
import { personalDeviceBlocksForeignPin, pinPushOriginAllowsCompany, registrationFromServer } from "../onesignalUser";
import { loadPinHubSession, pinHubSessionFromApi, savePinHubSession } from "../utils/pinHubSession";
import { PinNotificationSettings, PinNotificationStatus } from "./PinNotificationSettings.jsx";
import {
  dismissPinNotificationSetup,
  pinNotificationPassiveSource,
  pinNotificationSetupDismissed,
  pinNotificationSetupOffered,
} from "./pinNotificationSettings.js";

// Expose the settings content to server rendering without a browser portal.
vi.mock("@mui/material", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual.default,
    ...actual,
    Dialog: ({ children }) => <section>{children}</section>,
  };
});

const noop = () => {};
const t = (key, vars = {}) => (TRANSLATIONS.en[key] ?? key).replace("{time}", vars.time ?? "");
const stores = () => {
  const values = new Map();
  return { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value) };
};

afterEach(() => vi.unstubAllGlobals());

describe.each([
  ["washpro", 1, WASHPRO_WEB_ORIGIN, VEEWASH_WEB_ORIGIN],
  ["veewash", 3, VEEWASH_WEB_ORIGIN, WASHPRO_WEB_ORIGIN],
])("%s PIN notification settings", (slug, org, origin, wrongOrigin) => {
  it("uses its own permitted origin and the server entitlement", () => {
    vi.stubGlobal("sessionStorage", stores());
    const body = { token: "fixture-token", organization_slug: slug, organization_id: org };
    expect(pinHubSessionFromApi(body, { pin: "1234", slug }).notifications_enabled).toBe(false);
    for (const enabled of [false, true]) {
      savePinHubSession(pinHubSessionFromApi({ ...body, notifications_enabled: enabled }, { pin: "1234", slug }));
      expect(loadPinHubSession().notifications_enabled).toBe(enabled);
      expect(pinNotificationSetupOffered({ enabled })).toBe(enabled);
    }
    expect(pinPushOriginAllowsCompany(origin, slug)).toBe(true);
    expect(pinPushOriginAllowsCompany(wrongOrigin, slug)).toBe(false);
    expect(Boolean(onesignalAppIdForOrigin(slug === "washpro" ? "" : "test-app", origin))).toBe(true);
  });

  it("keeps the launcher compact and puts the full controls in settings", () => {
    const summaryKey = "mobileOps.pushLinkedEmployee";
    const time = "2026-12-12 15:10:00 ET";
    const row = renderToStaticMarkup(<PinNotificationStatus summaryKey={summaryKey} onSettings={noop} t={t} />);
    expect(row).toContain("Notifications");
    expect(row).toContain("Connected");
    expect(row).toContain('aria-label="Notification settings"');
    expect(row).not.toContain("Personal employee phone");
    expect(row).not.toContain("test notification");
    expect(row).not.toContain("Last verified");

    const panel = renderToStaticMarkup(
      <PinNotificationSettings
        deviceClass="personal_employee"
        phonePush={{ serverDeviceClass: "personal_employee", lastVerifiedAt: time }}
        summaryKey={summaryKey}
        t={t}
      />,
    );
    for (const label of ["Personal employee phone", "Personal management phone", "Shared operational phone"]) {
      expect(panel).toContain(label);
    }
    expect(panel).toContain("Send a test notification");
    expect(panel).toContain(`Last verified: ${time}`);
    expect(panel).not.toContain("Set up notifications");
  });

  it("offers setup once, never auto-enrols an unclassified phone, and holds a foreign personal PIN", () => {
    vi.stubGlobal("localStorage", stores());
    const input = { enabled: true };
    expect(pinNotificationSetupDismissed()).toBe(false);
    expect(pinNotificationPassiveSource(input)).toBe("status");
    expect(pinNotificationSetupOffered({ enabled: true })).toBe(true);
    dismissPinNotificationSetup();
    expect(pinNotificationSetupOffered({ enabled: true, dismissed: pinNotificationSetupDismissed() })).toBe(false);
    for (const deviceClass of ["personal_employee", "personal_management", "shared_operational"]) {
      expect(pinNotificationSetupOffered({ enabled: true, deviceClass })).toBe(false);
    }
    expect(pinNotificationPassiveSource({ ...input, deviceClass: "personal_employee" })).toBe("status");
    expect(pinNotificationPassiveSource({ ...input, deviceClass: "shared_operational" })).toBe("shared_pin");
    expect(pinNotificationPassiveSource({ ...input, enabled: false, deviceClass: "shared_operational" })).toBe(null);
    expect(personalDeviceBlocksForeignPin("", 8, 7)).toBe(true);
    expect(personalDeviceBlocksForeignPin("personal_management", 8, 7)).toBe(true);
    expect(personalDeviceBlocksForeignPin("shared_operational", 8, 7)).toBe(false);
    expect(pinNotificationSetupOffered({ enabled: true, ownershipHeld: true })).toBe(false);
    const held = registrationFromServer({
      status: "held",
      linked: false,
      notifications_enabled: true,
      last_verified_at: "private",
    });
    expect(held.notificationsOn).toBe(false);
    expect(held.lastVerifiedAt).toBe("");
  });
});
