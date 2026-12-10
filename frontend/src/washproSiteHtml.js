/** Static HTML for the Washpro validation site. The default build leaves VeeWash tags unchanged. */

export const WASHPRO_SITE_ORIGIN = "https://brave-ground-0020c3210.8.azurestaticapps.net";
export const WASHPRO_SITE_TITLE = "Washpro Mobile Ops";
export const WASHPRO_SITE_DESCRIPTION =
  "Washpro mobile operations for PIN access, attendance, and daily work.";

const ICON = {
  favicon: `${WASHPRO_SITE_ORIGIN}/icons/washpro-favicon-32-v2.png`,
  png: `${WASHPRO_SITE_ORIGIN}/icons/washpro-icon-192-v2.png`,
  apple: `${WASHPRO_SITE_ORIGIN}/icons/washpro-apple-touch-180-v2.png`,
  image: `${WASHPRO_SITE_ORIGIN}/icons/washpro-og.png`,
};

function meta(attr, key, content) {
  return `<meta ${attr}="${key}" content="${content}" />`;
}

export function washproSocialMeta() {
  return [
    meta("name", "description", WASHPRO_SITE_DESCRIPTION),
    meta("property", "og:type", "website"),
    meta("property", "og:site_name", WASHPRO_SITE_TITLE),
    meta("property", "og:title", WASHPRO_SITE_TITLE),
    meta("property", "og:description", WASHPRO_SITE_DESCRIPTION),
    meta("property", "og:url", `${WASHPRO_SITE_ORIGIN}/`),
    meta("property", "og:image", ICON.image),
    meta("property", "og:image:secure_url", ICON.image),
    meta("property", "og:image:type", "image/png"),
    meta("property", "og:image:width", "1200"),
    meta("property", "og:image:height", "1200"),
    meta("name", "twitter:card", "summary"),
    meta("name", "twitter:title", WASHPRO_SITE_TITLE),
    meta("name", "twitter:description", WASHPRO_SITE_DESCRIPTION),
    meta("name", "twitter:image", ICON.image),
  ].join("\n    ");
}

/** Rewrite the initial HTML response. Link previews do not run the page script. */
export function applyWashproValidationHtml(html) {
  let out = String(html || "");
  out = out.replace("<title>Laundry Ops</title>", `<title>${WASHPRO_SITE_TITLE}</title>`);
  out = out.replace(
    '<meta id="apple-app-title" name="apple-mobile-web-app-title" content="Laundry Ops" />',
    `<meta id="apple-app-title" name="apple-mobile-web-app-title" content="${WASHPRO_SITE_TITLE}" />`,
  );
  out = out.replace(
    '<meta name="theme-color" content="#16192b" />',
    '<meta name="theme-color" content="#2d3d9c" />',
  );
  out = out.replace(
    'id="app-icon-svg" rel="icon" href="/icons/veewash-favicon-32-v2.png"',
    `id="app-icon-svg" rel="icon" href="${ICON.favicon}"`,
  );
  out = out.replace(
    'id="app-icon-png" rel="icon" type="image/png" sizes="192x192" href="/icons/veewash-icon-192-v2.png"',
    `id="app-icon-png" rel="icon" type="image/png" sizes="192x192" href="${ICON.png}"`,
  );
  out = out.replace(
    'id="app-icon-apple" rel="apple-touch-icon" href="/icons/veewash-apple-touch-180-v2.png"',
    `id="app-icon-apple" rel="apple-touch-icon" href="${ICON.apple}"`,
  );
  if (!out.includes('property="og:title"')) {
    out = out.replace(
      '<link id="app-icon-apple"',
      `${washproSocialMeta()}\n    <link id="app-icon-apple"`,
    );
  }
  return out;
}
