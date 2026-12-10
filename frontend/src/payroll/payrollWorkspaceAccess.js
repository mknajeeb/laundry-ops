/** Existing payroll profiles open Payroll immediately. New profiles stay on the create flow. */
export function shouldOpenPayrollDirectly(hasPayroll) {
  return Boolean(hasPayroll);
}

/**
 * First-visit onboarding locks Payroll until Basic is saved.
 * An existing payroll profile is already past that step, so Payroll stays open.
 */
export function onboardingLocksPayrollTab({
  hasPayroll = false,
  platformMode = false,
  onboardingFreeNav = false,
  onboardMaxStep = 0,
} = {}) {
  if (hasPayroll || platformMode || onboardingFreeNav) return false;
  return Number(onboardMaxStep) < 1;
}
