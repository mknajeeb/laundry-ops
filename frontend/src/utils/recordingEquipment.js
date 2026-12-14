import { RECORDING_PHONE_NUMBERS } from "../opsMobile/recordingEquipment";

export const RECORDING_EQUIPMENT_SUMMARY = ["active", "available", "in_use", "overdue", "inactive"];
// Available and inactive describe phones, not assignment rows.
export const RECORDING_EQUIPMENT_HISTORY_STATUSES = ["in_use", "overdue", "returned"];
export const EMPTY_RECORDING_HISTORY_FILTERS = { date: "", employee: "", phone_number: "", status: "" };

export function recordingHistoryParams(filters, cursor) {
  const params = {};
  const phone = Number(filters.phone_number);
  if (filters.date) params.date = filters.date;
  if (filters.employee.trim()) params.employee = filters.employee.trim();
  if (RECORDING_PHONE_NUMBERS.includes(phone)) params.phone_number = phone;
  if (RECORDING_EQUIPMENT_HISTORY_STATUSES.includes(filters.status)) params.status = filters.status;
  if (cursor != null) params.before_id = cursor;
  return Object.keys(params).length ? params : undefined;
}

export function partnerRecordingParams(historyRequest) {
  if (!historyRequest) return { summary_only: 1 };
  return {
    summary_only: 0,
    ...recordingHistoryParams(historyRequest.filters, historyRequest.cursors.at(-1)),
  };
}

export function partnerRecordingPhoneScope(phones) {
  return phones.map(({ phone_number }) => phone_number).sort((a, b) => a - b).join(",");
}

export function applyPartnerRecordingResponse(previous, result, historyRequest) {
  const { phones = [], summary, history_available, history_scope } = result ?? {};
  const board = {
    phones,
    summary,
    history_available: history_available === true,
    history_scope: typeof history_scope === "string" && history_scope ? history_scope : null,
  };
  // The same phones can be re-shared under a new authorization window between polls.
  let history = null;
  if (board.history_available) {
    if (historyRequest) {
      const shared = new Set(phones.map(({ phone_number }) => phone_number));
      history = {
        ...historyRequest,
        rows: (result.history ?? []).filter(({ phone_number }) => shared.has(phone_number)),
        next: result.next_before_id,
      };
    } else if (board.history_scope && previous?.board?.history_available &&
      board.history_scope === previous.board.history_scope &&
      partnerRecordingPhoneScope(phones) === partnerRecordingPhoneScope(previous.board.phones)) {
      history = previous.history;
    }
  }
  return { board, history };
}

export function recordingPhones(phones, current = []) {
  const phonesByNumber = new Map(phones.map((phone) => [phone.phone_number, phone]));
  const assignmentsByNumber = new Map(current.map((assignment) => [assignment.phone_number, assignment]));
  return RECORDING_PHONE_NUMBERS.map((number) => {
    const assignment = assignmentsByNumber.get(number) ?? null;
    return phonesByNumber.get(number) ?? {
      phone_number: number,
      active: true,
      status: assignment?.status ?? (assignment ? "in_use" : "available"),
      recording_username: "",
      serial_number: "",
      assigned_employee_id: null,
      assigned_employee_name: null,
      assigned_employee_active: null,
      fixed_assignment: false,
      assignment,
    };
  });
}

export function recordingAssignedEmployee(phone) {
  if (phone.assigned_employee_id == null) return null;
  return {
    id: phone.assigned_employee_id,
    name: phone.assigned_employee_name,
    active: phone.assigned_employee_active,
  };
}

export function recordingAssignmentModeKey(fixed) {
  return fixed ? "recordingEquipment.assignmentFixed" : "recordingEquipment.assignmentShared";
}

export function isOpenEquipmentAssignment(assignment) {
  return assignment?.id != null && !assignment.returned_at && assignment.status !== "returned";
}

export function canEditRecordingPhone(phone) {
  return Boolean(phone && !isOpenEquipmentAssignment(phone.assignment) &&
    phone.status !== "in_use" && phone.status !== "overdue");
}

export function formatRecordingDuration(seconds, t) {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const minutes = Math.floor(seconds / 60);
  if (minutes === 0) return seconds === 0 ? t("recordingEquipment.minutes", { minutes }) : t("recordingEquipment.underMinute");
  const hours = Math.floor(minutes / 60);
  return hours
    ? t("recordingEquipment.hoursAndMinutes", { hours, minutes: minutes % 60 })
    : t("recordingEquipment.minutes", { minutes });
}
