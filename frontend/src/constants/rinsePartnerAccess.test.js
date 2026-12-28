import { describe, expect, it } from "vitest";
import { partnerLanding, partnerModuleVisible } from "./externalPartnerAccess";
import { tenantShellNavItems } from "./tenantNav";
import { tenantDefaultRoute } from "../utils/platformAccess";
import {
  RINSE_PARTNER_FALLBACK_PATH,
  RINSE_PARTNER_PERFORMANCE_ENABLED,
  isRinsePerformancePath,
  rinsePartnerDefaultPath,
  rinsePartnerPerformanceEnabled,
} from "./rinsePartnerAccess";

describe("rinse partner Performance gate", () => {
  it("keeps the restore flag explicit and currently off", () => {
    expect(RINSE_PARTNER_PERFORMANCE_ENABLED).toBe(false);
    expect(rinsePartnerPerformanceEnabled()).toBe(false);
  });

  it("lands Rinse partner users on Weekly Schedule while Performance is gated", () => {
    expect(rinsePartnerDefaultPath()).toBe(RINSE_PARTNER_FALLBACK_PATH);
    expect(rinsePartnerDefaultPath()).toBe("/performance/weekly-schedule");
  });

  it("identifies Performance URLs without changing other partner paths", () => {
    expect(isRinsePerformancePath("/rinse/performance")).toBe(true);
    expect(isRinsePerformancePath("/rinse/performance/employee")).toBe(true);
    expect(isRinsePerformancePath("/performance/weekly-schedule")).toBe(false);
    expect(isRinsePerformancePath("/management/recording-equipment")).toBe(false);
  });

  it("hides Performance for VeeWash partners and keeps the other partner modules", () => {
    const partner = {
      id: 41,
      organization_slug: "veewash",
      roles: ["RINSE"],
      partnerModules: {
        performance: true,
        weekly_schedule: true,
        task_review: true,
        inventory: true,
        recording_equipment: true,
      },
    };
    expect(partnerModuleVisible(partner, "performance")).toBe(false);
    expect(partnerModuleVisible(partner, "weekly_schedule")).toBe(true);
    expect(partnerModuleVisible(partner, "task_review")).toBe(true);
    expect(partnerModuleVisible(partner, "inventory")).toBe(true);
    expect(partnerModuleVisible(partner, "recording_equipment")).toBe(true);
    expect(partnerLanding(partner)).toBe("/performance/weekly-schedule");
    expect(tenantDefaultRoute(partner)).toBe("/performance/weekly-schedule");
    expect(tenantShellNavItems(partner).map(({ to }) => to)).toEqual([
      "/performance/weekly-schedule",
      "/management/tasks",
      "/inventory",
      "/management/recording-equipment",
    ]);
  });
});
