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
import { pinHubSessionFromApi } from "../utils/pinHubSession";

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
  it("lets a floor employee report only when that checkbox and the company module are on", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        report_issue_allowed: true,
        features: { issues: { allowed: false } },
      }),
    ).toBe(true);
  });

  it("does not treat the manager Issues tile or an Issues allow as Report Issue", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        issue_reports_enabled: true,
        issues_access: "allow",
        features: { issues: { allowed: true } },
      }),
    ).toBe(false);
  });

  it("does not use a System employment category as the Report Issue permission", () => {
    expect(
      employeeMayReportIssues({
        is_system: true,
        report_issue_allowed: true,
        issues_access: "deny",
      }),
    ).toBe(true);
    expect(
      employeeMayReportIssues({
        is_system: true,
        report_issue_allowed: false,
        issue_reports_enabled: true,
      }),
    ).toBe(false);
  });

  it("keeps Report Issue separate from an Issues deny and shows a disabled tile when the company module is off", () => {
    expect(
      employeeMayReportIssues({
        is_system: false,
        issues_access: "deny",
        report_issue_allowed: true,
      }),
    ).toBe(true);
    expect(
      employeeIssueReportTile({
        report_issue_grant: true,
        issue_reports_enabled: false,
      }).disabled,
    ).toBe(true);
    expect(
      employeeIssueReportTile({
        issues_access: "allow",
        issue_reports_enabled: true,
        features: { issues: { allowed: true } },
      }),
    ).toBe(null);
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

  it("keeps Report Issue on the menu after the hub response is stored", () => {
    for (const slug of ["veewash", "washpro"]) {
      const session = pinHubSessionFromApi(
        {
          token: "hub-token",
          organization_slug: slug,
          employee_id: slug === "veewash" ? 60 : 10,
          issue_reports_enabled: true,
          issues_access: "deny",
          report_issue_grant: true,
          report_issue_allowed: true,
          report_issue_needs_clock: false,
          features: {
            machines: { id: "machines", allowed: true },
            scan_chronology: { id: "scan_chronology", allowed: false },
            issues: { id: "issues", allowed: false },
          },
        },
        { pin: "1234", slug },
      );
      expect(employeeIssueReportTile(session)).toEqual({
        id: "lost_found_report",
        disabled: false,
      });
      expect(session.features.machines.allowed).toBe(true);
      expect(session.features.scan_chronology.allowed).toBe(false);
    }
    const needsClock = pinHubSessionFromApi(
      {
        token: "hub-token",
        organization_slug: "veewash",
        report_issue_grant: true,
        report_issue_allowed: false,
        report_issue_needs_clock: true,
        issue_reports_enabled: true,
      },
      { pin: "1234", slug: "veewash" },
    );
    expect(employeeIssueReportTile(needsClock).disabled).toBe(true);
  });

  it("shows Report Issue from the company module and the employee choice, not the manager Issues grant", () => {
    expect(page).toContain("pinHubSessionFromApi(body, { pin: cleanPin, slug })");
    expect(page).toContain("employeeIssueReportTile(hub, t)");
    const lost = page.slice(
      page.indexOf('featureId === "lost_found_report"'),
      page.indexOf('featureId === "my_training"'),
    );
    expect(lost).toContain("!employeeMayReportIssues(hub)");
    expect(lost).not.toContain("issues?.allowed");
  });
});
