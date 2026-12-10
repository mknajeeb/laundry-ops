import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  LINK_PREVIEW_SPECS,
  VEEWASH_SITE_ORIGIN,
  WASHPRO_SITE_ORIGIN,
  applyHostPortalHtml,
  applyLinkPreviewHtml,
  linkPreviewForPath,
  renderPreviewShells,
} from "./linkPreviewHtml";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const indexHtml = readFileSync(join(root, "index.html"), "utf8");
const swa = JSON.parse(readFileSync(join(root, "staticwebapp.config.json"), "utf8"));

const HOME_SCREEN_ICONS = {
  "public/icons/washpro-apple-touch-180-v3.png":
    "c2cc9c1601c544df48cda774ef080ea5b66f73113bfa1c8d48309f4e089e6960",
  "public/icons/washpro-icon-192-v3.png":
    "7c05015b9657ed994fee29b9e4ef784a159f647062fbe0c889d1f80fe83c8917",
  "public/icons/washpro-favicon-32-v3.png":
    "41966aa4046a8fa207421ab3a0ff38b5237ef568b5769939f1eb851dcf8a360d",
  "public/icons/veewash-apple-touch-180-v2.png":
    "0334d4ebf4f2d305782f131234540bf714cdd88283a4b7b344c524a9213e9448",
  "public/icons/veewash-icon-192-v2.png":
    "5821cad12d447f82869975b9a7d33bb950a2cc256a3d3f0ce5073023324e0718",
  "public/icons/veewash-favicon-32-v2.png":
    "4c5798cb7b5ce46aa4412fc10fe7b6210c9060c1613d5716553bb9a1d461964b",
};

function scripts(html) {
  return [...html.matchAll(/<script\b[\s\S]*?<\/script>/g)].map((match) => match[0]).join("\n");
}

function crawlerVisible(html) {
  const title = html.match(/<title>[^<]*<\/title>/)?.[0] || "";
  const links = [...html.matchAll(/<link id="app-icon-[^>]*>/g)].map((match) => match[0]).join("\n");
  const block = html.match(/<!-- link-preview:start -->[\s\S]*?<!-- link-preview:end -->/)?.[0] || "";
  const apple = html.match(/<meta id="apple-app-title"[^>]*>/)?.[0] || "";
  return `${title}\n${apple}\n${links}\n${block}`;
}

function pngInfo(relativePath) {
  const buf = readFileSync(join(root, relativePath));
  return {
    width: buf.readUInt32BE(16),
    height: buf.readUInt32BE(20),
    colorType: buf[25],
  };
}

describe("link preview HTML", () => {
  it("keeps the source template free of crawler tags and leaves the home-screen script intact", () => {
    expect(indexHtml).toContain("<title>Laundry Ops</title>");
    expect(indexHtml).not.toContain("og:title");
    for (const spec of Object.values(LINK_PREVIEW_SPECS)) {
      const html = applyLinkPreviewHtml(indexHtml, spec);
      expect(scripts(html)).toBe(scripts(indexHtml));
      expect(html.match(/property="og:title"/g)).toHaveLength(1);
      expect(applyLinkPreviewHtml(html, spec).match(/property="og:title"/g)).toHaveLength(1);
    }
  });

  it("stamps each company and entry point into the first HTML response", () => {
    const expected = {
      "washpro-portal": ["Washpro Portal", `${WASHPRO_SITE_ORIGIN}/login/washpro`, "link-preview-washpro-v1.png"],
      "veewash-portal": ["VeeWash Portal", `${VEEWASH_SITE_ORIGIN}/login/veewash`, "link-preview-veewash-v1.png"],
      "washpro-attendance": ["Washpro Attendance", `${WASHPRO_SITE_ORIGIN}/attendance/washpro`, "link-preview-washpro-v1.png"],
      "veewash-attendance": ["VeeWash Attendance", `${VEEWASH_SITE_ORIGIN}/attendance/veewash`, "link-preview-veewash-v1.png"],
      "washpro-mobile": ["Washpro Mobile Ops", `${WASHPRO_SITE_ORIGIN}/pin/washpro`, "link-preview-washpro-v1.png"],
      "veewash-mobile": ["VeeWash Mobile Ops", `${VEEWASH_SITE_ORIGIN}/pin/veewash`, "link-preview-veewash-v1.png"],
    };
    for (const [id, [title, pageUrl, imageName]] of Object.entries(expected)) {
      const visible = crawlerVisible(applyLinkPreviewHtml(indexHtml, LINK_PREVIEW_SPECS[id]));
      const origin = pageUrl.startsWith(WASHPRO_SITE_ORIGIN) ? WASHPRO_SITE_ORIGIN : VEEWASH_SITE_ORIGIN;
      expect(visible).toContain(`<title>${title}</title>`);
      expect(visible).toContain(`property="og:title" content="${title}"`);
      expect(visible).toContain(`name="twitter:title" content="${title}"`);
      expect(visible).toContain(`name="twitter:card" content="summary"`);
      expect(visible).toContain(`property="og:url" content="${pageUrl}"`);
      expect(visible).toContain(`property="og:image" content="${origin}/icons/${imageName}"`);
      expect(visible).toContain(`name="twitter:image" content="${origin}/icons/${imageName}"`);
      expect(visible).not.toContain(`href="/icons/${imageName}"`);
      expect(visible).toContain('property="og:image:width" content="1200"');
      expect(visible).toContain('property="og:image:height" content="1200"');
      expect(visible).not.toContain("Laundry Ops");
      expect(visible).not.toContain("washpro-og.png");
    }
  });

  it("never lets one company inherit the other company's preview", () => {
    for (const spec of Object.values(LINK_PREVIEW_SPECS)) {
      const visible = crawlerVisible(applyLinkPreviewHtml(indexHtml, spec)).toLowerCase();
      if (spec.company === "washpro") {
        expect(visible).not.toContain("veewash");
        expect(visible).toContain("/icons/washpro-apple-touch-180-v3.png");
      } else {
        expect(visible).not.toContain("washpro");
        expect(visible).toContain("/icons/veewash-apple-touch-180-v2.png");
      }
    }
  });

  it("uses the host build for the portal index and shells for slug routes", () => {
    expect(crawlerVisible(applyHostPortalHtml(indexHtml, { washpro: true }))).toContain("Washpro Portal");
    expect(crawlerVisible(applyHostPortalHtml(indexHtml, { washpro: false }))).toContain("VeeWash Portal");
    const shells = renderPreviewShells(applyHostPortalHtml(indexHtml, { washpro: false }));
    expect(shells.map((shell) => shell.fileName)).toEqual([
      "link-previews/washpro-portal.html",
      "link-previews/veewash-portal.html",
      "link-previews/washpro-attendance.html",
      "link-previews/veewash-attendance.html",
      "link-previews/washpro-mobile.html",
      "link-previews/veewash-mobile.html",
    ]);
    const washproMobile = shells.find((shell) => shell.id === "washpro-mobile").html;
    expect(crawlerVisible(washproMobile)).toContain("Washpro Mobile Ops");
    expect(crawlerVisible(washproMobile).toLowerCase()).not.toContain("veewash");
    expect(linkPreviewForPath("/pin/washpro/").id).toBe("washpro-mobile");
    expect(linkPreviewForPath("/attendance/veewash").title).toBe("VeeWash Attendance");
    expect(linkPreviewForPath("/management")).toBeNull();
    expect(linkPreviewForPath("/")).toBeNull();
  });

  it("serves slug previews before the SPA fallback and keeps portal routes on index.html", () => {
    const routes = swa.routes.map((route) => route.route);
    const pinFallback = routes.indexOf("/pin/*");
    for (const route of ["/pin/washpro", "/pin/veewash", "/attendance/washpro", "/attendance/veewash", "/login/washpro", "/login/veewash"]) {
      expect(routes.indexOf(route)).toBeGreaterThanOrEqual(0);
      expect(routes.indexOf(route)).toBeLessThan(pinFallback);
    }
    const byRoute = Object.fromEntries(swa.routes.map((route) => [route.route, route.rewrite || ""]));
    expect(byRoute["/pin/washpro"]).toBe("/link-previews/washpro-mobile.html");
    expect(byRoute["/pin/veewash"]).toBe("/link-previews/veewash-mobile.html");
    expect(byRoute["/attendance/washpro"]).toBe("/link-previews/washpro-attendance.html");
    expect(byRoute["/attendance/veewash"]).toBe("/link-previews/veewash-attendance.html");
    expect(byRoute["/login/washpro"]).toBe("/link-previews/washpro-portal.html");
    expect(byRoute["/login/veewash"]).toBe("/link-previews/veewash-portal.html");
    expect(byRoute["/login"]).toBe("/index.html");
    expect(byRoute["/management"]).toBe("/index.html");
    expect(byRoute["/management/*"]).toBe("/index.html");
    expect(swa.navigationFallback.rewrite).toBe("/index.html");
    expect(swa.navigationFallback.exclude).toContain("/link-previews/*");
    expect(swa.navigationFallback.exclude).toContain("/icons/*");
  });

  it("publishes opaque white preview images and does not replace home-screen icons", () => {
    for (const [file, sha] of Object.entries(HOME_SCREEN_ICONS)) {
      const bytes = readFileSync(join(root, file));
      expect(createHash("sha256").update(bytes).digest("hex")).toBe(sha);
    }
    for (const file of [
      "public/icons/link-preview-washpro-v1.png",
      "public/icons/link-preview-veewash-v1.png",
    ]) {
      const info = pngInfo(file);
      expect(info).toEqual({ width: 1200, height: 1200, colorType: 2 });
    }
  });
});
