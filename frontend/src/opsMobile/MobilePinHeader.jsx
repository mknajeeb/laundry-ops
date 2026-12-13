import { getSavedUser } from "../api";
import { VEEWASH_LOGO_URL } from "../theme/veewashBrand";
import { WASHPRO_LOGO_SX, washproCompanyLogoSrc } from "./companyLogos";
import { resolveOrgLogoUrl } from "../utils/resolveOrgLogoUrl";
import { loadPinHubSession } from "../utils/pinHubSession";
import OpsLocaleToggle from "./OpsLocaleToggle";
import OpsTopBar from "./OpsTopBar";

function logoFor(slug, logoUrl) {
  const key = String(slug || "").toLowerCase();
  if (key === "veewash") return VEEWASH_LOGO_URL;
  const raw = logoUrl != null ? String(logoUrl).trim() : "";
  if (key === "washpro") return washproCompanyLogoSrc(raw, resolveOrgLogoUrl);
  if (raw) return resolveOrgLogoUrl(raw);
  return null;
}

/**
 * Shared header for authenticated mobile PIN screens.
 * Logo, employee name, language, and Lock stay in one row.
 */
export default function MobilePinHeader({
  title = "",
  onBack = null,
  onLock = null,
  backLabel = "Home",
  identity = "",
  logoSrc = null,
  organizationSlug = "",
}) {
  const hub = loadPinHubSession();
  const user = getSavedUser();
  const slug = organizationSlug || hub?.organization_slug || user?.organization_slug || "";
  const name =
    identity ||
    hub?.employee_name ||
    user?.display_name ||
    user?.username ||
    "";
  const logo = logoSrc || logoFor(slug, user?.organization_logo_url);
  const washpro = String(slug || "").toLowerCase() === "washpro";
  return (
    <OpsTopBar
      title={title}
      identity={name}
      logoSrc={logo}
      logoSx={washpro ? { ...WASHPRO_LOGO_SX, objectPosition: "left center" } : null}
      onBack={onBack}
      onLock={onLock}
      backLabel={backLabel}
      right={<OpsLocaleToggle />}
      sticky
    />
  );
}
