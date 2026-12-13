import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../i18n/I18nContext";
import OpsSwitchRoleFlow from "./OpsSwitchRoleFlow";
import OpsRoleFirstSelector from "./OpsRoleFirstSelector";
import { flattenRoleCombos, groupCombosByFamily, resolvePrimaryRoleTap } from "./switchRoleFlowHelpers";
import { createSwitchRoleController } from "./createSwitchRoleController";

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal(),
  getSavedUser: () => null,
}));

const customers = [
  { id: 21, name: "DHS", logo_url: "/assets/customer-dhs.png" },
  { id: 42, name: "YWCA" },
];
const washproTree = [
  { id: 11, code: "RINSE_WF", name: "Rinse Wash & Fold", roles: [{ id: 31, name: "Operator" }] },
  { id: 12, code: "RINSE_HD", name: "Rinse Hang Dry", roles: [{ id: 32, code: "HANG_DRY" }] },
  { id: 13, code: "WASHPRO", name: "Non-Rinse", roles: [{ id: 31, name: "Operator", customers }] },
];
const veewashTree = [
  washproTree[0],
  { id: 15, code: "DROP_OFF", name: "Drop Off", roles: [{ id: 31, name: "Operator" }] },
];
const [rinseCombo, , washproCombo] = flattenRoleCombos(washproTree);

function render(Component, props) {
  return renderToStaticMarkup(createElement(I18nProvider, null, createElement(Component, props)));
}

describe("role and customer surfaces", () => {
  it("uses the Washpro display label and hanger icon without changing legacy VeeWash", () => {
    const washpro = render(OpsRoleFirstSelector, {
      selectionTree: washproTree,
      organizationSlug: "washpro",
      currentCategoryId: 13,
      currentRoleId: 31,
      currentCustomerId: 21,
    });
    expect(washpro).toContain('aria-label="Washpro Wash-Dry, Washpro · DHS · Current"');
    expect(washpro).toContain('aria-label="Rinse Hang Dry"');
    expect(washpro).toContain('data-testid="CheckroomOutlinedIcon"');
    expect(washpro).not.toContain("Non-Rinse");
    const legacy = render(OpsRoleFirstSelector, {
      selectionTree: veewashTree,
      organizationSlug: "veewash",
      currentCategoryId: 15,
      currentRoleId: 31,
    });
    expect(legacy).toContain('aria-label="VeeWash Wash-Dry-Fold, Non-Rinse · Current"');
  });

  it("retains company branding, language and Lock while changing Back to return to roles", () => {
    const props = {
      selectionTree: washproTree,
      organizationSlug: "washpro",
      logoSrc: "/assets/test-washpro-logo.png",
      onBack: vi.fn(),
      onBackToRoles: vi.fn(),
      onLock: vi.fn(),
    };
    const roles = render(OpsSwitchRoleFlow, props);
    const customer = render(OpsSwitchRoleFlow, { ...props, customerCombo: washproCombo });
    for (const html of [roles, customer]) {
      expect(html).toContain('src="/assets/test-washpro-logo.png"');
      expect(html).toContain('aria-label="Language"');
      expect(html).toContain('aria-label="Lock"');
    }
    expect(roles).toContain('aria-label="Back to PIN"');
    expect(customer).toContain('aria-label="Back"');
    expect(customer).toContain("Wash-Dry · Choose Customer");
    expect(customer).toContain('src="/assets/customer-dhs.png"');
    expect(customer).toContain('data-testid="BusinessOutlinedIcon"');
  });

  it("marks the actual customer only when the category and role both match", () => {
    const current = {
      currentCategoryId: "13",
      currentRoleId: "31",
      currentCustomerId: "21",
      customerCombo: washproCombo,
    };
    expect(render(OpsRoleFirstSelector, current)).toContain('aria-label="DHS, Current"');
    for (const override of [{ currentCategoryId: 11 }, { currentRoleId: 32 }, { markCurrent: false }]) {
      expect(render(OpsRoleFirstSelector, { ...current, ...override })).not.toContain("DHS, Current");
    }
  });

  it("shows a resume confirmation with the persisted customer's name", () => {
    const html = render(OpsSwitchRoleFlow, {
      organizationSlug: "washpro",
      resuming: true,
      success: true,
      successBody: {
        segment: { category_name: "Non-Rinse", role_code: "FOLDER", customer_name: "DHS" },
      },
    });
    expect(html).toContain("Work Resumed");
    expect(html).toContain("Fold | Washpro · DHS");
    expect(html).not.toContain("Role Changed");
  });

  it("only opens a customer step for the selected category and role with scoped customers", () => {
    const groups = groupCombosByFamily(flattenRoleCombos(washproTree), { organizationSlug: "washpro" });
    const [rinse, washpro] = groups.map((family) => family.roleGroups[0]);
    expect(resolvePrimaryRoleTap({ ...rinse })).toMatchObject({
      action: "switch", combo: { categoryId: 11, roleId: 31, customers: [] },
    });
    expect(resolvePrimaryRoleTap({ ...washpro, currentCategoryId: 13, currentRoleId: 31 }))
      .toMatchObject({ action: "switch", combo: { categoryId: 13, roleId: 31, customers } });
  });
});

describe("customer assignment submissions", () => {
  it("skips the exact current customer but submits a different customer on the same role", async () => {
    const api = vi.fn().mockResolvedValue({ status: 200, data: { ok: true } });
    const controller = createSwitchRoleController({
      selectionTree: washproTree,
      currentCategoryId: 13,
      currentRoleId: 31,
      currentCustomerId: 21,
      slug: "washpro",
      pin: "1234",
      switchRoleApi: api,
      createIdempotencyKey: () => "one",
      successDelayMs: 0,
    });
    expect(await controller.selectCombo(washproCombo, 21)).toMatchObject({ called: false });
    expect(await controller.selectCombo(washproCombo, 42)).toMatchObject({ called: true, ok: true });
    expect(api).toHaveBeenCalledExactlyOnceWith("washpro", "1234", {
      category_id: 13, role_id: 31, customer_id: 42, idempotency_key: "one",
    });
  });

  it("keeps a failed customer's key for retry and uses a fresh key for a different assignment", async () => {
    const api = vi.fn().mockResolvedValue({ status: 500, data: {} });
    const createIdempotencyKey = vi.fn().mockReturnValueOnce("one").mockReturnValueOnce("two");
    const controller = createSwitchRoleController({ switchRoleApi: api, createIdempotencyKey });
    await controller.selectCombo(washproCombo, 21);
    await controller.selectCombo(washproCombo, 21);
    await controller.selectCombo(rinseCombo);
    expect(api.mock.calls.map(([, , payload]) => payload)).toEqual([
      { category_id: 13, role_id: 31, customer_id: 21, idempotency_key: "one" },
      { category_id: 13, role_id: 31, customer_id: 21, idempotency_key: "one" },
      { category_id: 11, role_id: 31, idempotency_key: "two" },
    ]);
  });
});
