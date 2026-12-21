import { describe, expect, it } from "vitest";
import { createLatestRequest, describeRequest, describeResult, isStale } from "./performanceRequests";

// A transport that honours abort like axios does, and a second one that ignores it.
function slowGet(result, ms, { honourAbort = true } = {}) {
  return (signal) =>
    new Promise((resolve, reject) => {
      const timer = setTimeout(() => resolve(result), ms);
      if (honourAbort) {
        signal.addEventListener("abort", () => {
          clearTimeout(timer);
          reject(Object.assign(new Error("canceled"), { code: "ERR_CANCELED", name: "CanceledError" }));
        });
      }
    });
}

describe("what the screen says it shows", () => {
  it("labels a day from the response, not from the controls", () => {
    expect(describeResult({ period: "day", period_start: "2026-12-17", period_end: "2026-12-17" })).toBe("Day 2026-12-17");
  });
  it("labels a week and a month with their own range", () => {
    expect(describeResult({ period: "week", period_start: "2026-12-13", period_end: "2026-12-19" })).toBe("Week 2026-12-13 to 2026-12-19");
    expect(describeResult({ period: "month", period_start: "2026-11-01", period_end: "2026-11-30" })).toBe("Month 2026-11-01 to 2026-11-30");
  });
  it("handles a day payload that only carries period_start", () => {
    expect(describeResult({ period: "day", period_start: "2026-12-17" })).toBe("Day 2026-12-17");
  });
  it("describes the pending request separately", () => {
    expect(describeRequest("2026-12-19", "week")).toBe("Week ending 2026-12-19");
  });
  it("returns nothing for no data", () => {
    expect(describeResult(null)).toBe("");
  });
});

describe("stale data detection", () => {
  const shown = { date: "2026-12-17", period: "day" };
  it("is not stale when controls match the data", () => {
    expect(isStale(shown, "2026-12-17", "day")).toBe(false);
  });
  it("is stale when the period changed", () => {
    expect(isStale(shown, "2026-12-17", "month")).toBe(true);
  });
  it("is stale when the date changed", () => {
    expect(isStale(shown, "2026-12-18", "day")).toBe(true);
  });
  it("is never stale with nothing shown", () => {
    expect(isStale(null, "2026-12-18", "day")).toBe(false);
  });
});

describe("latest request wins (rapid switching)", () => {
  it("cancels the replaced request and delivers only the newest", async () => {
    const latest = createLatestRequest();
    const delivered = [];
    const errors = [];
    const settled = [];
    const opts = { onResult: (v) => delivered.push(v), onError: (e) => errors.push(e), onSettled: () => settled.push(1) };
    const day = latest.run(slowGet("day", 40), opts);
    const week = latest.run(slowGet("week", 20), opts);
    const month = latest.run(slowGet("month", 5), opts);
    await Promise.all([day, week, month]);
    expect(delivered).toEqual(["month"]);
    expect(errors).toEqual([]); // a cancelled request is not an error
    expect(settled).toHaveLength(1); // only the live request clears the loading state
  });

  it("an older slow answer cannot overwrite a newer fast one, even if the transport ignores abort", async () => {
    const latest = createLatestRequest();
    const delivered = [];
    const opts = { onResult: (v) => delivered.push(v) };
    const slowDay = latest.run(slowGet("day", 60, { honourAbort: false }), opts);
    const fastMonth = latest.run(slowGet("month", 5), opts);
    await Promise.all([slowDay, fastMonth]);
    expect(delivered).toEqual(["month"]);
  });

  it("an older failure cannot replace a newer success with an error", async () => {
    const latest = createLatestRequest();
    const delivered = [];
    const errors = [];
    const opts = { onResult: (v) => delivered.push(v), onError: (e) => errors.push(e) };
    const failing = latest.run(() => new Promise((_, reject) => setTimeout(() => reject(new Error("boom")), 30)), opts);
    const good = latest.run(slowGet("week", 5), opts);
    await Promise.all([failing, good]);
    expect(delivered).toEqual(["week"]);
    expect(errors).toEqual([]);
  });

  it("reports a real failure of the newest request", async () => {
    const latest = createLatestRequest();
    const errors = [];
    await latest.run(() => Promise.reject(new Error("server said no")), { onError: (e) => errors.push(e.message) });
    expect(errors).toEqual(["server said no"]);
  });

  it("abort() (unmount) delivers nothing", async () => {
    const latest = createLatestRequest();
    const delivered = [];
    const p = latest.run(slowGet("day", 20), { onResult: (v) => delivered.push(v) });
    latest.abort();
    await p;
    expect(delivered).toEqual([]);
    expect(latest.isActive()).toBe(false);
  });

  it("twenty rapid switches deliver exactly one result: the last", async () => {
    const latest = createLatestRequest();
    const delivered = [];
    const runs = [];
    for (let i = 0; i < 20; i += 1) {
      runs.push(latest.run(slowGet(`r${i}`, 30 - i), { onResult: (v) => delivered.push(v) }));
    }
    await Promise.all(runs);
    expect(delivered).toEqual(["r19"]);
  });
});
