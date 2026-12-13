import axios from "axios";
import { getWashproApiBase } from "../api";
import { RECORDING_PHONE_NUMBERS } from "../opsMobile/recordingEquipment";

export const EQUIPMENT = "recording_equipment";
export const PARTNER_MODULES = [
  ["performance", "Performance"],
  ["weekly_schedule", "Weekly Schedule"],
  ["task_review", "Task Review"],
  ["inventory", "Inventory"],
  [EQUIPMENT, "Recording Equipment"],
];
export const PARTNER_PHONE_NUMBERS = RECORDING_PHONE_NUMBERS;

const ACCESS_PATH = "/auth/organization/external-partner-access";

// Use the shared axios instance so requests use the active organization's auth interceptor.
export function getExternalPartnerAccess(selection, signal) {
  return axios.get(`${getWashproApiBase()}${ACCESS_PATH}`, {
    params: selection || undefined,
    signal,
  });
}

export function putExternalPartnerAccess(snapshot, config) {
  const { company_id, partner_key, version } = snapshot;
  return axios.put(`${getWashproApiBase()}${ACCESS_PATH}`, {
    company_id,
    partner_key,
    config,
    version,
  });
}

export function getExternalPartnerHistory(snapshot) {
  const { company_id, partner_key, history_next_before } = snapshot;
  return axios.get(`${getWashproApiBase()}${ACCESS_PATH}/history`, {
    params: { company_id, partner_key, before_version: history_next_before },
  });
}

const sortedUnique = (values) => [...new Set(values)].sort((a, b) => a - b);

export function normalizePartnerConfig(config) {
  return {
    account_ids: Array.isArray(config?.account_ids)
      ? sortedUnique(config.account_ids)
      : null,
    modules: Object.fromEntries(PARTNER_MODULES.map(([key]) => {
      const value = config?.modules?.[key];
      return [key, typeof value === "boolean" ? value : key === EQUIPMENT ? false : null];
    })),
    equipment: {
      account_ids: Array.isArray(config?.equipment?.account_ids)
        ? sortedUnique(config.equipment.account_ids) : [],
      customer_key: config?.equipment?.customer_key === "rinse" ? "rinse" : null,
      phone_numbers: sortedUnique(
        (config?.equipment?.phone_numbers || []).filter((number) => PARTNER_PHONE_NUMBERS.includes(number)),
      ),
    },
  };
}

export function setPartnerSelection(values, value, checked) {
  return checked ? sortedUnique([...values, value]) : values.filter((item) => item !== value);
}

export function unavailablePartnerAccounts(config, accounts) {
  const active = new Set(accounts.map(({ id }) => id));
  return sortedUnique([...(config.account_ids || []), ...config.equipment.account_ids])
    .filter((id) => !active.has(id));
}

export function partnerConfigError(config, accounts) {
  if (unavailablePartnerAccounts(config, accounts).length) {
    return "Remove unavailable accounts from the named roster before saving.";
  }
  if (!config.modules[EQUIPMENT]) return "";
  if (!config.equipment.account_ids.length) {
    return "Recording Equipment requires at least one named active Rinse account.";
  }
  if (config.equipment.customer_key !== "rinse") {
    return "Choose Rinse as the equipment customer.";
  }
  if (!config.equipment.phone_numbers.length) {
    return "Select at least one phone for the dedicated pool.";
  }
  return "";
}

export function partnerModeLabel(mode) {
  if (mode === true) return "On";
  if (mode === false) return "Off";
  return "Inherit existing restrictions";
}

export function partnerEffectiveStatus(config, companyModules, module, accounts) {
  if (companyModules?.[module] !== true) return "Off — company module is off";
  const mode = config.modules[module];
  if (mode === false) return "Off — partner access is off";
  if (module !== EQUIPMENT && config.account_ids && !accounts.some(({ id }) => config.account_ids.includes(id))) {
    return "Off — no eligible named accounts";
  }
  if (mode === null) return "Existing restrictions apply";
  if (module === EQUIPMENT && (
    !config.equipment.account_ids.some((id) => accounts.some((account) => account.id === id)) ||
    config.equipment.customer_key !== "rinse" || !config.equipment.phone_numbers.length
  )) {
    return "Off — equipment scope or roster incomplete";
  }
  return "On for eligible accounts";
}

export function partnerAuditSummary(config, accounts) {
  if (!config) return null;
  const { account_ids, modules, equipment } = normalizePartnerConfig(config);
  const byId = new Map(accounts.map((account) => [account.id, account]));
  const displayAccount = (id) => {
    const account = byId.get(id);
    if (!account) return `Unavailable account #${id}`;
    return account.name && account.name !== account.username
      ? `${account.name} (${account.username})` : account.username;
  };
  const accountNames = account_ids?.map(displayAccount);
  return {
    accounts: accountNames ? accountNames.join(", ") || "No named accounts" : "Inherit existing account access",
    modules: PARTNER_MODULES.map(([key, label]) => `${label}: ${partnerModeLabel(modules[key])}`),
    equipmentAccounts: equipment.account_ids.map(displayAccount).join(", ") || "No named accounts",
    equipment: equipment.customer_key
      ? `Rinse · ${equipment.phone_numbers.length ? `Phones ${equipment.phone_numbers.join(", ")}` : "No phones selected"}`
      : "No customer selected",
  };
}
