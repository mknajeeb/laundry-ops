import { describe, expect, it, vi } from "vitest";
import { createPlannerWeekLoader } from "./plannerWeekLoader";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function harness(overrides = {}) {
  const callbacks = {
    getFlags: vi.fn().mockResolvedValue({ manager_pilot: true }),
    getWeek: vi.fn(),
    onFlags: vi.fn(),
    onDisabled: vi.fn(),
    onWeek: vi.fn(),
    ...overrides,
  };
  return { ...callbacks, ...createPlannerWeekLoader(callbacks) };
}

describe("Planner week loading", () => {
  it("does not display or select the default week after explicit navigation, even before its next load starts", async () => {
    const defaultResponse = deferred();
    const chosen = { planner: { week_monday: "2026-12-28" } };
    const h = harness();
    h.getWeek.mockReturnValueOnce(defaultResponse.promise).mockResolvedValueOnce(chosen);
    const first = h.load("");
    await Promise.resolve();
    expect(h.getWeek).toHaveBeenCalledWith("");

    h.invalidate();
    defaultResponse.resolve({ planner: { week_monday: "2026-12-14" } });
    await first;
    expect(h.onWeek).not.toHaveBeenCalled();

    await h.load("2026-12-28");
    expect(h.onWeek).toHaveBeenCalledExactlyOnceWith(chosen, "2026-12-28");
  });

  it("keeps the newest explicitly selected week when requests finish out of order", async () => {
    const earlier = deferred();
    const later = { planner: { week_monday: "2026-12-28" } };
    const h = harness();
    h.getWeek.mockReturnValueOnce(earlier.promise).mockResolvedValueOnce(later);
    const first = h.load("2026-12-21", { refreshFlags: false });
    await h.load("2026-12-28");
    const previous = { planner: { week_monday: "2026-12-21" } };
    earlier.resolve(previous);
    expect(await first).toEqual(previous);
    expect(h.onWeek).toHaveBeenCalledExactlyOnceWith(later, "2026-12-28");
  });

  it("does not let stale errors or disabled flags undo a later successful load", async () => {
    const oldStatus = deferred();
    const oldWeek = deferred();
    const onError = vi.fn();
    const chosen = { planner: { week_monday: "2026-12-28" } };
    const h = harness();
    h.getFlags.mockReturnValueOnce(oldStatus.promise);
    h.getWeek.mockReturnValueOnce(oldWeek.promise).mockResolvedValueOnce(chosen);
    const outdatedStatus = h.load("", { onError });
    const outdatedWeek = h.load("2026-12-21", { onError });
    await Promise.resolve();
    await h.load("2026-12-28", { onError });

    oldStatus.resolve({ manager_pilot: false });
    oldWeek.reject(new Error("Earlier week unavailable"));
    await Promise.all([outdatedStatus, outdatedWeek]);
    expect(h.onDisabled).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
    expect(h.onWeek).toHaveBeenCalledExactlyOnceWith(chosen, "2026-12-28");
  });
});
