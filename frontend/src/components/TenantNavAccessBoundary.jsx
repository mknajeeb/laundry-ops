import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { isTenantModuleEnabled } from "../utils/platformAccess";
import { routeModuleGate, tenantNavItemForPath, tenantNavItemVisible } from "../constants/tenantNav";
import { isPayrollManagementOnlyUser, isRinseScheduleOnlyUser, tenantDefaultRoute, userSatisfiesRoleGate } from "../utils/platformAccess";
import { isPinHubAppSessionActive } from "../utils/pinHubSession";

function isLoginPath(path) {
  const p = path || "";
  return p === "/login" || p.startsWith("/login/");
}

/**
 * Redirects to home when the current route matches a sidebar nav item the user may not access
 * (e.g. CHECKOUT-only user opens /dashboard).
 */
export default function TenantNavAccessBoundary({ user, payrollNavVisible = true, children }) {
  const { pathname } = useLocation();
  const { hasPerm, loading: authLoading } = useAuth();
  const p = pathname || "/";

  if (!user || isLoginPath(p)) return children;

  if (isPinHubAppSessionActive() && (p === "/inventory" || p.startsWith("/inventory/"))) {
    if (!isTenantModuleEnabled(user, "inventory")) {
      return <Navigate to={tenantDefaultRoute(user)} replace />;
    }
    return children;
  }
  if (isPinHubAppSessionActive() && p === "/checkout") {
    return children;
  }

  if (isPayrollManagementOnlyUser(user)) {
    const onPayroll = p === "/payroll" || p.startsWith("/payroll/");
    const onKiosk = p === "/kiosk" || p.startsWith("/kiosk/");
    if (onKiosk || !onPayroll) {
      return <Navigate to="/payroll" replace />;
    }
    return children;
  }

  if (isRinseScheduleOnlyUser(user)) {
    const path = String(p || "").replace(/\/+$/, "") || "/";
    const onInventory = path === "/inventory" || path.startsWith("/inventory/");
    const onRinseHub =
      path === "/rinse/performance" ||
      path.startsWith("/rinse/performance/") ||
      path === "/performance/weekly-schedule" ||
      path.startsWith("/performance/weekly-schedule/") ||
      path === "/management/tasks" ||
      path.startsWith("/management/tasks/") ||
      (onInventory && isTenantModuleEnabled(user, "inventory"));
    if (!onRinseHub) {
      return <Navigate to="/rinse/performance" replace />;
    }
    return children;
  }

  const gate = routeModuleGate(p);
  if (gate && !isTenantModuleEnabled(user, gate.moduleKey)) {
    return <Navigate to={tenantDefaultRoute(user)} replace />;
  }

  const item = tenantNavItemForPath(p);
  /** Avoid sending users home while TA permissions are still loading (role gate would fail first). */
  if (
    item?.permissionsAnyOf?.length &&
    authLoading &&
    item.roles?.length &&
    !userSatisfiesRoleGate(user, item.roles)
  ) {
    return children;
  }
  if (item && !tenantNavItemVisible(user, item, payrollNavVisible, hasPerm)) {
    return <Navigate to={tenantDefaultRoute(user)} replace />;
  }
  return children;
}
