import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  directResumeNeedsRolePicker,
  employeeIssueReportTile,
  employeeMayReportIssues,
  resumeNeedsRole,
} from "./employeeReleaseGates";

const hiddenOnBreak = { allowed: false, hidden: true, blocked_reason: "on_break" };

describe("break recovery release gate", () => {
  it("keeps the role picker for VeeWash when Role is hidden only because of the break", () => {
    expect(resumeNeedsRole("veewash", hiddenOnBreak)).toBe(true);
    expect(resumeNeedsRole("veewash", { allowed: true })).toBe(true);
  });

  it("ends a Washpro break directly, including when Role is hidden", () => {
    expect(resumeNeedsRole("washpro", hiddenOnBreak)).toBe(false);
    expect(resumeNeedsRole("washpro", { allowed: false })).toBe(false);
    expect(resumeNeedsRole("washpro", null)).toBe(false);
  });

  it("ends the break directly when role tracking is off", () => {
    expect(resumeNeedsRole("veewash", { allowed: false })).toBe(false);
    expect(resumeNeedsRole("other", { allowed: false, blocked_reason: "feature_disabled" })).toBe(
      false,
    );
  });

  it("opens the role picker when a direct resume still needs a role", () => {
    expect(
      directResumeNeedsRolePicker(200, { ok: true, needs_selection: true, on_break: true }),
    ).toBe(true);
    expect(directResumeNeedsRolePicker(200, { ok: true, on_break: false })).toBe(false);
    expect(directResumeNeedsRolePicker(400, { ok: false, error: "Could not end break" })).toBe(
      false,
    );
  });
});

describe("report issue permission release gate", () => {
  it("lets a floor employee report when the company Issues module is on", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        issue_reports_enabled: true,
        features: { issues: { allowed: false } },
      }),
    ).toBe(true);
  });

  it("does not treat the manager Issues tile as permission to file a report by itself when the company module is off", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        issue_reports_enabled: false,
        features: { issues: { allowed: true } },
      }),
    ).toBe(false);
  });

  it("keeps system accounts from filing reports", () => {
    expect(
      employeeMayReportIssues({
        is_system: true,
        issue_reports_enabled: true,
        features: { issues: { allowed: true } },
      }),
    ).toBe(false);
  });

  it("respects an explicit Deny even when the company Issues module is on", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        issues_access: "deny",
        issue_reports_enabled: true,
      }),
    ).toBe(false);
    expect(
      employeeIssueReportTile({
        issues_access: "allow",
        issue_reports_enabled: false,
      }).disabled,
    ).toBe(true);
    expect(
      employeeIssueReportTile({
        issues_access: "inherited",
        issue_reports_enabled: false,
      }),
    ).toBe(null);
  });

  it("falls back to the manager tile only when the company flag is absent", () => {
    expect(employeeMayReportIssues({ features: { issues: { allowed: true } } })).toBe(true);
    expect(employeeMayReportIssues({ features: { issues: { allowed: false } } })).toBe(false);
  });
});

describe("employee hub uses the release gates", () => {
  const page = readFileSync(
    join(dirname(fileURLToPath(import.meta.url)), "../pages/EmployeePinHubPage.jsx"),
    "utf8",
  );

  it("does not treat a hidden Role tile as role tracking being off", () => {
    expect(page).toContain("resumeNeedsRole(slug, hub?.features?.switch_role)");
    expect(page).not.toContain("switch_role?.allowed !== true");
    expect(page).not.toContain('slug === "washpro" || hub?.features?.switch_role?.allowed');
  });

  it("shows Report Issue from the company module and the employee choice, not the manager Issues grant", () => {
    expect(page).toContain("employeeIssueReportTile(hub, t)");
    const lost = page.slice(
      page.indexOf('featureId === "lost_found_report"'),
      page.indexOf('featureId === "my_training"'),
    );
    expect(lost).toContain("!employeeMayReportIssues(hub)");
    expect(lost).not.toContain("issues?.allowed");
  });
});
