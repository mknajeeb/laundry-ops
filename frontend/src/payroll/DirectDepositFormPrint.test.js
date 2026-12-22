import { createElement } from "react";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import DirectDepositFormPrint, {
  buildDirectDepositPrefill,
  resolveDirectDepositSsnDisplay,
} from "./DirectDepositFormPrint";

describe("resolveDirectDepositSsnDisplay", () => {
  it("prefers full i9.ssn for W-2 employees (print form)", () => {
    expect(
      resolveDirectDepositSsnDisplay(
        { itin_ssn_last4: null },
        { i9: { ssn: "123-45-6789" } },
      ),
    ).toBe("123-45-6789");
  });

  it("falls back to masked payroll last4 when i9.ssn is absent", () => {
    expect(resolveDirectDepositSsnDisplay({ itin_ssn_last4: "6789" }, {})).toBe("***-**-6789");
  });

  it("returns empty when no tax id is on file", () => {
    expect(resolveDirectDepositSsnDisplay({}, {})).toBe("");
  });
});

describe("buildDirectDepositPrefill", () => {
  it("includes ssn_display from hr work_json.i9", () => {
    const prefill = buildDirectDepositPrefill(
      { first_name: "Paola", last_name: "Almiron" },
      { work_json: { i9: { ssn: "987654321" } } },
      {},
    );
    expect(prefill.ssn_display).toBe("987-65-4321");
  });

  it("uppercases state from mailing address", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      { work_json: { mailing: { state: "ny", city: "Brooklyn" } } },
      {},
    );
    expect(prefill.state).toBe("NY");
  });

  it("uppercases state from work root when mailing is absent", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      { work_json: { state: "ca" } },
      {},
    );
    expect(prefill.state).toBe("CA");
  });

  it("leaves pay amount blank when no numeric rate is stored", () => {
    const prefill = buildDirectDepositPrefill({}, { work_json: {} }, {});
    expect(prefill.pay_amount).toBe("");
  });

  it("uses the payroll hourly rate instead of a Full default", () => {
    const prefill = buildDirectDepositPrefill(
      { hourly_rate: 17 },
      { work_json: { pay_amount: "Full" } },
      {},
    );
    expect(prefill.pay_amount).toBe("17.00 per hour");
  });

  it("uses explicit pay_amount from profile when no payroll rate is present", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      { work_json: { pay_amount: "$500.00" } },
      {},
    );
    expect(prefill.pay_amount).toBe("500.00 per hour");
  });

  it("uses hourly_rate when pay_amount is absent", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      { work_json: { hourly_rate: "18.50" } },
      {},
    );
    expect(prefill.pay_amount).toBe("18.50 per hour");
  });

  it("maps saved Married Filing Jointly from W-4 compliance and does not default to Single", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      {
        work_json: {
          w4: { compliance: { filing_status: "mfj_or_qss", pay_frequency: "biweekly" } },
        },
      },
      {},
    );
    expect(prefill.federal_filing_status).toBe("mfj_or_qss");
    expect(prefill.pay_frequency).toBe("biweekly");
  });

  it("maps every supported federal filing status", () => {
    const cases = [
      ["single_or_mfs", "single_or_mfs"],
      ["mfj_or_qss", "mfj_or_qss"],
      ["hoh", "hoh"],
      ["married_joint", "mfj_or_qss"],
      ["Married Filing Jointly", "mfj_or_qss"],
      ["head_of_household", "hoh"],
      ["married_separate", "single_or_mfs"],
    ];
    for (const [saved, expected] of cases) {
      const prefill = buildDirectDepositPrefill(
        {},
        { work_json: { w4: { compliance: { filing_status: saved } } } },
        {},
      );
      expect(prefill.federal_filing_status).toBe(expected);
    }
  });

  it("uses saved pay type and shows the matching pay-amount unit", () => {
    const hourly = buildDirectDepositPrefill(
      { hourly_rate: 17 },
      { work_json: { pay_type: "hourly" } },
      {},
    );
    const salary = buildDirectDepositPrefill(
      { hourly_rate: 17 },
      { work_json: { pay_type: "salary" } },
      {},
    );
    expect(hourly.pay_type).toBe("hourly");
    expect(hourly.pay_amount).toBe("17.00 per hour");
    expect(salary.pay_type).toBe("salary");
    expect(salary.pay_amount).toBe("17.00 salary");
  });

  it("shows a saved weekly pay frequency instead of the old biweekly default", () => {
    const prefill = buildDirectDepositPrefill(
      {},
      { work_json: { w4: { compliance: { pay_frequency: "weekly" } } } },
      {},
    );
    expect(prefill.pay_frequency).toBe("weekly");
  });

  it("does not silently default a missing filing status to Single", () => {
    const prefill = buildDirectDepositPrefill({}, { work_json: { w4: { compliance: {} } } }, {});
    expect(prefill.federal_filing_status).toBe("");
  });
});

describe("DirectDepositFormPrint", () => {
  it("prints Married filing jointly and the numeric pay rate", () => {
    const prefill = buildDirectDepositPrefill(
      { first_name: "Samiya", last_name: "Fawad", hourly_rate: 17, hire_date: "2026-11-23" },
      {
        work_json: {
          w4: { compliance: { filing_status: "mfj_or_qss", pay_frequency: "biweekly" } },
        },
      },
      { employer_name: "VeeWash" },
    );
    const html = renderToStaticMarkup(createElement(DirectDepositFormPrint, { prefill }));
    const filing = html.split("Federal filing status")[1] || "";
    expect(html).toContain("17.00 per hour");
    expect(html).not.toContain(">Full<");
    expect(filing).toContain('vw-pill vw-pill--on"><span class="vw-pill-dot" aria-hidden="true"></span>Married filing jointly or Qualifying surviving spouse');
    expect(filing).toContain('vw-pill"><span class="vw-pill-dot" aria-hidden="true"></span>Single or Married filing separately');
    expect(html).toContain('vw-pill vw-pill--on"><span class="vw-pill-dot" aria-hidden="true"></span>Bi-weekly');
  });
});
