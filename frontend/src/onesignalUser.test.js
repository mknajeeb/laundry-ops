import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  awaitSubscriptionId,
  browserNotificationPermission,
  describePushReadiness,
  phoneRegistrationState,
  failedSwitchNeedsLogout,
  nextPushIdentityAction,
  pinPushAssociation,
  pushIdentityAccepted,
  compactPushStatus,
  employeePushStatusKey,
  pushRefreshNoteKey,
  registrationAttemptPlan,
  registrationSummary,
  subscriptionIsReady,
} from "./onesignalUser";

const root = dirname(fileURLToPath(import.meta.url));

function src(name) {
  return readFileSync(join(root, name), "utf8");
}

function block(text, signature) {
  const start = text.indexOf(signature);
  expect(start).toBeGreaterThan(-1);
  return text.slice(start, start + 700);
}

describe("company push identity", () => {
  it("replaces the previous company and keeps the same identity on reconnect", () => {
    expect(nextPushIdentityAction("lo-1-4", "lo-3-9")).toBe("replace");
    expect(nextPushIdentityAction("lo-3-9", "lo-3-9")).toBe("login");
    expect(nextPushIdentityAction("", "lo-3-9")).toBe("login");
    expect(nextPushIdentityAction("lo-3-9", "")).toBe("skip");
  });

  it("accepts only the employee who just signed in and clears a leftover id", () => {
    expect(pushIdentityAccepted("lo-1-9", "lo-1-9")).toBe(true);
    expect(pushIdentityAccepted("lo-1-4", "lo-1-9")).toBe(false);
    expect(pushIdentityAccepted("", "lo-1-9")).toBe(false);
    expect(failedSwitchNeedsLogout("lo-1-4", "lo-1-9")).toBe(true);
    expect(failedSwitchNeedsLogout("lo-1-9", "lo-1-9")).toBe(false);
    expect(failedSwitchNeedsLogout("", "lo-1-9")).toBe(false);
  });
});

describe("PIN push association", () => {
  it("links an authorized reviewer and replaces the previous person", () => {
    expect(
      pinPushAssociation({
        employee_id: 15,
        organization_id: 3,
        features: { issues: { allowed: true } },
      }),
    ).toEqual({ action: "link", user: { id: 15, organization_id: 3 } });
    expect(
      pinPushAssociation({
        employee_id: 41,
        organization_id: 3,
        is_system: true,
        features: { issues: { allowed: true } },
      }),
    ).toEqual({ action: "link", user: { id: 41, organization_id: 3 } });
  });

  it("links the person who signed in even without the Issues tile", () => {
    expect(
      pinPushAssociation({
        employee_id: 32,
        organization_id: 3,
        features: { issues: { allowed: false } },
      }),
    ).toEqual({ action: "link", user: { id: 32, organization_id: 3 } });
  });

  it("replaces the previous person when a different PIN is used", () => {
    const first = pinPushAssociation({
      employee_id: 32,
      organization_id: 3,
      features: { issues: { allowed: false } },
    });
    const second = pinPushAssociation({
      employee_id: 33,
      organization_id: 3,
      features: { issues: { allowed: true } },
    });
    expect(first.user).toEqual({ id: 32, organization_id: 3 });
    expect(second.user).toEqual({ id: 33, organization_id: 3 });
    expect(second.user).not.toEqual(first.user);
  });

  it("does not log out when the PIN response has no employee", () => {
    expect(pinPushAssociation({ organization_id: 3 })).toEqual({ action: "skip" });
  });
});

describe("phone registration status", () => {
  it("separates this account's link from this device's subscription", () => {
    expect(
      phoneRegistrationState({
        externalId: "lo-3-15",
        expectedExternalId: "lo-3-15",
        subscriptionId: "sub",
        optedIn: true,
      }),
    ).toEqual({ status: "ready", linked: true, notificationsOn: true });
    expect(
      phoneRegistrationState({
        externalId: "lo-3-32",
        expectedExternalId: "lo-3-15",
        subscriptionId: "sub",
        optedIn: true,
      }),
    ).toEqual({ status: "ready", linked: false, notificationsOn: true });
    expect(
      phoneRegistrationState({
        externalId: "lo-3-15",
        expectedExternalId: "lo-3-15",
        subscriptionId: "",
        optedIn: true,
      }),
    ).toEqual({ status: "ready", linked: true, notificationsOn: false });
    expect(
      phoneRegistrationState({
        externalId: "lo-3-32",
        expectedExternalId: "lo-3-32",
        subscriptionId: "sub",
        optedIn: false,
      }),
    ).toEqual({ status: "ready", linked: true, notificationsOn: false });
    expect(phoneRegistrationState({})).toEqual({
      status: "unavailable",
      linked: false,
      notificationsOn: false,
    });
  });
});

describe("PIN Lock keeps the notification association", () => {
  it("registers a Washpro phone on the same path as VeeWash", () => {
    const hub = src("pages/EmployeePinHubPage.jsx");
    const start = hub.indexOf("const refreshPhonePush");
    expect(hub.slice(start, start + 400)).not.toContain('if (slug === "washpro")');
  });

  it("hub lock clears the PIN session and does not log out of OneSignal", () => {
    const hub = block(src("pages/EmployeePinHubPage.jsx"), "const lockSession = () => {");
    expect(hub).toContain("clearPinHubSession()");
    expect(hub).toContain("clearPinHubAppSession()");
    expect(hub).toContain('setPhase("pin")');
    expect(hub).toContain('readDeviceClass() === "shared_operational"');
    expect(hub).toContain("releaseSharedDeviceNotifications()");
    expect(hub).not.toContain("clearOneSignalUser");
    expect(hub).not.toContain("OneSignal.logout");
  });

  it("module lock clears the PIN session and does not log out of OneSignal", () => {
    const page = block(src("pages/PinModulePage.jsx"), "const onLock = useCallback(async () => {");
    expect(page).toContain("clearPinHubSession()");
    expect(page).toContain("clearPinHubAppSession()");
    expect(page).toContain('readDeviceClass() === "shared_operational"');
    expect(page).toContain("releaseSharedDeviceNotifications()");
    expect(page).not.toContain("clearOneSignalUser");
    expect(page).not.toContain("OneSignal.logout");
  });

  it("waits for a subscription id that arrives after login", async () => {
    let reads = 0;
    let clock = 0;
    const result = await awaitSubscriptionId({
      read: () => ({ subscriptionId: reads++ >= 2 ? "sub-1" : "" }),
      timeoutMs: 5000,
      intervalMs: 400,
      sleep: async (ms) => {
        clock += ms;
      },
      now: () => clock,
      listen: () => () => {},
    });
    expect(result.subscriptionId).toBe("sub-1");
  });

  it("waits for opt-in when the subscription id is already present", async () => {
    let reads = 0;
    let clock = 0;
    const result = await awaitSubscriptionId({
      read: () => ({
        subscriptionId: "sub-1",
        localOptedIn: reads++ >= 2,
        sync: { opted_in: reads > 2 },
      }),
      timeoutMs: 5000,
      intervalMs: 400,
      sleep: async (ms) => {
        clock += ms;
      },
      now: () => clock,
      listen: () => () => {},
      until: (value) => subscriptionIsReady(value, { requireOptIn: true }),
    });
    expect(result.localOptedIn).toBe(true);
  });

  it("keeps a granted browser permission when OneSignal reports opted out", () => {
    expect(browserNotificationPermission({
      browserPermission: "granted",
      nativePermission: "default",
      sdkPermission: false,
    })).toBe("granted");
    expect(browserNotificationPermission({
      browserPermission: "default",
      nativePermission: "granted",
      sdkPermission: false,
    })).toBe("granted");
    expect(browserNotificationPermission({
      browserPermission: "denied",
      sdkPermission: false,
    })).toBe("denied");
    expect(browserNotificationPermission({
      sdkPermission: false,
    })).toBe("default");
    const source = src("onesignalUser.js");
    expect(source).toContain("sub.optIn()");
    expect(source).not.toContain("const optIn = OneSignal.User?.PushSubscription?.optIn");
  });

  it("keeps a matching OneSignal identity as unfinished until the server is called", () => {
    expect(describePushReadiness({
      subscriptionId: "sub-1",
      permission: "granted",
      timedOut: false,
    })).toEqual({ status: "ready", reason: null });
    expect(describePushReadiness({
      subscriptionId: "",
      permission: "granted",
      timedOut: true,
    })).toEqual({ status: "failed", reason: "subscription_pending" });
    expect(describePushReadiness({
      subscriptionId: "",
      permission: "default",
      timedOut: true,
    })).toEqual({ status: "permission", reason: "permission_required" });
    expect(registrationAttemptPlan(503)).toBe("retry");
    expect(registrationAttemptPlan(401)).toBe("stop");
    expect(registrationAttemptPlan(200)).toBe("stop");
  });

  it("checks saved devices on reopen without requesting permission on open", () => {
    const hub = src("pages/EmployeePinHubPage.jsx");
    const settings = src("opsMobile/PinNotificationSettings.jsx");
    expect(hub).toContain('refreshPhonePush(existing, "reopen")');
    expect(hub).toContain('requestPermission: !automatic && (source === "reconnect" || source === "refresh")');
    expect(hub).toContain("sync.opted_in !== true");
    expect(settings).toContain('data-testid="phone-push-status"');
    expect(settings).toContain('data-testid="phone-push-refresh"');
    expect(hub).not.toContain("setUnlinkConfirmOpen");
    expect(hub).not.toContain("unlinkPinPushDevice");
  });

  it("a successful PIN applies the reviewer association", () => {
    const hub = src("pages/EmployeePinHubPage.jsx");
    expect(hub).toContain("applyPinPushAssociation(body,");
  });

  it("names the signed-in employee and can recheck only that account", () => {
    const hub = src("pages/EmployeePinHubPage.jsx");
    const settings = src("opsMobile/PinNotificationSettings.jsx");
    expect(settings).toContain("mobileOps.pushRefresh");
    expect(hub).toContain('phonePush?.status === "credential_reset"');
    expect(hub).toContain('"reconnect"');
    expect(hub).toContain('phonePush?.status === "blocked"');
    expect(hub).not.toContain('t("mobileOps.pushUnlink")');
    expect(hub).toContain("employee_id: hub?.employee_id");
    expect(hub).toContain("organization_id: hub?.organization_id");
    const refresh = hub.slice(
      hub.indexOf("const refreshNotifications = () => {"),
      hub.indexOf("const lockSession = () => {"),
    );
    expect(refresh).not.toContain("clearOneSignalUser");
    expect(refresh).not.toContain("unlink");
    const lock = hub.slice(hub.indexOf("const lockSession = () => {"), hub.indexOf("const openFeature"));
    expect(lock).not.toContain("unlink");
    expect(employeePushStatusKey("mobileOps.pushLinkedEmployee")).toBe("mobileOps.pushStatusConnected");
    expect(employeePushStatusKey("mobileOps.pushVerificationUnavailable")).toBe("mobileOps.pushStatusConnected");
    expect(employeePushStatusKey("mobileOps.pushPermissionRequired")).toBe("mobileOps.pushStatusPermission");
    expect(employeePushStatusKey("mobileOps.pushBlocked")).toBe("mobileOps.pushStatusBlocked");
    expect(employeePushStatusKey("mobileOps.pushOptedOut")).toBe("mobileOps.pushStatusOff");
    expect(pushRefreshNoteKey("mobileOps.pushLinkedEmployee")).toBe("");
    expect(pushRefreshNoteKey("mobileOps.pushPermissionRequired")).toBe("mobileOps.pushNotePermission");
    expect(pushRefreshNoteKey("mobileOps.pushBlocked")).toBe("mobileOps.pushNoteBlocked");
    const center = src("pages/NotificationCenter.jsx");
    const roster = center.slice(center.indexOf('"Employee", "Username"'), center.indexOf("readinessSlice.rows.map"));
    expect(roster).not.toContain("registration_ref");
    expect(center).toContain("getNotificationEmployeeDevices");
    expect(center).toContain("Revoke this phone?");
    expect(center).toContain("employee-device-details");
    expect(registrationSummary(
      { status: "ready", linked: true, provider: "confirmed", localOptedIn: true },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushLinkedEmployee");
    expect(registrationSummary(
      { status: "ready", linked: true, provider: "confirmed", localOptedIn: true },
      "Jasanpreet Singh",
    ).key).toBe("mobileOps.pushLinkedEmployee");
    expect(registrationSummary(
      { status: "ready", linked: true, provider: "unavailable", localOptedIn: true },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushVerificationUnavailable");
    expect(describePushReadiness({
      subscriptionId: "sub-1",
      permission: "granted",
      optedIn: false,
    })).toEqual({ status: "opted_out", reason: "opted_out" });
    expect(describePushReadiness({
      subscriptionId: "sub-1",
      permission: "default",
      optedIn: false,
    })).toEqual({ status: "opted_out", reason: "opted_out" });
    expect(describePushReadiness({
      subscriptionId: "sub-1",
      permission: "denied",
      optedIn: false,
    })).toEqual({ status: "permission", reason: "permission_required" });
    expect(compactPushStatus(
      { status: "ready", linked: true, provider: "confirmed", localOptedIn: true },
      "Super",
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushIdentityMismatch");
    expect(compactPushStatus(
      { status: "ready", linked: false, provider: "missing", localOptedIn: false },
      "Super",
      "Super Admin",
    ).key).toBe("mobileOps.pushNotLinked");
    expect(registrationSummary(
      { status: "ready", linked: true, provider: "invalid", localOptedIn: false },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushOptedOut");
    expect(registrationSummary(
      { status: "permission" },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushPermissionRequired");
    expect(registrationSummary(
      { status: "ready", linked: false, provider: "confirmed", localOptedIn: true },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushNotLinked");
    expect(registrationSummary(
      { status: "registering" },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushRegistering");
    expect(registrationSummary(
      { status: "permission" },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushPermissionRequired");
    expect(registrationSummary(
      { status: "failed" },
      "Sarah Kamran",
    ).key).toBe("mobileOps.pushRegistrationFailed");
  });

  it("explicit sign-out and turning push off still unlink", () => {
    const auth = src("context/AuthContext.jsx");
    expect(auth).toMatch(/const logout = useCallback\(\(\) => \{\s*clearOneSignalUser\(\)/);
    const prefs = src("pages/NotificationsPage.jsx");
    expect(prefs).toContain("if (!prefs.push_out) clearOneSignalUser()");
  });

  it("opening the kiosk does not unlink push", () => {
    const auth = src("context/AuthContext.jsx");
    expect(auth).not.toContain("isSharedKioskPath");
  });

  it("a missing auth session does not unlink push", () => {
    const auth = src("context/AuthContext.jsx");
    const start = auth.indexOf("if (!token) {");
    const missing = auth.slice(start, auth.indexOf("refreshMe();", start));
    expect(missing).not.toContain("clearOneSignalUser");
  });
});
