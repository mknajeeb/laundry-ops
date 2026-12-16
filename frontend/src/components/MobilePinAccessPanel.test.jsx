import { describe, expect, it } from "vitest";
import {
  ISSUES_ACCESS_CHOICES,
  MOBILE_PIN_ACCESS_MODULES,
  issuesAccessHelp,
  mobilePinAccessSaveBody,
  normalizeMobilePinAccess,
} from "./MobilePinAccessPanel";

describe("MobilePinAccessPanel contracts", () => {
  it("exposes Role + Take a Break and optional apps without Clock", () => {
    expect(MOBILE_PIN_ACCESS_MODULES.map((m) => m.key)).toEqual([
      "switch_role",
      "take_break",
      "cleaning_tasks",
      "cleaning_task_review",
      "checklist",
      "inventory",
      "revenue_cost",
      "team_status",
      "checkout",
      "rush_checkout",
      "scan_chronology",
      "machines",
      "report_issue",
      "recording_equipment",
      "ops_dashboard",
      "payroll",
      "payroll_details",
      "payroll_payment",
      "issues",
    ]);
    expect(MOBILE_PIN_ACCESS_MODULES.map((m) => m.label)).toEqual([
      "Role",
      "Take a Break",
      "Tasks",
      "Task Review (supervisor)",
      "End-of-Day Checklist",
      "Inventory",
      "Revenue / Cash",
      "Team Status",
      "Checkout",
      "Rush Checkout",
      "Scan Chronology",
      "Machines",
      "Report Issue",
      "Recording Equipment",
      "Dashboard",
      "Payroll Summary",
      "Payroll Details",
      "Payroll Payment",
      "Issues",
    ]);
    expect(ISSUES_ACCESS_CHOICES.map((choice) => choice.value)).toEqual([
      "inherited",
      "allow",
      "deny",
    ]);
  });

  it("normalizes loaded API values into module booleans", () => {
    expect(
      normalizeMobilePinAccess({
        clock: 1,
        switch_role: 0,
        take_break: 1,
        cleaning_tasks: 1,
        cleaning_task_review: 0,
        checklist: true,
        inventory: false,
        revenue_cost: "1",
        team_status: 1,
        issues_access: "inherited",
        issues_effective: true,
        hang_dry: 1,
        extra: true,
      }),
    ).toEqual({
      switch_role: false,
      take_break: true,
      cleaning_tasks: true,
      cleaning_task_review: false,
      checklist: true,
      inventory: false,
      revenue_cost: true,
      team_status: true,
      checkout: false,
      rush_checkout: false,
      scan_chronology: false,
      machines: false,
      report_issue: false,
      recording_equipment: false,
      ops_dashboard: false,
      payroll: false,
      payroll_details: false,
      payroll_payment: false,
      issues_access: "inherited",
      issues_effective: true,
      clock_in_required: {
        switch_role: true,
        take_break: true,
        cleaning_tasks: false,
        cleaning_task_review: false,
        checklist: false,
        inventory: false,
        revenue_cost: false,
        team_status: false,
        checkout: false,
        rush_checkout: false,
        scan_chronology: false,
        machines: false,
        report_issue: false,
        recording_equipment: false,
        ops_dashboard: false,
        payroll: false,
        payroll_details: false,
        payroll_payment: false,
        issues: false,
      },
    });
  });

  it("keeps inherited Issues out of an unrelated tile save and sends an explicit choice only when selected", () => {
    expect(
      mobilePinAccessSaveBody({
        clock: true,
        inventory: true,
        hang_dry: true,
      }),
    ).toEqual({
      switch_role: false,
      take_break: false,
      cleaning_tasks: false,
      cleaning_task_review: false,
      checklist: false,
      inventory: true,
      revenue_cost: false,
      team_status: false,
      checkout: false,
      rush_checkout: false,
      scan_chronology: false,
      machines: false,
      report_issue: false,
      recording_equipment: false,
      ops_dashboard: false,
      payroll: false,
      payroll_details: false,
      payroll_payment: false,
      clock_in_required: {
        switch_role: true,
        take_break: true,
        cleaning_tasks: false,
        cleaning_task_review: false,
        checklist: false,
        inventory: false,
        revenue_cost: false,
        team_status: false,
        checkout: false,
        rush_checkout: false,
        scan_chronology: false,
        machines: false,
        report_issue: false,
        recording_equipment: false,
        ops_dashboard: false,
        payroll: false,
        payroll_details: false,
        payroll_payment: false,
        issues: false,
      },
    });
    expect(
      mobilePinAccessSaveBody({
        inventory: true,
        issues_access: "inherited",
        issues_effective: true,
      }).issues,
    ).toBeNull();
    expect(mobilePinAccessSaveBody({ issues_access: "allow" }).issues).toBe(true);
    expect(mobilePinAccessSaveBody({ issues_access: "deny" }).issues).toBe(false);
    expect(issuesAccessHelp("inherited", true)).toMatch(/Inherited/);
    expect(issuesAccessHelp("allow", false)).toMatch(/Explicit allow/);
    expect(issuesAccessHelp("deny", true)).toMatch(/Explicit deny/);
  });

  it("round-trips an independent Recording Equipment grant and its clock-in requirement", () => {
    const body = mobilePinAccessSaveBody(normalizeMobilePinAccess({
      recording_equipment: true,
      report_issue: false,
      clock_in_required: { recording_equipment: true, report_issue: false },
    }));
    expect(body.recording_equipment).toBe(true);
    expect(body.clock_in_required.recording_equipment).toBe(true);
    expect(body.report_issue).toBe(false);
    expect(body.clock_in_required.report_issue).toBe(false);
  });

  it("round-trips all payroll access and clock choices independently", () => {
    const body = mobilePinAccessSaveBody(normalizeMobilePinAccess({
      payroll: true,
      payroll_details: false,
      payroll_payment: true,
      clock_in_required: { payroll: false, payroll_details: true, payroll_payment: false },
    }));
    expect([body.payroll, body.payroll_details, body.payroll_payment]).toEqual([true, false, true]);
    expect([
      body.clock_in_required.payroll,
      body.clock_in_required.payroll_details,
      body.clock_in_required.payroll_payment,
    ]).toEqual([false, true, false]);
  });
});
