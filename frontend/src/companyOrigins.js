/** Browser origins for the two company frontends. Cutover stays off unless the build sets the flag. */

export const VEEWASH_WEB_ORIGIN = "https://zealous-bay-0fb502610.4.azurestaticapps.net";
export const WASHPRO_WEB_ORIGIN = "https://brave-ground-0020c3210.8.azurestaticapps.net";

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
