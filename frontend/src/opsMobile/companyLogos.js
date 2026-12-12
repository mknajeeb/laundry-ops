import washproLogo from "../assets/Washpro.png";

/**
 * Original Washpro lockup already imported by the app header.
 * Reused here so the role screen does not get a second file or a redraw.
 */
export const WASHPRO_LOGO_SRC = washproLogo;

/** Same height on the role screen, the kiosk card, and the desktop clock picker. */
export const WASHPRO_LOGO_FRAME = {
  height: { xs: 72, sm: 84 },
  maxWidth: { xs: 104, sm: 120 },
};

export const WASHPRO_LOGO_SX = {
  ...WASHPRO_LOGO_FRAME,
  width: "auto",
  objectFit: "contain",
  objectPosition: "center",
  display: "block",
  backgroundColor: "transparent",
  flexShrink: 0,
};

function storedLogo(brandingLogoUrl) {
  return brandingLogoUrl != null && String(brandingLogoUrl).trim()
    ? String(brandingLogoUrl).trim()
    : "";
}

/**
 * Washpro company mark for role selection and the attendance kiosk.
 * A stored organization logo is used when it is not the VeeWash file
 * and not a square app-icon stand-in. Otherwise the original lockup is used.
 */
export function washproCompanyLogoSrc(brandingLogoUrl, resolve) {
  const stored = storedLogo(brandingLogoUrl);
  if (
    !stored ||
    /veewash/i.test(stored) ||
    /washpro-icon|washpro-mark|washpro-brand-source/i.test(stored)
  ) {
    return WASHPRO_LOGO_SRC;
  }
  return typeof resolve === "function" ? resolve(stored) : stored;
}
