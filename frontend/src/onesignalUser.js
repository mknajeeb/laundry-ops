/**
 * OneSignal External User ID — must match backend/onesignal_client.external_user_id().
 * Uses the same `id` and `organization_id` as GET /api/ta/auth/me.
 */

import { isVeeWashWebOrigin, isWashproWebOrigin, onesignalAppIdForOrigin } from "./companyOrigins";

const ONESIGNAL_APP_ID = onesignalAppIdForOrigin(
  import.meta.env.VITE_ONESIGNAL_APP_ID,
  typeof window === "undefined" ? "" : window.location.origin,
);
const ONESIGNAL_DISABLED =
  import.meta.env.VITE_ONESIGNAL_DISABLED === "true" ||
  import.meta.env.VITE_ONESIGNAL_DISABLED === "1";

/** Match main.jsx: dashboard allowlist often blocks localhost; avoid queued SDK calls after login. */
function skipLocalOneSignal() {
  if (!import.meta.env.DEV || typeof window === "undefined") return false;
  const h = window.location.hostname;
  return h === "localhost" || h === "127.0.0.1";
}

/** Shared kiosk unlock must not keep a management push identity on that device. */
export function isSharedKioskPath(pathname) {
  const p = String(pathname || "");
  return p === "/kiosk" || p.startsWith("/kiosk/");
}

/** One installed app holds one push identity. A company change logs the previous id out first. */
const DEVICE_CLASS_KEY = "lo_notification_device_class";
const DEVICE_OWNER_KEY = "lo_notification_owner_user_id";

export const NOTIFICATION_DEVICE_CLASSES = [
  "personal_employee",
  "personal_management",
  "shared_operational",
];

export function readDeviceClass() {
  try {
    const value = localStorage.getItem(DEVICE_CLASS_KEY) || "";
    return NOTIFICATION_DEVICE_CLASSES.includes(value) ? value : "";
  } catch {
    return "";
  }
}

export function saveDeviceClass(value) {
  if (!NOTIFICATION_DEVICE_CLASSES.includes(value)) return "";
  try {
    localStorage.setItem(DEVICE_CLASS_KEY, value);
  } catch {
    return "";
  }
  return value;
}

export function readNotificationOwner() {
  try {
    const value = Number(localStorage.getItem(DEVICE_OWNER_KEY) || 0);
    return Number.isFinite(value) && value > 0 ? value : 0;
  } catch {
    return 0;
  }
}

export function saveNotificationOwner(userId) {
  const value = Number(userId || 0);
  if (!value) return;
  try {
    localStorage.setItem(DEVICE_OWNER_KEY, String(value));
  } catch {
    /* private mode */
  }
}

/** A personal phone does not take a push subscription during someone else's PIN session. */
export function personalDeviceBlocksForeignPin(deviceClass, ownerUserId, currentUserId) {
  // An unclassified installation with a known owner is not a shared phone.
  if (deviceClass === "shared_operational") return false;
  const owner = Number(ownerUserId || 0);
  const current = Number(currentUserId || 0);
  return Boolean(owner && current && owner !== current);
}

export function nextPushIdentityAction(currentExternalId, nextExternalId) {
  const next = String(nextExternalId || "");
  const current = String(currentExternalId || "");
  if (!next) return "skip";
  if (current && current !== next) return "replace";
  return "login";
}

/** The installation belongs to the new employee only when the SDK reports that exact id. */
export function pushIdentityAccepted(observedExternalId, expectedExternalId) {
  const expected = String(expectedExternalId || "");
  const observed = String(observedExternalId || "");
  return Boolean(expected) && observed === expected;
}

/** A failed switch must drop a leftover id so the previous employee is not left on this phone. */
export function failedSwitchNeedsLogout(observedExternalId, expectedExternalId) {
  const observed = String(observedExternalId || "");
  return Boolean(observed) && !pushIdentityAccepted(observed, expectedExternalId);
}

export function buildOneSignalExternalUserId(user) {
  if (!user || user.id == null || user.id === undefined) return null;
  const org = Number(user.organization_id ?? 1);
  const uid = Number(user.id);
  if (!Number.isFinite(org) || !Number.isFinite(uid)) return null;
  return `lo-${org}-${uid}`;
}

function deferredPush(fn) {
  window.OneSignalDeferred = window.OneSignalDeferred || [];
  window.OneSignalDeferred.push(fn);
}

/**
 * The person who just entered a PIN becomes this phone's push identity.
 * A different PIN replaces the previous id. Issue-review access does not
 * decide the link. Lock, session expiry, and a missing identity do not log out.
 */
export function pinPushAssociation(body) {
  const id = Number(body?.employee_id);
  const org = Number(body?.organization_id);
  if (!Number.isFinite(id) || id <= 0 || !Number.isFinite(org) || org <= 0) {
    return { action: "skip" };
  }
  return { action: "link", user: { id, organization_id: org } };
}

/**
 * Local SDK status only. Never include the external id or subscription id.
 * `linked` is this account's identity. `notificationsOn` is this device's
 * opted-in subscription. Either one can be true without the other.
 */
export function phoneRegistrationState({
  externalId,
  expectedExternalId,
  subscriptionId,
  optedIn,
} = {}) {
  if (!expectedExternalId) {
    return { status: "unavailable", linked: false, notificationsOn: false };
  }
  return {
    status: "ready",
    linked: externalId === expectedExternalId,
    notificationsOn: Boolean(subscriptionId) && optedIn === true,
  };
}

function unknownPhoneRegistration() {
  return { status: "unknown", linked: false, notificationsOn: false, localOptedIn: false, provider: "unavailable", sync: null };
}

const INSTALL_KEY = "vw_push_installation_id";

export function detectPushPlatform() {
  if (typeof navigator === "undefined") return "web";
  const ua = navigator.userAgent || "";
  const touch = Number(navigator.maxTouchPoints) > 1;
  if (/android/i.test(ua)) return "android";
  if (/iPhone|iPad|iPod/i.test(ua) || (touch && /Macintosh/i.test(ua))) return "ios";
  return "web";
}

/** Stable id for this installed app. Not a hardware id and not a PIN. */
export function appInstallationId() {
  let store = null;
  try {
    store = typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    store = null;
  }
  if (!store) return null;
  const current = String(store.getItem(INSTALL_KEY) || "");
  if (/^[0-9a-f-]{36}$/i.test(current)) return current.toLowerCase();
  const created = String(globalThis.crypto?.randomUUID?.() || "").toLowerCase();
  if (!/^[0-9a-f-]{36}$/i.test(created)) return null;
  store.setItem(INSTALL_KEY, created);
  return created;
}

export function registrationSummary({ status, linked, provider, localOptedIn } = {}, name) {
  const person = String(name || "").trim() || "this person";
  if (status === "registering" || status === "pending") {
    return { tone: "warn", key: "mobileOps.pushRegistering", name: person };
  }
  if (status === "credential_reset") {
    return { tone: "warn", key: "mobileOps.pushCredentialReset", name: person };
  }
  if (status === "held") {
    return { tone: "warn", key: "mobileOps.pushHeld", name: person };
  }
  if (status === "blocked") {
    return { tone: "warn", key: "mobileOps.pushBlocked", name: person };
  }
  if (status === "permission") {
    return { tone: "warn", key: "mobileOps.pushPermissionRequired", name: person };
  }
  if (status === "opted_out") {
    return { tone: "warn", key: "mobileOps.pushOptedOut", name: person };
  }
  if (status === "failed" || status === "unknown") {
    return { tone: "warn", key: "mobileOps.pushRegistrationFailed", name: person };
  }
  if (provider === "unavailable" && linked && localOptedIn) {
    return { tone: "quiet", key: "mobileOps.pushVerificationUnavailable", name: person };
  }
  if (provider === "invalid" || (linked && localOptedIn === false)) {
    return { tone: "warn", key: "mobileOps.pushOptedOut", name: person };
  }
  if (linked && provider === "confirmed" && localOptedIn) {
    return { tone: "ready", key: "mobileOps.pushLinkedEmployee", name: person };
  }
  return { tone: "quiet", key: "mobileOps.pushNotLinked", name: person };
}

export function identityMatchesHeader(headerName, linkedName) {
  const header = String(headerName || "").trim().toLowerCase();
  const linked = String(linkedName || "").trim().toLowerCase();
  if (!header || !linked) return true;
  return linked === header || linked.startsWith(`${header} `);
}

export function compactPushStatus(state, headerName, linkedName) {
  if (
    state?.linked
    && state?.provider === "confirmed"
    && state?.localOptedIn
    && !identityMatchesHeader(headerName, linkedName)
  ) {
    return { tone: "warn", key: "mobileOps.pushIdentityMismatch", name: headerName, action: "check" };
  }
  const summary = registrationSummary(state, headerName || linkedName);
  const action = summary.key === "mobileOps.pushLinkedEmployee" ? "check" : "reconnect";
  return { ...summary, action };
}

/** Four employee-facing states. The employee name stays in the hub header. */
export function employeePushStatusKey(summaryKey) {
  if (summaryKey === "mobileOps.pushLinkedEmployee" || summaryKey === "mobileOps.pushVerificationUnavailable") {
    return "mobileOps.pushStatusConnected";
  }
  if (summaryKey === "mobileOps.pushPermissionRequired") return "mobileOps.pushStatusPermission";
  if (summaryKey === "mobileOps.pushHeld") return "mobileOps.pushStatusOff";
  if (summaryKey === "mobileOps.pushCredentialReset") return "mobileOps.pushStatusOff";
  if (summaryKey === "mobileOps.pushBlocked") return "mobileOps.pushStatusBlocked";
  if (summaryKey === "mobileOps.pushRegistering") return "mobileOps.pushStatusChecking";
  return "mobileOps.pushStatusOff";
}

/** Instructions for a problem state. Connected phones do not get a second line. */
export function pushRefreshNoteKey(summaryKey) {
  if (summaryKey === "mobileOps.pushPermissionRequired") return "mobileOps.pushNotePermission";
  if (summaryKey === "mobileOps.pushVerificationUnavailable") return "mobileOps.pushNotePending";
  if (
    summaryKey === "mobileOps.pushRegistrationFailed"
    || summaryKey === "mobileOps.pushNotLinked"
  ) {
    return "mobileOps.pushNoteUnavailable";
  }
  if (summaryKey === "mobileOps.pushIdentityMismatch") return "mobileOps.pushNoteMismatch";
  if (summaryKey === "mobileOps.pushHeld") return "mobileOps.pushNoteHeld";
  if (summaryKey === "mobileOps.pushCredentialReset") return "mobileOps.pushNoteCredentialReset";
  if (summaryKey === "mobileOps.pushBlocked") return "mobileOps.pushNoteBlocked";
  return "";
}

/** A local identity match is not a completed registration. The server must confirm it. */
export function describePushReadiness({ subscriptionId, permission, timedOut, loginFailed, optedIn } = {}) {
  if (loginFailed) return { status: "failed", reason: "login_failed" };
  if (subscriptionId && optedIn === false) {
    if (permission === "denied") {
      return { status: "permission", reason: "permission_required" };
    }
    return { status: "opted_out", reason: "opted_out" };
  }
  if (subscriptionId) return { status: "ready", reason: null };
  if (!timedOut) return { status: "registering", reason: null };
  if (permission === "denied" || permission === "default") {
    return { status: "permission", reason: "permission_required" };
  }
  return { status: "failed", reason: "subscription_pending" };
}

export function registrationAttemptPlan(status) {
  const code = Number(status) || 0;
  if (code >= 200 && code < 500) return "stop";
  return "retry";
}

/** A granted browser permission wins. OneSignal's boolean is not a denial. */
export function browserNotificationPermission({ browserPermission, nativePermission, sdkPermission } = {}) {
  const values = [browserPermission, nativePermission];
  if (values.includes("granted") || sdkPermission === true) return "granted";
  if (values.includes("denied")) return "denied";
  if (values.includes("default")) return "default";
  return "default";
}

export function subscriptionIsReady(snapshot, { requireOptIn = false } = {}) {
  if (!snapshot?.subscriptionId) return false;
  if (!requireOptIn) return true;
  return snapshot.localOptedIn === true || snapshot.sync?.opted_in === true;
}

export async function awaitSubscriptionId({
  read,
  timeoutMs = 12000,
  intervalMs = 400,
  listen,
  sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  now = () => Date.now(),
  until,
}) {
  const accept = typeof until === "function" ? until : (value) => Boolean(value?.subscriptionId);
  const initial = read();
  if (accept(initial)) return initial;
  let settled = false;
  let stop = () => {};
  let resolvePromise = () => {};
  const done = new Promise((resolve) => {
    resolvePromise = (value) => {
      if (settled) return;
      settled = true;
      try {
        stop();
      } catch {
        /* listener already removed */
      }
      resolve(value);
    };
  });
  if (typeof listen === "function") {
    stop = listen((next) => {
      if (accept(next)) resolvePromise(next);
    }) || (() => {});
  }
  const started = now();
  while (!settled && now() - started < timeoutMs) {
    await sleep(intervalMs);
    const next = read();
    if (accept(next)) {
      resolvePromise(next);
      return done;
    }
  }
  if (!settled) resolvePromise(read());
  return done;
}

export function registrationFromServer(body, local) {
  const data = body && typeof body === "object" ? body : {};
  if (NOTIFICATION_DEVICE_CLASSES.includes(data.device_class)) {
    saveDeviceClass(data.device_class);
  }
  if (data.owner_user_id) saveNotificationOwner(data.owner_user_id);
  const preserved = ["blocked", "credential_reset", "held", "permission", "suspended"];
  const notificationsEnabled = data.linked === true && data.notifications_enabled === true;
  return {
    status: preserved.includes(data.status) ? data.status
      : local?.status === "permission" ? "permission" : "ready",
    linked: data.linked === true,
    notificationsOn: notificationsEnabled && local?.localOptedIn !== false,
    notificationsEnabled,
    provider: data.provider_sync || "missing",
    employeeName: data.employee_name || "",
    deviceClass: data.device_class || readDeviceClass(),
    serverDeviceClass: data.linked === true ? data.device_class || "" : "",
    lastVerifiedAt: data.status === "held" ? "" : data.last_verified_at || "",
    ownerUserId: data.owner_user_id || readNotificationOwner() || null,
    localOptedIn: local?.localOptedIn ?? local?.notificationsOn ?? notificationsEnabled,
    receipt: "unconfirmed",
    sync: local?.sync || null,
  };
}

function readPermission(OneSignal) {
  const browser = typeof Notification !== "undefined" ? Notification.permission : "";
  return browserNotificationPermission({
    browserPermission: browser,
    nativePermission: OneSignal?.Notifications?.permissionNative,
    sdkPermission: OneSignal?.Notifications?.permission,
  });
}

function readSdkRegistration(OneSignal, externalId, { readOnly = false } = {}) {
  const sub = OneSignal?.User?.PushSubscription;
  const subscriptionId = sub?.id ? String(sub.id) : "";
  const permission = readPermission(OneSignal);
  const state = phoneRegistrationState({
    externalId: OneSignal?.User?.externalId,
    expectedExternalId: externalId,
    subscriptionId,
    optedIn: sub?.optedIn,
  });
  return {
    ...state,
    subscriptionId,
    permission,
    localOptedIn: state.notificationsOn === true,
    provider: "local",
    sync: subscriptionId
      ? {
          subscription_id: subscriptionId,
          ...(readOnly ? {} : { installation_id: appInstallationId() }),
          platform: detectPushPlatform(),
          opted_in: sub?.optedIn === true,
          permission: sub?.optedIn === true ? "granted" : permission,
        }
      : null,
  };
}

async function preparePushIdentity(OneSignal, externalId, {
  requestPermission = false, readOnly = false, canHandoffShared, isCurrent = () => true, timeoutMs = 12000,
} = {}) {
  if (!isCurrent()) return null;
  if (!OneSignal || typeof OneSignal.login !== "function") {
    return { status: "failed", reason: "sdk_unavailable", linked: false, notificationsOn: false, sync: null };
  }
  if (readOnly) {
    const snapshot = readSdkRegistration(OneSignal, externalId, { readOnly: true });
    if (!snapshot.linked) {
      const foreign = Boolean(OneSignal.User?.externalId && snapshot.subscriptionId);
      return {
        status: foreign ? "held" : "failed",
        reason: "identity_unavailable",
        linked: false,
        notificationsOn: false,
        localOptedIn: false,
        // An anonymous SDK may still have a saved subscription. Read its
        // ownership before allowing any explicit reconnect to change identity.
        sync: foreign ? null : snapshot.sync,
      };
    }
    return {
      ...snapshot,
      ...describePushReadiness({
        subscriptionId: snapshot.subscriptionId,
        permission: snapshot.permission,
        timedOut: true,
        optedIn: snapshot.localOptedIn,
      }),
    };
  }
  if (canHandoffShared) {
    const { subscriptionId } = readSdkRegistration(OneSignal, externalId, { readOnly: true });
    if (!subscriptionId || !await canHandoffShared(subscriptionId)) {
      return { status: "held", linked: false, notificationsOn: false, sync: null };
    }
    if (!isCurrent()) return null;
  }
  try {
    const current = OneSignal.User?.externalId || "";
    if (
      nextPushIdentityAction(current, externalId) === "replace" &&
      typeof OneSignal.logout === "function"
    ) {
      await OneSignal.logout();
    }
    if (!isCurrent()) return null;
    await Promise.race([
      OneSignal.login(externalId),
      new Promise((_resolve, reject) => setTimeout(() => reject(new Error("login_timeout")), 8000)),
    ]);
    if (!isCurrent()) return null;
    const observed = OneSignal.User?.externalId || "";
    if (!pushIdentityAccepted(observed, externalId)) {
      if (failedSwitchNeedsLogout(observed, externalId) && typeof OneSignal.logout === "function") {
        await OneSignal.logout();
      }
      return { status: "failed", reason: "login_failed", linked: false, notificationsOn: false, sync: null };
    }
  } catch {
    if (!isCurrent()) return null;
    try {
      const observed = OneSignal?.User?.externalId || "";
      if (failedSwitchNeedsLogout(observed, externalId) && typeof OneSignal.logout === "function") {
        await OneSignal.logout();
      }
    } catch {
      /* The switch stays failed and sends no registration. */
    }
    return { status: "failed", reason: "login_failed", linked: false, notificationsOn: false, sync: null };
  }
  const current = readSdkRegistration(OneSignal, externalId);
  const needsOptIn = requestPermission && current.localOptedIn !== true && current.permission !== "denied";
  if (needsOptIn) {
    const notes = OneSignal.Notifications;
    if (current.permission === "default") {
      const slide = OneSignal.Slidedown;
      try {
        if (slide && typeof slide.promptPush === "function") {
          await Promise.race([
            slide.promptPush({ force: false }),
            new Promise((_resolve, reject) => setTimeout(() => reject(new Error("permission_timeout")), 8000)),
          ]);
        } else if (notes && typeof notes.requestPermission === "function") {
          await Promise.race([
            notes.requestPermission(),
            new Promise((_resolve, reject) => setTimeout(() => reject(new Error("permission_timeout")), 8000)),
          ]);
        }
      } catch {
        /* A dismissed prompt stays permission-required. */
      }
    }
    if (!isCurrent()) return null;
    const sub = OneSignal.User?.PushSubscription;
    if (sub && typeof sub.optIn === "function") {
      try {
        await Promise.race([
          sub.optIn(),
          new Promise((_resolve, reject) => setTimeout(() => reject(new Error("opt_in_timeout")), 8000)),
        ]);
      } catch {
        /* Opt-in did not finish. The status below stays turned off, not permission. */
      }
    }
  }
  const found = await awaitSubscriptionId({
    timeoutMs,
    until: (value) => subscriptionIsReady(value, { requireOptIn: needsOptIn }),
    read: () => readSdkRegistration(OneSignal, externalId),
    listen: (notify) => {
      const sub = OneSignal.User?.PushSubscription;
      if (!sub || typeof sub.addEventListener !== "function") return () => {};
      const onChange = () => notify(readSdkRegistration(OneSignal, externalId));
      sub.addEventListener("change", onChange);
      return () => {
        if (typeof sub.removeEventListener === "function") sub.removeEventListener("change", onChange);
      };
    },
  });
  const readiness = describePushReadiness({
    subscriptionId: found?.subscriptionId,
    permission: found?.permission,
    timedOut: !found?.subscriptionId,
    optedIn: found?.localOptedIn === true ? true : found?.sync?.opted_in === true ? true : false,
  });
  return { ...found, status: readiness.status, reason: readiness.reason };
}

/**
 * Link this phone, then report whether the SDK's identity and push
 * subscription match. Resolves "unavailable" when OneSignal is not in use.
 */
export function applyPinPushAssociation(body, options = {}) {
  if (personalDeviceBlocksForeignPin(readDeviceClass(), readNotificationOwner(), body?.employee_id)) {
    return Promise.resolve({
      status: "held",
      linked: false,
      notificationsOn: false,
      sync: null,
      reason: "personal_device_held",
    });
  }
  const decision = pinPushAssociation(body);
  if (decision.action !== "link") {
    return Promise.resolve({ status: "unavailable", linked: false, notificationsOn: false, sync: null });
  }
  if (!pinPushOriginAllowsCompany(
    typeof window === "undefined" ? "" : window.location.origin,
    body?.organization_slug,
  )) {
    return Promise.resolve({ status: "failed", linked: false, notificationsOn: false, sync: null, reason: "wrong_origin" });
  }
  return registerPhoneForPush(decision.user, options);
}

export function pinPushOriginAllowsCompany(origin, organizationSlug) {
  const slug = String(organizationSlug || "").trim().toLowerCase();
  if (isWashproWebOrigin(origin) && slug && slug !== "washpro") return false;
  if (isVeeWashWebOrigin(origin) && slug === "washpro") return false;
  return true;
}

export function registerPhoneForPush(user, options = {}) {
  const externalId = buildOneSignalExternalUserId(user);
  if (!ONESIGNAL_APP_ID || ONESIGNAL_DISABLED || skipLocalOneSignal() || !externalId) {
    return Promise.resolve({ status: "unavailable", linked: false, notificationsOn: false, sync: null, reason: "sdk_unavailable" });
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      resolve(value);
    };
    const timer = setTimeout(() => finish({ ...unknownPhoneRegistration(), status: "failed", reason: "sdk_timeout" }), 25000);
    deferredPush(async function linkUser(OneSignal) {
      if (settled) return;
      clearTimeout(timer);
      try {
        finish(await preparePushIdentity(OneSignal, externalId, options));
      } catch {
        finish({ ...unknownPhoneRegistration(), status: "failed", reason: "login_failed" });
      }
    });
  });
}

/**
 * After TA user is known (post login / refreshMe). Links this browser to the DB user for targeted push.
 */
export function syncOneSignalUser(user) {
  if (!ONESIGNAL_APP_ID || ONESIGNAL_DISABLED) return;
  const externalId = buildOneSignalExternalUserId(user);
  if (!externalId) return;

  deferredPush(async function linkUser(OneSignal) {
    try {
      if (!OneSignal || typeof OneSignal.login !== "function") return;
      const current = OneSignal.User?.externalId || "";
      if (
        nextPushIdentityAction(current, externalId) === "replace" &&
        typeof OneSignal.logout === "function"
      ) {
        await OneSignal.logout();
      }
      await OneSignal.login(externalId);
    } catch (e) {
      console.warn("OneSignal.login failed", e);
    }
  });
}

/**
 * Web sign-out drops the SDK identity on this browser. It does not revoke the
 * persistent device row. Unlink This Device is the action that stops eligibility.
 */
/** Lock on a shared phone drops the live push identity. A personal phone keeps it. */
export function releaseSharedDeviceNotifications() {
  if (readDeviceClass() !== "shared_operational") return;
  clearOneSignalUser();
}

export function clearOneSignalUser() {
  if (!ONESIGNAL_APP_ID || ONESIGNAL_DISABLED || skipLocalOneSignal()) return;

  deferredPush(async function unlinkUser(OneSignal) {
    try {
      if (!OneSignal || typeof OneSignal.logout !== "function") return;
      await OneSignal.logout();
    } catch (e) {
      console.warn("OneSignal.logout failed", e);
    }
  });
}

/** Explicit unlink: stop this browser's subscription, then drop the SDK identity. */
export function unlinkPushSubscription() {
  if (!ONESIGNAL_APP_ID || ONESIGNAL_DISABLED || skipLocalOneSignal()) return Promise.resolve();
  return new Promise((resolve) => {
    deferredPush(async function unlinkUser(OneSignal) {
      try {
        const sub = OneSignal?.User?.PushSubscription;
        if (sub && typeof sub.optOut === "function") await sub.optOut();
        if (OneSignal && typeof OneSignal.logout === "function") await OneSignal.logout();
      } catch (e) {
        console.warn("OneSignal unlink failed", e);
      }
      resolve();
    });
  });
}
