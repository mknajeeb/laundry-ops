import { describe, expect, it } from "vitest";
import {
  onboardingLocksPayrollTab,
  shouldOpenPayrollDirectly,
} from "./payrollWorkspaceAccess";

describe("existing payroll profile", () => {
  it("opens Payroll without saving Basic again", () => {
    expect(shouldOpenPayrollDirectly(true)).toBe(true);
    expect(
      onboardingLocksPayrollTab({
        hasPayroll: true,
        onboardMaxStep: 0,
      }),
    ).toBe(false);
  });

  it("keeps a new employee on the existing create flow", () => {
    expect(shouldOpenPayrollDirectly(false)).toBe(false);
    expect(onboardingLocksPayrollTab({ hasPayroll: false, onboardMaxStep: 0 })).toBe(true);
    expect(onboardingLocksPayrollTab({ hasPayroll: false, onboardMaxStep: 1 })).toBe(false);
  });
});
