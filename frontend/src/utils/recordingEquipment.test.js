import { describe, expect, it, vi } from "vitest";
import { canAccessRecordingEquipment, RECORDING_EQUIPMENT_PERMISSIONS } from "../constants/recordingEquipmentAccess";
import {
  canEditRecordingPhone, EMPTY_RECORDING_HISTORY_FILTERS, formatRecordingDuration,
  isOpenEquipmentAssignment, recordingAssignedEmployee, recordingAssignmentModeKey,
  recordingHistoryParams, recordingHistoryRange, recordingPhones,
} from "./recordingEquipment";

describe("equipment register and board", () => {
  it("models all 20 numbers, defaulting missing register entries and keeping server statuses", () => {
    const inactive = { phone_number: 4, active: false, status: "inactive", recording_username: "user", serial_number: "SN" };
    const overdue = { id: 21, phone_number: 20, status: "overdue", returned_at: null };
    const rows = recordingPhones([inactive], [overdue]);
    expect(rows.map(({ phone_number }) => phone_number)).toEqual(Array.from({ length: 20 }, (_, i) => i + 1));
    expect(rows[0]).toMatchObject({ active: true, recording_username: "", serial_number: "", status: "available", assignment: null });
    expect(rows[0]).toMatchObject({
      assigned_employee_id: null, assigned_employee_name: null, assigned_employee_active: null, fixed_assignment: false,
    });
    expect(rows[3]).toBe(inactive);
    expect(rows[19]).toMatchObject({ assignment: overdue, status: "overdue" });
  });

  it("uses the mapping even when inactive and never infers it from the current pickup", () => {
    const mapped = {
      phone_number: 4, status: "available", assigned_employee_id: 23, assigned_employee_name: "Ana",
      assigned_employee_active: false, fixed_assignment: true,
    };
    const [checkedOut, , , available] = recordingPhones([mapped], [{
      phone_number: 1, id: 21, employee_name: "Mario", status: "in_use",
    }]);
    expect(recordingAssignedEmployee(checkedOut)).toBeNull();
    expect(recordingAssignedEmployee(available)).toEqual({ id: 23, name: "Ana", active: false });
    expect(recordingAssignedEmployee({ ...mapped, assigned_employee_name: null, assigned_employee_active: null }))
      .toEqual({ id: 23, name: null, active: null });
    expect(recordingAssignmentModeKey(checkedOut.fixed_assignment)).toBe("recordingEquipment.assignmentShared");
    expect(recordingAssignmentModeKey(available.fixed_assignment)).toBe("recordingEquipment.assignmentFixed");
  });

  it("blocks register edits even when assignment details were redacted by the server", () => {
    expect(canEditRecordingPhone({ status: "in_use", assignment: null })).toBe(false);
    expect(canEditRecordingPhone({ status: "overdue", assignment: null })).toBe(false);
    expect(canEditRecordingPhone({ status: "available", assignment: { id: 4, returned_at: null } })).toBe(false);
    expect(canEditRecordingPhone({ status: "inactive", assignment: null })).toBe(true);
    expect(isOpenEquipmentAssignment({ id: 4, returned_at: "2026-12-13T23:59:00-05:00" })).toBe(false);
  });

  it("keeps history filters away from phone-only statuses and uses elapsed seconds from the API", () => {
    expect(recordingHistoryParams({ ...EMPTY_RECORDING_HISTORY_FILTERS, employee: " ", phone_number: 21, status: "inactive" }, null))
      .toBeUndefined();
    expect(formatRecordingDuration(null)).toBe("—");
    const translate = (key, values) => [key, values];
    expect(formatRecordingDuration(3660, translate)).toEqual(["recordingEquipment.hoursAndMinutes", { hours: 1, minutes: 1 }]);
  });

  it("uses the current ET date and Monday–Sunday weeks, even across a UTC day boundary", () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date("2026-11-02T03:00:00Z")); // Sunday 10 PM ET.
      for (const [preset, from_date, to_date] of [
        ["today", "2026-11-01", "2026-11-01"], ["yesterday", "2026-10-31", "2026-10-31"],
        ["thisWeek", "2026-10-26", "2026-11-01"], ["lastWeek", "2026-10-19", "2026-10-25"],
        ["last7", "2026-10-26", "2026-11-01"], ["last30", "2026-10-03", "2026-11-01"],
      ]) expect(recordingHistoryRange(preset)).toEqual({ from_date, to_date });
      expect(recordingHistoryParams({
        ...EMPTY_RECORDING_HISTORY_FILTERS, ...recordingHistoryRange("today"), preset: "today",
        recording_username: "Archive-1", phone_number: "5", status: "returned",
      }, "opaque")).toEqual({
        from_date: "2026-11-01", to_date: "2026-11-01", recording_username: "Archive-1",
        phone_number: 5, status: "returned", before_id: "opaque",
      });
    } finally {
      vi.useRealTimers();
    }
  });
});

it.each(["washpro", "veewash"])("does not imply exceptional-return permission for %s", (organization_slug) => {
  const user = { organization_slug, roles: ["ADMIN"], tenant_modules: { recording_equipment: true } };
  const { view, return: returns, manage } = RECORDING_EQUIPMENT_PERMISSIONS;
  expect(canAccessRecordingEquipment(user, (key) => key === view || key === manage, "return")).toBe(false);
  expect(canAccessRecordingEquipment(user, (key) => key === returns, "return")).toBe(true);
  expect(canAccessRecordingEquipment(user, (key) => key === returns, "view")).toBe(false);
});
