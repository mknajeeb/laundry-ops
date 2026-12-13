import axios from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  checkInPinRecordingEquipment,
  checkOutPinRecordingEquipment,
  getManagementRecordingEquipment,
  getPinRecordingEquipment,
} from "../api";
import { formatIsoEtWall } from "../utils/rinseTimeFormat";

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
    const cursor = 55;
    await getManagementRecordingEquipment(null);
    await getManagementRecordingEquipment(cursor);
    expect(requests.map(({ method, url }) => [method, url])).toEqual([
      ["get", "/api/management/recording-equipment"],
      ["get", "/api/management/recording-equipment"],
    ]);
    expect(requests[0].params).toBeUndefined();
    expect(requests[1].params).toEqual({ before_id: cursor });
    expect(requests[1].headers.get("Authorization")).toBe("Bearer manager-session");
    expect(requests[1].headers.has("X-Pin-Hub-Token")).toBe(false);
  });

  it("renders collection and return timestamps as Eastern time across a UTC day boundary", () => {
    expect(formatIsoEtWall("2026-12-13T23:50:00-05:00")).toBe("2026-12-13 23:50:00 ET");
    expect(formatIsoEtWall("2026-12-14T05:10:00Z")).toBe("2026-12-14 00:10:00 ET");
  });
});
