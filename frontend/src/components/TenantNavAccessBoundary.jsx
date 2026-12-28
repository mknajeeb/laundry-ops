import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { isTenantModuleEnabled } from "../utils/platformAccess";
import { recordingEquipmentParentRedirect, routeModuleGate, tenantNavItemForPath, tenantNavItemVisible } from "../constants/tenantNav";
import { canAccessRecordingEquipment, recordingEquipmentBootstrapMatches } from "../constants/recordingEquipmentAccess";
import { isPayrollManagementOnlyUser, isRinseScheduleOnlyUser, tenantDefaultRoute, userSatisfiesRoleGate, usesExternalPartnerAccess } from "../utils/platformAccess";
import { isPinHubAppSessionActive } from "../utils/pinHubSession";
import { PARTNER_ACCESS_HOME, partnerLanding, partnerModuleForPath, partnerModuleVisible } from "../constants/externalPartnerAccess";
import { rinsePartnerDefaultPath } from "../constants/rinsePartnerAccess";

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
  const { hasPerm, user: bootstrapUser, loading: authLoading } = useAuth();
  const p = pathname || "/";

  if (!user || isLoginPath(p)) return children;

  const gate = routeModuleGate(p);
  const path = p.replace(/\/+$/, "") || "/";
  if (isRinseScheduleOnlyUser(user)) {
    const centralized = usesExternalPartnerAccess(user);
    if (centralized && user.partnerAccessLoading) return null;
    if (centralized && path === PARTNER_ACCESS_HOME) return children;
    const target = partnerModuleForPath(path);
    if (!target || !partnerModuleVisible(user, target.module)) {
      return <Navigate to={centralized ? partnerLanding(user) : rinsePartnerDefaultPath()} replace />;
    }
    return children;
  }
  // The app session and the bootstrap can briefly belong to different logins during a switch.
  const hasEquipmentPerm = recordingEquipmentBootstrapMatches(user, bootstrapUser) ? hasPerm : null;
  if (gate?.recordingAction) {
    if (authLoading) return null;
    return canAccessRecordingEquipment(user, hasEquipmentPerm, gate.recordingAction)
      ? children
      : <Navigate to={tenantDefaultRoute(user)} replace />;
  }
  if (path === "/management" || path === "/maintenance") {
    if (authLoading) return null;
    const equipment = recordingEquipmentParentRedirect(path, user, hasEquipmentPerm);
    if (equipment) return <Navigate to={equipment} replace />;
  }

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

  if (gate && !isTenantModuleEnabled(user, gate.moduleKey)) {
    return <Navigate to={tenantDefaultRoute(user)} replace />;
  }

  const item = tenantNavItemForPath(path);
  if (item && path !== item.to && recordingEquipmentParentRedirect(item.to, user, hasEquipmentPerm)) {
    return <Navigate to={item.to} replace />;
  }
  /** Avoid sending users home while TA permissions are still loading (role gate would fail first). */
  if (
    item?.permissionsAnyOf?.length &&
    authLoading &&
    item.roles?.length &&
    !userSatisfiesRoleGate(user, item.roles)
  ) {
    return children;
  }
  if (item && !tenantNavItemVisible(user, item, payrollNavVisible,
    item.to === "/management" || item.to === "/maintenance" ? hasEquipmentPerm : hasPerm)) {
    const fallback = tenantDefaultRoute(user);
    return <Navigate to={fallback === path ? "/" : fallback} replace />;
  }
  return children;
}
