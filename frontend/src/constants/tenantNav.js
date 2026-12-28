import {
  hasPlatformAdminRole,
  isPayrollManagementOnlyUser,
  isRinsePartnerOnlyUser,
  isRinseScheduleOnlyUser,
  isTenantModuleEnabled,
  MANAGEMENT_HUB_ROLES,
  TENANT_PORTAL_ROLES,
  TENANT_STANDARD_OPS_ROLES,
  userSatisfiesRoleGate,
  usesExternalPartnerAccess,
} from "../utils/platformAccess";
import { canAccessRecordingEquipment, RECORDING_EQUIPMENT_ROUTES } from "./recordingEquipmentAccess";
import { PARTNER_MODULE_ROUTES, partnerModuleForPath, partnerModuleVisible } from "./externalPartnerAccess";
import { rinsePartnerPerformanceEnabled } from "./rinsePartnerAccess";

const OPS = [...TENANT_STANDARD_OPS_ROLES];
/** Checkout counter + clock + notifications for front-line staff without full ops roles. */
const PORTAL = [...TENANT_PORTAL_ROLES];

/** Legacy route list retained for callers that display the original catalog. */
export const RINSE_HUB_NAV_ITEMS = PARTNER_MODULE_ROUTES.filter(({ module }) => module !== "recording_equipment");

/** Future modules reserved in architecture — not shown in Phase 1 nav. */
export const RINSE_HUB_RESERVED = [
  { id: "supplies_rejects", label: "Supplies & Rejects", enabled: false },
  { id: "issues", label: "Issues", enabled: false },
];


/** Tenant app sidebar / mobile drawer — single source of truth. */
export const TENANT_NAV_ITEMS = [
  { to: "/", labelKey: "nav.home", anyTenantUser: true, moduleKey: "home" },
  { to: "/report-issue", labelKey: "lostFound.report", anyTenantUser: true, moduleKey: "issues" },
  {
    to: "/dashboard",
    labelKey: "nav.dashboard",
    roles: OPS,
    /** Matches TA matrix (custom roles may have permissions without OPS role code). */
    permissionsAnyOf: ["dashboard.view", "dashboard.update"],
    moduleKey: "dashboard",
  },
  {
    to: "/checkout",
    labelKey: "nav.checkout",
    roles: PORTAL,
    moduleKey: "checkout",
  },
  { to: "/checkout-history", labelKey: "nav.checkoutHistory", roles: OPS, moduleKey: "checkout" },
  {
    to: "/upload",
    labelKey: "nav.upload",
    roles: ["ADMIN", "OPS", "UPLOAD"],
    permissionsAnyOf: ["upload.view", "upload.create"],
    moduleKey: "upload",
  },
  { to: "/discrepancies", labelKey: "nav.discrepancies", roles: ["ADMIN", "OPS"], moduleKey: "discrepancies" },
  { to: "/inventory", labelKey: "nav.inventory", roles: ["ADMIN", "OPS", "FRONT_DESK"], moduleKey: "inventory", permissionsAnyOf: ["inventory.view", "inventory.dashboard.view", "inventory.check.view", "inventory.orders.view", "inventory.reports.view", "inventory.settings.view", "inventory.settings.manage"] },
  {
    to: "/clock",
    labelKey: "nav.clock",
    roles: PORTAL,
    permissionsAnyOf: ["ta.clock", "clock.view"],
    moduleKey: "clock",
  },
  { to: "/issues", labelKey: "nav.issues", roles: OPS, moduleKey: "issues" },
  { to: "/production", labelKey: "nav.production", roles: OPS, moduleKey: "production" },
  { to: "/scoreboard", labelKey: "nav.scoreboard", roles: OPS, moduleKey: "scoreboard" },
  {
    to: "/management",
    labelKey: "nav.managementHub",
    roles: MANAGEMENT_HUB_ROLES,
    moduleKey: "dashboard",
  },
  {
    to: "/management/issues?source=employee",
    labelKey: "nav.lostFound",
    matchSource: "employee",
    roles: ["ADMIN", "OPS", "MANAGER"],
    moduleKey: "issues",
  },
  {
    to: "/performance/daily-roster",
    labelKey: "nav.dailyShiftRoster",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/scan-chronology",
    labelKey: "nav.scanChronology",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/operations-timeline",
    labelKey: "nav.operationsTimeline",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/shift-capacity-planner",
    labelKey: "nav.shiftCapacityPlanner",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/weekly-schedule",
    labelKey: "nav.weeklySchedule",
    roles: ["RINSE"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/operations-planner",
    label: "Operations Planner",
    labelKey: "nav.operationsPlanner",
    roles: ["ADMIN", "OPS"],
    moduleKey: "operations_planner",
  },
  {
    to: "/performance/settings",
    labelKey: "nav.performanceSettings",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/performance/user-mapping",
    labelKey: "nav.performanceUserMapping",
    roles: ["ADMIN", "OPS"],
    moduleKey: "scoreboard",
  },
  {
    to: "/rinse/order-search",
    labelKey: "nav.rinseOrderSearch",
    roles: ["ADMIN"],
    moduleKey: "scoreboard",
  },
  {
    to: "/rinse/scheduled-sync",
    labelKey: "nav.rinseScheduledSync",
    roles: ["ADMIN"],
    moduleKey: "scoreboard",
  },
  { to: "/rinse/folding-tv", labelKey: "nav.foldingTv", roles: OPS, moduleKey: "scoreboard" },
  { to: "/maintenance", labelKey: "nav.maintenance", roles: OPS, moduleKey: "maintenance" },
  { to: "/maintenance/supply-usage", labelKey: "nav.supplyUsage", roles: OPS, moduleKey: "maintenance" },
  { to: "/maintenance/machine-configuration", labelKey: "nav.machineConfiguration", roles: OPS, moduleKey: "maintenance" },
  { to: RECORDING_EQUIPMENT_ROUTES.maintenance, labelKey: "recordingEquipment.register", recordingAction: "manage" },
  { to: "/employees", labelKey: "nav.people", roles: ["ADMIN"], moduleKey: "people" },
  { to: "/documents", labelKey: "nav.documents", roles: ["ADMIN"], moduleKey: "people" },
  { to: "/payroll", labelKey: "nav.payrollMgmt", roles: ["ADMIN", "OPS", "FINANCE", "ACCOUNTANT", "PAYROLL_ANALYTICS"], permissionsAnyOf: ["users.view", "payroll.view", "payroll.analytics.view"], moduleKey: "payroll" },
  { to: "/operations/daily", labelKey: "nav.dailyOperations", roles: ["ADMIN", "OPS", "MANAGER"], moduleKey: "finance" },
  { to: "/finance/daily-revenue-cost", labelKey: "nav.dailyRevenueCost", roles: ["ADMIN"], moduleKey: "finance" },
  { to: "/organization", labelKey: "nav.organization", roles: ["ADMIN"], moduleKey: "organization" },
  { to: "/notifications", labelKey: "nav.notifications", roles: PORTAL, moduleKey: "notifications" },
  { to: "/permissions", labelKey: "nav.permissions", roles: ["ADMIN"], moduleKey: "permissions" },
  {
    to: "/platform",
    labelKey: "nav.platformTenants",
    roles: [],
    skipModuleCheck: true,
  },
];

/**
 * Sidebar / drawer visibility (roles + optional TA permission keys + tenant module toggles).
 * @param {(key: string) => boolean} [hasPerm] — from `useAuth()`; when omitted, only role gates apply.
 */
/** Direct routes whose module is stricter than the sidebar parent. */
export const ROUTE_MODULE_GATES = [
  { prefix: "/management/rinse-wf", moduleKey: "scoreboard" },
  { prefix: "/management/rinse-hd", moduleKey: "scoreboard" },
  { prefix: "/management/revenue", moduleKey: "finance" },
  { prefix: "/management/issues", moduleKey: "issues" },
  { prefix: RECORDING_EQUIPMENT_ROUTES.management, moduleKey: "recording_equipment", recordingAction: "view" },
  { prefix: RECORDING_EQUIPMENT_ROUTES.maintenance, moduleKey: "recording_equipment", recordingAction: "manage" },
  { prefix: "/management/lost-found", moduleKey: "issues" },
  { prefix: "/pin-issues", moduleKey: "issues" },
  { prefix: "/report-issue", moduleKey: "issues" },
  { prefix: "/issues", moduleKey: "issues" },
  { prefix: "/scoreboard", moduleKey: "scoreboard" },
  { prefix: "/production", moduleKey: "production" },
  { prefix: "/rinse", moduleKey: "scoreboard" },
  { prefix: "/performance/scan-chronology", moduleKey: "scoreboard" },
  { prefix: "/performance/operations-timeline", moduleKey: "scoreboard" },
  { prefix: "/performance/operations-planner", moduleKey: "operations_planner" },
  { prefix: "/management/task-library", moduleKey: "tasks" },
  { prefix: "/management/tasks", moduleKey: "task_review" },
  { prefix: "/attendance/cleaning-tasks/review", moduleKey: "task_review" },
  { prefix: "/attendance/cleaning-tasks", moduleKey: "tasks" },
  { prefix: "/pin/me/schedule", moduleKey: "operations_planner" },
  { prefix: "/inventory", moduleKey: "inventory" },
];

export function routeModuleGate(pathname) {
  const path = String(pathname || "/").split("?")[0].replace(/\/+$/, "") || "/";
  const gates = [...ROUTE_MODULE_GATES].sort((a, b) => b.prefix.length - a.prefix.length);
  return gates.find((gate) => path === gate.prefix || path.startsWith(`${gate.prefix}/`)) || null;
}

export function recordingEquipmentParentRedirect(pathname, user, hasPerm) {
  const path = String(pathname || "").replace(/\/+$/, "");
  const action = path === "/management" ? "view" : path === "/maintenance" ? "manage" : null;
  if (!action || !canAccessRecordingEquipment(user, hasPerm, action)) return null;
  const parent = TENANT_NAV_ITEMS.find(({ to }) => to === path);
  const hasFullParent = !isPayrollManagementOnlyUser(user) && !isRinsePartnerOnlyUser(user) &&
    isTenantModuleEnabled(user, parent.moduleKey) && userSatisfiesRoleGate(user, parent.roles);
  if (hasFullParent) return null;
  return action === "view" ? RECORDING_EQUIPMENT_ROUTES.management : RECORDING_EQUIPMENT_ROUTES.maintenance;
}

export function tenantNavItemVisible(user, item, payrollNavVisible = true, hasPerm = null) {
  if (isRinsePartnerOnlyUser(user) || isRinseScheduleOnlyUser(user)) {
    const target = partnerModuleForPath(item.to);
    return Boolean(target && partnerModuleVisible(user, target.module));
  }
  if (recordingEquipmentParentRedirect(item.to, user, hasPerm)) return true;
  if (item.recordingAction) return canAccessRecordingEquipment(user, hasPerm, item.recordingAction) &&
    !recordingEquipmentParentRedirect("/maintenance", user, hasPerm);
  if (isPayrollManagementOnlyUser(user)) {
    if (item.to !== "/payroll") return false;
    if (payrollNavVisible === false) return false;
    return isTenantModuleEnabled(user, item.moduleKey || "payroll");
  }
  if (item.to === "/payroll" && payrollNavVisible === false) return false;
  if (item.skipModuleCheck) return hasPlatformAdminRole(user);
  if (item.anyTenantUser) return isTenantModuleEnabled(user, item.moduleKey || "home");

  const moduleOk = () => isTenantModuleEnabled(user, item.moduleKey || "home");
  const permKeys = item.permissionsAnyOf;
  if (permKeys?.length && typeof hasPerm === "function") {
    if (permKeys.some((k) => hasPerm(k))) return moduleOk();
  }

  if (!item.roles?.length) return false;
  if (!userSatisfiesRoleGate(user, item.roles)) return false;
  return moduleOk();
}

export function tenantShellNavItems(user, payrollNavVisible, hasPerm) {
  if (isRinsePartnerOnlyUser(user)) {
    if (!usesExternalPartnerAccess(user)) {
      return RINSE_HUB_NAV_ITEMS.filter(
        ({ module }) => module !== "performance" || rinsePartnerPerformanceEnabled(),
      );
    }
    return PARTNER_MODULE_ROUTES.filter(({ module }) => partnerModuleVisible(user, module));
  }
  return TENANT_NAV_ITEMS.filter((item) => tenantNavItemVisible(user, item, payrollNavVisible, hasPerm));
}

/** Longest nav prefix match for nested routes (e.g. /employees/12 → /employees). */
export function tenantNavItemForPath(pathname) {
  const p = pathname || "/";
  const exact = TENANT_NAV_ITEMS.find((i) => i.to === p);
  if (exact) return exact;
  const nested = [...TENANT_NAV_ITEMS]
    .filter((i) => i.to !== "/")
    .sort((a, b) => b.to.length - a.to.length)
    .find((i) => p.startsWith(`${i.to}/`));
  return nested || null;
}
