import { describe, expect, it } from "vitest";
import { permissionRoleCodes } from "./authRoles";

const choices = [
  { code: "SYSTEM", name: "System user (not on payroll)" },
  { code: "CLOCK", name: "Clock" },
];

describe("permissionRoleCodes", () => {
  it("keeps the system permission and drops its classification label", () => {
    expect(permissionRoleCodes(
      ["SYSTEM", "SYSTEM USER (NOT ON PAYROLL)"],
      choices,
    )).toEqual(["SYSTEM"]);
  });

  it("maps the classification label back to the existing permission", () => {
    expect(permissionRoleCodes(["System user (not on payroll)"], choices)).toEqual(["SYSTEM"]);
  });

  it("omits a payroll classification that is not a permission label", () => {
    expect(permissionRoleCodes(["CLOCK", "W-2 EMPLOYEE"], choices)).toEqual(["CLOCK"]);
  });
});
