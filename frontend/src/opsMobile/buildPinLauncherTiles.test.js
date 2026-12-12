import { describe, expect, it } from "vitest";
import {
  buildPinLauncherTiles,
  clockTileLabel,
  CLOCK_DISABLED_HELPER,
  ROLE_CLOCK_IN_FIRST_MESSAGE,
  isClockAllowedFromHub,
  shapeWashproPinHomeTiles,
} from "./buildPinLauncherTiles";

describe("clockTileLabel", () => {
  it("uses reliable clocked state only", () => {
    expect(clockTileLabel({ clocked_in: false })).toBe("Clock In");
    expect(clockTileLabel({ clocked_in: true })).toBe("Clock Out");
    expect(clockTileLabel({})).toBe("Clock");
    expect(clockTileLabel({ clocked_in: null })).toBe("Clock");
    expect(clockTileLabel(null)).toBe("Clock");
  });
});

describe("isClockAllowedFromHub", () => {
  it("defaults on when field is absent", () => {
    expect(isClockAllowedFromHub({})).toBe(true);
    expect(isClockAllowedFromHub(null)).toBe(true);
    expect(isClockAllowedFromHub({ allow_clock_from_hub: true })).toBe(true);
    expect(isClockAllowedFromHub({ allow_clock_from_hub: false })).toBe(false);
  });
});

describe("buildPinLauncherTiles", () => {
  it("shows Issues with an outstanding count only when the hub allows it", () => {
    const tiles = buildPinLauncherTiles({
      features: {
        issues: { allowed: true, outstanding: 4 },
        team_status: { allowed: true },
      },
      attendance: { clocked_in: true },
    });
    const issues = tiles.find((tile) => tile.id === "issues");
    expect(issues?.label).toBe("Issues");
    expect(issues?.badge).toBe(4);
    expect(issues?.group).toBe("management");
    expect(tiles.find((tile) => tile.id === "team_status")?.group).toBe("work");
    expect(tiles.find((tile) => tile.id === "clock")?.group).toBe("attendance");
    const hidden = buildPinLauncherTiles({
      features: { issues: { allowed: false, outstanding: 9 } },
      attendance: { clocked_in: true },
    });
    expect(hidden.some((tile) => tile.id === "issues")).toBe(false);
  });

  it("puts Clock last; disables when allow_clock_from_hub is false", () => {
    const enabled = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: true },
        checklist: { allowed: true },
        inventory: { allowed: true },
      },
      featureOrder: ["switch_role", "checklist", "inventory"],
      attendance: { shared_device_enabled: true, clocked_in: false, on_break: false },
    });
    expect(enabled.map((t) => t.id)).toEqual(["switch_role", "checklist", "inventory", "clock"]);
    expect(enabled.find((t) => t.id === "clock")?.label).toBe("Clock In");
    expect(enabled.find((t) => t.id === "clock")?.disabled).toBe(false);

    const disabled = buildPinLauncherTiles({
      features: { inventory: { allowed: true } },
      attendance: {
        shared_device_enabled: true,
        allow_clock_from_hub: false,
        clocked_in: false,
      },
    });
    const clock = disabled.find((t) => t.id === "clock");
    expect(clock.disabled).toBe(true);
    expect(clock.disabledHelper).toBe(CLOCK_DISABLED_HELPER);
    expect(disabled.map((t) => t.id)).toEqual(["inventory", "clock"]);
  });

  it("keeps Clock visible even when shared-device attendance is off", () => {
    const tiles = buildPinLauncherTiles({
      features: { inventory: { allowed: true } },
      attendance: { shared_device_enabled: false, clocked_in: false },
    });
    expect(tiles.map((t) => t.id)).toEqual(["inventory", "clock"]);
  });

  it("shows Role when allowed even if clocked out (requiresClockIn)", () => {
    const out = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: true, requires_clock_in: true },
        checklist: { allowed: false },
        inventory: { allowed: false },
      },
      attendance: { shared_device_enabled: true, clocked_in: false },
    });
    expect(out.map((t) => t.id)).toEqual(["switch_role", "clock"]);
    expect(out.find((t) => t.id === "switch_role")?.requiresClockIn).toBe(true);
    expect(ROLE_CLOCK_IN_FIRST_MESSAGE).toMatch(/shared attendance tablet/i);
  });

  it("hides Role when not allowed", () => {
    const tiles = buildPinLauncherTiles({
      features: { switch_role: { allowed: false }, inventory: { allowed: true } },
      attendance: { shared_device_enabled: true, clocked_in: true },
    });
    expect(tiles.map((t) => t.id)).toEqual(["inventory", "clock"]);
  });

  it("shows Revenue / Cash when allowed (Hang Dry is inside that flow)", () => {
    const tiles = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: true },
        revenue_cost: { allowed: true },
        hang_dry: { allowed: true },
      },
      attendance: { clocked_in: true, allow_clock_from_hub: true },
    });
    expect(tiles.map((t) => t.id)).toEqual(["switch_role", "revenue_cost", "clock"]);
    expect(tiles.find((t) => t.id === "revenue_cost")?.label).toBe("Revenue / Cash");
    expect(tiles.find((t) => t.id === "hang_dry")).toBeUndefined();
  });

  it("hides Revenue / Cash when not allowed", () => {
    const tiles = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: true },
        revenue_cost: { allowed: false },
        hang_dry: { allowed: false },
      },
      attendance: { clocked_in: true },
    });
    expect(tiles.map((t) => t.id)).toEqual(["switch_role", "clock"]);
  });

  it("disables Tasks tile when checklist is not assigned today", () => {
    const tiles = buildPinLauncherTiles({
      features: {
        checklist: {
          allowed: true,
          disabled: true,
          disabled_helper: "No maintenance checklist assigned today.",
        },
        inventory: { allowed: false },
      },
      attendance: { shared_device_enabled: true, clocked_in: false, allow_clock_from_hub: true },
    });
    const tasks = tiles.find((t) => t.id === "checklist");
    expect(tasks?.disabled).toBe(true);
    expect(tasks?.disabledHelper).toBe("No maintenance checklist assigned today.");
    expect(tiles.map((t) => t.id)).toEqual(["checklist", "clock"]);
  });

  it("shows Take a Break when working; Resume Work when on break (hides Role)", () => {
    const working = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: true },
        take_break: { allowed: true, label: "Take a Break" },
      },
      attendance: { clocked_in: true, on_break: false },
    });
    expect(working.map((t) => t.id)).toEqual(["switch_role", "take_break", "clock"]);

    const onBreak = buildPinLauncherTiles({
      features: {
        switch_role: { allowed: false, hidden: true, blocked_reason: "on_break" },
        resume_work: { allowed: true, label: "Resume Work", resume_from_break: true },
      },
      attendance: { clocked_in: true, on_break: true },
    });
    expect(onBreak.map((t) => t.id)).toEqual(["resume_work"]);
    expect(onBreak.find((t) => t.id === "resume_work")?.resumeFromBreak).toBe(true);
    expect(onBreak.find((t) => t.id === "switch_role")).toBeUndefined();
    expect(onBreak.find((t) => t.id === "take_break")).toBeUndefined();
    expect(onBreak.find((t) => t.id === "clock")).toBeUndefined();
  });
});

describe("shapeWashproPinHomeTiles", () => {
  const features = {
    switch_role: { allowed: true },
    take_break: { allowed: true },
    machines: { allowed: true },
    checkout: { allowed: true },
    rush_checkout: { allowed: true },
    inventory: { allowed: true },
  };

  it("keeps VeeWash clock, machines, and role tiles", () => {
    const tiles = buildPinLauncherTiles({
      features,
      attendance: { clocked_in: true, on_break: false, allow_clock_from_hub: true },
    });
    const shaped = shapeWashproPinHomeTiles(tiles, {
      organizationSlug: "veewash",
      attendance: { clocked_in: true },
    });
    expect(shaped.map((tile) => tile.id)).toEqual(tiles.map((tile) => tile.id));
    expect(shaped.map((tile) => tile.id)).toContain("clock");
    expect(shaped.map((tile) => tile.id)).toContain("switch_role");
  });

  it("shows only Take a Break and one Checkout tile when both lanes are allowed", () => {
    const tiles = buildPinLauncherTiles({
      features,
      attendance: { clocked_in: true, on_break: false, allow_clock_from_hub: true },
    });
    const shaped = shapeWashproPinHomeTiles(tiles, {
      organizationSlug: "washpro",
      attendance: { clocked_in: true, on_break: false },
    });
    expect(shaped.map((tile) => tile.id)).toEqual([
      "switch_role",
      "take_break",
      "machines",
      "inventory",
      "checkout",
    ]);
    expect(shaped.map((tile) => tile.id)).not.toContain("clock");
    expect(shaped.map((tile) => tile.id)).not.toContain("rush_checkout");
  });

  it("opens the only authorized checkout lane directly", () => {
    const rushOnly = buildPinLauncherTiles({
      features: { rush_checkout: { allowed: true }, take_break: { allowed: true } },
      attendance: { clocked_in: true, on_break: false },
    });
    expect(
      shapeWashproPinHomeTiles(rushOnly, {
        organizationSlug: "washpro",
        attendance: { clocked_in: true, on_break: false },
      }).map((tile) => tile.id)
    ).toEqual(["take_break", "checkout"]);

    const neither = buildPinLauncherTiles({
      features: { take_break: { allowed: true } },
      attendance: { clocked_in: true, on_break: false },
    });
    expect(
      shapeWashproPinHomeTiles(neither, {
        organizationSlug: "washpro",
        attendance: { clocked_in: true, on_break: false },
      }).map((tile) => tile.id)
    ).toEqual(["take_break"]);
  });

  it("offers End Break only while on break and keeps Take a Break visible but unavailable while clocked out", () => {
    const onBreak = buildPinLauncherTiles({
      features: {
        resume_work: { allowed: true },
        checkout: { allowed: true },
        rush_checkout: { allowed: true },
      },
      attendance: { clocked_in: true, on_break: true },
    });
    const ended = shapeWashproPinHomeTiles(onBreak, {
      organizationSlug: "washpro",
      attendance: { clocked_in: true, on_break: true },
    });
    expect(ended.map((tile) => tile.id)).toEqual(["resume_work"]);
    expect(ended[0].label).toBe("End Break / Resume Work");

    const out = buildPinLauncherTiles({
      features: { take_break: { allowed: true }, checkout: { allowed: true } },
      attendance: { clocked_in: false, on_break: false },
    });
    const clockedOut = shapeWashproPinHomeTiles(out, {
      organizationSlug: "washpro",
      attendance: { clocked_in: false },
    });
    expect(clockedOut.map((tile) => tile.id)).toEqual(["take_break", "checkout"]);
    expect(clockedOut[0].disabled).toBe(true);
    expect(clockedOut[0].disabledHelper).toContain("Clock in");
  });

  it("keeps Checkout visible but disabled when clock-in is required and the employee is clocked out", () => {
    const message = "Clock in at the attendance kiosk first.";
    const features = {
      take_break: { allowed: true, disabled: true, disabled_helper: message },
      cleaning_tasks: { allowed: true, clock_in_required: true, disabled: true, disabled_helper: message },
      checkout: { allowed: true, clock_in_required: true, disabled: true, disabled_helper: message },
      rush_checkout: { allowed: true, clock_in_required: true, disabled: true, disabled_helper: message },
    };
    for (const slug of ["washpro", "veewash"]) {
      const shaped = shapeWashproPinHomeTiles(
        buildPinLauncherTiles({ features, attendance: { clocked_in: false, on_break: false } }),
        { organizationSlug: slug, attendance: { clocked_in: false, on_break: false } },
      );
      const checkout = shaped.find((tile) => tile.id === "checkout");
      const tasks = shaped.find((tile) => tile.id === "cleaning_tasks");
      expect(checkout.disabled).toBe(true);
      expect(checkout.disabledHelper).toBe(message);
      expect(tasks.disabled).toBe(true);
      expect(tasks.disabledHelper).toBe(message);
      if (slug === "veewash") {
        expect(shaped.find((tile) => tile.id === "rush_checkout").disabled).toBe(true);
      } else {
        expect(shaped.find((tile) => tile.id === "rush_checkout")).toBeUndefined();
      }
    }
    const clockedIn = shapeWashproPinHomeTiles(
      buildPinLauncherTiles({
        features: {
          checkout: { allowed: true, clock_in_required: true },
          rush_checkout: { allowed: true, clock_in_required: true },
          cleaning_tasks: { allowed: true, clock_in_required: true },
        },
        attendance: { clocked_in: true, on_break: false },
      }),
      { organizationSlug: "washpro", attendance: { clocked_in: true, on_break: false } },
    );
    expect(clockedIn.find((tile) => tile.id === "checkout").disabled).toBeUndefined();
    expect(clockedIn.find((tile) => tile.id === "cleaning_tasks").disabled).toBeUndefined();
  });

  it("keeps Report Issue and does not add Rush when only standard checkout is allowed", () => {
    const tiles = [
      { id: "take_break", label: "Take a Break" },
      { id: "lost_found_report", label: "Report Issue", disabled: true, disabledHelper: "Issues are turned off for this company." },
      { id: "checkout", label: "Checkout" },
      { id: "rush_checkout", label: "Rush Checkout", disabled: true },
    ];
    const shaped = shapeWashproPinHomeTiles(tiles, {
      organizationSlug: "washpro",
      attendance: { clocked_in: true, on_break: false },
    });
    expect(shaped.map((tile) => tile.id)).toEqual(["take_break", "lost_found_report", "checkout"]);
  });
});
