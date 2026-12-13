const SETUP_DISMISSED = "lo_pin_notification_setup_dismissed";

export function pinNotificationSetupDismissed() {
  try {
    return localStorage.getItem(SETUP_DISMISSED) === "1";
  } catch {
    return false;
  }
}

export function dismissPinNotificationSetup() {
  try {
    localStorage.setItem(SETUP_DISMISSED, "1");
  } catch {
    // The launcher still remembers the dismissal for this session.
  }
}

export function pinNotificationSetupOffered({ enabled, deviceClass, dismissed, ownershipHeld }) {
  return enabled === true && !deviceClass && !dismissed && !ownershipHeld;
}

export function pinNotificationPassiveSource({ enabled, deviceClass }) {
  if (enabled !== true) return null;
  // Only an already-shared phone can use the PIN handoff path. Every other
  // installation is checked without enrolling it or switching SDK identities.
  return deviceClass === "shared_operational" ? "shared_pin" : "status";
}
