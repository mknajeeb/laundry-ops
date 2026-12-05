import { describe, expect, it } from "vitest";
import { profileSaveFailureMessage, summarizeSettled } from "./profileSaveResult";

describe("profile save partial failure", () => {
  it("names the sections that saved and the sections that failed", () => {
    const summary = summarizeSettled([
      { label: "Login", ok: true },
      { label: "Payroll", ok: true },
      { label: "HR profile", ok: false, message: "The HR profile could not be saved." },
      { label: "Geofences", ok: true },
      { label: "Employment categories", ok: false, message: "Choose a valid employment category." },
    ]);
    expect(summary.ok).toBe(false);
    expect(summary.saved).toEqual(["Login", "Payroll", "Geofences"]);
    const text = profileSaveFailureMessage({
      saved: summary.saved,
      failed: summary.failed,
      noneLabel: "none",
      template:
        "Some sections did not save. Saved: {saved}. Not saved: {failed}. Your entries are still in the form.",
    });
    expect(text).toContain("Saved: Login, Payroll, Geofences");
    expect(text).toContain("HR profile: The HR profile could not be saved.");
    expect(text).toContain("Employment categories: Choose a valid employment category.");
    expect(text).not.toMatch(/^Saved$/);
  });

  it("does not describe a failed save as having no failures", () => {
    const summary = summarizeSettled([{ label: "Login", ok: false, message: "The login could not be saved." }]);
    expect(summary.ok).toBe(false);
    expect(summary.saved).toEqual([]);
  });
});
