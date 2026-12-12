import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { buildPinLauncherTiles, shapeWashproPinHomeTiles } from "./buildPinLauncherTiles";
import { OpsLauncherSections } from "./OpsLauncherGrid";

const MESSAGE = "Clock in at the attendance kiosk first.";

const MODULES = [
  ["switch_role", "Role"],
  ["take_break", "Take a Break"],
  ["cleaning_tasks", "Tasks"],
  ["cleaning_task_review", "Task Review"],
  ["team_status", "Team Status"],
  ["ops_dashboard", "Dashboard"],
  ["issues", "Issues"],
  ["scan_chronology", "Scan Chronology"],
  ["payroll", "Payroll"],
  ["machines", "Machines"],
  ["revenue_cost", "Revenue / Cash"],
  ["checklist", "End-of-Day Checklist"],
  ["inventory", "Inventory"],
  ["checkout", "Checkout"],
  ["rush_checkout", "Rush Checkout"],
];

function featureMap(state) {
  const features = {};
  for (const [id] of MODULES) {
    if (state === "hidden") {
      features[id] = { id, allowed: false };
      continue;
    }
    const clockedIn = state === "enabled";
    features[id] = {
      id,
      allowed: true,
      clock_in_required: true,
      disabled: !clockedIn,
      hidden: false,
      blocked_reason: clockedIn ? null : "not_clocked_in",
      disabled_helper: clockedIn ? "" : MESSAGE,
    };
  }
  return features;
}

function renderMenu(slug, state) {
  const attendance = { clocked_in: state === "enabled", on_break: false };
  const tiles = shapeWashproPinHomeTiles(
    buildPinLauncherTiles({ features: featureMap(state), attendance }),
    { organizationSlug: slug, attendance },
  );
  return renderToStaticMarkup(createElement(OpsLauncherSections, { tiles }));
}

describe("rendered mobile launcher clock-in states", () => {
  for (const slug of ["washpro", "veewash"]) {
    it(`renders ${slug} authorized tiles disabled with the kiosk message when clocked out`, () => {
      const html = renderMenu(slug, "disabled");
      for (const [id, label] of MODULES) {
        if (slug === "washpro" && (id === "rush_checkout" || id === "clock")) continue;
        if (id === "rush_checkout" && slug === "washpro") continue;
        expect(html).toContain(label);
      }
      expect(html).toContain(MESSAGE);
      expect(html).toContain("disabled");
      if (slug === "veewash") expect(html).toContain("Rush Checkout");
      else expect(html).not.toContain("Rush Checkout");
    });

    it(`renders ${slug} authorized tiles enabled when the employee is clocked in`, () => {
      const html = renderMenu(slug, "enabled");
      expect(html).toContain("Checkout");
      expect(html).toContain("Tasks");
      expect(html).toContain("Machines");
      expect(html).toContain("Scan Chronology");
      expect(html).not.toContain(MESSAGE);
      if (slug === "veewash") expect(html).toContain("Rush Checkout");
      if (slug === "washpro") expect(html).not.toContain("Rush Checkout");
    });

    it(`hides ${slug} tiles that are not authorized`, () => {
      const html = renderMenu(slug, "hidden");
      expect(html).not.toContain("Checkout");
      expect(html).not.toContain("Rush Checkout");
      expect(html).not.toContain("Tasks");
      expect(html).not.toContain("Machines");
      expect(html).not.toContain("Scan Chronology");
      expect(html).not.toContain(MESSAGE);
    });
  }

  it("keeps Role enabled when its own clock-in requirement is off", () => {
    const attendance = { clocked_in: false, on_break: false };
    const tiles = shapeWashproPinHomeTiles(
      buildPinLauncherTiles({
        features: {
          switch_role: { allowed: true, clock_in_required: false },
          checkout: { allowed: true, clock_in_required: true, disabled: true, disabled_helper: MESSAGE },
        },
        attendance,
      }),
      { organizationSlug: "washpro", attendance },
    );
    expect(tiles.find((tile) => tile.id === "switch_role").disabled).toBeUndefined();
    const html = renderToStaticMarkup(createElement(OpsLauncherSections, { tiles }));
    expect(html).toContain("Role");
    expect(html).toContain("Checkout");
    expect(html).toContain(MESSAGE);
  });

  it("keeps Washpro break mode to Resume Work", () => {
    const attendance = { clocked_in: true, on_break: true };
    const tiles = shapeWashproPinHomeTiles(
      buildPinLauncherTiles({
        features: {
          resume_work: { allowed: true, label: "Resume Work" },
          checkout: { allowed: true },
          cleaning_tasks: { allowed: true },
        },
        attendance,
      }),
      { organizationSlug: "washpro", attendance },
    );
    const html = renderToStaticMarkup(createElement(OpsLauncherSections, { tiles }));
    expect(html).toContain("Resume Work");
    expect(html).not.toContain("Checkout");
    expect(html).not.toContain("Tasks");
  });
});
