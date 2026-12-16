import axios from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getPinPayrollBatch, getPinPayrollBatches, postPinPayrollPayments } from "../api";

const PATH = "/api/ta/payroll/mobile/batches";

afterEach(() => vi.restoreAllMocks());

describe("PIN payroll API", () => {
  it("requests only the scoped mobile list and on-demand mobile batch detail", async () => {
    const get = vi.spyOn(axios, "get").mockResolvedValue({ data: {} });
    const { signal } = new AbortController();
    for (const basis of ["period", "paid"]) {
      const params = { basis, from_date: "2026-11-15", to_date: "2026-11-16" };
      await getPinPayrollBatches(params, { signal });
      expect(get).toHaveBeenLastCalledWith(PATH, { params, signal });
    }
    await getPinPayrollBatch(42, { signal });
    expect(get).toHaveBeenLastCalledWith(`${PATH}/42`, { signal });
  });

  it("posts the reviewed payments without any desktop batch action", async () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { ok: true, batch_id: 42, count: 1 } });
    const patch = vi.spyOn(axios, "patch");
    const payments = [{
      line_id: 9,
      payment_date: "2026-11-16",
      payment_method: "check",
      check_number: "abc123",
      reference: "memo",
      expected_outstanding: 100,
    }];
    await postPinPayrollPayments(42, payments);
    expect(post).toHaveBeenCalledExactlyOnceWith(`${PATH}/42/payments`, { payments });
    expect(patch).not.toHaveBeenCalled();
  });
});
