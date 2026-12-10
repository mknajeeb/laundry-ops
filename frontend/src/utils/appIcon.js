import { isWashproWebOrigin } from "../companyOrigins";

/** Default VeeWash home-screen / favicon set (versioned; replaces legacy LO mark). */
const DEFAULT_FAVICON = "/icons/veewash-favicon-32-v2.png";
const DEFAULT_PNG = "/icons/veewash-icon-192-v2.png";
const DEFAULT_APPLE = "/icons/veewash-apple-touch-180-v2.png";
const WASHPRO_FAVICON = "/icons/washpro-favicon-32-v3.png";
const WASHPRO_PNG = "/icons/washpro-icon-192-v3.png";
const WASHPRO_APPLE = "/icons/washpro-apple-touch-180-v3.png";

export function defaultAppIcons(origin = "") {
  if (isWashproWebOrigin(origin)) {
    return { favicon: WASHPRO_FAVICON, png: WASHPRO_PNG, apple: WASHPRO_APPLE };
  }
  return { favicon: DEFAULT_FAVICON, png: DEFAULT_PNG, apple: DEFAULT_APPLE };
}

/**
 * Home-screen and tab icons stay the prepared square company mark.
 * The uploaded organization logo is a wide transparent image. iOS stretches
 * that file into the square icon and paints the transparent area black.
 */
export function applyAppIconFromOrganizationLogo(_logoUrl) {
  if (typeof document === "undefined") return;

  const icons = defaultAppIcons(typeof window !== "undefined" ? window.location.origin : "");
  const svgEl = document.getElementById("app-icon-svg");
  const pngEl = document.getElementById("app-icon-png");
  const appleEl = document.getElementById("app-icon-apple");
  if (svgEl) {
    svgEl.href = icons.favicon;
    svgEl.type = "image/png";
  }
  if (pngEl) {
    pngEl.href = icons.png;
    pngEl.type = "image/png";
  }
  if (appleEl) appleEl.href = icons.apple;
}
