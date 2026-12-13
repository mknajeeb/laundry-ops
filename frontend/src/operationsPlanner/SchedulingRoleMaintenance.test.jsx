import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import SchedulingRoleMaintenance from "./SchedulingRoleMaintenance";
import { movedSchedulingRoleCodes, schedulingRoleChanges } from "./schedulingRoleMaintenanceModel";

describe("Scheduling Role Maintenance", () => {
  it("mounts inside Planner Settings and only loads roles after mounting", () => {
    const api = vi.fn();
    const html = renderToStaticMarkup(<SchedulingRoleMaintenance api={api} />);
    expect(html).toContain("Scheduling Role Maintenance");
    expect(html).toContain("Deactivation keeps existing shifts");
    expect(html).toContain("Loading scheduling roles");
    expect(api).not.toHaveBeenCalled();
  });

  it("reorders the active roles without dropping or enabling historical roles", () => {
    const roles = [
      { code: "wash", active: true },
      { code: "sort", active: false },
      { code: "fold", active: true },
    ];
    const active = roles.filter((role) => role.active);
    expect(movedSchedulingRoleCodes(roles, active, 1, -1)).toEqual(["fold", "sort", "wash"]);
    expect(movedSchedulingRoleCodes(roles, active, 0, -1)).toBeNull();
    expect(roles.map((role) => role.active)).toEqual([true, false, true]);
  });

  it("sends only changed role fields and explicitly clears the custom color", () => {
    const stored = { code: "fold", name: "Fold", short_code: "FLD", color: "#123456", display_order: 40, active: false };
    expect(schedulingRoleChanges({ ...stored, name: " Press ", short_code: " prs ", display_order: "20" }, stored))
      .toEqual({ name: "Press", short_code: "PRS", display_order: 20 });
    expect(schedulingRoleChanges({ ...stored, color: null }, stored)).toEqual({ color: null });
    expect(schedulingRoleChanges(stored, stored)).toEqual({});
    expect(schedulingRoleChanges({ name: "Runner", short_code: "run", color: null, display_order: "" }))
      .toEqual({ name: "Runner", short_code: "RUN", color: null });
  });
});
