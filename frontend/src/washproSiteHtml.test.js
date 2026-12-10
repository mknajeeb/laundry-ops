import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { defaultAppIcons } from "./utils/appIcon";
import {
  WASHPRO_SITE_ORIGIN,
  applyWashproValidationHtml,
} from "./washproSiteHtml";

const indexHtml = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "..", "index.html"),
  "utf8",
);

describe("Washpro validation HTML", () => {
  it("leaves the shared source tagged for the existing site", () => {
    expect(indexHtml).toContain("<title>Laundry Ops</title>");
    expect(indexHtml).toContain('href="/icons/veewash-apple-touch-180-v2.png"');
    expect(indexHtml).not.toContain('property="og:title"');
  });

  it("puts Washpro title, logo, and absolute preview URLs in the first HTML response", () => {
    const html = applyWashproValidationHtml(indexHtml);
    expect(html).toContain("<title>Washpro Mobile Ops</title>");
    expect(html).toContain('content="Washpro Mobile Ops"');
    expect(html).toContain(`href="${WASHPRO_SITE_ORIGIN}/icons/washpro-apple-touch-180-v2.png"`);
    expect(html).toContain(`href="${WASHPRO_SITE_ORIGIN}/icons/washpro-favicon-32-v2.png"`);
    expect(html).toContain('property="og:title" content="Washpro Mobile Ops"');
    expect(html).toContain('name="twitter:title" content="Washpro Mobile Ops"');
    expect(html).toContain(`property="og:image" content="${WASHPRO_SITE_ORIGIN}/icons/washpro-og.png"`);
    expect(html).not.toContain('id="app-icon-apple" rel="apple-touch-icon" href="/icons/veewash-apple-touch-180-v2.png"');
    expect(applyWashproValidationHtml(html).match(/property="og:title"/g)).toHaveLength(1);
  });

  it("keeps VeeWash icons on the original origin and Washpro icons on the new origin", () => {
    expect(defaultAppIcons("https://zealous-bay-0fb502610.4.azurestaticapps.net").apple).toBe(
      "/icons/veewash-apple-touch-180-v2.png",
    );
    expect(defaultAppIcons(WASHPRO_SITE_ORIGIN).apple).toBe("/icons/washpro-apple-touch-180-v2.png");
  });
});
