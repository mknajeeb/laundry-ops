import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { permissionRoleCodes } from "../authRoles";
import { mobilePinAccessSaveBody } from "../components/MobilePinAccessPanel.jsx";

const srcRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const apiSource = readFileSync(join(srcRoot, "api.js"), "utf8");
const profileSource = readFileSync(join(srcRoot, "pages/UserProfilePage.jsx"), "utf8");

const pinBase = {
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
};

describe("people session release gate", () => {
  it("sends the current login token ahead of a leftover payroll token", () => {
    expect(apiSource).toContain(
      'const bearer = getAuthToken() || localStorage.getItem("ta_token") || "";',
    );
    expect(apiSource).not.toContain("if (isTa)");
  });

  it("keeps the payroll token aligned with login and logout", () => {
    expect(apiSource).toContain('localStorage.setItem("ta_token", token)');
    expect(apiSource).toContain('localStorage.removeItem("ta_token")');
  });

  it("submits geofences and employment categories only when those lists changed", () => {
    expect(profileSource).toContain("canEditPayrollRecords && geofencesChanged");
    expect(profileSource).toContain("canEditPayrollRecords && categoriesChanged");
  });

  it("uses the App Roles list as the only role editor when linking payroll", () => {
    const choices = [
      { code: "CLOCK", name: "Clock" },
      { code: "UPLOAD", name: "Upload" },
      { code: "CHECKOUT", name: "Checkout" },
    ];
    const selected = permissionRoleCodes(["Clock", "UPLOAD"], choices);
    expect(permissionRoleCodes([...selected, "Checkout"], choices)).toEqual([
      "CLOCK", "UPLOAD", "CHECKOUT",
    ]);
    expect(profileSource).toMatch(/roles:\s*appRoleCodes\b/);
    expect(profileSource).toContain("wantsNewProfile && !appRoleCodes.length");
    expect(profileSource).not.toMatch(/\b(?:role_id\s*:|setRoleId\b|setTaRoleChoices\b)/);
  });
});

describe("mobile pin access stays independent of the other People sections", () => {
  it("preserves Inherited, Allow, and Deny", () => {
    expect(mobilePinAccessSaveBody({ ...pinBase, issues_access: "inherited" }).issues).toBe(null);
    expect(mobilePinAccessSaveBody({ ...pinBase, issues_access: "allow" }).issues).toBe(true);
    expect(mobilePinAccessSaveBody({ ...pinBase, issues_access: "deny" }).issues).toBe(false);
  });

  it("does not send payroll, management roles, or notification recipients", () => {
    const body = mobilePinAccessSaveBody({ ...pinBase, issues_access: "allow" });
    expect(body).not.toHaveProperty("roles");
    expect(body).not.toHaveProperty("user_ids");
    expect(body.payroll).toBe(false);
    expect(body).not.toHaveProperty("payroll_profile");
    expect(body).not.toHaveProperty("geofence_ids");
    expect(body).not.toHaveProperty("assignments");
  });
});
