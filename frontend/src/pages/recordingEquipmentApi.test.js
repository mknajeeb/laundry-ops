import axios from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  checkInPinRecordingEquipment,
  checkOutPinRecordingEquipment,
  getManagementRecordingEquipment,
  getMaintenanceRecordingEquipment,
  getPinRecordingEquipment,
  getRecordingEquipmentReservationHistory,
  recordExceptionalEquipmentReturn,
  searchRecordingEquipmentEmployees,
  updateMaintenanceRecordingPhone,
} from "../api";
import { formatIsoEtWall } from "../utils/rinseTimeFormat";
import { EMPTY_RECORDING_HISTORY_FILTERS, recordingHistoryParams } from "../utils/recordingEquipment";

const adapter = axios.defaults.adapter;

afterEach(() => {
  axios.defaults.adapter = adapter;
  vi.unstubAllGlobals();
});

function trackRequests() {
  vi.stubGlobal("localStorage", {
    getItem: (key) => key === "washpro_token" ? "manager-session" : null,
  });
  const requests = [];
  axios.defaults.adapter = async (config) => {
    requests.push(config);
    return { status: 200, data: {}, config };
  };
  return requests;
}

describe("Recording Equipment API contracts", () => {
  it("uses only the scoped PIN token and sends the exact action bodies", async () => {
    const requests = trackRequests();
    const base = "/api/employee-pin/recording-equipment";
    await getPinRecordingEquipment("employee-token");
    await checkInPinRecordingEquipment("employee-token", 20, "5cc3fad7-9e98-42da-b02c-a8faeb41847e");
    await checkOutPinRecordingEquipment("employee-token", 42);
    expect(requests.map(({ method, url }) => [method, url])).toEqual([
      ["get", base],
      ["post", `${base}/check-in`],
      ["post", `${base}/check-out`],
    ]);
    expect(requests.map(({ headers }) => headers.get("X-Pin-Hub-Token"))).toEqual([
      "employee-token", "employee-token", "employee-token",
    ]);
    expect(requests.some(({ headers }) => headers.has("Authorization"))).toBe(false);
    expect(requests[0].params).toBeUndefined();
    expect(JSON.parse(requests[1].data)).toEqual({
      phone_number: 20,
      request_id: "5cc3fad7-9e98-42da-b02c-a8faeb41847e",
    });
    expect(JSON.parse(requests[2].data)).toEqual({ assignment_id: 42 });
  });

  it("uses management auth and keyset pagination without sending a cursor for page one", async () => {
    const requests = trackRequests();
    await getManagementRecordingEquipment(recordingHistoryParams(EMPTY_RECORDING_HISTORY_FILTERS, null));
    await getManagementRecordingEquipment(recordingHistoryParams({
      from_date: "2026-12-12",
      to_date: "2026-12-13",
      recording_username: "Archive-8",
      phone_number: "8",
      status: "overdue",
    }, 55));
    expect(requests.map(({ method, url }) => [method, url])).toEqual([
      ["get", "/api/management/recording-equipment"],
      ["get", "/api/management/recording-equipment"],
    ]);
    expect(requests[0].params).toBeUndefined();
    expect(requests[1].params).toEqual({
      from_date: "2026-12-12", to_date: "2026-12-13", recording_username: "Archive-8",
      phone_number: 8, status: "overdue", before_id: 55,
    });
    expect(requests[1].headers.get("Authorization")).toBe("Bearer manager-session");
    expect(requests[1].headers.has("X-Pin-Hub-Token")).toBe(false);
  });

  it("uses separate authenticated return and phone-register requests with only the required fields", async () => {
    const requests = trackRequests();
    const register = "/api/maintenance/recording-equipment";
    await recordExceptionalEquipmentReturn(42, "Back at the desk");
    await getMaintenanceRecordingEquipment();
    await updateMaintenanceRecordingPhone(8, {
      active: false, recording_username: "capture8", serial_number: "SN08",
      assigned_employee_id: 17, fixed_assignment: true, status: "available", password: "omitted",
    });
    await updateMaintenanceRecordingPhone(8, {
      active: true, recording_username: "capture8", serial_number: "SN08",
      assigned_employee_id: null, fixed_assignment: false,
    });
    expect(requests.map(({ method, url }) => [method, url])).toEqual([
      ["post", "/api/management/recording-equipment/exceptional-return"],
      ["get", register],
      ["put", `${register}/8`],
      ["put", `${register}/8`],
    ]);
    expect(requests.every(({ headers }) => headers.get("Authorization") === "Bearer manager-session")).toBe(true);
    expect(JSON.parse(requests[0].data)).toEqual({ assignment_id: 42, reason: "Back at the desk" });
    expect(JSON.parse(requests[2].data)).toEqual({
      active: false, recording_username: "capture8", serial_number: "SN08",
      assigned_employee_id: 17, fixed_assignment: true,
    });
    expect(JSON.parse(requests[3].data)).toEqual({
      active: true, recording_username: "capture8", serial_number: "SN08",
      assigned_employee_id: null, fixed_assignment: false,
    });
  });

  it("uses the scoped employee directory without attendance filters", async () => {
    const requests = trackRequests();
    const { signal } = new AbortController();
    await searchRecordingEquipmentEmployees("  Ana Pérez ", signal);
    await searchRecordingEquipmentEmployees("", signal);
    expect(requests[0]).toMatchObject({
      method: "get", url: "/api/maintenance/recording-equipment/employees", params: { q: "Ana Pérez" }, signal,
    });
    expect(requests[1].params).toEqual({ q: "" });
    expect(requests[0].headers.get("Authorization")).toBe("Bearer manager-session");
    expect(requests[0].headers.has("X-Pin-Hub-Token")).toBe(false);
  });

  it("requests reservation audit by phone and only sends a cursor for older pages", async () => {
    const requests = trackRequests();
    const { signal } = new AbortController();
    await getRecordingEquipmentReservationHistory(8, null, signal);
    await getRecordingEquipmentReservationHistory(8, 41, signal);
    expect(requests).toHaveLength(2);
    for (const request of requests) {
      expect(request).toMatchObject({
        method: "get", url: "/api/management/recording-equipment/8/reservation-history", signal,
      });
      expect(request.headers.get("Authorization")).toBe("Bearer manager-session");
      expect(request.headers.has("X-Pin-Hub-Token")).toBe(false);
    }
    expect(requests[0].params).toBeUndefined();
    expect(requests[1].params).toEqual({ before_id: 41 });
  });

  it("renders collection and return timestamps as Eastern time across a UTC day boundary", () => {
    expect(formatIsoEtWall("2026-12-13T23:50:00-05:00")).toBe("2026-12-13 23:50:00 ET");
    expect(formatIsoEtWall("2026-12-14T05:10:00Z")).toBe("2026-12-14 00:10:00 ET");
  });
});
