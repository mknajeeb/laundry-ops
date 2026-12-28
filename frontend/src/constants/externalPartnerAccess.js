import { rinsePartnerPerformanceEnabled } from "./rinsePartnerAccess.js";

export const PARTNER_ACCESS_HOME = "/rinse/access";

export const isExternalPartnerCompany = (user) =>
  String(user?.organization_slug ?? "").toLowerCase() === "veewash";

export const PARTNER_MODULE_ROUTES = [
  { module: "performance", to: "/rinse/performance", labelKey: "nav.rinsePerformance", label: "Performance" },
  { module: "weekly_schedule", to: "/performance/weekly-schedule", labelKey: "nav.weeklySchedule", label: "Weekly Schedule" },
  { module: "task_review", to: "/management/tasks", labelKey: "nav.taskReview", label: "Task Review" },
  { module: "inventory", to: "/inventory", labelKey: "nav.inventory", label: "Inventory" },
  { module: "recording_equipment", to: "/management/recording-equipment", labelKey: "recordingEquipment.partnerTitle", label: "Recording Equipment Dashboard" },
];

export function partnerModuleVisible(user, module) {
  if (module === "performance" && !rinsePartnerPerformanceEnabled()) {
    return false;
  }
  const centralized = isExternalPartnerCompany(user);
  if (module === "recording_equipment" && !centralized) {
    return false;
  }
  // Washpro and the pre-feature API keep the existing legacy visibility.
  if (!centralized || user?.partnerModules === undefined) {
    if (module === "recording_equipment") return false;
    return module !== "inventory" || user?.tenant_modules?.inventory !== false;
  }
  return user?.partnerModules?.[module] === true;
}

export function partnerModuleForPath(path) {
  const normalized = (path || "/").replace(/\/+$/, "") || "/";
  return PARTNER_MODULE_ROUTES.find(({ to, module }) =>
    normalized === to || (module !== "recording_equipment" && normalized.startsWith(`${to}/`)));
}

export function partnerLanding(user) {
  return PARTNER_MODULE_ROUTES.find(({ module }) => partnerModuleVisible(user, module))?.to
    ?? PARTNER_ACCESS_HOME;
}
