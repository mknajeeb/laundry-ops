/**
 * OneSignal External User ID — must match backend/onesignal_client.external_user_id().
 * Uses the same `id` and `organization_id` as GET /api/ta/auth/me.
 */

const ONESIGNAL_APP_ID = import.meta.env.VITE_ONESIGNAL_APP_ID;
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

export function registrationSummary({ linked, provider, localOptedIn } = {}, name) {
  const person = String(name || "").trim() || "this person";
  if (localOptedIn && linked && provider === "confirmed") {
    return { tone: "ready", key: "mobileOps.pushEnabledLinked", name: person };
  }
  if (localOptedIn && !linked) {
    return { tone: "warn", key: "mobileOps.pushEnabledUnlinked", name: person };
  }
  if (linked && provider !== "confirmed") {
    return { tone: "warn", key: "mobileOps.pushLinkedUnconfirmed", name: person };
  }
  if (linked) return { tone: "warn", key: "mobileOps.pushOffLinked", name: person };
  return { tone: "warn", key: "mobileOps.pushOffUnlinked", name: person };
}

export function registrationFromServer(body, local) {
  const data = body && typeof body === "object" ? body : {};
  return {
    status: data.status === "blocked" ? "blocked" : "ready",
    linked: data.linked === true,
    notificationsOn: data.notifications_enabled === true,
    notificationsEnabled: data.notifications_enabled === true,
    provider: data.provider_sync || "missing",
    employeeName: data.employee_name || "",
    localOptedIn: local?.notificationsOn === true || data.notifications_enabled === true,
    receipt: "unconfirmed",
    sync: local?.sync || null,
  };
}

function readSdkRegistration(OneSignal, externalId) {
  const sub = OneSignal?.User?.PushSubscription;
  const state = phoneRegistrationState({
    externalId: OneSignal?.User?.externalId,
    expectedExternalId: externalId,
    subscriptionId: sub?.id,
    optedIn: sub?.optedIn,
  });
  const subscriptionId = sub?.id ? String(sub.id) : "";
  return {
    ...state,
    localOptedIn: state.notificationsOn === true,
    provider: "local",
    sync: subscriptionId
      ? {
          subscription_id: subscriptionId,
          installation_id: appInstallationId(),
          platform: detectPushPlatform(),
          opted_in: sub?.optedIn === true,
          permission: sub?.optedIn === true ? "granted" : "default",
        }
      : null,
  };
}

/**
 * Link this phone, then report whether the SDK's identity and push
 * subscription match. Resolves "unavailable" when OneSignal is not in use.
 */
export function applyPinPushAssociation(body) {
  const decision = pinPushAssociation(body);
  if (decision.action !== "link") {
    return Promise.resolve({ status: "unavailable", linked: false, notificationsOn: false, sync: null });
  }
  return registerPhoneForPush(decision.user);
}

export function registerPhoneForPush(user) {
  const externalId = buildOneSignalExternalUserId(user);
  if (!ONESIGNAL_APP_ID || ONESIGNAL_DISABLED || skipLocalOneSignal() || !externalId) {
    return Promise.resolve("unavailable");
  }
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(unknownPhoneRegistration()), 8000);
    deferredPush(async function linkUser(OneSignal) {
      clearTimeout(timer);
      try {
        if (!OneSignal || typeof OneSignal.login !== "function") {
          resolve(unknownPhoneRegistration());
          return;
        }
        await OneSignal.login(externalId);
        resolve(readSdkRegistration(OneSignal, externalId));
      } catch (e) {
        console.warn("OneSignal.login failed", e);
        resolve(unknownPhoneRegistration());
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
