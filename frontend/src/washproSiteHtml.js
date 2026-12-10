/** Washpro portal HTML. The shared source file stays the VeeWash template until build. */

export {
  WASHPRO_SITE_ORIGIN,
  applyHostPortalHtml,
  applyLinkPreviewHtml,
  LINK_PREVIEW_SPECS,
} from "./linkPreviewHtml.js";

import { LINK_PREVIEW_SPECS, applyLinkPreviewHtml } from "./linkPreviewHtml.js";

export const WASHPRO_SITE_TITLE = LINK_PREVIEW_SPECS["washpro-portal"].title;
export const WASHPRO_SITE_DESCRIPTION = LINK_PREVIEW_SPECS["washpro-portal"].description;

/** Index.html for the Washpro Static Web App. Link previews do not run the page script. */
export function applyWashproValidationHtml(html) {
  return applyLinkPreviewHtml(html, LINK_PREVIEW_SPECS["washpro-portal"]);
}
