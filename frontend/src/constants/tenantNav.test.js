import { describe, expect, it } from "vitest";
import { RINSE_HUB_NAV_ITEMS, TENANT_NAV_ITEMS, recordingEquipmentParentRedirect, tenantNavItemVisible, tenantShellNavItems } from "./tenantNav";
import { RECORDING_EQUIPMENT_PERMISSIONS, RECORDING_EQUIPMENT_ROUTES } from "./recordingEquipmentAccess";
import {
  isAccountantOnlyUser,
  isFinanceOnlyUser,
  isPayrollAnalyticsOnlyUser,
  isPayrollManagementOnlyUser,
  isRinseScheduleOnlyUser,
  tenantDefaultRoute,
  userMayUseKioskLock,
  userSatisfiesRoleGate,
} from "../utils/platformAccess";

describe("accountant-only navigation", () => {
  const accountantOnly = { id: 1, roles: ["ACCOUNTANT"] };
  const adminAccountant = { id: 2, roles: ["ADMIN", "ACCOUNTANT"] };
  const checkoutAccountant = { id: 3, roles: ["CHECKOUT", "ACCOUNTANT"] };

  it("detects pure accountant role", () => {
    expect(isAccountantOnlyUser(accountantOnly)).toBe(true);
    expect(isAccountantOnlyUser(adminAccountant)).toBe(false);
    expect(isAccountantOnlyUser(checkoutAccountant)).toBe(false);
    expect(isAccountantOnlyUser({ roles: ["SUPER_ADMIN", "ACCOUNTANT"] })).toBe(false);
  });

  it("uses payroll as default route for accountant-only users", () => {
    expect(tenantDefaultRoute(accountantOnly)).toBe("/payroll");
    expect(tenantDefaultRoute(adminAccountant)).toBe("/management");
    expect(tenantDefaultRoute(null)).toBe("/");
  });

  it("shows only payroll in sidebar nav", () => {
    const visible = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(accountantOnly, item));
    expect(visible.map((item) => item.to)).toEqual(["/payroll"]);
  });

  it("keeps home and portal nav for admin with accountant role", () => {
    const home = TENANT_NAV_ITEMS.find((item) => item.to === "/");
    const checkout = TENANT_NAV_ITEMS.find((item) => item.to === "/checkout");
    expect(tenantNavItemVisible(adminAccountant, home)).toBe(true);
    expect(tenantNavItemVisible(adminAccountant, checkout)).toBe(true);
  });

  it("blocks kiosk lock for accountant-only users", () => {
    expect(userMayUseKioskLock(accountantOnly)).toBe(false);
    expect(userMayUseKioskLock(adminAccountant)).toBe(false);
    expect(userMayUseKioskLock({ id: 4, roles: ["CHECKOUT"] })).toBe(true);
  });
  it("blocks kiosk lock for finance-only users", () => {
    expect(userMayUseKioskLock({ roles: ["FINANCE"] })).toBe(false);
  });
});

describe("finance-only navigation", () => {
  const financeOnly = { id: 7, roles: ["FINANCE"] };
  const adminFinance = { id: 8, roles: ["ADMIN", "FINANCE"] };

  it("detects pure finance role", () => {
    expect(isFinanceOnlyUser(financeOnly)).toBe(true);
    expect(isFinanceOnlyUser(adminFinance)).toBe(false);
    expect(isPayrollManagementOnlyUser(financeOnly)).toBe(true);
  });

  it("uses payroll as default route for finance-only users", () => {
    expect(tenantDefaultRoute(financeOnly)).toBe("/payroll");
  });

  it("shows only payroll in sidebar nav", () => {
    const visible = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(financeOnly, item));
    expect(visible.map((item) => item.to)).toEqual(["/payroll"]);
  });
});

describe("payroll-analytics-only navigation", () => {
  const analyticsOnly = { id: 11, roles: ["PAYROLL_ANALYTICS"] };
  const adminAnalytics = { id: 12, roles: ["ADMIN", "PAYROLL_ANALYTICS"] };

  it("detects pure payroll analytics role", () => {
    expect(isPayrollAnalyticsOnlyUser(analyticsOnly)).toBe(true);
    expect(isPayrollAnalyticsOnlyUser(adminAnalytics)).toBe(false);
    expect(isPayrollManagementOnlyUser(analyticsOnly)).toBe(true);
  });

  it("uses payroll as default route for analytics-only users", () => {
    expect(tenantDefaultRoute(analyticsOnly)).toBe("/payroll");
  });

  it("shows only payroll in sidebar nav", () => {
    const visible = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(analyticsOnly, item));
    expect(visible.map((item) => item.to)).toEqual(["/payroll"]);
  });

  it("blocks kiosk lock for analytics-only users", () => {
    expect(userMayUseKioskLock(analyticsOnly)).toBe(false);
  });
});

describe("rinse schedule-only navigation", () => {
  const rinseOnly = { id: 5, roles: ["RINSE"] };
  const adminRinse = { id: 6, roles: ["ADMIN", "RINSE"] };

  it("detects pure rinse schedule role", () => {
    expect(isRinseScheduleOnlyUser(rinseOnly)).toBe(true);
    expect(isRinseScheduleOnlyUser(adminRinse)).toBe(false);
    expect(isRinseScheduleOnlyUser({ roles: ["OPS"] })).toBe(false);
  });

  it("uses weekly schedule as default route for rinse-only users while Performance is gated", () => {
    expect(tenantDefaultRoute(rinseOnly)).toBe("/performance/weekly-schedule");
    expect(tenantDefaultRoute(adminRinse)).toBe("/management");
  });

  it("shows rinse hub nav items including task dashboard", () => {
    expect(RINSE_HUB_NAV_ITEMS.map((item) => item.to)).toEqual([
      "/rinse/performance",
      "/performance/weekly-schedule",
      "/management/tasks",
      "/inventory",
    ]);
    const visible = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(rinseOnly, item));
    expect(visible.map((item) => item.to)).toEqual(["/inventory", "/performance/weekly-schedule"]);
    const inventoryOff = { ...rinseOnly, tenant_modules: { inventory: false, scoreboard: true } };
    const hidden = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(inventoryOff, item));
    expect(hidden.map((item) => item.to)).toEqual(["/performance/weekly-schedule"]);
  });

  it("blocks kiosk lock for rinse-only users", () => {
    expect(userMayUseKioskLock(rinseOnly)).toBe(false);
  });
});

describe("Washpro admin portal landing", () => {
  const washproAdmin = {
    id: 1,
    organization_slug: "washpro",
    roles: ["PLATFORM_ADMIN"],
  };
  const veewashPlatformAdmin = {
    id: 3,
    organization_slug: "veewash",
    roles: ["PLATFORM_ADMIN"],
  };

  it("opens Management after a Washpro manager signs in", () => {
    expect(tenantDefaultRoute(washproAdmin)).toBe("/management");
    expect(tenantDefaultRoute({ ...washproAdmin, roles: ["OPS"] })).toBe("/management");
    expect(tenantDefaultRoute(null)).toBe("/");
  });

  it("leaves a VeeWash platform admin on the existing home route", () => {
    expect(tenantDefaultRoute(veewashPlatformAdmin)).toBe("/");
    expect(tenantDefaultRoute({ id: 4, organization_slug: "veewash", roles: ["ADMIN"] })).toBe(
      "/management",
    );
  });

  it("lets a Washpro platform admin open Employees to assign attendance PINs", () => {
    expect(userSatisfiesRoleGate(washproAdmin, ["ADMIN"])).toBe(true);
    expect(userSatisfiesRoleGate({ roles: ["SUPER_ADMIN"] }, ["ADMIN"])).toBe(true);
    expect(userSatisfiesRoleGate({ roles: ["ADMIN"] }, ["ADMIN"])).toBe(true);
    expect(userSatisfiesRoleGate({ roles: ["OPS"] }, ["ADMIN"])).toBe(false);
    expect(userSatisfiesRoleGate({ roles: ["MANAGER"] }, ["ADMIN"])).toBe(false);
    expect(userSatisfiesRoleGate({ roles: ["CHECKOUT"] }, ["ADMIN"])).toBe(false);
    expect(userSatisfiesRoleGate({ roles: [] }, ["ADMIN"])).toBe(false);
    const people = TENANT_NAV_ITEMS.find((item) => item.to === "/employees");
    expect(tenantNavItemVisible(washproAdmin, people)).toBe(true);
    expect(tenantNavItemVisible({ id: 4, organization_slug: "veewash", roles: ["ADMIN"] }, people)).toBe(
      true,
    );
    expect(tenantNavItemVisible({ id: 9, organization_slug: "washpro", roles: ["CHECKOUT"] }, people)).toBe(
      false,
    );
  });
});

describe("Washpro manager without the scoreboard", () => {
  const washproManager = {
    id: 20,
    roles: ["OPS"],
    tenant_modules: {
      dashboard: true,
      payroll: true,
      scoreboard: false,
      production: false,
      finance: false,
      issues: false,
      checkout: true,
      upload: true,
    },
  };

  it("opens management and the operations planner", () => {
    const visible = TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(washproManager, item)).map(
      (item) => item.to,
    );
    expect(visible).toContain("/management");
    expect(visible).toContain("/performance/operations-planner");
    expect(visible).toContain("/checkout");
    expect(visible).toContain("/upload");
    expect(visible).not.toContain("/scoreboard");
    expect(visible).not.toContain("/rinse/scheduled-sync");
    expect(visible).not.toContain("/production");
    expect(visible).not.toContain("/finance/daily-revenue-cost");
    expect(visible).not.toContain("/issues");
  });

  it.each(["washpro", "veewash"])("exposes only the granted equipment destinations for %s", (slug) => {
    const management = TENANT_NAV_ITEMS.find(({ to }) => to === "/management");
    const maintenance = TENANT_NAV_ITEMS.find(({ to }) => to === "/maintenance");
    const config = TENANT_NAV_ITEMS.find(({ to }) => to === "/maintenance/machine-configuration");
    const manager = {
      ...washproManager,
      organization_slug: slug,
      tenant_modules: { dashboard: false, maintenance: false, recording_equipment: true },
    };
    const view = (key) => key === RECORDING_EQUIPMENT_PERMISSIONS.view;
    const manage = (key) => key === RECORDING_EQUIPMENT_PERMISSIONS.manage;
    const returns = (key) => key === RECORDING_EQUIPMENT_PERMISSIONS.return;
    expect(tenantNavItemVisible(manager, management)).toBe(false);
    expect(tenantNavItemVisible(manager, management, true, returns)).toBe(false);
    expect(tenantNavItemVisible(manager, management, true, view)).toBe(true);
    expect(tenantNavItemVisible(manager, maintenance, true, view)).toBe(false);
    expect(tenantNavItemVisible(manager, maintenance, true, manage)).toBe(true);
    expect(tenantNavItemVisible(manager, config, true, manage)).toBe(false);
    expect(tenantNavItemVisible({ ...manager, tenant_modules: { dashboard: false } }, management, true, view)).toBe(false);
    expect(recordingEquipmentParentRedirect("/management", manager, view)).toBe(RECORDING_EQUIPMENT_ROUTES.management);
    expect(recordingEquipmentParentRedirect("/maintenance", manager, manage)).toBe(RECORDING_EQUIPMENT_ROUTES.maintenance);
    expect(recordingEquipmentParentRedirect("/maintenance", { ...manager, tenant_modules: {
      ...manager.tenant_modules, maintenance: true,
    } }, manage)).toBeNull();
    const partner = { ...manager, roles: ["RINSE"] };
    expect(tenantShellNavItems(partner, true, view).map(({ to }) => to)
      .filter((to) => to.startsWith("/management/recording-equipment") || to === "/management")).toEqual([]);
    expect(tenantShellNavItems({ ...partner, partnerModules: { recording_equipment: true } }, true, null)
      .map(({ to }) => to)).toEqual(slug === "veewash"
      ? [RECORDING_EQUIPMENT_ROUTES.management]
      : RINSE_HUB_NAV_ITEMS.filter(({ to }) => to !== "/rinse/performance").map(({ to }) => to));
  });

  it("hides the planner only for the company whose own row is off", () => {
    const washproWithoutPlanner = {
      ...washproManager,
      tenant_modules: { ...washproManager.tenant_modules, operations_planner: false, tasks: true, task_review: true },
    };
    const veewashWithPlanner = {
      id: 3,
      organization_slug: "veewash",
      roles: ["OPS"],
      tenant_modules: { dashboard: false, scoreboard: false, operations_planner: true, tasks: true, task_review: true },
    };
    const washproVisible = TENANT_NAV_ITEMS.filter((item) =>
      tenantNavItemVisible(washproWithoutPlanner, item),
    ).map((item) => item.to);
    const veewashVisible = TENANT_NAV_ITEMS.filter((item) =>
      tenantNavItemVisible(veewashWithPlanner, item),
    ).map((item) => item.to);
    expect(washproVisible).not.toContain("/performance/operations-planner");
    expect(veewashVisible).toContain("/performance/operations-planner");
    expect(veewashVisible).not.toContain("/scoreboard");
  });
});
