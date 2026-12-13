import axios from "axios";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import ExternalPartnerAccessPanel, { PartnerAccessEditor, PartnerAccessHistory } from "./ExternalPartnerAccessPanel";
import {
  getExternalPartnerAccess, normalizePartnerConfig, partnerConfigError, partnerEffectiveStatus,
  putExternalPartnerAccess, setPartnerSelection,
} from "./externalPartnerAccess";

const accounts = [{ id: 12, name: "Rinse Reviewer", username: "rinse.review" }];
const legacy = normalizePartnerConfig();
const equipmentDraft = ({ equipment, ...patch } = {}) => ({
  ...legacy,
  modules: { ...legacy.modules, recording_equipment: true },
  ...patch,
  equipment: { customer_key: "rinse", phone_numbers: [3, 20], account_ids: [12], ...equipment },
});
const companyModules = { performance: true, weekly_schedule: true, recording_equipment: true };
const snapshot = {
  accounts,
  config: legacy,
  company_modules: companyModules,
  history: [],
};
const axiosAdapter = axios.defaults.adapter;

afterEach(() => {
  axios.defaults.adapter = axiosAdapter;
  vi.unstubAllGlobals();
});

it("keeps all legacy rules inherited and equipment unshared by default", () => {
  expect(legacy).toEqual({
    account_ids: null,
    modules: {
      performance: null, weekly_schedule: null, task_review: null, inventory: null, recording_equipment: false,
    },
    equipment: { customer_key: null, phone_numbers: [], account_ids: [] },
  });
  expect(normalizePartnerConfig({ account_ids: [], modules: { performance: false, weekly_schedule: true } })).toMatchObject({
    account_ids: [],
    modules: { performance: false, weekly_schedule: true, recording_equipment: false },
  });
  expect(partnerConfigError(legacy, accounts)).toBe("");
  expect(setPartnerSelection([20, 2], 1, true)).toEqual([1, 2, 20]);
  expect(setPartnerSelection([1, 2, 20], 2, false)).toEqual([1, 20]);
});

it("requires a separate active equipment roster, a customer and explicit phone numbers", () => {
  expect(partnerConfigError(equipmentDraft({ account_ids: [12], equipment: { account_ids: [] } }), accounts)).toMatch(/named active Rinse/);
  expect(partnerConfigError(equipmentDraft({ equipment: { account_ids: [80] } }), accounts)).toMatch(/unavailable accounts/);
  expect(partnerConfigError(equipmentDraft({ equipment: { customer_key: null } }), accounts)).toMatch(/Choose Rinse/);
  expect(partnerConfigError(equipmentDraft({ equipment: { phone_numbers: [] } }), accounts)).toMatch(/Select at least one/);
  expect(partnerConfigError(equipmentDraft({ account_ids: [] }), accounts)).toBe("");
  expect(partnerConfigError(equipmentDraft(), accounts)).toBe("");
});

it("reports company limits separately from the partner setting and named access", () => {
  const draft = equipmentDraft({ modules: { ...equipmentDraft().modules, inventory: true } });
  expect(partnerEffectiveStatus(draft, companyModules, "inventory", accounts)).toBe("Off — company module is off");
  expect(partnerEffectiveStatus(draft, companyModules, "performance", accounts)).toBe("Existing restrictions apply");
  expect(partnerEffectiveStatus(legacy, companyModules, "recording_equipment", accounts)).toBe("Off — partner access is off");
  expect(partnerEffectiveStatus(draft, companyModules, "recording_equipment", accounts)).toBe("On for eligible accounts");
  expect(partnerEffectiveStatus({ ...draft, account_ids: [] }, companyModules, "performance", accounts)).toMatch(/no eligible/);
  expect(partnerEffectiveStatus(equipmentDraft({ equipment: { account_ids: [] } }), companyModules, "recording_equipment", accounts)).toMatch(/roster incomplete/);
});

describe.each([{ id: 1, name: "Washpro" }, { id: 3, name: "VeeWash" }])("authorized $name admin", ({ id }) => {
  it("uses the active session and the exact selected scope and version on save", async () => {
    const requests = [];
    vi.stubGlobal("localStorage", {
      getItem: (key) => key === "washpro_token" ? "test-admin-session" : null,
    });
    axios.defaults.adapter = async (config) => {
      requests.push(config);
      return { status: 200, data: {}, config };
    };
    const scope = { company_id: id, partner_key: "rinse" };
    const signal = new AbortController().signal;
    await getExternalPartnerAccess(null, signal);
    await getExternalPartnerAccess(scope, signal);
    await putExternalPartnerAccess({ ...scope, version: 5, accounts }, equipmentDraft());

    expect(requests.map(({ method, url }) => [method, url])).toEqual(
      ["get", "get", "put"].map((method) => [method, "/auth/organization/external-partner-access"]),
    );
    expect(requests.every(({ headers }) => headers.get("Authorization") === "Bearer test-admin-session")).toBe(true);
    expect(requests[0].params).toBeUndefined();
    expect(requests[0].signal).toBe(signal);
    expect(requests[1].params).toEqual(scope);
    expect(JSON.parse(requests[2].data)).toEqual({ ...scope, config: equipmentDraft(), version: 5 });
  });
});

function renderEditor(draft, props = {}) {
  return renderToStaticMarkup(
    <PartnerAccessEditor snapshot={snapshot} draft={draft} setDraft={vi.fn()} onSave={vi.fn()} {...props} />,
  );
}

it("starts closed and requires deliberate selection and save of a dedicated pool", () => {
  const panel = renderToStaticMarkup(<ExternalPartnerAccessPanel />);
  expect(panel).toContain("External Partner Access");
  expect(panel).not.toContain("Save partner access");

  const html = renderEditor(equipmentDraft());
  expect(html).toContain("Rinse Reviewer (rinse.review)");
  expect(html).toContain('aria-label="Recording Equipment accounts"');
  expect(html).not.toContain('aria-label="Named Rinse accounts"');
  expect(html).toContain("dedicated Rinse pool");
  expect(html).toContain("customer stays internal");
  expect(html).toContain("Select All");
  expect(html).toContain("2 of 20 phones selected");
  expect(html.match(/aria-label="Phone \d+"/g)).toHaveLength(20);
  const checkedNumbers = [...html.matchAll(/<input\b[^>]*aria-label="Phone (\d+)"[^>]*checked=""/g)]
    .map((match) => Number(match[1]));
  expect(checkedNumbers).toEqual([3, 20]);
  expect(html).toMatch(/<button[^>]*type="submit"(?![^>]*disabled)[^>]*>Save partner access<\/button>/);
  expect(renderEditor(legacy)).toMatch(/<button[^>]*disabled=""[^>]*>Save partner access<\/button>/);
  expect(renderEditor(equipmentDraft(), { conflict: true })).toMatch(/<button[^>]*disabled=""[^>]*>Save partner access<\/button>/);
});

it("keeps the authoritative saved visibility separate from its draft preview", () => {
  const saved = { ...snapshot, effective_visibility: { recording_equipment: false, performance: true } };
  const html = renderEditor(equipmentDraft(), { snapshot: saved });
  expect(html).toContain("Saved access: Unavailable");
  expect(html).toContain("Saved access: Available to eligible accounts");
  expect(html).toContain("Draft access: On for eligible accounts");
});

it("shows the actor, previous and new permissions and scope, and Eastern change time", () => {
  const html = renderToStaticMarkup(
    <PartnerAccessHistory accounts={accounts} history={[{
      actor_name: "Organization Admin",
      changed_at: "2026-12-14T01:15:00Z",
      previous: legacy,
      current: equipmentDraft(),
    }]} />,
  );
  expect(html).toContain("Organization Admin");
  expect(html).toContain("Dec 13, 2026, 8:15 PM ET");
  expect(html).toContain("Previous");
  expect(html).toContain("New");
  expect(html).toContain("Inherit existing account access");
  expect(html).toContain("Equipment accounts: Rinse Reviewer (rinse.review)");
  expect(html).toContain("Recording Equipment: Off");
  expect(html).toContain("Recording Equipment: On");
  expect(html).toContain("Phones 3, 20");
});
