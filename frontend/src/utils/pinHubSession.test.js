import { beforeEach, describe, expect, it } from "vitest";
import { buildPinLauncherTiles } from "../opsMobile/buildPinLauncherTiles";
import { employeeIssueReportTile } from "../opsMobile/employeeReleaseGates";
import {
  clearPinHubSession,
  loadPinHubSession,
  pinHubSessionFromApi,
  savePinHubSession,
} from "./pinHubSession";

function memoryStorage() {
  const data = new Map();
  return {
    getItem(key) {
      return data.has(key) ? data.get(key) : null;
    },
    setItem(key, value) {
      data.set(key, String(value));
    },
    removeItem(key) {
      data.delete(key);
    },
  };
}

const MODULES = [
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
  "issues",
  "ops_dashboard",
  "payroll",
];

function apiBody({ slug, employeeId, clockedIn, reportNeedsClock }) {
  const features = {};
  for (const id of MODULES) {
    const clockInRequired = id === "checkout" || id === "machines" || id === "cleaning_tasks";
    features[id] = {
      id,
      allowed: id !== "issues" && id !== "ops_dashboard" && id !== "payroll",
      clock_in_required: clockInRequired,
      disabled: clockInRequired && !clockedIn,
      hidden: false,
      blocked_reason: clockInRequired && !clockedIn ? "not_clocked_in" : null,
      disabled_helper: clockInRequired && !clockedIn ? "Clock in at the attendance kiosk first." : "",
    };
  }
  features.scan_chronology.allowed = slug === "veewash";
  features.scan_chronology.clock_in_required = false;
  features.scan_chronology.disabled = false;
  return {
    ok: true,
    token: `hub-${slug}`,
    organization_slug: slug,
    organization_id: slug === "veewash" ? 3 : 1,
    employee_id: employeeId,
    employee_name: slug === "veewash" ? "Jassi" : "Corazon Gomez Suero",
    employee_first_name: slug === "veewash" ? "Jassi" : "Corazon",
    expires_in_seconds: 3600,
    features,
    feature_order: MODULES,
    maintenance_token: null,
    attendance: { clocked_in: clockedIn, on_break: false },
    selection_tree: [],
    is_system: false,
    management_access: false,
    issue_reports_enabled: true,
    issues_access: "deny",
    report_issue_grant: true,
    report_issue_allowed: !reportNeedsClock || clockedIn,
    report_issue_needs_clock: reportNeedsClock && !clockedIn,
  };
}

beforeEach(() => {
  globalThis.sessionStorage = memoryStorage();
});

describe("PIN session keeps the API permission and clock-in fields", () => {
  for (const slug of ["veewash", "washpro"]) {
    for (const clockedIn of [false, true]) {
      it(`keeps ${slug} fields when the employee is ${clockedIn ? "clocked in" : "clocked out"}`, () => {
        const body = apiBody({
          slug,
          employeeId: slug === "veewash" ? 60 : 10,
          clockedIn,
          reportNeedsClock: false,
        });
        const session = pinHubSessionFromApi(body, { pin: "1234", slug });
        expect(session.issues_access).toBe("deny");
        expect(employeeIssueReportTile(session)).toEqual({
          id: "lost_found_report",
          disabled: false,
        });
        for (const id of ["machines", "scan_chronology", "cleaning_tasks", "checkout"]) {
          expect(session.features[id].allowed).toBe(body.features[id].allowed);
          expect(session.features[id].clock_in_required).toBe(body.features[id].clock_in_required);
          expect(session.features[id].disabled).toBe(body.features[id].disabled);
        }
        const tiles = buildPinLauncherTiles({
          features: session.features,
          featureOrder: session.feature_order,
          attendance: session.attendance,
        });
        const checkout = tiles.find((tile) => tile.id === "checkout");
        const machines = tiles.find((tile) => tile.id === "machines");
        const tasks = tiles.find((tile) => tile.id === "cleaning_tasks");
        expect(Boolean(checkout.disabled)).toBe(!clockedIn);
        expect(Boolean(machines.disabled)).toBe(!clockedIn);
        expect(Boolean(tasks.disabled)).toBe(!clockedIn);
        if (slug === "veewash") {
          expect(tiles.some((tile) => tile.id === "scan_chronology" && !tile.disabled)).toBe(true);
        } else {
          expect(tiles.some((tile) => tile.id === "scan_chronology")).toBe(false);
        }
        expect(tiles.some((tile) => tile.id === "issues")).toBe(false);
        expect(tiles.some((tile) => tile.id === "payroll")).toBe(false);

        savePinHubSession(session);
        const refreshed = loadPinHubSession();
        expect(refreshed.report_issue_allowed).toBe(true);
        expect(refreshed.features.checkout.clock_in_required).toBe(true);
        expect(refreshed.pin).toBe("1234");

        clearPinHubSession();
        expect(loadPinHubSession()).toBeNull();

        const again = pinHubSessionFromApi(body, { pin: "1234", slug });
        savePinHubSession(again);
        expect(loadPinHubSession().token).toBe(`hub-${slug}`);
      });
    }
  }

  it("shows Report Issue as disabled when clock-in is required and the employee is clocked out", () => {
    const session = pinHubSessionFromApi(
      apiBody({ slug: "veewash", employeeId: 60, clockedIn: false, reportNeedsClock: true }),
      { pin: "1234", slug: "veewash" },
    );
    expect(employeeIssueReportTile(session)).toEqual({
      id: "lost_found_report",
      disabled: true,
      disabledHelper: "Clock in at the attendance kiosk first.",
    });
    const clockedIn = pinHubSessionFromApi(
      apiBody({ slug: "washpro", employeeId: 10, clockedIn: true, reportNeedsClock: true }),
      { pin: "1234", slug: "washpro" },
    );
    expect(employeeIssueReportTile(clockedIn).disabled).toBe(false);
  });
});
