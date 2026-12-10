import React from "react";
import ReactDOM from "react-dom/client";
import "./api";
import { getSavedUser } from "./api";
import { applyAppIconFromOrganizationLogo } from "./utils/appIcon";
import App from "./App.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import "./index.css";
import { AuthProvider } from "./context/AuthContext.jsx";
import { I18nProvider } from "./i18n/I18nContext.jsx";
import {
  dedicatedHostEntry,
  isWashproWebOrigin,
  legacyWashproPinRedirectTarget,
  onesignalAppIdForOrigin,
} from "./companyOrigins";

const washproEntry = dedicatedHostEntry(window.location, {
  signedIn: Boolean(getSavedUser()?.id),
});
const washproPinMove = washproEntry || legacyWashproPinRedirectTarget();
if (washproPinMove) {
  window.location.replace(washproPinMove);
}

const ONESIGNAL_APP_ID = onesignalAppIdForOrigin(
  import.meta.env.VITE_ONESIGNAL_APP_ID,
  typeof window !== "undefined" ? window.location.origin : "",
);
const ONESIGNAL_DISABLED =
  import.meta.env.VITE_ONESIGNAL_DISABLED === "true" ||
  import.meta.env.VITE_ONESIGNAL_DISABLED === "1";
/** OneSignal dashboard often allowlists only production (e.g. *.azurestaticapps.net); skip on localhost to avoid init errors. */
const onesignalSkipLocalDev =
  import.meta.env.DEV &&
  typeof window !== "undefined" &&
  (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1");
/** When false, app registers /service-worker.js in production (see block below). */
const onesignalActive =
  Boolean(ONESIGNAL_APP_ID) && !ONESIGNAL_DISABLED && !onesignalSkipLocalDev;

/** OneSignal Web Push: requires VITE_ONESIGNAL_APP_ID and index.html OneSignalSDK.page.js script. */
if (typeof window !== "undefined" && onesignalActive && !window.__laundryOpsOneSignalInitQueued) {
  window.__laundryOpsOneSignalInitQueued = true;
  window.OneSignalDeferred = window.OneSignalDeferred || [];
  window.OneSignalDeferred.push(async function initOneSignal(OneSignal) {
    const washproPrompt = isWashproWebOrigin(window.location.origin);
    await OneSignal.init({
      appId: ONESIGNAL_APP_ID,
      allowLocalhostAsSecureOrigin: Boolean(import.meta.env.DEV),
      // Default: /OneSignalSDKWorker.js in public/ (from OneSignal SDK zip)
      promptOptions: {
        slidedown: {
          prompts: [
            {
              type: "push",
              autoPrompt: false,
              text: {
                actionMessage: washproPrompt
                  ? "Allow Washpro notifications for checkout, breaks, and issues."
                  : "Allow VeeWash notifications for shifts, breaks, and issues.",
                acceptButton: "Allow",
                cancelButton: "Not now",
              },
            },
          ],
        },
      },
    });
    try {
      const notes = OneSignal.Notifications;
      if (notes && typeof notes.addEventListener === "function") {
        // An open VeeWash page must still show the banner. Older workers waited
        // forever for this answer and the lock screen stayed empty.
        notes.addEventListener("foregroundWillDisplay", (event) => {
          const notification = event?.notification;
          if (notification && typeof notification.display === "function") {
            notification.display();
          }
        });
        notes.addEventListener("click", (event) => {
          const n = event?.notification;
          const data = n?.additionalData || n?.data || {};
          const path =
            data.open_path ||
            (typeof data.url === "string" && data.url.startsWith("/") ? data.url : null);
          if (typeof path === "string" && path.startsWith("/")) {
            window.location.assign(`${window.location.origin}${path}`);
          }
        });
      }
    } catch (e) {
      console.warn("OneSignal notification click handler", e);
    }
  });
}

const appTree = (
  <ErrorBoundary>
    <I18nProvider>
      <AuthProvider>
        <App />
      </AuthProvider>
    </I18nProvider>
  </ErrorBoundary>
);

/** StrictMode double-mounts effects in dev and makes local feel much slower; production still uses it. */
ReactDOM.createRoot(document.getElementById("root")).render(
  import.meta.env.PROD ? <React.StrictMode>{appTree}</React.StrictMode> : appTree
);

/** Tab / home-screen icon: tenant logo when logged in, else LO defaults (also updated on login/kiosk branding). */
function syncAppIconFromSavedSession() {
  try {
    const u = getSavedUser();
    applyAppIconFromOrganizationLogo(u?.organization_logo_url);
  } catch {
    applyAppIconFromOrganizationLogo(null);
  }
}
syncAppIconFromSavedSession();
window.addEventListener("washpro-session-changed", syncAppIconFromSavedSession);

// PWA shell updates: register SW when not using OneSignal (OneSignal.init registers /service-worker.js).
// Skip on phone PIN / attendance / kiosk surfaces so iOS home-screen installs are not tied to the main app shell.
if ("serviceWorker" in navigator && import.meta.env.PROD && !ONESIGNAL_APP_ID) {
  window.addEventListener("load", async () => {
    try {
      const path = String(location.pathname || "").replace(/\/{2,}/g, "/");
      const pinSurface =
        window.__laundryOpsPinSurface ||
        path === "/pin" ||
        path.startsWith("/pin/") ||
        path === "/attendance" ||
        path.startsWith("/attendance/") ||
        path === "/kiosk" ||
        path.startsWith("/kiosk/");
      if (pinSurface) {
        const regs = await navigator.serviceWorker.getRegistrations();
        await Promise.all(regs.map((r) => r.unregister()));
        return;
      }

      const registration = await navigator.serviceWorker.register("/service-worker.js");

      const notifyUpdateReady = () => {
        window.dispatchEvent(new CustomEvent("washpro:update-ready"));
      };

      if (registration.waiting) {
        notifyUpdateReady();
      }

      registration.addEventListener("updatefound", () => {
        const newWorker = registration.installing;
        if (!newWorker) return;

        newWorker.addEventListener("statechange", () => {
          if (newWorker.state === "installed" && navigator.serviceWorker.controller) {
            notifyUpdateReady();
          }
        });
      });
    } catch (error) {
      console.error("Service worker registration failed:", error);
    }
  });
}
