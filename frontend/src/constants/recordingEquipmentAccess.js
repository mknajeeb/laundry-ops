import { isPlatformOnlyUser, isTenantModuleEnabled } from "../utils/platformAccess";

export const RECORDING_EQUIPMENT_PERMISSIONS = {
  view: "recording_equipment.status.view",
  return: "recording_equipment.returns.record",
  manage: "recording_equipment.register.manage",
};

export const RECORDING_EQUIPMENT_ROUTES = {
  management: "/management/recording-equipment",
  maintenance: "/maintenance/recording-equipment",
};

export function recordingEquipmentBootstrapMatches(user, bootstrapUser) {
  const appUserId = bootstrapUser?.washpro_user_id ?? bootstrapUser?.id;
  return user?.id != null && appUserId != null && String(user.id) === String(appUserId) &&
    (user.organization_id == null || bootstrapUser.organization_id == null ||
      String(user.organization_id) === String(bootstrapUser.organization_id));
}

export function canAccessRecordingEquipment(user, hasPerm, action) {
  const permission = RECORDING_EQUIPMENT_PERMISSIONS[action];
  return Boolean(permission && user && !isPlatformOnlyUser(user) &&
    isTenantModuleEnabled(user, "recording_equipment") && hasPerm?.(permission));
}
