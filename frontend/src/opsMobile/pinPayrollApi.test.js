import axios from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getPinPayrollBatch, getPinPayrollBatches, patchPayoutBatch, postPinPayrollPayments, reversePayrollPayment } from "../api";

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
      amount: 25.03,
      payment_date: "2026-11-16",
      payment_method: "check",
      check_number: "abc123",
      reference: "memo",
      expected_outstanding: 100,
    }];
    const body = { payments, request_id: "request-1", mode: "individual" };
    await postPinPayrollPayments(42, body);
    expect(post).toHaveBeenCalledExactlyOnceWith(`${PATH}/42/payments`, body);
    expect(patch).not.toHaveBeenCalled();
  });

  it("preserves explicit PIN bulk mode even when one worker is eligible", async () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: { ok: true } });
    const body = {
      payments: [{ line_id: 9, payment_method: "cash", payment_date: "2026-11-16", expected_outstanding: 100 }],
      request_id: "request-2", mode: "bulk",
    };
    await postPinPayrollPayments(42, body);
    expect(post).toHaveBeenCalledExactlyOnceWith(`${PATH}/42/payments`, body);
  });
});

describe("desktop payment API", () => {
  const desktop = "/api/ta/payroll/payout-batches/42";
  it("forwards the partial amount and operation ID to the payroll batch action", async () => {
    const patch = vi.spyOn(axios, "patch").mockResolvedValue({ data: {} });
    const body = { action: "mark_line_paid", line_id: 9, payments: [{ line_id: 9, amount: 25.03 }], request_id: "request-3" };
    await patchPayoutBatch(42, body);
    expect(patch).toHaveBeenCalledExactlyOnceWith(desktop, body);
  });
  it("posts the reversal only to the audited desktop endpoint", async () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue({ data: {} });
    const body = { line_id: 9, event_id: "p1", reason: "Duplicate payment record", effective_date: "2026-11-16", request_id: "request-4" };
    await reversePayrollPayment(42, body);
    expect(post).toHaveBeenCalledExactlyOnceWith(`${desktop}/payment-reversals`, body);
  });
});
