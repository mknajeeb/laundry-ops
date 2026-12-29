import { describe, expect, it } from "vitest";
import { scanOutsideSessions } from "./scanSessionMatch";

const records = [
  {
    role_segments: [
      { started_at: "2026-12-28T08:00:00-05:00", ended_at: "2026-12-28T12:00:00-05:00" },
    ],
  },
];

describe("scanOutsideSessions", () => {
  it("accepts a scan inside a recorded role session", () => {
    expect(scanOutsideSessions({ time_et: "2026-12-28 09:15:00" }, records)).toBe(false);
  });

  it("flags a scan outside recorded role sessions", () => {
    expect(scanOutsideSessions({ time_et: "2026-12-28 07:15:00" }, records)).toBe(true);
  });
});
