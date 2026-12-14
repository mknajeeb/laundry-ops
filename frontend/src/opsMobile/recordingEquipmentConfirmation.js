import { clearPinHubAppSession, clearPinHubSession, loadPinHubSession } from "../utils/pinHubSession.js";
import { formatBusinessDateTime, parseRinseApiInstant } from "../utils/rinseTimeFormat.js";

export const RECORDING_RETURN_CONFIRMATION_SECONDS = 5;

/** A successful check-in response must confirm this phone is now assigned to this PIN session. */
export function confirmedRecordingCollection(phoneNumber, data, employeeName) {
  const assignment = data?.assignment;
  if (!Number.isInteger(assignment?.id) || assignment.id < 1 ||
      assignment.phone_number !== phoneNumber || assignment.returned_at ||
      !Number.isFinite(parseRinseApiInstant(assignment.collected_at))) return null;
  return {
    employee_name: employeeName,
    phone_number: assignment.phone_number,
    collected_at: assignment.collected_at,
  };
}

/** Successful legacy responses returned status only, with the employee's assignment cleared. */
export function confirmedRecordingReturn(assignment, data, employeeName) {
  const receipt = data?.returned_assignment;
  if (receipt != null) {
    if (receipt.id !== assignment.id || receipt.phone_number !== assignment.phone_number ||
        !Number.isFinite(parseRinseApiInstant(receipt.returned_at))) return null;
    return {
      employee_name: receipt.employee_name || employeeName,
      phone_number: receipt.phone_number,
      collected_at: receipt.collected_at || assignment.collected_at,
      returned_at: receipt.returned_at,
      duration_seconds: receipt.duration_seconds,
    };
  }
  if (data?.assignment !== null) return null;
  // Don't invent a return time or duration when an older server doesn't provide them.
  return {
    employee_name: employeeName,
    phone_number: assignment.phone_number,
    collected_at: assignment.collected_at,
  };
}

/** Clear this browser's PIN session before rendering the receipt so Back cannot reopen the menu. */
export function clearRecordingPinCredentials(token) {
  if (!token || loadPinHubSession()?.token !== token) return false;
  clearPinHubSession();
  clearPinHubAppSession();
  return true;
}

export function startRecordingReturnCountdown(onTick, onLock, now = () => performance.now()) {
  const deadline = now() + RECORDING_RETURN_CONFIRMATION_SECONDS * 1000;
  let timeout = setTimeout(tick, 1000);
  function tick() {
    const remaining = deadline - now();
    if (remaining <= 0) {
      onLock();
      return;
    }
    const seconds = Math.ceil(remaining / 1000);
    onTick(seconds);
    timeout = setTimeout(tick, remaining - (seconds - 1) * 1000);
  }
  return () => clearTimeout(timeout);
}

export function formatRecordingReturnTime(value, locale) {
  return formatBusinessDateTime(value, {
    withYear: true,
    withSeconds: true,
    locale: locale === "es" ? "es-US" : "en-US",
  });
}

export function formatRecordingReturnDuration(seconds, t) {
  if (!Number.isInteger(seconds) || seconds < 0) return "—";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remaining = seconds % 60;
  if (hours > 0) return t("recordingEquipment.pinReturn.hoursMinutesSeconds", { hours, minutes, seconds: remaining });
  if (minutes > 0) return t("recordingEquipment.pinReturn.minutesSeconds", { minutes, seconds: remaining });
  return t("recordingEquipment.pinReturn.seconds", { seconds: remaining });
}
