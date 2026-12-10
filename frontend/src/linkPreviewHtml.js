/**
 * Link-preview tags for the HTML crawlers read before JavaScript runs.
 * iMessage, WhatsApp, and similar apps do not execute the page script.
 *
 * Azure Static Web Apps serves one index.html for the portal (`/`, `/login`,
 * `/management`). That file is stamped at build time:
 *   WASHPRO_VALIDATION_SITE=true → Washpro Portal
 *   otherwise → VeeWash Portal
 *
 * Attendance and Mobile PIN URLs include the company slug. Those routes are
 * rewritten to dedicated HTML shells so each company keeps its own title,
 * description, favicon, and preview image. The home-screen icon files and the
 * inline manifest script are left unchanged.
 */

export const WASHPRO_SITE_ORIGIN = "https://brave-ground-0020c3210.8.azurestaticapps.net";
export const VEEWASH_SITE_ORIGIN = "https://zealous-bay-0fb502610.4.azurestaticapps.net";

const PREVIEW_EDGE = "1200";

const COMPANIES = {
  washpro: {
    slug: "washpro",
    siteName: "Washpro",
    origin: WASHPRO_SITE_ORIGIN,
    favicon: "/icons/washpro-favicon-32-v3.png",
    icon192: "/icons/washpro-icon-192-v3.png",
    apple: "/icons/washpro-apple-touch-180-v3.png",
    imagePath: "/icons/link-preview-washpro-v1.png",
    imageAlt: "Washpro logo",
  },
  veewash: {
    slug: "veewash",
    siteName: "VeeWash",
    origin: VEEWASH_SITE_ORIGIN,
    favicon: "/icons/veewash-favicon-32-v2.png",
    icon192: "/icons/veewash-icon-192-v2.png",
    apple: "/icons/veewash-apple-touch-180-v2.png",
    imagePath: "/icons/link-preview-veewash-v1.png",
    imageAlt: "VeeWash logo",
  },
};

function surfaceCopy(company, surface) {
  const name = company.siteName;
  if (surface === "portal") {
    return {
      title: `${name} Portal`,
      description: `Sign in to the ${name} management portal.`,
      path: `/login/${company.slug}`,
    };
  }
  if (surface === "attendance") {
    return {
      title: `${name} Attendance`,
      description: `Clock in and out with the ${name} attendance PIN.`,
      path: `/attendance/${company.slug}`,
    };
  }
  return {
    title: `${name} Mobile Ops`,
    description: `${name} mobile operations for PIN access and daily work.`,
    path: `/pin/${company.slug}`,
  };
}

function buildSpec(companyKey, surface) {
  const company = COMPANIES[companyKey];
  const copy = surfaceCopy(company, surface);
  return {
    id: `${company.slug}-${surface}`,
    company: company.slug,
    surface,
    ...copy,
    siteName: company.siteName,
    favicon: company.favicon,
    icon192: company.icon192,
    apple: company.apple,
    imagePath: company.imagePath,
    imageAlt: company.imageAlt,
    pageUrl: `${company.origin}${copy.path}`,
    imageUrl: `${company.origin}${company.imagePath}`,
  };
}

export const LINK_PREVIEW_SPECS = {
  "washpro-portal": buildSpec("washpro", "portal"),
  "veewash-portal": buildSpec("veewash", "portal"),
  "washpro-attendance": buildSpec("washpro", "attendance"),
  "veewash-attendance": buildSpec("veewash", "attendance"),
  "washpro-mobile": buildSpec("washpro", "mobile"),
  "veewash-mobile": buildSpec("veewash", "mobile"),
};

export const LINK_PREVIEW_SHELLS = [
  { id: "washpro-portal", fileName: "link-previews/washpro-portal.html" },
  { id: "veewash-portal", fileName: "link-previews/veewash-portal.html" },
  { id: "washpro-attendance", fileName: "link-previews/washpro-attendance.html" },
  { id: "veewash-attendance", fileName: "link-previews/veewash-attendance.html" },
  { id: "washpro-mobile", fileName: "link-previews/washpro-mobile.html" },
  { id: "veewash-mobile", fileName: "link-previews/veewash-mobile.html" },
];

const BLOCK_START = "<!-- link-preview:start -->";
const BLOCK_END = "<!-- link-preview:end -->";
const BLOCK_RE = /<!-- link-preview:start -->[\s\S]*?<!-- link-preview:end -->/;

function esc(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;");
}

function meta(attr, key, content) {
  return `<meta ${attr}="${key}" content="${esc(content)}" />`;
}

function socialBlock(spec) {
  const tags = [
    meta("name", "description", spec.description),
    meta("property", "og:type", "website"),
    meta("property", "og:site_name", spec.siteName),
    meta("property", "og:title", spec.title),
    meta("property", "og:description", spec.description),
    meta("property", "og:url", spec.pageUrl),
    meta("property", "og:image", spec.imageUrl),
    meta("property", "og:image:secure_url", spec.imageUrl),
    meta("property", "og:image:type", "image/png"),
    meta("property", "og:image:width", PREVIEW_EDGE),
    meta("property", "og:image:height", PREVIEW_EDGE),
    meta("property", "og:image:alt", spec.imageAlt),
    meta("name", "twitter:card", "summary"),
    meta("name", "twitter:title", spec.title),
    meta("name", "twitter:description", spec.description),
    meta("name", "twitter:image", spec.imageUrl),
    meta("name", "twitter:image:alt", spec.imageAlt),
  ];
  return `${BLOCK_START}\n    ${tags.join("\n    ")}\n    ${BLOCK_END}`;
}

function replaceLinkHref(html, id, href) {
  const re = new RegExp(`(<link id="${id}"[^>]*href=")[^"]*(")`);
  if (!re.test(html)) throw new Error(`missing icon link ${id}`);
  return html.replace(re, `$1${href}$2`);
}

/** Stamp crawler metadata. Does not edit inline scripts or icon file bytes. */
export function applyLinkPreviewHtml(html, spec) {
  if (!spec?.title || !spec?.imageUrl) throw new Error("link preview spec is incomplete");
  let out = String(html || "");
  if (!/<title>[^<]*<\/title>/.test(out)) throw new Error("missing title");
  out = out.replace(/<title>[^<]*<\/title>/, `<title>${esc(spec.title)}</title>`);
  out = out.replace(
    /(<meta id="apple-app-title" name="apple-mobile-web-app-title" content=")[^"]*(")/,
    `$1${esc(spec.title)}$2`,
  );
  out = replaceLinkHref(out, "app-icon-svg", spec.favicon);
  out = replaceLinkHref(out, "app-icon-png", spec.icon192);
  out = replaceLinkHref(out, "app-icon-apple", spec.apple);
  const block = socialBlock(spec);
  if (BLOCK_RE.test(out)) {
    out = out.replace(BLOCK_RE, block);
  } else {
    const anchor = '<link id="app-icon-apple"';
    if (!out.includes(anchor)) throw new Error("missing apple icon link");
    out = out.replace(anchor, `${block}\n    ${anchor}`);
  }
  return out;
}

export function applyHostPortalHtml(html, { washpro = false } = {}) {
  const id = washpro ? "washpro-portal" : "veewash-portal";
  return applyLinkPreviewHtml(html, LINK_PREVIEW_SPECS[id]);
}

export function renderPreviewShells(indexHtml) {
  return LINK_PREVIEW_SHELLS.map((shell) => ({
    fileName: shell.fileName,
    id: shell.id,
    html: applyLinkPreviewHtml(indexHtml, LINK_PREVIEW_SPECS[shell.id]),
  }));
}

export function linkPreviewForPath(pathname) {
  let value = String(pathname || "/").split("?")[0].replace(/\/{2,}/g, "/");
  if (!value.startsWith("/")) value = `/${value}`;
  if (value.length > 1) value = value.replace(/\/$/, "");
  return Object.values(LINK_PREVIEW_SPECS).find((spec) => spec.path === value) || null;
}

export function previewShellForPath(pathname) {
  const spec = linkPreviewForPath(pathname);
  if (!spec) return "";
  const shell = LINK_PREVIEW_SHELLS.find((item) => item.id === spec.id);
  return shell ? shell.fileName : "";
}
