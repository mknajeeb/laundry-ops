/** Browser origins for the two company frontends. Cutover stays off unless the build sets the flag. */

export const VEEWASH_WEB_ORIGIN = "https://zealous-bay-0fb502610.4.azurestaticapps.net";
export const WASHPRO_WEB_ORIGIN = "https://brave-ground-0020c3210.8.azurestaticapps.net";
export const VEEWASH_ONESIGNAL_APP_ID = "b7b691a5-e8ba-49c0-a8f1-2ce56b9a17f9";
export const WASHPRO_ONESIGNAL_APP_ID = "d72b4e3c-ca14-4558-ac3f-85b61bbe2e4c";

function cleanOrigin(value) {
  return String(value || "").trim().replace(/\/$/, "");
}

export function washproOriginCutoverEnabled() {
  const flag = import.meta.env.VITE_WASHPRO_ORIGIN_CUTOVER;
  return flag === "true" || flag === "1";
}

export function companyWebOrigin(slug, currentOrigin = "") {
  const clean = String(slug || "").trim().toLowerCase();
  if (clean === "washpro" && washproOriginCutoverEnabled()) {
    return cleanOrigin(import.meta.env.VITE_WASHPRO_WEB_ORIGIN) || WASHPRO_WEB_ORIGIN;
  }
  if (clean === "veewash") {
    const configured = cleanOrigin(import.meta.env.VITE_VEEWASH_WEB_ORIGIN);
    if (configured && washproOriginCutoverEnabled()) return configured;
  }
  return cleanOrigin(currentOrigin || (typeof window !== "undefined" ? window.location.origin : ""));
}

export function companyAbsoluteUrl(slug, path, currentOrigin) {
  const origin = companyWebOrigin(slug, currentOrigin);
  if (!origin) return "";
  const suffix = String(path || "").startsWith("/") ? String(path) : `/${path}`;
  return `${origin}${suffix}`;
}

export function isWashproWebOrigin(origin) {
  const here = cleanOrigin(origin);
  const expected = cleanOrigin(import.meta.env.VITE_WASHPRO_WEB_ORIGIN) || WASHPRO_WEB_ORIGIN;
  return Boolean(here) && here === expected;
}

export function isVeeWashWebOrigin(origin) {
  const here = cleanOrigin(origin);
  const expected = cleanOrigin(import.meta.env.VITE_VEEWASH_WEB_ORIGIN) || VEEWASH_WEB_ORIGIN;
  return Boolean(here) && here === expected;
}

function barePath(pathname) {
  const path = String(pathname || "/").replace(/\/+$/, "");
  return path || "/";
}

/** Company locked to this host for employee PIN and attendance. Empty on any other host. */
export function dedicatedEmployeeSlug(origin, pathname = "/") {
  if (isWashproWebOrigin(origin)) return "washpro";
  if (!isVeeWashWebOrigin(origin)) return "";
  const path = barePath(pathname);
  if (
    path === "/pin" ||
    path === "/attendance" ||
    path === "/attendance/role" ||
    path === "/attendance/maintenance"
  ) {
    return "veewash";
  }
  return "";
}

/** The Washpro origin initializes only its own verified app. It never falls back to VeeWash. */
export function onesignalAppIdForOrigin(configuredId, origin = "") {
  if (!isWashproWebOrigin(origin)) return String(configuredId || "");
  const dedicated = String(import.meta.env.VITE_ONESIGNAL_APP_ID_WASHPRO || "");
  return dedicated === WASHPRO_ONESIGNAL_APP_ID ? dedicated : "";
}

/** On the Washpro host, open that company's own PIN, login, or attendance page. */
export function washproHostEntry(location, options = {}) {
  if (!location || !isWashproWebOrigin(location.origin)) return "";
  const path = barePath(location.pathname);
  // A signed-in admin portal stays on the app home. Anonymous visitors still open the PIN hub.
  if (path === "/" && options.signedIn) return "";
  if (path === "/" || path === "/pin") return "/pin/washpro";
  if (path === "/login") return "/login/washpro";
  if (path === "/attendance") return "/attendance/washpro";
  if (path === "/attendance/role") return "/attendance/role/washpro";
  if (path === "/attendance/maintenance") return "/attendance/maintenance/washpro";
  const pin = path.match(/^\/pin\/([^/]+)$/i);
  if (pin && pin[1].toLowerCase() !== "washpro") return "/pin/washpro";
  const login = path.match(/^\/login\/([^/]+)$/i);
  if (login) {
    const slug = login[1].toLowerCase();
    if (slug !== "washpro" && slug !== "platform") return "/login/washpro";
  }
  const attendance = path.match(/^\/attendance\/([^/]+)$/i);
  if (attendance) {
    const slug = attendance[1].toLowerCase();
    const reserved = new Set(["role", "maintenance", "lost-found", "cleaning-tasks", "training"]);
    if (!reserved.has(slug) && slug !== "washpro") return "/attendance/washpro";
  }
  return "";
}

/** Bare employee routes on the VeeWash host use VeeWash. Explicit Washpro bookmarks stay. */
export function veewashEmployeeEntry(location) {
  if (!location || !isVeeWashWebOrigin(location.origin)) return "";
  const path = barePath(location.pathname);
  if (path === "/pin") return "/pin/veewash";
  if (path === "/attendance") return "/attendance/veewash";
  if (path === "/attendance/role") return "/attendance/role/veewash";
  if (path === "/attendance/maintenance") return "/attendance/maintenance/veewash";
  return "";
}

export function dedicatedHostEntry(location, options) {
  return washproHostEntry(location, options) || veewashEmployeeEntry(location);
}

/** Old Washpro PIN bookmarks move only after the cutover flag is on, and only from the VeeWash origin. */
export function legacyWashproPinRedirectTarget(location = typeof window !== "undefined" ? window.location : null) {
  if (!washproOriginCutoverEnabled() || !location) return "";
  const here = cleanOrigin(location.origin);
  const oldOrigin = cleanOrigin(import.meta.env.VITE_VEEWASH_WEB_ORIGIN) || VEEWASH_WEB_ORIGIN;
  const nextOrigin = cleanOrigin(import.meta.env.VITE_WASHPRO_WEB_ORIGIN) || WASHPRO_WEB_ORIGIN;
  if (!here || here !== oldOrigin || here === nextOrigin) return "";
  const path = String(location.pathname || "");
  if (path !== "/pin/washpro" && !path.startsWith("/pin/washpro/")) return "";
  return `${nextOrigin}${path}${location.search || ""}`;
}
