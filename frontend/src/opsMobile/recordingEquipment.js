export const RECORDING_PHONE_NUMBERS = Array.from({ length: 20 }, (_, i) => i + 1);

function requestUuid() {
  if (globalThis.crypto.randomUUID) return globalThis.crypto.randomUUID();
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function activeRecordingAssignment(status) {
  const assignment = status?.assignment;
  return assignment && !assignment.returned_at ? assignment : null;
}

export function recordingReturnFromBreak(feature) {
  return feature?.allowed === true && !feature.disabled && !feature.hidden &&
    feature.has_active_assignment === true;
}

export function recordingPhoneStatus(status, number) {
  if (status?.inactive_phone_numbers?.includes(number)) return "inactive";
  if (status?.occupied_phone_numbers?.includes(number)) return "occupied";
  if (status?.reserved_phone_numbers?.includes(number)) return "reserved";
  return "available";
}

export function recordingPhoneAvailable(status, number) {
  return status?.can_check_in === true &&
    !activeRecordingAssignment(status) &&
    RECORDING_PHONE_NUMBERS.includes(number) &&
    recordingPhoneStatus(status, number) === "available";
}

export function ambiguousRecordingFailure(error) {
  const status = error?.response?.status;
  return !status || status === 408 || status >= 500;
}

/** One intent per selection; retain its UUID only when the outcome is uncertain. */
export function createRecordingActionState(newUuid = requestUuid) {
  let intent = null;
  let pending = false;
  return {
    get pending() {
      return pending;
    },
    selecting(phoneNumber) {
      if (!pending && intent?.phoneNumber !== phoneNumber) intent = null;
    },
    async run({ assignment, phoneNumber, checkIn, checkOut }) {
      if (pending) return undefined;
      pending = true;
      try {
        if (assignment) {
          intent = null;
          return await checkOut(assignment.id);
        }
        if (intent?.phoneNumber !== phoneNumber) intent = { phoneNumber, id: newUuid() };
        const status = await checkIn(phoneNumber, intent.id);
        intent = null;
        return status;
      } catch (error) {
        if (!ambiguousRecordingFailure(error)) intent = null;
        throw error;
      } finally {
        pending = false;
      }
    },
  };
}
