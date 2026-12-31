import axios from "axios";

/* =========================================
   API BASE
========================================= */

const PRODUCTION_API_FALLBACK =
  "https://laundryops-api-dscucxa8c6dbghd9.centralus-01.azurewebsites.net";

function normalizeApiBase(raw) {
  let b = String(raw || "").trim().replace(/\/+$/, "");
  if (!b) return "";
  // HTTPS pages cannot call HTTP APIs (browser blocks as mixed content → "Network Error").
  if (typeof window !== "undefined" && window.location?.protocol === "https:" && b.startsWith("http://")) {
    b = `https://${b.slice(7)}`;
  }
  return b;
}

function resolveApiBase() {
  if (import.meta.env.DEV) return "";
  const fromEnv = import.meta.env.VITE_API_BASE;
  if (fromEnv != null && String(fromEnv).trim() !== "") {
    return normalizeApiBase(fromEnv);
  }
  return PRODUCTION_API_FALLBACK;
}

const API_BASE = resolveApiBase();

/** No trailing slash; empty in dev when Vite proxy is used. */
export function getWashproApiBase() {
  return normalizeApiBase(API_BASE);
}

const AUTH_TOKEN_KEY = "washpro_token";
const AUTH_USER_KEY = "washpro_user";
const ACTIVE_ORG_KEY = "lo_active_org";

function scopedTokenKey(slug) {
  return `lo_token_${String(slug || "").toLowerCase()}`;
}

function scopedUserKey(slug) {
  return `lo_user_${String(slug || "").toLowerCase()}`;
}

/** Company slug from a login, PIN, attendance, or kiosk URL. Empty on shared app routes. */
export function orgSlugFromLocation() {
  if (typeof window === "undefined") return "";
  const path = String(window.location.pathname || "");
  const nested = path.match(/^\/attendance\/(?:role|maintenance|recording-equipment)\/([a-z0-9-]+)\/?$/i);
  if (nested) return nested[1].toLowerCase();
  const top = path.match(/^\/(?:login|pin|attendance|kiosk)\/([a-z0-9-]+)\/?$/i);
  return top ? top[1].toLowerCase() : "";
}

function readUserRecord(raw) {
  try {
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function legacyMatchesSlug(slug) {
  const user = readUserRecord(localStorage.getItem(AUTH_USER_KEY));
  return Boolean(slug) && String(user?.organization_slug || "").toLowerCase() === slug;
}

function copyLegacySessionToSlug(slug) {
  if (!legacyMatchesSlug(slug)) return "";
  const token = localStorage.getItem(AUTH_TOKEN_KEY) || "";
  const user = localStorage.getItem(AUTH_USER_KEY) || "";
  if (token) localStorage.setItem(scopedTokenKey(slug), token);
  if (user) localStorage.setItem(scopedUserKey(slug), user);
  localStorage.setItem(ACTIVE_ORG_KEY, slug);
  return token;
}

export const getAuthToken = () => {
  const pathSlug = orgSlugFromLocation();
  if (pathSlug) {
    return localStorage.getItem(scopedTokenKey(pathSlug)) || copyLegacySessionToSlug(pathSlug) || "";
  }
  const active = String(localStorage.getItem(ACTIVE_ORG_KEY) || "").toLowerCase();
  if (active) {
    const scoped = localStorage.getItem(scopedTokenKey(active));
    if (scoped) return scoped;
  }
  return localStorage.getItem(AUTH_TOKEN_KEY) || "";
};

/** True when any API token exists (Washpro or legacy TA). */
export const hasAuthToken = () =>
  !!(getAuthToken() || localStorage.getItem("ta_token"));
/** Dedupe + TTL: many components call clock-payroll-ui on first paint (Sidebar, gate, clock page). */
let _clockPayrollUiCache = { res: null, at: 0, inflight: null };
const CLOCK_PAYROLL_UI_TTL_MS = 90000;

function invalidateClockPayrollUiSettingsCache() {
  _clockPayrollUiCache = { res: null, at: 0, inflight: null };
}

export const setAuthSession = ({ token, user }) => {
  const previous = readUserRecord(localStorage.getItem(AUTH_USER_KEY));
  const previousSlug = String(previous?.organization_slug || "").toLowerCase();
  const previousToken = localStorage.getItem(AUTH_TOKEN_KEY) || "";
  if (previousSlug && previousToken && !localStorage.getItem(scopedTokenKey(previousSlug))) {
    localStorage.setItem(scopedTokenKey(previousSlug), previousToken);
    localStorage.setItem(scopedUserKey(previousSlug), JSON.stringify(previous));
  }
  const slug = String(user?.organization_slug || orgSlugFromLocation() || "").toLowerCase();
  if (slug) {
    if (token) localStorage.setItem(scopedTokenKey(slug), token);
    if (user) localStorage.setItem(scopedUserKey(slug), JSON.stringify(user));
    localStorage.setItem(ACTIVE_ORG_KEY, slug);
  }
  if (token) {
    localStorage.setItem(AUTH_TOKEN_KEY, token);
    // Payroll routes prefer this key. It must be the session that just logged in.
    localStorage.setItem("ta_token", token);
  }
  if (user) localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
  invalidateClockPayrollUiSettingsCache();
  window.dispatchEvent(new CustomEvent("washpro-session-changed"));
};
export const clearAuthSession = () => {
  const slug = String(orgSlugFromLocation() || localStorage.getItem(ACTIVE_ORG_KEY) || "").toLowerCase();
  if (slug) {
    localStorage.removeItem(scopedTokenKey(slug));
    localStorage.removeItem(scopedUserKey(slug));
  }
  localStorage.removeItem(ACTIVE_ORG_KEY);
  localStorage.removeItem(AUTH_TOKEN_KEY);
  localStorage.removeItem(AUTH_USER_KEY);
  localStorage.removeItem("ta_token");
  invalidateClockPayrollUiSettingsCache();
  window.dispatchEvent(new CustomEvent("washpro-session-changed"));
};
export const getSavedUser = () => {
  const pathSlug = orgSlugFromLocation();
  if (pathSlug) {
    const scoped = readUserRecord(localStorage.getItem(scopedUserKey(pathSlug)));
    if (scoped) return scoped;
    if (legacyMatchesSlug(pathSlug)) return readUserRecord(localStorage.getItem(AUTH_USER_KEY));
    return null;
  }
  const active = String(localStorage.getItem(ACTIVE_ORG_KEY) || "").toLowerCase();
  if (active) {
    const scoped = readUserRecord(localStorage.getItem(scopedUserKey(active)));
    if (scoped) return scoped;
  }
  return readUserRecord(localStorage.getItem(AUTH_USER_KEY));
};

axios.interceptors.request.use((config) => {
  const url = String(config.url || "");
  if (typeof FormData !== "undefined" && config.data instanceof FormData && config.headers) {
    if (typeof config.headers.delete === "function") config.headers.delete("Content-Type");
    else {
      delete config.headers["Content-Type"];
      delete config.headers["content-type"];
    }
  }
  /** Public PIN surfaces — never send another user's Bearer token. */
  if (
    url.includes("/auth/attendance-pin-unlock") ||
    url.includes("/api/public/attendance/pin-punch") ||
    url.includes("/api/public/attendance/pin-switch-role") ||
    url.includes("/api/public/attendance/pin-break/") ||
    url.includes("/api/public/attendance/pin-cleaning-tasks") ||
    url.includes("/api/public/attendance/pin-lost-found") ||
    url.includes("/api/public/attendance/pin-maintenance-tasks") ||
    url.includes("/api/public/attendance/pin-hub") ||
    url.includes("/api/public/attendance/pin-planner/") ||
    url.includes("/api/employee-pin/recording-equipment")
  ) {
    return config;
  }
  config.headers = config.headers || {};
  // One login owns every management request. A leftover ta_token from an older
  // session was sent to payroll, HR, geofences, and Mobile PIN Access after
  // re-login, and those calls returned 401 Unauthorized.
  const bearer = getAuthToken() || localStorage.getItem("ta_token") || "";
  if (bearer) config.headers.Authorization = `Bearer ${bearer}`;
  return config;
});

/* =========================================
   AUTH
========================================= */

/** Avoid infinite "Signing in…" when the API is unreachable or a proxy hangs (no default axios timeout). */
const AUTH_LOGIN_TIMEOUT_MS = 60000;

export const authLogin = (username, password, organization_slug) =>
  axios.post(
    `${API_BASE}/auth/login`,
    {
      username,
      password,
      ...(organization_slug != null && String(organization_slug).trim() !== ""
        ? { organization_slug: String(organization_slug).trim().toLowerCase() }
        : {}),
    },
    { timeout: AUTH_LOGIN_TIMEOUT_MS },
  );

/** Shared tablet / PIN Hub unlock: slug + PIN, or hub_token to skip a second PIN scan. */
export const authAttendancePinUnlock = (organization_slug, pin, opts = {}) =>
  axios.post(
    `${API_BASE}/auth/attendance-pin-unlock`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      pin: String(pin || "").trim(),
      hub_token: opts.hubToken ? String(opts.hubToken) : undefined,
      pin_hub_module: opts.pinHubModule ? String(opts.pinHubModule) : undefined,
    },
    { timeout: AUTH_LOGIN_TIMEOUT_MS },
  );

/** Not logged in: change password with current password. */
export const postPublicChangePassword = (body) =>
  axios.post(`${API_BASE}/auth/public/change-password`, body);

export const postPasswordResetRequest = (body) =>
  axios.post(`${API_BASE}/auth/password-reset/request`, body);

export const postPasswordResetComplete = (body) =>
  axios.post(`${API_BASE}/auth/password-reset/complete`, body);

export const getNotificationPreferences = () =>
  axios.get(`${API_BASE}/auth/me/notification-preferences`);

export const putNotificationPreferences = (body) =>
  axios.put(`${API_BASE}/auth/me/notification-preferences`, body);

/** ADMIN: notification groups, event routing, manual dispatch */
export const getNotificationGroups = () =>
  axios.get(`${API_BASE}/auth/notifications/groups`);
export const postNotificationGroup = (body) =>
  axios.post(`${API_BASE}/auth/notifications/groups`, body);
export const putNotificationGroup = (groupId, body) =>
  axios.put(`${API_BASE}/auth/notifications/groups/${groupId}`, body);
export const deleteNotificationGroup = (groupId) =>
  axios.delete(`${API_BASE}/auth/notifications/groups/${groupId}`);
export const getNotificationGroupMembers = (groupId) =>
  axios.get(`${API_BASE}/auth/notifications/groups/${groupId}/members`);
export const putNotificationGroupMembers = (groupId, userIds) =>
  axios.put(`${API_BASE}/auth/notifications/groups/${groupId}/members`, { user_ids: userIds });

export const getNotificationEvents = () =>
  axios.get(`${API_BASE}/auth/notifications/events`);
export const postNotificationEvent = (body) =>
  axios.post(`${API_BASE}/auth/notifications/events`, body);
export const putNotificationEvent = (eventId, body) =>
  axios.put(`${API_BASE}/auth/notifications/events/${eventId}`, body);
export const deleteNotificationEvent = (eventId) =>
  axios.delete(`${API_BASE}/auth/notifications/events/${eventId}`);
export const getNotificationEventAudiences = (eventId) =>
  axios.get(`${API_BASE}/auth/notifications/events/${eventId}/audiences`);
export const putNotificationEventAudiences = (eventId, body) =>
  axios.put(`${API_BASE}/auth/notifications/events/${eventId}/audiences`, body);
export const postNotificationDispatch = (body) =>
  axios.post(`${API_BASE}/auth/notifications/dispatch`, body);
export const postNotificationTestSelf = () =>
  axios.post(`${API_BASE}/auth/notifications/test-self`, {});
export const getNotificationManagement = () =>
  axios.get(`${API_BASE}/auth/notifications/management`);
export const getNotificationManagementUsers = (query) =>
  axios.get(`${API_BASE}/auth/notifications/management/users`, { params: { q: query || "" } });
export const putNotificationManagementCategory = (eventKey, body) =>
  axios.put(`${API_BASE}/auth/notifications/management/${encodeURIComponent(eventKey)}`, body);
export const putNotificationManagementRouting = (body) =>
  axios.put(`${API_BASE}/auth/notifications/management/routing`, body);
export const registerPinPushDevice = (body) =>
  axios.post(`${API_BASE}/api/public/attendance/push-device`, body, {
    validateStatus: (status) => status >= 200 && status < 600,
  });
export const unlinkPinPushDevice = (body) =>
  axios.post(`${API_BASE}/api/public/attendance/push-device/unlink`, body, {
    validateStatus: (status) => status >= 200 && status < 600,
  });
export const suspendPinPushDevice = (body) =>
  axios.post(`${API_BASE}/api/public/attendance/push-device/suspend`, body, {
    validateStatus: (status) => status >= 200 && status < 600,
  });
export const testPinPushDevice = (body) =>
  axios.post(`${API_BASE}/api/public/attendance/push-device/test`, body, {
    validateStatus: (status) => status >= 200 && status < 600,
  });
export const getNotificationOutbox = () =>
  axios.get(`${API_BASE}/auth/notifications/management/outbox`);
export const retryNotificationOutbox = (outboxId) =>
  axios.post(`${API_BASE}/auth/notifications/management/outbox/${outboxId}/retry`, {});
export const getNotificationDevices = () =>
  axios.get(`${API_BASE}/auth/notifications/management/devices`);
export const putNotificationDeviceRouting = (body) =>
  axios.put(`${API_BASE}/auth/notifications/management/device-routing`, body);
export const revokeNotificationDevice = (registrationId, reason, action = "revoke") =>
  axios.post(`${API_BASE}/auth/notifications/management/devices/${registrationId}/revoke`, {
    reason: reason || "admin_revoked",
    action,
  });
export const getNotificationEmployeeDevices = (userId) =>
  axios.get(`${API_BASE}/auth/notifications/center/employees/${userId}/devices`);
export const allowNotificationDeviceReconnect = (registrationId) =>
  axios.post(`${API_BASE}/auth/notifications/management/devices/${registrationId}/allow-reconnect`, {});
export const getNotificationCenter = () =>
  axios.get(`${API_BASE}/auth/notifications/center`);
export const saveNotificationBroadcastExclusions = (userIds) =>
  axios.put(`${API_BASE}/auth/notifications/center/exclusions`, { user_ids: userIds });
export const previewNotificationBroadcast = (body) =>
  axios.post(`${API_BASE}/auth/notifications/center/broadcast/preview`, body);
export const sendNotificationBroadcast = (body) =>
  axios.post(`${API_BASE}/auth/notifications/center/broadcast`, body, {
    validateStatus: (status) => status >= 200 && status < 500,
  });

/** Single in-flight GET /auth/me (App bootstrap + refresh events can overlap). */
let _authMeInflight = null;
export const authMe = () => {
  if (_authMeInflight) return _authMeInflight;
  _authMeInflight = axios.get(`${API_BASE}/auth/me`).finally(() => {
    _authMeInflight = null;
  });
  return _authMeInflight;
};

export const putAuthPassword = (body) =>
  axios.put(`${API_BASE}/auth/me/password`, body);

export const authLogout = () =>
  axios.post(`${API_BASE}/auth/logout`);

export const getExternalPartnerModules = (signal) =>
  axios.get(`${API_BASE}/auth/external-partner-access/me`, { signal });

/** Public: branding for login when user enters organization slug */
export const getPublicOrgBranding = (slug) =>
  axios.get(`${API_BASE}/api/public/organization/branding`, {
    params: { slug: String(slug || "").trim().toLowerCase() },
    validateStatus: (status) => status === 200 || status === 404 || status === 400,
  });

/** Public kiosk: users currently clocked in for tenant slug */
export const getPublicActiveClockIns = (slug) =>
  axios.get(`${API_BASE}/api/public/organization/active-clock-ins`, {
    params: { slug: String(slug || "").trim().toLowerCase() },
    validateStatus: (status) => status === 200 || status === 404 || status === 400,
  });

export function createTaskTrackingSwitchIdempotencyKey() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `switch-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

/** Kiosk attendance: clock in/out with PIN only (no session). */
export const ATTENDANCE_PIN_PUNCH_TIMEOUT_MS = 25000;

export const attendancePinPunch = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-punch`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      pin: String(pin || "").trim(),
      ...(options.category_id != null ? { category_id: options.category_id } : {}),
      ...(options.role_id != null ? { role_id: options.role_id } : {}),
      ...(options.customer_id != null ? { customer_id: options.customer_id } : {}),
      ...(options.confirm_clock_out ? { confirm_clock_out: true } : {}),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      /** Handle 401/403/503 in UI instead of throwing before response body is read. */
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );

/** Mobile PIN role switch (no clock in/out). Employee must already be clocked in. */
export const attendancePinSwitchRole = (organization_slug, pin, options = {}) => {
  const idempotency_key =
    (options.idempotency_key || "").trim() ||
    (options.category_id != null && options.role_id != null
      ? createTaskTrackingSwitchIdempotencyKey()
      : undefined);
  const hubToken = options.hubToken ? String(options.hubToken) : "";
  return axios.post(
    `${API_BASE}/api/public/attendance/pin-switch-role`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      ...(hubToken
        ? { hub_token: hubToken }
        : { pin: String(pin || "").trim() }),
      ...(options.category_id != null ? { category_id: options.category_id } : {}),
      ...(options.role_id != null ? { role_id: options.role_id } : {}),
      ...(options.customer_id != null ? { customer_id: options.customer_id } : {}),
      // Body only — do not send Idempotency-Key header (CORS preflight blocks it on older API).
      ...(idempotency_key ? { idempotency_key } : {}),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      /** Same as pin-punch: surface 4xx/5xx bodies in UI instead of throwing first. */
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );
};

/** Mobile Ops Take a Break (closes open role segment; keeps shift open). */
export const attendancePinBreakStart = (organization_slug, pin, options = {}) => {
  const hubToken = options.hubToken ? String(options.hubToken) : "";
  return axios.post(
    `${API_BASE}/api/public/attendance/pin-break/start`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      ...(hubToken ? { hub_token: hubToken } : { pin: String(pin || "").trim() }),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );
};

/** Mobile Ops Resume Work — end break + start role. */
export const attendancePinBreakResume = (organization_slug, pin, options = {}) => {
  const idempotency_key =
    (options.idempotency_key || "").trim() ||
    (options.category_id != null && options.role_id != null
      ? createTaskTrackingSwitchIdempotencyKey()
      : undefined);
  const hubToken = options.hubToken ? String(options.hubToken) : "";
  return axios.post(
    `${API_BASE}/api/public/attendance/pin-break/resume`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      ...(hubToken ? { hub_token: hubToken } : { pin: String(pin || "").trim() }),
      ...(options.category_id != null ? { category_id: options.category_id } : {}),
      ...(options.role_id != null ? { role_id: options.role_id } : {}),
      ...(options.customer_id != null ? { customer_id: options.customer_id } : {}),
      ...(idempotency_key ? { idempotency_key } : {}),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );
};

/** PIN open for Maintenance Task List (short-lived session token, not full login). */
export const attendancePinMaintenanceTasks = (organization_slug, pin) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-maintenance-tasks`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      pin: String(pin || "").trim(),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );

/** Phone PIN hub: one PIN → permission-gated feature menu. */
export const attendancePinHub = (organization_slug, pin) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-hub`,
    {
      organization_slug: String(organization_slug || "").trim().toLowerCase(),
      pin: String(pin || "").trim(),
    },
    {
      timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );

const recordingEquipmentPinUrl = `${API_BASE}/api/employee-pin/recording-equipment`;
const recordingEquipmentPinConfig = (hubToken, signal) => ({
  headers: { "X-Pin-Hub-Token": hubToken },
  timeout: 15000,
  signal,
});

export const getPinRecordingEquipment = (hubToken, signal) =>
  axios.get(recordingEquipmentPinUrl, recordingEquipmentPinConfig(hubToken, signal));

export const checkInPinRecordingEquipment = (hubToken, phoneNumber, requestId) =>
  axios.post(
    `${recordingEquipmentPinUrl}/check-in`,
    { phone_number: phoneNumber, request_id: requestId },
    recordingEquipmentPinConfig(hubToken),
  );

export const checkOutPinRecordingEquipment = (hubToken, assignmentId) =>
  axios.post(
    `${recordingEquipmentPinUrl}/check-out`,
    { assignment_id: assignmentId },
    recordingEquipmentPinConfig(hubToken),
  );

const recordingEquipmentManagementUrl = `${API_BASE}/api/management/recording-equipment`;
const recordingEquipmentMaintenanceUrl = `${API_BASE}/api/maintenance/recording-equipment`;

export const getManagementRecordingEquipment = (params, signal) =>
  axios.get(recordingEquipmentManagementUrl, {
    params,
    timeout: 15000,
    signal,
  });

export const getRecordingEquipmentReservationHistory = (phoneNumber, beforeId, signal) =>
  axios.get(`${recordingEquipmentManagementUrl}/${phoneNumber}/reservation-history`, {
    params: beforeId == null ? undefined : { before_id: beforeId },
    timeout: 15000,
    signal,
  });

export const recordExceptionalEquipmentReturn = (assignmentId, reason, signal) =>
  axios.post(`${recordingEquipmentManagementUrl}/exceptional-return`, {
    assignment_id: assignmentId,
    reason,
  }, { timeout: 15000, signal });

export const getMaintenanceRecordingEquipment = (signal) =>
  axios.get(recordingEquipmentMaintenanceUrl, { timeout: 15000, signal });

export const searchRecordingEquipmentEmployees = (query, signal) =>
  axios.get(`${recordingEquipmentMaintenanceUrl}/employees`, {
    params: { q: query.trim() },
    timeout: 15000,
    signal,
  });

export const updateMaintenanceRecordingPhone = (phoneNumber, fields, signal) =>
  axios.put(`${recordingEquipmentMaintenanceUrl}/${phoneNumber}`, {
    active: fields.active,
    recording_username: fields.recording_username,
    serial_number: fields.serial_number,
    assigned_employee_id: fields.assigned_employee_id ?? null,
    fixed_assignment: fields.fixed_assignment ?? false,
  }, { timeout: 15000, signal });

function _pinCleaningBody(organization_slug, pin, options = {}, extra = {}) {
  const hubToken = options.hubToken ? String(options.hubToken) : "";
  return {
    organization_slug: String(organization_slug || "").trim().toLowerCase(),
    ...(hubToken ? { hub_token: hubToken } : { pin: String(pin || "").trim() }),
    ...extra,
  };
}

const _pinCleaningOpts = {
  timeout: ATTENDANCE_PIN_PUNCH_TIMEOUT_MS,
  validateStatus: (status) => status >= 200 && status < 600,
};

/** PIN Tasks — list today's assigned tasks (My Tasks). */
export const attendancePinCleaningTasksList = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks`,
    _pinCleaningBody(organization_slug, pin, options, {
      ...(options.business_date ? { business_date: options.business_date } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksStart = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/start`,
    _pinCleaningBody(organization_slug, pin, options, {
      responsibility_id: options.responsibility_id,
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksComplete = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/complete`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      ...(options.completion_input != null ? { completion_input: options.completion_input } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksGroupCheckoff = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/group-checkoff`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      task_code: options.task_code,
      ...(options.completion_input != null ? { completion_input: options.completion_input } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksCompleteGroup = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/complete-group`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      ...(options.remark ? { remark: options.remark } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksAddRemark = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/remarks`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      body: options.body || options.remark || "",
      ...(options.task_code ? { task_code: options.task_code } : {}),
    }),
    _pinCleaningOpts,
  );

function _lostFoundForm(organization_slug, pin, options, extra = {}) {
  const body = new FormData();
  const hubToken = options.hubToken ? String(options.hubToken) : "";
  body.append("organization_slug", String(organization_slug || "").trim().toLowerCase());
  if (hubToken) body.append("hub_token", hubToken);
  else body.append("pin", String(pin || "").trim());
  Object.entries(extra).forEach(([key, value]) => {
    if (value != null && value !== "") body.append(key, value);
  });
  for (const file of options.files || []) body.append("photos", file);
  if (options.file) body.append("photos", options.file);
  return body;
}

export const pinLostFoundLocations = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-lost-found/locations`,
    _pinCleaningBody(organization_slug, pin, options),
    _pinCleaningOpts,
  );

export const pinLostFoundReport = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-lost-found/report`,
    _lostFoundForm(organization_slug, pin, options, {
      client_request_id: options.client_request_id,
      report_category: options.report_category,
      location_kind: options.location_kind,
      location_number: options.location_number,
      location_detail: options.location_detail,
      notes: options.notes,
      redry_missing_ticket: options.redry_missing_ticket ? "1" : "0",
      redry_mesh_bag: options.redry_mesh_bag ? "1" : "0",
      redry_wrong_pocket: options.redry_wrong_pocket ? "1" : "0",
    }),
    _pinCleaningOpts,
  );

export const pinLostFoundReconciliation = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-lost-found/reconciliation`,
    _pinCleaningBody(organization_slug, pin, options),
    _pinCleaningOpts,
  );

export const pinLostFoundAccount = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-lost-found/account`,
    _pinCleaningBody(organization_slug, pin, options, {
      item_id: options.item_id,
      action: options.action,
      status: options.status,
      order_reference: options.order_reference,
      comment: options.comment,
      reason: options.reason,
    }),
    _pinCleaningOpts,
  );

export const pinLostFoundBoxPhoto = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-lost-found/box-photo`,
    _lostFoundForm(organization_slug, pin, options),
    _pinCleaningOpts,
  );

export const getPinLostFoundPhoto = (organization_slug, hubToken, photoId) =>
  axios.get(`${API_BASE}/api/public/attendance/pin-lost-found/photos/${photoId}`, {
    params: { organization_slug, hub_token: hubToken },
    responseType: "blob",
    validateStatus: (status) => status >= 200 && status < 600,
  });

export const getLostFoundList = (params = {}) =>
  axios.get(`${API_BASE}/api/lost-found`, { params });

export const getLostFoundLocations = () => axios.get(`${API_BASE}/api/lost-found/locations`);

export const postLostFoundReport = (options = {}) => {
  const body = new FormData();
  body.append("client_request_id", options.client_request_id || "");
  body.append("report_category", options.report_category || "");
  body.append("location_kind", options.location_kind || "");
  if (options.location_number) body.append("location_number", options.location_number);
  if (options.location_detail) body.append("location_detail", options.location_detail);
  if (options.notes) body.append("notes", options.notes);
  body.append("redry_missing_ticket", options.redry_missing_ticket ? "1" : "0");
  body.append("redry_mesh_bag", options.redry_mesh_bag ? "1" : "0");
  body.append("redry_wrong_pocket", options.redry_wrong_pocket ? "1" : "0");
  for (const file of options.files || []) body.append("photos", file);
  return axios.post(`${API_BASE}/api/lost-found/report`, body);
};

export const getRedryPockets = () => axios.get(`${API_BASE}/api/lost-found/redry-pockets`);

export const saveRedryPockets = (pockets) =>
  axios.post(`${API_BASE}/api/lost-found/redry-pockets`, { pockets });

export const getUiLocale = () => axios.get(`${API_BASE}/api/me/ui-locale`);

export const saveUiLocale = (locale) => axios.post(`${API_BASE}/api/me/ui-locale`, { locale });

export const getLostFoundReconciliation = (date) =>
  axios.get(`${API_BASE}/api/lost-found/reconciliation`, { params: { date } });

export const getLostFoundItem = (itemId) =>
  axios.get(`${API_BASE}/api/lost-found/${itemId}`);

export const updateLostFoundStatus = (itemId, body) =>
  axios.post(`${API_BASE}/api/lost-found/${itemId}/status`, body);

export const getLostFoundPhoto = (photoId, { download = false } = {}) =>
  axios.get(`${API_BASE}/api/lost-found/photos/${photoId}`, {
    params: download ? { download: 1 } : undefined,
    responseType: "blob",
    validateStatus: (status) => status >= 200 && status < 600,
  });

export const attendancePinCleaningTasksCompleteUntimed = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/complete-untimed`,
    _pinCleaningBody(organization_slug, pin, options, {
      responsibility_id: options.responsibility_id,
      ...(options.completion_input != null ? { completion_input: options.completion_input } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksVerifyQueue = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/verify-queue`,
    _pinCleaningBody(organization_slug, pin, options, {
      ...(options.business_date ? { business_date: options.business_date } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksChecklistVerify = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/checklist-verify`,
    _pinCleaningBody(organization_slug, pin, options, {
      checklist_id: options.checklist_id,
      business_date: options.business_date,
      group_id: options.group_id,
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksChecklistRejectItem = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/checklist-reject-item`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      reason: options.reason,
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksNext = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/next`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      choice: options.choice,
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksReview = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/review`,
    _pinCleaningBody(organization_slug, pin, options, {
      ...(options.business_date ? { business_date: options.business_date } : {}),
      ...(options.status ? { status: options.status } : {}),
      ...(options.user_id != null ? { user_id: options.user_id } : {}),
      ...(options.role ? { role: options.role } : {}),
      ...(options.progress_date ? { progress_date: options.progress_date } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinResolveUnassignedVerification = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/resolve-unassigned-verification`,
    _pinCleaningBody(organization_slug, pin, options, {
      activity_id: options.activity_id,
      reason: options.reason,
      ...(options.business_date ? { business_date: options.business_date } : {}),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksApprove = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/approve`,
    _pinCleaningBody(organization_slug, pin, options, {
      ...(options.activity_ids
        ? { activity_ids: options.activity_ids }
        : { activity_id: options.activity_id }),
    }),
    _pinCleaningOpts,
  );

export const attendancePinCleaningTasksReject = (organization_slug, pin, options = {}) =>
  axios.post(
    `${API_BASE}/api/public/attendance/pin-cleaning-tasks/reject`,
    _pinCleaningBody(organization_slug, pin, options, {
      ...(options.activity_ids
        ? { activity_ids: options.activity_ids }
        : { activity_id: options.activity_id }),
      reason: options.reason,
    }),
    _pinCleaningOpts,
  );

export const getManagementTaskDashboard = (params = {}) =>
  axios.get(`${API_BASE}/api/management/task-dashboard`, { params });

export const getManagementTaskDashboardMonthly = (params = {}) =>
  axios.get(`${API_BASE}/api/management/task-dashboard/monthly`, { params });

export const approveManagementTaskDashboard = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/approve`, body);

export const addManagementTaskRemark = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/remarks`, body);

export const rejectManagementTaskDashboard = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/reject`, body);

export const manualCompleteManagementTask = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/manual-complete`, body);

export const correctManagementTaskCompletion = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/correct-completion`, body);

export const correctManagementTaskParticipation = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/correct-participation`, body);

export const excuseManagementParticipant = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/excuse-participant`, body);

export const retireManagementActivityGroup = (groupId, body) =>
  axios.post(`${API_BASE}/api/management/task-catalog/activity-groups/${groupId}/retire`, body);

export const updateManagementTaskRecord = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/update-record`, body);

export const voidManagementTaskActivity = (body) =>
  axios.post(`${API_BASE}/api/management/task-dashboard/void-activity`, body);

export const getManagementTaskActivityHistory = (params = {}) =>
  axios.get(`${API_BASE}/api/management/task-dashboard/activity-history`, { params });

export const getManagementTaskCatalog = () =>
  axios.get(`${API_BASE}/api/management/task-catalog`);

export const getManagementTaskAssignees = () =>
  axios.get(`${API_BASE}/api/management/task-catalog/assignees`);

export const getEndOfDayClosingTemplate = () =>
  axios.get(`${API_BASE}/api/management/task-catalog/templates/end-of-day-closing`);

export const createManagementTaskCategory = (body) =>
  axios.post(`${API_BASE}/api/management/task-catalog/categories`, body);

export const updateManagementTaskCategory = (categoryId, body) =>
  axios.put(`${API_BASE}/api/management/task-catalog/categories/${categoryId}`, body);

export const reorderManagementTaskCategories = (ordered_codes) =>
  axios.post(`${API_BASE}/api/management/task-catalog/categories/reorder`, { ordered_codes });

export const upsertManagementTaskDefinition = (body) =>
  axios.post(`${API_BASE}/api/management/task-catalog/tasks`, body);

export const upsertManagementTaskChecklist = (body) =>
  axios.post(`${API_BASE}/api/management/task-catalog/checklists`, body);

export const upsertManagementTaskActivityGroup = (body) =>
  axios.post(`${API_BASE}/api/management/task-catalog/activity-groups`, body);

export const getManagementTaskVerificationPolicy = () =>
  axios.get(`${API_BASE}/api/management/task-catalog/verification-policy`);

export const upsertManagementTaskVerificationPolicy = (body) =>
  axios.put(`${API_BASE}/api/management/task-catalog/verification-policy`, body);

function mtlPinHeaders(sessionToken) {
  const token = String(sessionToken || "").trim();
  return token
    ? { Authorization: `Bearer ${token}`, "X-Maintenance-Session": token }
    : {};
}

export const getPublicMaintenanceTaskListToday = (sessionToken) =>
  axios.get(`${API_BASE}/api/public/maintenance-task-list/today`, {
    headers: mtlPinHeaders(sessionToken),
    validateStatus: (status) => status >= 200 && status < 600,
  });

export const savePublicMaintenanceTaskList = (sessionToken, listId, body) =>
  axios.post(`${API_BASE}/api/public/maintenance-task-list/${listId}/save`, body, {
    headers: mtlPinHeaders(sessionToken),
    validateStatus: (status) => status >= 200 && status < 600,
  });

export const patchPublicMaintenanceTaskItem = (sessionToken, listId, itemId, body) =>
  axios.patch(
    `${API_BASE}/api/public/maintenance-task-list/${listId}/items/${itemId}`,
    body,
    {
      headers: mtlPinHeaders(sessionToken),
      validateStatus: (status) => status >= 200 && status < 600,
    },
  );

export const submitPublicMaintenanceTaskList = (sessionToken, listId, body = {}) =>
  axios.post(`${API_BASE}/api/public/maintenance-task-list/${listId}/submit`, body, {
    headers: mtlPinHeaders(sessionToken),
    validateStatus: (status) => status >= 200 && status < 600,
  });

export const getMaintenanceTaskListMeta = () =>
  axios.get(`${API_BASE}/api/maintenance-task-list/meta`);

export const getMaintenanceTaskListReports = (params) =>
  axios.get(`${API_BASE}/api/maintenance-task-list/reports`, { params });

export const getMaintenanceTaskListDetail = (listId) =>
  axios.get(`${API_BASE}/api/maintenance-task-list/${listId}`);

export const getMaintenanceWeekdayAssignments = () =>
  axios.get(`${API_BASE}/api/maintenance-task-list/weekday-assignments`);

export const putMaintenanceWeekdayAssignments = (assignments) =>
  axios.put(`${API_BASE}/api/maintenance-task-list/weekday-assignments`, { assignments });

export const saveMaintenanceTaskList = (listId, body) =>
  axios.post(`${API_BASE}/api/maintenance-task-list/${listId}/save`, body);

export const getMaintenanceTaskDefinitions = (params) =>
  axios.get(`${API_BASE}/api/maintenance-task-list/definitions`, { params });

export const createMaintenanceTaskDefinition = (body) =>
  axios.post(`${API_BASE}/api/maintenance-task-list/definitions`, body);

export const updateMaintenanceTaskDefinition = (body) =>
  axios.put(`${API_BASE}/api/maintenance-task-list/definitions`, body);

export const setMaintenanceTaskDefinitionActive = (definitionId, is_active) =>
  axios.post(`${API_BASE}/api/maintenance-task-list/definitions/${definitionId}/active`, {
    is_active,
  });

export const reorderMaintenanceTaskDefinitions = (ordered_ids) =>
  axios.post(`${API_BASE}/api/maintenance-task-list/definitions/reorder`, { ordered_ids });

/** Public: active tenants for /attendance picker */
export const getPublicOrganizationsForAttendance = () =>
  axios.get(`${API_BASE}/api/public/organizations/for-attendance`, {
    validateStatus: (status) => status === 200 || status === 503,
  });

/** ADMIN: current tenant organization row (slug, display_name, logo_url) */
export const getOrganization = () =>
  axios.get(`${API_BASE}/auth/organization`);

export const putOrganization = (body) =>
  axios.put(`${API_BASE}/auth/organization`, body);

export const uploadOrganizationLogo = (file) => {
  const fd = new FormData();
  fd.append("file", file);
  return axios.post(`${API_BASE}/auth/organization/logo`, fd, {
    headers: { "Content-Type": "multipart/form-data" },
  });
};

/** SUPER_ADMIN / PLATFORM_ADMIN: all tenants */
export const getPlatformOrganizations = () =>
  axios.get(`${API_BASE}/auth/platform/organizations`);

export const createPlatformOrganization = (body) =>
  axios.post(`${API_BASE}/auth/platform/organizations`, body);

export const putPlatformOrganization = (orgId, body) =>
  axios.put(`${API_BASE}/auth/platform/organizations/${orgId}`, body);

export const deletePlatformOrganization = (orgId) =>
  axios.delete(`${API_BASE}/auth/platform/organizations/${orgId}`);

export const uploadPlatformOrganizationLogo = (orgId, file) => {
  const fd = new FormData();
  fd.append("file", file);
  return axios.post(`${API_BASE}/auth/platform/organizations/${orgId}/logo`, fd, {
    headers: { "Content-Type": "multipart/form-data" },
  });
};

export const getPlatformEntitlements = (orgId) =>
  axios.get(`${API_BASE}/auth/platform/organizations/${orgId}/entitlements`);

export const putPlatformEntitlements = (orgId, modules) =>
  axios.put(`${API_BASE}/auth/platform/organizations/${orgId}/entitlements`, { modules });

export const getPlatformPermissionMatrix = () =>
  axios.get(`${API_BASE}/auth/platform/permission-matrix`);

export const createPlatformRole = (payload) =>
  axios.post(`${API_BASE}/auth/platform/roles`, payload);

export const deletePlatformRole = (roleId) =>
  axios.delete(`${API_BASE}/auth/platform/roles/${roleId}`);

export const putPlatformRolePermissions = (roleId, permission_keys) =>
  axios.put(`${API_BASE}/auth/platform/roles/${roleId}/permissions`, {
    permission_keys,
  });

export const getRoles = () =>
  axios.get(`${API_BASE}/auth/roles`);

export const getUsers = () =>
  axios.get(`${API_BASE}/auth/users`);

export const createUser = (payload) =>
  axios.post(`${API_BASE}/auth/users`, payload);

export const updateUser = (userId, payload) =>
  axios.put(`${API_BASE}/auth/users/${userId}`, payload);

/** ADMIN: single Laundry Ops user in your organization (includes geofence / entity tag hints). */
export const getAuthUser = (userId) =>
  axios.get(`${API_BASE}/auth/users/${userId}`);

export const deleteUser = (userId) =>
  axios.delete(`${API_BASE}/auth/users/${userId}`);

/** SUPER_ADMIN / PLATFORM_ADMIN: search logins across tenants */
export const searchPlatformUsers = (q) =>
  axios.get(`${API_BASE}/auth/platform/users`, { params: { q: q || "" } });

export const getPlatformUserProfile = (userId) =>
  axios.get(`${API_BASE}/auth/platform/users/${userId}`);

export const putPlatformUserProfile = (userId, body) =>
  axios.put(`${API_BASE}/auth/platform/users/${userId}`, body);

/* =========================================
   DASHBOARD
========================================= */

export const getDashboard = () =>
  axios.get(`${API_BASE}/dashboard`);

export const getOperationsDashboardSummary = (params = {}) =>
  axios.get(`${API_BASE}/rinse/operations-dashboard/summary`, { params, timeout: 30000 });

/* =========================================
   ORDERS
========================================= */

export const lookupOrdersByScan = (body) => axios.post(`${API_BASE}/orders/lookup_scan`, body);

export const getOrders = (options = {}) =>
  axios.get(`${API_BASE}/orders`, {
    params: {
      ...(options.include_all ? { include_all: 1 } : {}),
      ...(options.checkout_batch ? { checkout_batch: 1 } : {}),
    },
  });

export const updateOrder = (id, data) =>
  axios.put(`${API_BASE}/orders/${id}`, data);

export const deleteOrder = (id) =>
  axios.delete(`${API_BASE}/orders/${id}`);

/* =========================================
   CHECKOUT
========================================= */

export const checkoutOrder = (order_id) =>
  axios.post(`${API_BASE}/checkout`, {
    order_id: order_id,
  });

export const checkoutBulk = (order_ids) =>
  axios.post(`${API_BASE}/checkout_bulk`, {
    order_ids: order_ids,
  });

export const getCheckoutLaneAccess = () =>
  axios.get(`${API_BASE}/checkout/lane-access`);

export const getCheckoutLog = (dateValue = "") =>
  axios.get(`${API_BASE}/checkout_log`, {
    params: dateValue ? { date: dateValue } : {}
  });

export const getCheckoutBatchSummary = () =>
  axios.get(`${API_BASE}/checkout/batch_summary`, { timeout: 30000 });

export const undoCheckout = (order_id) =>
  axios.post(`${API_BASE}/checkout_undo`, {
    order_id: order_id
  });

/* =========================================
   UPLOAD ORDERS
========================================= */

export const uploadOrders = (formData) =>
  axios.post(`${API_BASE}/upload_orders`, formData, {
    timeout: 60000,
    headers: {
      "Content-Type": "multipart/form-data"
    }
  });

/** Portal-style CSV (Rinse scrape export). Does not use Excel `transform_orders`. */
export const uploadPortalOrdersCsv = (formData) =>
  axios.post(`${API_BASE}/upload_orders_portal_csv`, formData, {
    timeout: 120000,
    headers: { "Content-Type": "multipart/form-data" },
  });

/** Portal + scan-events CSV in one request (required when upload_batch_require_both_csv is on). */
export const uploadRinseDualCsv = (formData) =>
  axios.post(`${API_BASE}/upload_orders_rinse_dual_csv`, formData, {
    timeout: 120000,
    headers: { "Content-Type": "multipart/form-data" },
  });

/** Optional Rinse scan-events CSV (Bag ID + scans only) for an existing draft upload batch. */
export const uploadRinseScanEventsCsv = (batchId, formData) =>
  axios.post(`${API_BASE}/upload_batches/${batchId}/rinse-scan-events`, formData, {
    timeout: 120000,
    headers: { "Content-Type": "multipart/form-data" },
  });

export const getRinseBagDetail = (bagId) =>
  axios.get(`${API_BASE}/rinse/bags/${encodeURIComponent(bagId)}/detail`, { timeout: 30000 });

export const getRinseBagScanEvents = (bagId, params = {}) =>
  axios.get(`${API_BASE}/rinse/bags/${encodeURIComponent(bagId)}/scan-events`, {
    params,
    timeout: 30000,
  });

export const getRinseScheduledScrapeStatus = () =>
  axios.get(`${API_BASE}/rinse/scheduled-scrape/status`, { timeout: 30000 });

export const saveRinseScheduledScrapeSchedule = (body) =>
  axios.put(`${API_BASE}/rinse/scheduled-scrape/schedule`, body, { timeout: 30000 });

export const getRinseScheduledScrapeRuns = (params = {}) =>
  axios.get(`${API_BASE}/rinse/scheduled-scrape/runs`, { params, timeout: 30000 });

export const searchRinseOrders = (params = {}) =>
  axios.get(`${API_BASE}/rinse/order-search`, { params, timeout: 30000 });

export const getRinseOrderArchiveDetail = (bagId) =>
  axios.get(`${API_BASE}/rinse/order-search/${encodeURIComponent(bagId)}`, { timeout: 30000 });

export const postRinseBagRecomputeCompletion = (bagId) =>
  axios.post(`${API_BASE}/rinse/bags/${encodeURIComponent(bagId)}/recompute-completion`, {}, {
    timeout: 30000,
  });

/** Folding performance list (completed bags only). */
export const listFoldingPerformance = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/performance`, { params, timeout: 30000 });

export const listFoldingExceptions = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/exceptions`, { params, timeout: 30000 });

export const searchFoldingExceptions = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/exceptions/search`, { params, timeout: 30000 });

export const getFoldingExceptionRules = () =>
  axios.get(`${API_BASE}/rinse/folding/settings/exception-rules`, { timeout: 15000 });

export const putFoldingExceptionRules = (body) =>
  axios.put(`${API_BASE}/rinse/folding/settings/exception-rules`, body, { timeout: 15000 });

export const dryRunFoldingExceptionRules = () =>
  axios.post(`${API_BASE}/rinse/folding/exception-rules/dry-run`, {}, { timeout: 300000 });

export const applyFoldingExceptionRules = () =>
  axios.post(`${API_BASE}/rinse/folding/exception-rules/apply`, {}, { timeout: 300000 });

export const getFoldingUserSequence = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/user-sequence`, { params, timeout: 60000 });

export const getFoldingUserProductivity = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/user-productivity`, { params, timeout: 60000 });

export const getProcessingProductivity = (params = {}) =>
  axios.get(`${API_BASE}/rinse/processing/productivity`, { params, timeout: 60000 });

export const getProcessingSettings = () =>
  axios.get(`${API_BASE}/rinse/processing/settings`, { timeout: 15000 });

export const putProcessingSettings = (body) =>
  axios.put(`${API_BASE}/rinse/processing/settings`, body, { timeout: 15000 });

export const listFoldingUserMappings = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/rinse/folding/user-mappings`, { params, timeout: 30000, ...config });

export const reviewRinseIdentity = (body) =>
  axios.post(`${API_BASE}/rinse/folding/identity-reviews`, body, { timeout: 30000 });

export const reviewSupervisorIdentity = (body) =>
  axios.post(`${API_BASE}/api/supervisor/identity-review`, body, { timeout: 30000 });

export const upsertFoldingUserMapping = (body) =>
  axios.put(`${API_BASE}/rinse/folding/user-mappings`, body, { timeout: 30000 });

export const deleteFoldingUserMapping = (id) =>
  axios.delete(`${API_BASE}/rinse/folding/user-mappings`, { params: { id }, timeout: 30000 });

export const markFoldingExceptionReviewed = (bagId, body = {}) =>
  axios.post(`${API_BASE}/rinse/folding/exceptions/${encodeURIComponent(bagId)}/reviewed`, body, { timeout: 30000 });

export const approveFoldingException = (bagId, body = {}) =>
  axios.post(`${API_BASE}/rinse/folding/exceptions/${encodeURIComponent(bagId)}/approve`, body, { timeout: 30000 });

export const excludeFoldingException = (bagId, body = {}) =>
  axios.post(`${API_BASE}/rinse/folding/exceptions/${encodeURIComponent(bagId)}/exclude`, body, { timeout: 30000 });

export const bulkFoldingExceptionsAction = (body) =>
  axios.post(`${API_BASE}/rinse/folding/exceptions/bulk-action`, body, { timeout: 120000 });

export const overrideFoldingExceptionReview = (bagId, body = {}) =>
  axios.post(`${API_BASE}/rinse/folding/exceptions/${encodeURIComponent(bagId)}/override`, body, { timeout: 30000 });

export const getFoldingPerformanceDetail = (bagId) =>
  axios.get(`${API_BASE}/rinse/folding/performance/${encodeURIComponent(bagId)}`, {
    timeout: 30000,
  });

export const recomputeFoldingPerformance = (body) =>
  axios.post(`${API_BASE}/rinse/folding/recompute`, body, { timeout: 120000 });

export const runCleanerTicketPresenceScrape = (body) =>
  axios.post(`${API_BASE}/api/rinse/cleaner-ticket-presence/scrape`, body, { timeout: 600000 });

export const runRinseBothSyncs = (body = {}) =>
  axios.post(`${API_BASE}/api/rinse/sync/both`, body, { timeout: 60000 });

export const getCleanerTicketPresenceSummary = () =>
  axios.get(`${API_BASE}/api/rinse/cleaner-ticket-presence/summary`, { timeout: 30000 });

export const overrideFoldingPerformance = (bagId, body) =>
  axios.post(`${API_BASE}/rinse/folding/performance/${encodeURIComponent(bagId)}/override`, body, {
    timeout: 30000,
  });

export const applyFoldingScoringOverride = (bagId, body) =>
  axios.post(
    `${API_BASE}/rinse/folding/performance/${encodeURIComponent(bagId)}/scoring-override`,
    body,
    { timeout: 30000 }
  );

export const getFoldingBenchmarks = () =>
  axios.get(`${API_BASE}/rinse/folding/benchmarks`, { timeout: 15000 });

export const updateFoldingBenchmarks = (body) =>
  axios.put(`${API_BASE}/rinse/folding/benchmarks`, body, { timeout: 15000 });

export const getFoldingDailyStats = (params) =>
  axios.get(`${API_BASE}/rinse/folding/stats/daily`, { params, timeout: 30000 });

export const getFoldingWeeklyStats = (params) =>
  axios.get(`${API_BASE}/rinse/folding/stats/weekly`, { params, timeout: 30000 });

export const getFoldingLeaderboard = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/leaderboard`, { params, timeout: 30000 });

export const getFoldingEmployeeAnalysis = (params = {}) =>
  axios.get(`${API_BASE}/rinse/folding/employee-analysis`, { params, timeout: 30000 });

export const getShiftAnalysisSimple = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/simple`, {
    params: { ...params, _t: Date.now() },
    timeout: 120000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
  });

/** Completion Review — bags that likely finished between portal scrapes. */
export const getCompletionReview = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/completion-review`, {
    params: { ...params, _t: Date.now() },
    timeout: 60000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
  });

export const confirmCompletionReview = (bagId, body) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/completion-review/${encodeURIComponent(bagId)}/confirm`,
    body,
    { timeout: 60000 }
  );

export const resolveCompletionReview = (bagId, body) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/completion-review/${encodeURIComponent(bagId)}/resolve`,
    body,
    { timeout: 30000 }
  );

export const batchConfirmCompletionReviews = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/completion-review/batch-confirm`, body, {
    timeout: 120000,
  });

/** VeeWash Step-1 metric drill-down (summary by default; paginated). */
export const getVeewashStep1Drilldown = (params = {}) => {
  const { signal, timeout_ms, ...query } = params || {};
  return axios.get(`${API_BASE}/rinse/shift-analysis/veewash-step1/drilldown`, {
    params: {
      page: 1,
      page_size: 25,
      include_details: false,
      ...query,
      _t: Date.now(),
    },
    signal,
    timeout: Number(timeout_ms) || 20000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
  });
};

/** One-bag chronology + corrections (lazy expand). */
export const getVeewashStep1BagDetail = (params = {}) => {
  const { signal, timeout_ms, ...query } = params || {};
  return axios.get(`${API_BASE}/rinse/shift-analysis/veewash-step1/drilldown`, {
    params: {
      include_details: true,
      page_size: 1,
      ...query,
      _t: Date.now(),
    },
    signal,
    timeout: Number(timeout_ms) || 20000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
  });
};

/** Bulk workitem maintenance (Settings → Bulk Workitems). */
export const getBulkWorkitems = (params = {}) =>
  axios.get(`${API_BASE}/rinse/bulk-workitems`, {
    params: { include_inactive: true, ...params, _t: Date.now() },
    timeout: 30000,
  });

export const createBulkWorkitem = (body) =>
  axios.post(`${API_BASE}/rinse/bulk-workitems`, body, { timeout: 30000 });

export const updateBulkWorkitem = (id, body) =>
  axios.put(`${API_BASE}/rinse/bulk-workitems/${id}`, body, { timeout: 30000 });

export const deleteBulkWorkitem = (id) =>
  axios.delete(`${API_BASE}/rinse/bulk-workitems/${id}`, { timeout: 30000 });

export const getBulkWorkitemRevenue = (params = {}) =>
  axios.get(`${API_BASE}/rinse/bulk-workitems/revenue`, {
    params: { ...params, _t: Date.now() },
    timeout: 60000,
  });

/** Manager correction for Step-1 Review Required bags. */
export const postVeewashStep1Correction = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/veewash-step1/correct`, body, {
    timeout: 60000,
  });

/** Alias used by Step1MetricDrawer. */
export const correctVeewashStep1Bag = postVeewashStep1Correction;

export const getVeewashStep1DayStatus = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/veewash-step1/day-status`, {
    params: { ...params, _t: Date.now() },
    timeout: 90000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
  });

export const closeVeewashStep1Day = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/veewash-step1/close`, body, { timeout: 90000 });

export const reopenVeewashStep1Day = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/veewash-step1/reopen`, body, { timeout: 60000 });

export const backfillVeewashStep1Day = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/veewash-step1/backfill-day`, body, { timeout: 120000 });

/** Stage-B only: rebuild OPEN day snapshot without scraping the portal. */
export const retryVeewashStep1Refresh = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/veewash-step1/retry-refresh`, body, {
    timeout: 120000,
  });

/** Phase 2 — employee productivity section only (full bag drilldown, single ET day). */
export const getEmployeeProductivityDashboard = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/employee-productivity`, {
    params: { ...params, _t: Date.now() },
    timeout: 30000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
    ...config,
  });

export const getEmployeeProductivityBags = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/employee-productivity/bags`, {
    params: { ...params, _t: Date.now() },
    timeout: 30000,
    headers: { "Cache-Control": "no-cache", Pragma: "no-cache" },
    ...config,
  });
export const postEmployeeBagSessionAssignment = (body = {}, config = {}) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/employee-productivity/bag-session-assignment`,
    body,
    { timeout: 30000, ...config },
  );


/** Daily shift roster — end-of-day labor recording. */
export const getDailyShiftRoster = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/daily-roster`, { params, timeout: 30000 });

export const createDailyShiftRosterEntry = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/daily-roster`, body, { timeout: 30000 });

export const updateDailyShiftRosterEntry = (entryId, body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/daily-roster/${encodeURIComponent(entryId)}`, body, { timeout: 30000 });

export const deleteDailyShiftRosterEntry = (entryId) =>
  axios.delete(`${API_BASE}/rinse/shift-analysis/daily-roster/${encodeURIComponent(entryId)}`, { timeout: 30000 });

export const importDailyShiftRosterFromPayroll = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/daily-roster/import-from-payroll`, body, { timeout: 30000 });

export const refreshDailyShiftRosterFromPayroll = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/daily-roster/refresh-from-payroll`, body, { timeout: 30000 });

export const batchSaveDailyShiftRoster = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/daily-roster/batch-save`, body, { timeout: 60000 });

export const getWeeklySchedule = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/weekly-schedule`, { params, timeout: 30000 });

export const createWeeklyScheduleEntry = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule`, body, { timeout: 30000 });

export const updateWeeklyScheduleEntry = (entryId, body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}`, body, { timeout: 30000 });

export const deleteWeeklyScheduleEntry = (entryId) =>
  axios.delete(`${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}`, { timeout: 30000 });

export const moveWeeklyScheduleEntry = (entryId, body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}/move`, body, { timeout: 30000 });

export const duplicateWeeklyScheduleEntry = (entryId, body = {}) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}/duplicate`, body, { timeout: 30000 });

export const previewWeeklyScheduleCopy = (entryId, body = {}) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}/copy-preview`,
    body,
    { timeout: 30000 },
  );

export const copyWeeklyScheduleShift = (entryId, body = {}) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/weekly-schedule/${encodeURIComponent(entryId)}/copy`,
    body,
    { timeout: 30000 },
  );

export const setWeeklyScheduleExclusion = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/exclusions`, body, { timeout: 30000 });

export const bulkSetWeeklyScheduleEmployer = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/bulk-employer`, body, { timeout: 30000 });

export const cascadeWeeklySchedule = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/cascade`, body, { timeout: 60000 });

export const getWeeklyScheduleFutureWeeks = (sourceWeekStart) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/weekly-schedule/future-weeks`, {
    params: { source_week_start: sourceWeekStart },
    timeout: 30000,
  });

export const enableWeeklyScheduleTemplate = (weekStart) =>
  axios.post(
    `${API_BASE}/rinse/shift-analysis/weekly-schedule/template`,
    { week_start: weekStart },
    { timeout: 60000 },
  );

export const disableWeeklyScheduleTemplate = (weekStart) =>
  axios.delete(`${API_BASE}/rinse/shift-analysis/weekly-schedule/template`, {
    data: { week_start: weekStart },
    timeout: 30000,
  });

export const getWeeklyScheduleDisplaySettings = () =>
  axios.get(`${API_BASE}/rinse/shift-analysis/weekly-schedule/display-settings`, { timeout: 30000 });

export const updateWeeklyScheduleDisplaySettings = (body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/weekly-schedule/display-settings`, body, { timeout: 30000 });

export const getWeeklyScheduleRoles = () =>
  axios.get(`${API_BASE}/rinse/shift-analysis/weekly-schedule/roles`, { timeout: 30000 });

export const createWeeklyScheduleRole = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/roles`, body, { timeout: 30000 });

export const updateWeeklyScheduleRole = (roleCode, body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/weekly-schedule/roles/${encodeURIComponent(roleCode)}`, body, { timeout: 30000 });

export const createWeeklyScheduleRoleGroup = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/role-groups`, body, { timeout: 30000 });

export const updateWeeklyScheduleRoleGroup = (groupCode, body) =>
  axios.put(
    `${API_BASE}/rinse/shift-analysis/weekly-schedule/role-groups/${encodeURIComponent(groupCode)}`,
    body,
    { timeout: 30000 },
  );

export const reorderWeeklyScheduleRoleGroups = (codes) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/weekly-schedule/role-groups/order`, { codes }, { timeout: 30000 });

export const createWeeklyScheduleResponsibility = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities`, body, { timeout: 30000 });

export const updateWeeklyScheduleResponsibility = (id, body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities/${encodeURIComponent(id)}`, body, { timeout: 30000 });

export const deleteWeeklyScheduleResponsibility = (id) =>
  axios.delete(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities/${encodeURIComponent(id)}`, { timeout: 30000 });

export const assignWeeklyScheduleTasks = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities/assign`, body, { timeout: 30000 });

export const moveWeeklyScheduleTask = (id, body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities/${encodeURIComponent(id)}/move`, body, { timeout: 30000 });

export const reorderWeeklyScheduleTasks = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/weekly-schedule/responsibilities/reorder`, body, { timeout: 30000 });

export const getShiftAnalysisSummary = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/summary`, { params, timeout: 60000 });

export const getShiftAnalysisPending = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/pending`, { params, timeout: 30000 });

export const getShiftAnalysisRecords = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/records`, { params, timeout: 60000 });

export const getSortingChronology = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/sorting-chronology`, { params, timeout: 60000 });

export const getScanChronology = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/scan-chronology`, {
    params,
    timeout: 60000,
    ...config,
  });

/** Scan Chronology local sessions (separate from payroll / attendance). */
export const createScanChronologyLocalSession = (body) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/scan-chronology/local-sessions`, body, {
    timeout: 30000,
  });

export const updateScanChronologyLocalSession = (id, body) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/scan-chronology/local-sessions/${id}`, body, {
    timeout: 30000,
  });

export const deleteScanChronologyLocalSession = (id) =>
  axios.delete(`${API_BASE}/rinse/shift-analysis/scan-chronology/local-sessions/${id}`, {
    timeout: 30000,
  });

/** Read-only Process Flow stage-availability calculator. */
export const calculateProcessFlowIntervals = (body = {}, config = {}) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/process-flow-calculator`, body, {
    timeout: 60000,
    ...config,
  });

export const getOperationsTimeline = (params = {}) =>
  axios.get(`${API_BASE}/rinse/shift-analysis/operations-timeline`, { params, timeout: 60000 });

export const simulateShiftCapacity = (body = {}, config = {}) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulate`, body, {
    timeout: 60000,
    ...config,
  });

/** User-facing planner simulate error (never raw Axios timeout strings). */
export function formatPlannerSimulateError(err) {
  const code = err?.code;
  const msg = String(err?.message || "");
  if (code === "ECONNABORTED" || /timeout/i.test(msg)) {
    return "Calculation is taking longer than expected. Please wait or recalculate.";
  }
  return err?.response?.data?.error || msg || "Simulation failed";
}

/** Org-scoped Shift Capacity Planner saved Plan/Process parameters. */
export const getShiftCapacityPlannerSettings = () =>
  axios.get(`${API_BASE}/rinse/shift-analysis/shift-capacity-planner/settings`, { timeout: 15000 });

export const saveShiftCapacityPlannerSettings = (body = {}) =>
  axios.put(`${API_BASE}/rinse/shift-analysis/shift-capacity-planner/settings`, body, { timeout: 15000 });

/** Saved Simulations (scenarios) — separate from org PARAMETERS. */
export const listShiftCapacitySimulations = () =>
  axios.get(`${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations`, { timeout: 15000 });

export const getShiftCapacitySimulation = (id) =>
  axios.get(
    `${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations/${encodeURIComponent(id)}`,
    { timeout: 15000 },
  );

export const createShiftCapacitySimulation = (body = {}) =>
  axios.post(`${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations`, body, {
    timeout: 15000,
  });

export const updateShiftCapacitySimulation = (id, body = {}) =>
  axios.put(
    `${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations/${encodeURIComponent(id)}`,
    body,
    { timeout: 15000 },
  );

export const renameShiftCapacitySimulation = (id, name) =>
  axios.patch(
    `${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations/${encodeURIComponent(id)}`,
    { name },
    { timeout: 15000 },
  );

export const deleteShiftCapacitySimulation = (id) =>
  axios.delete(
    `${API_BASE}/rinse/shift-analysis/shift-capacity-planner/simulations/${encodeURIComponent(id)}`,
    { timeout: 15000 },
  );

export const listFoldingUsers = () =>
  axios.get(`${API_BASE}/rinse/folding/users`, { timeout: 30000 });

export const listFoldingExcludedUsers = () =>
  axios.get(`${API_BASE}/rinse/folding/excluded-users`, { timeout: 30000 });

export const addFoldingExcludedUser = (body) =>
  axios.post(`${API_BASE}/rinse/folding/excluded-users`, body, { timeout: 30000 });

export const removeFoldingExcludedUser = (body) =>
  axios.delete(`${API_BASE}/rinse/folding/excluded-users`, { data: body, timeout: 30000 });

/** Admin: GET whether Rinse bag CSV export can run on the server (Node + scraper + env). */
export const getRinseBagExportConfig = () =>
  axios.get(`${API_BASE}/admin/rinse/bag-export/config`, { timeout: 15000 });

/**
 * Admin: run Playwright scrape on API host; returns CSV as blob on success.
 * Long timeout — many ticket pages can take several minutes.
 */
export const postRinseBagExport = () =>
  axios.post(`${API_BASE}/admin/rinse/bag-export`, {}, { responseType: "blob", timeout: 900000 });

/**
 * Admin: run Rinse portal scrape on the API and insert a draft upload batch (same pipeline as file upload).
 * Optional body: { batch_date: "YYYY-MM-DD" } (defaults to today on the server).
 * Prefer startRinseImportUploadBatchJob + polling — this call holds one HTTP request for the entire scrape.
 */
export const postRinseImportToUploadBatch = (body = {}) =>
  axios.post(`${API_BASE}/admin/rinse/import-upload-batch`, body, { timeout: 900000 });

/** Admin: enqueue async Rinse → draft batch import (returns job_id, HTTP 202). */
export const startRinseImportUploadBatchJob = (body = {}) =>
  axios.post(`${API_BASE}/admin/rinse/import-upload-batch/jobs`, body, { timeout: 120000 });

/** Admin: poll async Rinse import job until succeeded or failed.
 * Use a long timeout per request — after a large scrape the API can be busy parsing CSV / DB commit
 * for several minutes; a 120s cap caused false "timeout" while the job was still running. */
export const getRinseImportUploadBatchJob = (jobId) =>
  axios.get(`${API_BASE}/admin/rinse/import-upload-batch/jobs/${encodeURIComponent(jobId)}`, {
    timeout: 900000,
  });

/** Admin: request cancellation of a running / queued Rinse import job (Playwright scrape). */
export const cancelRinseImportUploadBatchJob = (jobId) =>
  axios.post(
    `${API_BASE}/admin/rinse/import-upload-batch/jobs/${encodeURIComponent(jobId)}/cancel`,
    {},
    { timeout: 60000 }
  );

export const getUploadConflicts = (batch_id = null, status = "PENDING") =>
  axios.get(`${API_BASE}/upload_conflicts`, {
    timeout: 30000,
    params: {
      ...(batch_id ? { batch_id } : {}),
      status
    }
  });

export const overrideUploadConflicts = (conflict_ids, overridden_by = "admin") =>
  axios.post(`${API_BASE}/upload_conflicts/override`, {
    conflict_ids,
    overridden_by
  });

/** Badge + Upload page — can exceed 30s when API workers are busy (e.g. Rinse scrape). */
export const getCurrentUploadBatch = () =>
  axios.get(`${API_BASE}/upload_batches/current`, { timeout: 120000 });

export const getUploadBatches = (params = {}) =>
  axios.get(`${API_BASE}/upload_batches`, {
    timeout: 30000,
    params: { range: "last_3_days", limit: 50, ...params },
  });

export const getUploadBatchRows = (batch_id, row_status = "") =>
  axios.get(`${API_BASE}/upload_batches/${batch_id}/rows`, {
    timeout: 30000,
    params: row_status ? { row_status } : {}
  });

export const overrideUploadBatchRow = (batch_id, row_id, payload) =>
  axios.post(`${API_BASE}/upload_batches/${batch_id}/rows/${row_id}/override`, payload);

export const deleteUploadBatchRow = (batch_id, row_id) =>
  axios.post(`${API_BASE}/upload_batches/${batch_id}/rows/${row_id}/delete`);

export const addUploadBatchRow = (batch_id, payload) =>
  axios.post(`${API_BASE}/upload_batches/${batch_id}/rows/add`, payload);

export const confirmUploadBatch = (batch_id, force_confirm = false) =>
  axios.post(`${API_BASE}/upload_batches/${batch_id}/confirm`, { force_confirm });

export const resetCurrentDraftBatch = () =>
  axios.post(`${API_BASE}/upload_batches/current/reset`);

export const resetAllUploadBatches = (cascade_data = true) =>
  axios.post(`${API_BASE}/upload_batches/reset_all`, { cascade_data });

export const deleteUploadBatch = (batch_id, cascade_data = true) =>
  axios.post(`${API_BASE}/upload_batches/${batch_id}/delete`, { cascade_data });

export const getDailyOperationalResetSettings = () =>
  axios.get(`${API_BASE}/maintenance/daily-operational-reset`);

export const putDailyOperationalResetSettings = (body) =>
  axios.put(`${API_BASE}/maintenance/daily-operational-reset`, body);

export const getOpsUiFlags = () => axios.get(`${API_BASE}/maintenance/ops-ui-flags`);

export const putOpsUiFlags = (body) => axios.put(`${API_BASE}/maintenance/ops-ui-flags`, body);

export const getSupplyUsage = (params) =>
  axios.get(`${API_BASE}/maintenance/supply-usage`, { params, timeout: 30000 });

export const getSupplyUsageDosages = () =>
  axios.get(`${API_BASE}/maintenance/supply-usage/dosages`, { timeout: 15000 });

export const getSupplyUsageSettings = () =>
  axios.get(`${API_BASE}/maintenance/supply-usage/settings`, { timeout: 15000 });

export const getSupplyUsageMappingRules = () =>
  axios.get(`${API_BASE}/maintenance/supply-usage/mapping-rules`, { timeout: 15000 });

export const updateSupplyUsageDosages = (body) =>
  axios.put(`${API_BASE}/maintenance/supply-usage/dosages`, body, { timeout: 15000 });

export const updateSupplyUsageMappingRules = (body) =>
  axios.put(`${API_BASE}/maintenance/supply-usage/mapping-rules`, body, { timeout: 15000 });

export const getManagementSupplyProductsMeta = () =>
  axios.get(`${API_BASE}/api/management/supply-products/meta`, { timeout: 15000 });

export const getManagementSupplyProducts = (params) =>
  axios.get(`${API_BASE}/api/management/supply-products`, { params, timeout: 20000 });

export const postManagementSupplyProduct = (body) =>
  axios.post(`${API_BASE}/api/management/supply-products`, body, { timeout: 20000 });

export const putManagementSupplyProduct = (productId, body) =>
  axios.put(`${API_BASE}/api/management/supply-products/${productId}`, body, { timeout: 20000 });

export const postManagementSupplyProductPrice = (productId, body) =>
  axios.post(`${API_BASE}/api/management/supply-products/${productId}/prices`, body, {
    timeout: 20000,
  });

export const getManagementSupplyMappings = () =>
  axios.get(`${API_BASE}/api/management/supply-mappings`, { timeout: 15000 });

export const putManagementSupplyMappings = (body) =>
  axios.put(`${API_BASE}/api/management/supply-mappings`, body, { timeout: 15000 });

export const getMachineConfiguration = () =>
  axios.get(`${API_BASE}/maintenance/machine-configuration`, { timeout: 15000 });

export const updateMachineConfiguration = (body) =>
  axios.put(`${API_BASE}/maintenance/machine-configuration`, body, { timeout: 15000 });

export const listCheckoutHistorySnapshots = () =>
  axios.get(`${API_BASE}/checkout_history/snapshots`);

export const getCheckoutHistoryOrders = (snapshotId) =>
  axios.get(`${API_BASE}/checkout_history/snapshots/${snapshotId}/orders`);

export const getCheckoutHistoryCheckouts = (snapshotId) =>
  axios.get(`${API_BASE}/checkout_history/snapshots/${snapshotId}/checkouts`);

/* =========================================
   EMPLOYEES
========================================= */

export const getEmployees = () =>
  axios.get(`${API_BASE}/employees`);

/* =========================================
   ISSUES
========================================= */

export const getIssues = () =>
  axios.get(`${API_BASE}/issues`);

export const addIssue = (issue_name) =>
  axios.post(`${API_BASE}/issues/add`, {
    issue_name: issue_name
  });

/* =========================================
   ORDER PROCESSING
========================================= */

export const processOrder = (payload) =>
  axios.post(`${API_BASE}/order_processing`, payload);

export const submitProcessedOrder = (order_id, payload) =>
  axios.post(`${API_BASE}/orders/${order_id}/submit_processed`, payload);

export const uploadOrderTicket = (order_id, payload) =>
  axios.post(`${API_BASE}/orders/${order_id}/ticket`, payload);

export const getOrderTicket = (order_id) =>
  axios.get(`${API_BASE}/orders/${order_id}/ticket`);

export const deleteOrderTicket = (order_id) =>
  axios.delete(`${API_BASE}/orders/${order_id}/ticket`);

export const getOrderGamingSession = (order_id) =>
  axios.get(`${API_BASE}/orders/${order_id}/gaming/session`);

export const startOrderGamingSession = (order_id, body) =>
  axios.post(`${API_BASE}/orders/${order_id}/gaming/start`, body);

export const scanOrderGamingDryer = (order_id, body) =>
  axios.post(`${API_BASE}/orders/${order_id}/gaming/scan`, body);

export const completeOrderGamingTicket = (order_id, body) =>
  axios.post(`${API_BASE}/orders/${order_id}/gaming/complete`, body);

export const cancelOrderGamingSession = (order_id, body) =>
  axios.post(`${API_BASE}/orders/${order_id}/gaming/cancel`, body);

export const getOrderTickets = (params = {}) =>
  axios.get(`${API_BASE}/order_tickets`, { params });

export const getOrderDiscrepancies = (params = {}) =>
  axios.get(`${API_BASE}/orders/discrepancies`, { params });

/* =========================================
   FOLDER SHIFT
========================================= */

export const startFolderShift = (employee_id, start_time) =>
  axios.post(`${API_BASE}/folder_shift/start`, {
    employee_id,
    start_time
  });

export const getCurrentShift = () =>
  axios.get(`${API_BASE}/folder_shift/current`);

/* =========================================
   GEOFENCE / ATTENDANCE
========================================= */

export const getGeofenceConfig = () =>
  axios.get(`${API_BASE}/geofence/config`);

export const saveGeofenceConfig = (payload) =>
  axios.post(`${API_BASE}/geofence/config`, payload);

export const clearGeofenceConfig = () =>
  axios.delete(`${API_BASE}/geofence/config`);

export const punchAttendance = (payload) =>
  axios.post(`${API_BASE}/attendance/punch`, payload);

export const pingAttendanceLocation = (payload) =>
  axios.post(`${API_BASE}/attendance/location_ping`, payload);

export const getAttendanceAlerts = (since_id = null) =>
  axios.get(`${API_BASE}/attendance/alerts`, {
    params: since_id ? { since_id } : {}
  });

export const getAttendanceLive = () =>
  axios.get(`${API_BASE}/attendance/live`);

export const getAttendanceEventsToday = (employee_id) =>
  axios.get(`${API_BASE}/attendance/events_today`, {
    params: { employee_id }
  });

export const getAttendanceMyState = () =>
  axios.get(`${API_BASE}/attendance/my_state`);

export const punchAttendanceMy = (payload) =>
  axios.post(`${API_BASE}/attendance/my_punch`, payload);

export const getAttendancePayrollMonitor = (params = {}) =>
  axios.get(`${API_BASE}/attendance/payroll_monitor`, { params });

/* =========================================
   MAINTENANCE
========================================= */

export const getMaintenanceTasks = () =>
  axios.get(`${API_BASE}/maintenance/tasks`);

export const createMaintenanceTask = (payload) =>
  axios.post(`${API_BASE}/maintenance/tasks`, payload);

export const updateMaintenanceTask = (payload) =>
  axios.put(`${API_BASE}/maintenance/tasks`, payload);

export const deleteMaintenanceTask = (id) =>
  axios.delete(`${API_BASE}/maintenance/tasks`, {
    params: { id },
  });

export const getMaintenanceAssignments = (status = "") =>
  axios.get(`${API_BASE}/maintenance/assignments`, {
    params: status ? { status } : {}
  });

export const createMaintenanceAssignment = (payload) =>
  axios.post(`${API_BASE}/maintenance/assignments`, payload);

export const updateMaintenanceAssignment = (payload) =>
  axios.put(`${API_BASE}/maintenance/assignments`, payload);

export const deleteMaintenanceAssignment = (id) =>
  axios.delete(`${API_BASE}/maintenance/assignments`, {
    params: { id },
  });

export const getMaintenanceLogs = () =>
  axios.get(`${API_BASE}/maintenance/logs`);

export const createMaintenanceLog = (payload) =>
  axios.post(`${API_BASE}/maintenance/logs`, payload);

export const updateMaintenanceLog = (payload) =>
  axios.put(`${API_BASE}/maintenance/logs`, payload);

export const deleteMaintenanceLog = (id) =>
  axios.delete(`${API_BASE}/maintenance/logs`, {
    params: { id },
  });

export const getMaintenanceAgenda = () =>
  axios.get(`${API_BASE}/maintenance/agenda`);

/* =========================================
   INVENTORY (v2)
========================================= */

export const getInventoryDashboard = () =>
  axios.get(`${API_BASE}/inventory/dashboard`);

export const getInventoryMeta = () =>
  axios.get(`${API_BASE}/inventory/meta`);

export const getInventoryBootstrap = () =>
  axios.get(`${API_BASE}/inventory/bootstrap`);

export const getInventoryCategories = (params = {}) =>
  axios.get(`${API_BASE}/inventory/categories`, { params });

export const createInventoryCategory = (payload) =>
  axios.post(`${API_BASE}/inventory/categories`, payload);

export const updateInventoryCategory = (payload) =>
  axios.put(`${API_BASE}/inventory/categories`, payload);

export const getInventoryVendors = (params = {}) =>
  axios.get(`${API_BASE}/inventory/vendors`, { params });

export const createInventoryVendor = (payload) =>
  axios.post(`${API_BASE}/inventory/vendors`, payload);

export const updateInventoryVendor = (payload) =>
  axios.put(`${API_BASE}/inventory/vendors`, payload);

export const getInventoryItems = (params = {}) =>
  axios.get(`${API_BASE}/inventory/items`, { params });

export const createInventoryItem = (payload) =>
  axios.post(`${API_BASE}/inventory/items`, payload);

export const updateInventoryItem = (payload) =>
  axios.put(`${API_BASE}/inventory/items`, payload);

export const removeInventoryItem = (id) =>
  axios.delete(`${API_BASE}/inventory/items`, { params: { id } });

export const getInventoryStockCheckDraft = (params = {}) =>
  axios.get(`${API_BASE}/inventory/stock-check/draft`, { params });

export const saveInventoryStockCheckDraft = (payload) =>
  axios.post(`${API_BASE}/inventory/stock-check/draft`, payload);

export const submitInventoryStockCheck = (payload) =>
  axios.post(`${API_BASE}/inventory/stock-check/submit`, payload);

export const getInventoryReorderSuggestions = () =>
  axios.get(`${API_BASE}/inventory/reorder-suggestions`);

export const duplicateInventoryOrder = (orderId) =>
  axios.post(`${API_BASE}/inventory/orders/${orderId}/duplicate`);

export const getInventoryVendorDetail = (vendorId) =>
  axios.get(`${API_BASE}/inventory/vendors/${vendorId}`);

export const getInventoryItemHistory = (itemId, params = {}) =>
  axios.get(`${API_BASE}/inventory/items/${itemId}/history`, { params });

export const getInventoryReports = (params = {}) =>
  axios.get(`${API_BASE}/inventory/reports`, { params });

export const saveInventoryVarianceThreshold = (payload) =>
  axios.put(`${API_BASE}/inventory/settings/variance-threshold`, payload);

export const createInventoryAdjustment = (payload) =>
  axios.post(`${API_BASE}/inventory/adjustments`, payload);

export const getInventoryOrdersSummary = () =>
  axios.get(`${API_BASE}/inventory/orders/summary`);

export const getInventoryOrders = (params = {}) =>
  axios.get(`${API_BASE}/inventory/orders`, { params });

export const createInventoryOrder = (payload) =>
  axios.post(`${API_BASE}/inventory/orders`, payload);

export const updateInventoryOrder = (payload) =>
  axios.put(`${API_BASE}/inventory/orders`, payload);

export const receiveInventoryOrder = (orderId, payload) =>
  axios.post(`${API_BASE}/inventory/orders/${orderId}/receive`, payload);

export const getInventoryWeeklyOrderReport = (params = {}) =>
  axios.get(`${API_BASE}/inventory/reports/weekly-orders`, { params });

export const saveInventoryCount = (payload) =>
  axios.post(`${API_BASE}/inventory/counts`, payload);

export const getBagSales = () =>
  axios.get(`${API_BASE}/inventory/bag_sales`);

export const createBagSale = (payload) =>
  axios.post(`${API_BASE}/inventory/bag_sales`, payload);

export const getLowStockItems = () =>
  axios.get(`${API_BASE}/inventory/low_stock`);

export const saveInventoryCountsBulk = (payload) =>
  axios.post(`${API_BASE}/inventory/counts/bulk`, payload);

export const createInventoryReorder = (payload) =>
  axios.post(`${API_BASE}/inventory/reorder`, payload);

export const getInventoryBagPrice = () =>
  axios.get(`${API_BASE}/inventory/bag_price`);

export const saveInventoryBagPrice = (payload) =>
  axios.post(`${API_BASE}/inventory/bag_price`, payload);

export const getInventoryReport = (params = {}) =>
  axios.get(`${API_BASE}/inventory/report`, { params });

export const getInventoryShoppingList = () =>
  axios.get(`${API_BASE}/inventory/shopping-list`);

export const saveInventoryShoppingQty = (payload) =>
  axios.put(`${API_BASE}/inventory/shopping-list`, payload);

export const saveInventoryQuickCheck = (payload) =>
  axios.put(`${API_BASE}/inventory/settings/quick-check`, payload);

export const migrateInventoryCatalog = () =>
  axios.post(`${API_BASE}/inventory/catalog/migrate`);

export const previewInventoryCatalog = () =>
  axios.get(`${API_BASE}/inventory/catalog/preview`);

export const getInventoryCompanies = () =>
  axios.get(`${API_BASE}/inventory/companies`);

export const deleteInventoryItem = (itemId) =>
  axios.post(`${API_BASE}/inventory/items/${itemId}/delete`);

export const mergeInventoryItems = (payload) =>
  axios.post(`${API_BASE}/inventory/items/merge`, payload);

export const recordInventoryPurchase = (payload) =>
  axios.post(`${API_BASE}/inventory/purchases`, payload);

export const getInventoryInvoices = (params = {}) =>
  axios.get(`${API_BASE}/inventory/invoices`, { params });

export const uploadInventoryInvoiceFile = (orderId, file, shared = false) => {
  const body = new FormData();
  body.append("file", file);
  return axios.post(`${API_BASE}/inventory/orders/${orderId}/files${shared ? "?shared=1" : ""}`, body);
};

export const downloadInventoryInvoiceFile = (orderId, fileId) =>
  axios.get(`${API_BASE}/inventory/orders/${orderId}/files/${encodeURIComponent(fileId)}`, {
    responseType: "blob",
  });

export const shareInventoryInvoice = (orderId, payload = {}) =>
  axios.post(`${API_BASE}/inventory/invoices/${orderId}/share`, payload);

export const setInventoryClaim = (orderId, payload) =>
  axios.put(`${API_BASE}/inventory/invoices/${orderId}/claim`, payload);

export const submitRinseInvoices = (payload) =>
  axios.post(`${API_BASE}/inventory/rinse/submissions`, payload);

export const recordRinsePayment = (payload) =>
  axios.post(`${API_BASE}/inventory/rinse/payments`, payload);

export const getRinseSharedInvoices = () =>
  axios.get(`${API_BASE}/inventory/rinse/shared`);

export const exportInventoryReport = (params = {}) =>
  axios.get(`${API_BASE}/inventory/reports/export`, { params, responseType: "blob" });

/* =========================================
   TIME & ATTENDANCE / PAYROLL (Bearer: ta_token)
========================================= */

export const taLogin = (email, password) =>
  axios.post(`${API_BASE}/api/ta/auth/login`, { email, password });

/** Alias for AuthContext */
export const login = taLogin;

/** Single in-flight GET /api/ta/auth/me (legacy; prefer getTaBootstrap). */
let _taAuthMeInflight = null;
export const getMe = () => {
  if (_taAuthMeInflight) return _taAuthMeInflight;
  _taAuthMeInflight = axios.get(`${API_BASE}/api/ta/auth/me`).finally(() => {
    _taAuthMeInflight = null;
  });
  return _taAuthMeInflight;
};

function _primeClockPayrollCacheFromBootstrap(res) {
  const ui = res?.data?.clock_payroll_ui;
  if (ui && typeof ui === "object") {
    _clockPayrollUiCache = { res: { data: ui }, at: Date.now(), inflight: null };
  }
}

/** One round-trip: user + permissions + clock/payroll UI + optional session (replaces /me + /clock-payroll-ui + often /sessions/current). */
let _taBootstrapInflight = null;
export const getTaBootstrap = (params = {}) => {
  const hasCoords =
    params &&
    (params.latitude != null || params.longitude != null || params.lat != null || params.lng != null);
  if (!hasCoords && _taBootstrapInflight) return _taBootstrapInflight;
  const req = axios
    .get(`${API_BASE}/api/ta/bootstrap`, { params })
    .then((res) => {
      _primeClockPayrollCacheFromBootstrap(res);
      return res;
    })
    .finally(() => {
      if (!hasCoords) _taBootstrapInflight = null;
    });
  if (!hasCoords) _taBootstrapInflight = req;
  return req;
};

export const getMyGeofence = () => axios.get(`${API_BASE}/api/ta/me/geofence`);

export const getTaSessionCurrent = (params, extraConfig = {}) =>
  axios.get(`${API_BASE}/api/ta/sessions/current`, { params, ...extraConfig });

/** Tenant clock banner / geofence labels + payroll screen field visibility (cached; see invalidate). */
export const getClockPayrollUiSettings = () => {
  if (!hasAuthToken()) {
    return Promise.resolve({ data: { clock: {}, payroll: {} } });
  }
  const now = Date.now();
  if (_clockPayrollUiCache.res && now - _clockPayrollUiCache.at < CLOCK_PAYROLL_UI_TTL_MS) {
    return Promise.resolve(_clockPayrollUiCache.res);
  }
  if (_clockPayrollUiCache.inflight) return _clockPayrollUiCache.inflight;
  _clockPayrollUiCache.inflight = axios
    .get(`${API_BASE}/api/ta/clock-payroll-ui`)
    .then((res) => {
      _clockPayrollUiCache = { res, at: Date.now(), inflight: null };
      return res;
    })
    .catch((e) => {
      _clockPayrollUiCache.inflight = null;
      throw e;
    });
  return _clockPayrollUiCache.inflight;
};

export const putClockPayrollUiSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/admin/clock-payroll-ui`, body).then((res) => {
    invalidateClockPayrollUiSettingsCache();
    return res;
  });

export const taClockIn = (body) =>
  axios.post(`${API_BASE}/api/ta/sessions/clock-in`, body);

export const taClockOut = (body) =>
  axios.post(`${API_BASE}/api/ta/sessions/clock-out`, body);

export const taBreakStart = () =>
  axios.post(`${API_BASE}/api/ta/sessions/break/start`);

export const taBreakEnd = (body = {}) =>
  axios.post(`${API_BASE}/api/ta/sessions/break/end`, body);

export const getTaskTrackingTasks = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/job-names`, { params });

export const getTaskTrackingSelectionTree = () =>
  axios.get(`${API_BASE}/api/ta/job-tracking/selection-tree`);

export const getCategoryRoleTrackingFeatureFlag = () =>
  axios.get(`${API_BASE}/api/ta/job-tracking/feature-flag`);

export const putCategoryRoleTrackingFeatureFlag = (body) =>
  axios.put(`${API_BASE}/api/ta/job-tracking/feature-flag`, body, { timeout: 15000 });

export const getTaskTrackingCategories = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/categories`, { params });

export const postTaskTrackingCategory = (body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/categories`, body);

export const patchTaskTrackingCategory = (categoryId, body) =>
  axios.patch(`${API_BASE}/api/ta/job-tracking/categories/${categoryId}`, body);

export const deleteTaskTrackingCategory = (categoryId) =>
  axios.delete(`${API_BASE}/api/ta/job-tracking/categories/${categoryId}`);

export const postTaskTrackingCategoriesReorder = (body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/categories/reorder`, body);

export const getTaskTrackingCategoryRoles = (categoryId, params = {}) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/categories/${categoryId}/roles`, { params });

export const postTaskTrackingCategoryRole = (categoryId, body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/categories/${categoryId}/roles`, body);

export const postTaskTrackingCategoryRolesReorder = (categoryId, body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/categories/${categoryId}/roles/reorder`, body);

export const patchTaskTrackingCategoryRole = (assignmentId, body) =>
  axios.patch(`${API_BASE}/api/ta/job-tracking/category-roles/${assignmentId}`, body);

export const deleteTaskTrackingCategoryRole = (assignmentId) =>
  axios.delete(`${API_BASE}/api/ta/job-tracking/category-roles/${assignmentId}`);

export const getAttendanceRoleCustomers = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/customers`, { params });

export const postAttendanceRoleCustomer = (body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/customers`, body);

export const patchAttendanceRoleCustomer = (customerId, body) =>
  axios.patch(`${API_BASE}/api/ta/job-tracking/customers/${customerId}`, body);

export const getTaskTrackingRoles = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/roles`, { params });

export const postTaskTrackingRole = (body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/roles`, body);

export const patchTaskTrackingRole = (roleId, body) =>
  axios.patch(`${API_BASE}/api/ta/job-tracking/roles/${roleId}`, body);

export const deleteTaskTrackingRole = (roleId) =>
  axios.delete(`${API_BASE}/api/ta/job-tracking/roles/${roleId}`);

export const postTaskTrackingRolesReorder = (body) =>
  axios.post(`${API_BASE}/api/ta/job-tracking/roles/reorder`, body);

/**
 * Switch category/role.
 * Caller should generate one UUID per user action and reuse it on retry of that same action.
 * If idempotency_key is omitted, a new key is generated for this single request only.
 */
export const postTaskTrackingSwitchTask = (body = {}) => {
  const idempotency_key =
    (body.idempotency_key || "").trim() || createTaskTrackingSwitchIdempotencyKey();
  return axios.post(
    `${API_BASE}/api/ta/job-tracking/sessions/current/switch-task`,
    { ...body, idempotency_key },
    { headers: { "Idempotency-Key": idempotency_key }, timeout: 15000 }
  );
};

export const getTaskTrackingReports = (params) =>
  axios.get(`${API_BASE}/api/ta/job-tracking/reports`, { params });

/** @deprecated */
export const getJobTrackingJobNames = getTaskTrackingTasks;
/** @deprecated */
export const postJobTrackingSwitchJob = postTaskTrackingSwitchTask;
/** @deprecated */
export const getJobTrackingReports = getTaskTrackingReports;

export const getTaUsers = () => axios.get(`${API_BASE}/api/ta/users`);

/** 1099 contractors for current tenant (payroll_profiles + contractor_1099 lane). */
export const getContractors = () => axios.get(`${API_BASE}/api/ta/contractors`);

export const getContractorPrefill = (userId) =>
  axios.get(`${API_BASE}/api/ta/contractors/${userId}/prefill`);

export const getContractorPaymentSummaries = (userId) =>
  axios.get(`${API_BASE}/api/ta/contractors/${userId}/payment-summaries`);

export const getContractorPaymentYtd = (userId, year) =>
  axios.get(`${API_BASE}/api/ta/contractors/${userId}/payment-ytd`, {
    params: year != null ? { year } : {},
  });

export const postContractorPaymentSummary = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/contractors/${userId}/payment-summaries`, body);

/** Save invoice/payment receipt; user_id optional in body for manual temp/one-time. */
export const postContractorPaymentRecord = (body) =>
  axios.post(`${API_BASE}/api/ta/contractors/payment-records`, body);

export const getContractorManualPaymentRecords = () =>
  axios.get(`${API_BASE}/api/ta/contractors/payment-records`);

export const patchContractorPaymentRecord = (recordId, body) =>
  axios.patch(`${API_BASE}/api/ta/contractors/payment-records/${recordId}`, body);

export const deleteContractorPaymentRecord = (recordId) =>
  axios.delete(`${API_BASE}/api/ta/contractors/payment-records/${recordId}`);

export const getPayrollTimeRecords = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/time-records`, { params });

export const postPayrollHourlyCostAnalysis = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/hourly-cost-analysis`, body);

export const getLaborCostAnalysis = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/labor-cost-analysis`, { params });

export const postPayrollTimeRecord = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records`, body);

/** POST save avoids PATCH blocked by API CORS on some deployments. */
export const patchPayrollTimeRecord = (recordId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records/${recordId}/save`, body);

export const postPayrollTimeRecordSegment = (recordId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records/${recordId}/segments`, body);

export const patchPayrollTimeRecordSegment = (recordId, segmentId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/segments/${segmentId}/save`,
    body,
  );

export const deletePayrollTimeRecordSegment = (recordId, segmentId) =>
  axios.delete(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/segments/${segmentId}`,
  );

export const postPayrollTimeRecordBreak = (recordId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records/${recordId}/breaks`, body);

export const patchPayrollTimeRecordBreak = (recordId, breakId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/breaks/${breakId}/save`,
    body,
  );

export const deletePayrollTimeRecordBreak = (recordId, breakId) =>
  axios.delete(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/breaks/${breakId}`,
  );

export const postApprovePayrollTimeRecord = (recordId) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records/${recordId}/approve`, {});

export const postPayrollClassificationOverride = (recordId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/classification-override`,
    body,
  );

export const postPayrollRateOverride = (recordId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/time-records/${recordId}/rate-override`,
    body,
  );

export const postPayrollEmployeeWeekOtOverride = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/employee-week-ot-override`, body);

export const postBulkApprovePayrollTimeRecords = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/time-records/bulk-approve`, body);

export const deletePayrollTimeRecord = (recordId) =>
  axios.delete(`${API_BASE}/api/ta/payroll/time-records/${recordId}`);

export const postAdjustSessionTimes = (sessionId, body) =>
  axios.post(`${API_BASE}/api/ta/sessions/${sessionId}/adjust-times`, body);

export const getPayrollTaxSettings = () =>
  axios.get(`${API_BASE}/api/ta/payroll/tax-settings`);

export const putPayrollTaxSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/payroll/tax-settings`, body);

export const getPayrollEmployeePto = (userId) =>
  axios.get(`${API_BASE}/api/ta/payroll/pto/${userId}`);

export const postPayrollEmployeePtoAdjust = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/pto/${userId}`, body);

export const getPayrollScheduleSettings = () =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/settings`);

export const postPayrollScheduleSettings = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/settings`, body);

export const getPayrollSchedule = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule`, { params });

export const postPayrollScheduleEntry = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule`, body);

export const patchPayrollScheduleEntry = (entryId, body) =>
  axios.patch(`${API_BASE}/api/ta/payroll/schedule/${entryId}`, body);

export const deletePayrollScheduleEntry = (entryId) =>
  axios.delete(`${API_BASE}/api/ta/payroll/schedule/${entryId}`);

export const getPayrollFundingForecast = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/funding-forecast`, { params });

export const getPayrollCalendarSettings = () =>
  axios.get(`${API_BASE}/api/ta/payroll/calendar-settings`);

export const putPayrollCalendarSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/payroll/calendar-settings`, body);

export const getPayrollScheduleCoverageTargets = () =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/coverage-targets`);

export const postPayrollScheduleCoverageTargets = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/coverage-targets`, body);

export const getPayrollPlanningMaintenance = () =>
  axios.get(`${API_BASE}/api/ta/payroll/planning-maintenance`);

export const putPayrollPlanningMaintenance = (body) =>
  axios.put(`${API_BASE}/api/ta/payroll/planning-maintenance`, body);

export const getPayrollScheduleWorkers = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/workers`, { params });

export const getPayrollWorkerSchedulingProfile = (userId) =>
  axios.get(`${API_BASE}/api/ta/payroll/workers/by-user/${userId}/scheduling`);

export const putPayrollWorkerSchedulingProfile = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/payroll/workers/by-user/${userId}/scheduling`, body);

export const getPayrollEmployerAffiliations = () =>
  axios.get(`${API_BASE}/api/ta/payroll/workers/employer-affiliations`, { timeout: 30000 });

export const putPayrollEmployerAffiliation = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/payroll/workers/by-user/${userId}/employer-affiliation`, body, {
    timeout: 30000,
  });

export const getPayrollWorkerAvailability = (workerProfileId) =>
  axios.get(`${API_BASE}/api/ta/payroll/workers/${workerProfileId}/availability`);

export const postPayrollWorkerAvailability = (workerProfileId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/workers/${workerProfileId}/availability`, body);

export const getPayrollScheduleWeeklySummary = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/weekly-summary`, { params });

export const getPayrollScheduleOvertimeRisk = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/overtime-risk`, { params });

export const getPayrollScheduleReplacements = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/replacement-suggestions`, { params });

export const getPayrollSchedulePlan = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/plan`, { params });

export const postPayrollScheduleSaveDraft = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/plan/save-draft`, body);

export const postPayrollSchedulePublish = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/plan/publish`, body);

export const postPayrollScheduleGenerateRoster = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/generate-roster`, body);

export const getPayrollScheduleSuggestions = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/suggestions`, { params });

export const getPayrollScheduleChangeLog = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/change-log`, { params });

export const getRosterShareLinks = () =>
  axios.get(`${API_BASE}/api/ta/payroll/schedule/roster-share-links`);

export const postRosterShareLink = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/schedule/roster-share-links`, body);

export const patchRosterShareLink = (linkId, body) =>
  axios.patch(`${API_BASE}/api/ta/payroll/schedule/roster-share-links/${linkId}`, body);

export const deleteRosterShareLink = (linkId) =>
  axios.delete(`${API_BASE}/api/ta/payroll/schedule/roster-share-links/${linkId}`);

export const getPublicRoster = (token, params) =>
  axios.get(`${API_BASE}/api/public/roster/${token}`, { params });

export const postPublicRosterVerify = (token, body) =>
  axios.post(`${API_BASE}/api/public/roster/${token}/verify`, body);

export const getPayrollDue = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/pay-due`, { params });

export const getWorkerPayments = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/worker-payments`, { params });

export const getPayoutBatches = (params, config = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches`, { params, ...config });

const PIN_PAYROLL_BATCHES = `${API_BASE}/api/ta/payroll/mobile/batches`;

export const getPinPayrollBatches = (params, { signal } = {}) =>
  axios.get(PIN_PAYROLL_BATCHES, { params, signal });

export const getPinPayrollBatch = (batchId, { signal } = {}) =>
  axios.get(`${PIN_PAYROLL_BATCHES}/${batchId}`, { signal });

export const postPinPayrollPayments = (batchId, { payments, request_id, mode }) =>
  axios.post(`${PIN_PAYROLL_BATCHES}/${batchId}/payments`, { payments, request_id, mode });

export const getPayrollAnalysisWeekAvailability = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/analysis-week-availability`, { params });

export const postPayrollAnalysisWeekAvailability = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/analysis-week-availability`, body);

export const deletePayrollAnalysisWeekAvailability = (body) =>
  axios.delete(`${API_BASE}/api/ta/payroll/analysis-week-availability`, { data: body });

export const getPayrollReport = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/report`, { params });

export const getPayrollReportMeta = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/report/meta`, { params });

export const getPayrollReportExcel = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/report/export.xlsx`, {
    params,
    responseType: "blob",
  });

export const getPayrollReportCsv = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/report/export.csv`, {
    params,
    responseType: "blob",
  });

export const getPayrollReportPdfHtml = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/report/export.pdf`, {
    params,
    responseType: "text",
  });

export const postPayoutBatch = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches`, body);

export const getPayoutBatch = (batchId, params) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}`, { params });

export const patchPayoutBatch = (batchId, body) =>
  axios.patch(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}`, body);

export const reversePayrollPayment = (batchId, body) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/payment-reversals`, body);

export const processPayoutBatch = (batchId) =>
  patchPayoutBatch(batchId, { action: "process_batch" });

export const deletePayoutBatch = (batchId) =>
  axios.delete(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}`);

export const getPayoutAccountantQueue = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/accountant-queue`, { params });

export const getPayoutBatchDetails = (batchId) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/details`);

export const getEmployeePayrollHistory = (userId, params = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/employee/${userId}/history`, { params });

export const putPayoutBatchDetails = (batchId, body) =>
  axios.put(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/details`, body);

export const confirmPayoutPayment = (batchId) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/confirm-payment`);

export const finalizePayoutDetails = (batchId, body = {}) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/finalize-details`, body);

export const setOfficialPayDate = (batchId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/payout-batches/${batchId}/official-pay-date`,
    body,
  );

export const unfinalizePayoutDetails = (batchId) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/unfinalize-details`);

export const reopenPaidForCorrection = (batchId, reason) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/reopen-paid-for-correction`, {
    reason,
  });

export const unfinalizeAndDeletePayoutBatch = (batchId) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/unfinalize-and-delete`, {
    confirm: true,
  });

export const estimatePayoutTaxes = (batchId, body = {}) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/estimate-taxes`, body);

export const postRefreshPriorBalances = (batchId, body = {}) =>
  axios.post(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/refresh-prior-balances`, body);

export const setPayoutDocumentMode = (batchId, documentMode) =>
  axios.put(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/document-mode`, {
    document_mode: documentMode,
  });

export const getPaystubUrl = (batchId, lineId) =>
  `${API_BASE}/api/ta/payroll/payout-batches/${batchId}/paystub/${lineId}`;

export const getPaystubHtml = (batchId, lineId, { preview = false, copy = "employee" } = {}) =>
  axios.get(getPaystubUrl(batchId, lineId), {
    params: {
      ...(preview ? { preview: 1 } : {}),
      ...(copy ? { copy } : {}),
    },
    responseType: "text",
  });

export const postPaystubPreviewHtml = (batchId, lineId, body) =>
  axios.post(
    `${API_BASE}/api/ta/payroll/payout-batches/${batchId}/paystub-preview/${lineId}`,
    body,
    { responseType: "text" },
  );

export const getBatchPaystubsHtml = (batchId, { preview = false, copy = "employee" } = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/paystubs`, {
    params: {
      ...(preview ? { preview: 1 } : {}),
      ...(copy ? { copy } : {}),
    },
    responseType: "text",
  });

export const getPaystubArchiveMeta = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/paystub-archive/meta`, { params });

export const getEmployeePaystubArchiveHtml = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/paystub-archive`, {
    params,
    responseType: "text",
  });

export const getEmployerPayrollPacketHtml = (batchId, { preview = false } = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/employer-packet`, {
    params: preview ? { preview: 1 } : {},
    responseType: "text",
  });

export const getPayRegisterHtml = (batchId, { preview = false } = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/pay-register`, {
    params: preview ? { preview: 1 } : {},
    responseType: "text",
  });

export const getPaymentReceiptUrl = (batchId, lineId) =>
  `${API_BASE}/api/ta/payroll/payout-batches/${batchId}/payment-receipt/${lineId}`;

export const getPaymentReceiptHtml = (batchId, lineId) =>
  axios.get(getPaymentReceiptUrl(batchId, lineId), { responseType: "text" });

export const getVendorReceiptUrl = (batchId, lineId) =>
  `${API_BASE}/api/ta/payroll/payout-batches/${batchId}/vendor-receipt/${lineId}`;

export const getVendorReceiptHtml = (batchId, lineId, { preview = false } = {}) =>
  axios.get(getVendorReceiptUrl(batchId, lineId), {
    params: preview ? { preview: 1 } : {},
    responseType: "text",
  });

export const getBatchVendorReceiptsHtml = (batchId, { preview = false } = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/payout-batches/${batchId}/vendor-receipts`, {
    params: preview ? { preview: 1 } : {},
    responseType: "text",
  });

export const listPayrollVendors = ({ includeInactive = true, paymentOnly = false } = {}) =>
  axios.get(`${API_BASE}/api/ta/payroll/vendors`, {
    params: {
      include_inactive: includeInactive ? 1 : 0,
      ...(paymentOnly ? { payment_only: 1 } : {}),
    },
  });

export const convertTryOut = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/users/${userId}/convert-tryout`, body);

export const createPayrollVendor = (body) =>
  axios.post(`${API_BASE}/api/ta/payroll/vendors`, body);

export const updatePayrollVendor = (vendorId, body) =>
  axios.put(`${API_BASE}/api/ta/payroll/vendors/${vendorId}`, body);

export const setWorkerDefaultVendor = (userId, vendorId) =>
  axios.put(`${API_BASE}/api/ta/payroll/workers/${userId}/default-vendor`, {
    vendor_id: vendorId,
  });

export const getAccountantYtd = (params) =>
  axios.get(`${API_BASE}/api/ta/payroll/accountant/ytd`, { params });

export const computeContractorPayment = (body) =>
  axios.post(`${API_BASE}/api/ta/contractors/compute-payment`, body);

export const getTaUser = (id) => axios.get(`${API_BASE}/api/ta/users/${id}`);

export const getTaUserMobilePinAccess = (id) =>
  axios.get(`${API_BASE}/api/ta/users/${id}/mobile-pin-access`);

export const putTaUserMobilePinAccess = (id, body) =>
  axios.put(`${API_BASE}/api/ta/users/${id}/mobile-pin-access`, body);

export const createTaUser = (body) =>
  axios.post(`${API_BASE}/api/ta/users`, body);

export const releaseFutureSchedule = (id, body) =>
  axios.post(`${API_BASE}/api/ta/users/${id}/release-future-schedule`, body);

export const updateTaUser = (id, body) =>
  axios.put(`${API_BASE}/api/ta/users/${id}`, body);

/** Removes payroll/TA profile only; Washpro login row stays (unified payroll). Legacy: deletes ta_users row. */
export const deleteTaUser = (id) => axios.delete(`${API_BASE}/api/ta/users/${id}`);

export const putUserGeofences = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/geofences`, body);

export const putUserEmploymentCategories = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/employment-categories`, body);

export const getUserEntityTags = (userId) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/entity-tags`);

export const putUserEntityTags = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/entity-tags`, body);

export const getTaHrEmployerSettings = () =>
  axios.get(`${API_BASE}/api/ta/org/hr-employer-settings`);

export const putTaHrEmployerSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/org/hr-employer-settings`, body);

/** W-4 Step 3 credit rates per tax year (GET any user with HR access; PUT requires ta.settings). */
export const getTaTaxFormYearSettings = (taxYear) =>
  axios.get(`${API_BASE}/api/ta/org/tax-form-year-settings`, {
    params: { tax_year: taxYear },
  });

export const putTaTaxFormYearSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/org/tax-form-year-settings`, body, {
    headers: { "Content-Type": "application/json" },
  });

export const getTaUserHrProfile = (userId) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/hr-profile`);

export const putTaUserHrProfile = (userId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/hr-profile`, body, {
    headers: { "Content-Type": "application/json" },
  });

export const getHrTimelineMeta = () =>
  axios.get(`${API_BASE}/api/ta/hr-timeline/meta`);

export const getUserHrTimeline = (userId) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/hr-timeline`);

export const createUserHrTimelineEntry = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/users/${userId}/hr-timeline`, body);

export const updateUserHrTimelineEntry = (userId, entryId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/hr-timeline/${entryId}`, body);

export const deleteUserHrTimelineEntry = (userId, entryId) =>
  axios.delete(`${API_BASE}/api/ta/users/${userId}/hr-timeline/${entryId}`);

export const previewUserHrTimelineEmail = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/users/${userId}/hr-timeline/preview-email`, body);

export const getTaUserHrFormsInventory = (userId) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/hr-forms/inventory`);

const HR_FORM_DOWNLOAD_TIMEOUT_MS = 120000;

function hrFormBase64ToBlob(b64, contentType) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new Blob([bytes], { type: contentType || "application/pdf" });
}

/**
 * Download HR form bytes via axios (same stack as profile/inventory loads).
 * Server returns JSON+base64 when Accept is application/json.
 */
export async function getTaUserHrForm(userId, formId, locale = "en") {
  try {
    const res = await axios.get(
      `${API_BASE}/api/ta/users/${userId}/hr-forms/${encodeURIComponent(formId)}`,
      {
        params: { locale },
        timeout: HR_FORM_DOWNLOAD_TIMEOUT_MS,
        validateStatus: () => true,
        headers: {
          Accept: "application/json",
        },
      },
    );
    const body = res.data;
    if (res.status >= 200 && res.status < 300 && body && typeof body === "object" && body.data_base64) {
      return {
        status: res.status,
        data: hrFormBase64ToBlob(body.data_base64, body.content_type),
        headers: {
          "content-type": body.content_type || "application/pdf",
          "x-suggested-filename": body.filename || "",
        },
      };
    }
    const ct = String(res.headers?.["content-type"] || "").toLowerCase();
    if (res.status >= 200 && res.status < 300 && (ct.includes("pdf") || ct.includes("octet-stream"))) {
      const blobRes = await axios.get(
        `${API_BASE}/api/ta/users/${userId}/hr-forms/${encodeURIComponent(formId)}`,
        {
          params: { locale },
          timeout: HR_FORM_DOWNLOAD_TIMEOUT_MS,
          responseType: "blob",
          validateStatus: () => true,
          headers: { Accept: "application/pdf" },
        },
      );
      return {
        status: blobRes.status,
        data: blobRes.data,
        headers: blobRes.headers || {},
      };
    }
    const errMsg =
      body && typeof body === "object" && typeof body.error === "string"
        ? body.error
        : `Download failed (HTTP ${res.status})`;
    return {
      status: res.status,
      data: new Blob([JSON.stringify({ error: errMsg })], { type: "application/json" }),
      headers: res.headers || {},
    };
  } catch (e) {
    const apiErr = e?.response?.data?.error;
    if (typeof apiErr === "string" && apiErr.trim()) {
      throw new Error(apiErr.trim());
    }
    if (e?.code === "ECONNABORTED" || /timeout/i.test(String(e?.message || ""))) {
      throw new Error("Download timed out. Try again.");
    }
    if (!e?.response) {
      throw new Error(
        e?.message ||
          `Cannot reach the API (${getWashproApiBase() || "unknown host"}). Hard-refresh after deploy.`,
      );
    }
    throw e;
  }
}

/** @deprecated Use getTaUserHrForm */
export const postTaUserHrForm = (userId, formId, body = {}) =>
  getTaUserHrForm(userId, formId, body?.locale || "en");

export const getTaUserHrFormI9 = (userId, locale = "en") => getTaUserHrForm(userId, "i9", locale);

/** @deprecated Use getTaUserHrFormI9 */
export const postTaUserHrFormI9 = (userId, locale = "en") => getTaUserHrFormI9(userId, locale);

export const getTaUserDocuments = (userId) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/documents`);

export const postTaUserDocument = (userId, body) =>
  axios.post(`${API_BASE}/api/ta/users/${userId}/documents`, body);

export const uploadTaUserDocumentFile = (userId, file) => {
  const fd = new FormData();
  fd.append("file", file);
  return axios.post(`${API_BASE}/api/ta/users/${userId}/documents/upload`, fd, {
    headers: { "Content-Type": "multipart/form-data" },
  });
};

export const putTaUserDocument = (userId, recordId, body) =>
  axios.put(`${API_BASE}/api/ta/users/${userId}/documents/${recordId}`, body);

export const deleteTaUserDocument = (userId, recordId) =>
  axios.delete(`${API_BASE}/api/ta/users/${userId}/documents/${recordId}`);

/** Authenticated stream of an uploaded HR document (private blob proxy). */
export const getTaUserDocumentFile = (userId, recordId, opts = {}) =>
  axios.get(`${API_BASE}/api/ta/users/${userId}/documents/${recordId}/file`, {
    responseType: "blob",
    params: opts.download ? { download: 1 } : undefined,
  });

export const getDocumentCompliancePolicy = () =>
  axios.get(`${API_BASE}/api/ta/admin/document-compliance-policy`);

export const putDocumentCompliancePolicy = (body) =>
  axios.put(`${API_BASE}/api/ta/admin/document-compliance-policy`, body);

export const getExpiringDocuments = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/admin/document-compliance/expiring`, { params });

export const getGeofences = () => axios.get(`${API_BASE}/api/ta/geofences`);

export const createGeofence = (body) =>
  axios.post(`${API_BASE}/api/ta/geofences`, body);

export const updateGeofence = (id, body) =>
  axios.put(`${API_BASE}/api/ta/geofences/${id}`, body);

export const deleteGeofence = (id) =>
  axios.delete(`${API_BASE}/api/ta/geofences/${id}`);

export const getOrgHrLookups = (params = {}) =>
  axios.get(`${API_BASE}/api/ta/org-hr-lookups`, { params });

export const createOrgHrLookup = (body) =>
  axios.post(`${API_BASE}/api/ta/org-hr-lookups`, body);

export const updateOrgHrLookup = (id, body) =>
  axios.put(`${API_BASE}/api/ta/org-hr-lookups/${id}`, body);

export const getHrFormsOrgSummary = () => axios.get(`${API_BASE}/api/ta/hr-forms/org-summary`);

/** Documents & Evidence center: all org document records + reminder_days_before */
export const getOrgDocumentRecords = () => axios.get(`${API_BASE}/api/ta/documents/org-records`);

/** Bulk download: ZIP of http(s) file_uri / evidence_uri for selected record ids (cap 120). */
export const exportOrgDocumentRecordsZip = (recordIds) =>
  axios.post(
    `${API_BASE}/api/ta/documents/org-records/export-zip`,
    { record_ids: recordIds },
    {
      responseType: "blob",
      headers: { "Cache-Control": "no-store", Pragma: "no-cache" },
    },
  );

export const getEmploymentCategories = () =>
  axios.get(`${API_BASE}/api/ta/employment-categories`);

export const createEmploymentCategory = (body) =>
  axios.post(`${API_BASE}/api/ta/employment-categories`, body);

export const updateEmploymentCategory = (id, body) =>
  axios.put(`${API_BASE}/api/ta/employment-categories/${id}`, body);

export const deleteEmploymentCategory = (id) =>
  axios.delete(`${API_BASE}/api/ta/employment-categories/${id}`);

export const getUserRates = (userId) =>
  axios.get(`${API_BASE}/api/ta/user-rates`, {
    params: userId ? { user_id: userId } : {},
  });

export const createUserRate = (body) =>
  axios.post(`${API_BASE}/api/ta/user-rates`, body);

export const updateUserRate = (id, body) =>
  axios.put(`${API_BASE}/api/ta/user-rates/${id}`, body);

export const deleteUserRate = (id) =>
  axios.delete(`${API_BASE}/api/ta/user-rates/${id}`);

export const getMonitorSessions = (params) =>
  axios.get(`${API_BASE}/api/ta/monitor/sessions`, { params });

export const getPayrollCycles = () =>
  axios.get(`${API_BASE}/api/ta/payroll-cycles`);

export const submitPayrollCycleForApproval = (cycleId) =>
  axios.post(`${API_BASE}/api/ta/payroll-cycles/${cycleId}/submit-for-approval`);

export const approvePayrollCycle = (cycleId) =>
  axios.post(`${API_BASE}/api/ta/payroll-cycles/${cycleId}/approve`);

export const patchSessionPayrollLine = (sessionId, body) =>
  axios.patch(`${API_BASE}/api/ta/sessions/${sessionId}/payroll-line`, body);

export const getPayrollPeriodSettings = () =>
  axios.get(`${API_BASE}/api/ta/admin/payroll-period`);

export const putPayrollPeriodSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/admin/payroll-period`, body);

export const getTaRoles = () => axios.get(`${API_BASE}/api/ta/roles`);

export const getTaSettings = () => axios.get(`${API_BASE}/api/ta/settings`);

export const putTaSettings = (body) =>
  axios.put(`${API_BASE}/api/ta/settings`, body);

export const getTaBagRates = () => axios.get(`${API_BASE}/api/ta/bag-rates`);

export const getPermissionMatrix = () =>
  axios.get(`${API_BASE}/api/ta/admin/permission-matrix`);

export const putRolePermissions = (roleId, permission_keys) =>
  axios.put(`${API_BASE}/api/ta/admin/roles/${roleId}/permissions`, {
    permission_keys,
  });

export const createTaAdminRole = (payload) =>
  axios.post(`${API_BASE}/api/ta/admin/roles`, payload);

export const deleteTaAdminRole = (roleId) =>
  axios.delete(`${API_BASE}/api/ta/admin/roles/${roleId}`);

export const getAuditLog = () => axios.get(`${API_BASE}/api/ta/audit-log`);

export const forceClockOut = (sessionId, remarks) =>
  axios.post(`${API_BASE}/api/ta/sessions/${sessionId}/force-clock-out`, {
    remarks,
  });

export const getTaExceptions = () =>
  axios.get(`${API_BASE}/api/ta/exceptions`);

// Daily Revenue & Cost
export const getDrcCostSettings = () =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/cost-settings`);

export const updateDrcCostSettings = (body) =>
  axios.put(`${API_BASE}/finance/daily-revenue-cost/cost-settings`, body);

export const getDrcCommercialAccounts = (params) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/commercial-accounts`, { params });

export const createDrcCommercialAccount = (body) =>
  axios.post(`${API_BASE}/finance/daily-revenue-cost/commercial-accounts`, body);

export const updateDrcCommercialAccount = (id, body) =>
  axios.put(`${API_BASE}/finance/daily-revenue-cost/commercial-accounts/${id}`, body);

export const getDrcRinseWfTiers = () =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/rinse-wf-tiers`);

export const updateDrcRinseWfTiers = (body) =>
  axios.put(`${API_BASE}/finance/daily-revenue-cost/rinse-wf-tiers`, body);

export const getDailyRevenueEntry = (entryDate) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/entries/${entryDate}`);

export const saveDailyRevenueEntry = (entryDate, body) =>
  axios.put(`${API_BASE}/finance/daily-revenue-cost/entries/${entryDate}`, body);

export const previewDailyRevenueEntry = (entryDate, body) =>
  axios.post(`${API_BASE}/finance/daily-revenue-cost/entries/${entryDate}/preview`, body);

export const getDrcDashboard = (params) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/dashboard`, { params });

export const postDrcEntryWorkflow = (entryDate, body) =>
  axios.post(`${API_BASE}/finance/daily-revenue-cost/entries/${entryDate}/workflow`, body);

/** Employee PIN Revenue & Cost floor (Phase 5E) — not the manager Daily Entry APIs. */
export const getDrcMobileToday = (params = {}) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/mobile/today`, { params });

export const putDrcMobileSectionDraft = (sectionKey, payload) =>
  axios.put(
    `${API_BASE}/finance/daily-revenue-cost/mobile/sections/${encodeURIComponent(sectionKey)}/draft`,
    payload,
  );

export const submitDrcMobileSection = (sectionKey, payload = {}) =>
  axios.post(
    `${API_BASE}/finance/daily-revenue-cost/mobile/sections/${encodeURIComponent(sectionKey)}/submit`,
    payload,
  );

export const submitDrcMobileAll = (payload = {}) =>
  axios.post(`${API_BASE}/finance/daily-revenue-cost/mobile/submit`, payload);

/** Manager Cost Maintenance — weekday section assignments. */
export const getDrcMobileWeekdayAssignments = () =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/mobile/weekday-assignments`);

export const putDrcMobileWeekdayAssignments = (assignments) =>
  axios.put(`${API_BASE}/finance/daily-revenue-cost/mobile/weekday-assignments`, {
    assignments,
  });

export const getDrcMobileSubmissions = (params = {}) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/mobile/submissions`, { params });

export const getDrcMobileSubmission = (submissionId) =>
  axios.get(`${API_BASE}/finance/daily-revenue-cost/mobile/submissions/${submissionId}`);

export const reviewDrcMobileSubmission = (submissionId, body) =>
  axios.post(
    `${API_BASE}/finance/daily-revenue-cost/mobile/submissions/${submissionId}/review`,
    body,
  );

export const getManagementToday = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/today`, {
    params: { date_et: dateEt, ...rest },
    signal,
  });
};

export const getManagementRinseWf = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/rinse-wf`, {
    params: { date_et: dateEt, ...rest },
    signal,
  });
};

/** Read-only org WF ops maintenance flag (CLI remains the write path). */
export const getManagementWfOpsMaintenance = (params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/wf-ops-maintenance`, {
    params: rest,
    signal,
    timeout: 15000,
  });
};

export const getManagementRinseWfSecondary = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/rinse-wf/secondary`, {
    params: { date_et: dateEt, ...rest },
    signal,
  });
};

export const getManagementRinseWfReviewCounts = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/rinse-wf/review-counts`, {
    params: { date_et: dateEt, ...rest },
    signal,
  });
};

export const getManagementRinseWfReviewList = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/rinse-wf/review`, {
    params: { date_et: dateEt, ...rest },
    signal,
  });
};

export const getManagementRinseWfReviewDetail = (dateEt, bagId, params = {}) => {
  const { signal, include_scans, ...rest } = params || {};
  return axios.get(
    `${API_BASE}/api/management/rinse-wf/review/${encodeURIComponent(bagId)}`,
    {
      params: {
        date_et: dateEt,
        include_scans: include_scans ? 1 : 0,
        ...rest,
      },
      signal,
    },
  );
};

export const getManagementRinseWfReviewAction = (dateEt, bagId, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(
    `${API_BASE}/api/management/rinse-wf/review/${encodeURIComponent(bagId)}/action`,
    {
      params: { date_et: dateEt, ...rest },
      signal,
    },
  );
};

/** Targeted Pending/Review bag detail — one bag, no full-day rebuild. */
export const getManagementRinseWfBagDetail = (dateEt, params = {}) => {
  const { signal, bag_id, order_instance_id, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/rinse-wf/bag-detail`, {
    params: {
      date_et: dateEt,
      bag_id: bag_id || undefined,
      order_instance_id: order_instance_id || undefined,
      ...rest,
    },
    signal,
    timeout: 30000,
  });
};

/** Current Workload Pending → Manual Review (soft override). */
export const postManagementWfCwMoveToReview = (dateEt, bagId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/rinse-wf/current-workload/${encodeURIComponent(bagId)}/move-to-review`,
    body,
    { params: { date_et: dateEt }, timeout: 60000 },
  );

/** Soft-exclude open CW bag from operational workload. */
export const postManagementWfCwExclude = (dateEt, bagId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/rinse-wf/current-workload/${encodeURIComponent(bagId)}/exclude`,
    body,
    { params: { date_et: dateEt }, timeout: 60000 },
  );

/** Clear Manual Review soft disposition (Return to Pending). */
export const postManagementWfCwResolveManual = (dateEt, bagId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/rinse-wf/current-workload/${encodeURIComponent(bagId)}/resolve-manual`,
    body,
    { params: { date_et: dateEt }, timeout: 60000 },
  );

/** Restore soft-excluded CW bag. */
export const postManagementWfCwRestore = (dateEt, bagId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/rinse-wf/current-workload/${encodeURIComponent(bagId)}/restore`,
    body,
    { params: { date_et: dateEt }, timeout: 60000 },
  );

export const getManagementRinseWfReviewScans = (dateEt, bagId, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(
    `${API_BASE}/api/management/rinse-wf/review/${encodeURIComponent(bagId)}/scans`,
    {
      params: { date_et: dateEt, ...rest },
      signal,
    },
  );
};

export const postManagementRinseWfSplitDecision = (dateEt, bagId, body = {}) => {
  return axios.post(
    `${API_BASE}/api/management/rinse-wf/review/${encodeURIComponent(bagId)}/split-decision`,
    body,
    { params: { date_et: dateEt } },
  );
};

export const getManagementTodaySupplies = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/today/supplies`, {
    params: { date_et: dateEt, ...rest },
    signal,
    timeout: 120000,
  });
};

export const getManagementTodaySuppliesDetail = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/today/supplies/detail`, {
    params: { date_et: dateEt, ...rest },
    signal,
    timeout: 120000,
  });
};

/** Split Cost Simulator — CLOSED-day historical baseline (read-only). */
export const getManagementSplitCostSimulatorBaseline = (dateEt, params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/today/supplies/split-cost-simulator`, {
    params: { date_et: dateEt, ...rest },
    signal,
    timeout: 120000,
  });
};

/** Split Cost Simulator — baseline vs target (read-only; no writes). */
export const postManagementSplitCostSimulate = (dateEt, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/today/supplies/split-cost-simulate`,
    body,
    { params: { date_et: dateEt }, timeout: 120000 },
  );

/** Supplies Dashboard period aggregates. */
export const getManagementSuppliesDashboard = (params = {}) => {
  const { signal, ...rest } = params || {};
  return axios.get(`${API_BASE}/api/management/supplies/dashboard`, {
    params: { ...rest },
    signal,
    timeout: 120000,
  });
};

export const getManagementRinseHd = (dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/rinse-hd`, {
    params: { date_et: dateEt, ...params },
  });

export const getManagementRinseHdSummary = (params = {}) =>
  axios.get(`${API_BASE}/api/management/rinse-hd/summary`, { params });

export const getManagementRinseHdPerformance = (dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/rinse-hd/performance`, {
    params: { date_et: dateEt, ...params },
  });

export const getManagementRinseHdPerformanceEmployee = (userId, dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/rinse-hd/performance/employees/${encodeURIComponent(userId)}`, {
    params: { date_et: dateEt, ...params },
  });

export const getManagementRinseHdDetail = (bagId, params = {}) =>
  axios.get(`${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}`, {
    params,
  });

export const saveManagementRinseHdProduction = (bagId, body) =>
  axios.put(`${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/production`, body);

export const markManagementRinseHdComplete = (bagId, body) =>
  axios.post(
    `${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/mark-complete`,
    body,
  );

export const updateManagementRinseHdAttribution = (bagId, body) =>
  axios.put(
    `${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/attribution`,
    body,
  );

export const applyManagementRinseHdProcessing = (bagId, body) =>
  axios.post(
    `${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/processing`,
    body,
  );

export const excludeManagementRinseHdOrder = (bagId, body = {}) =>
  axios.post(`${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/exclude`, body);

export const restoreManagementRinseHdOrder = (bagId, body = {}) =>
  axios.post(`${API_BASE}/api/management/rinse-hd/${encodeURIComponent(bagId)}/restore`, body);

export const permanentDeleteManagementRinseHdOrders = (body = {}) =>
  axios.post(`${API_BASE}/api/management/rinse-hd/permanent-delete`, body);

export const runManagementRinseHdFreshStart = (body = {}) =>
  axios.post(`${API_BASE}/api/management/rinse-hd/fresh-start`, body);

/** Management → Performance → WF Folder Performance */
export const getManagementWfFolderPerformance = (dateEt, params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/management/performance/wf-folder`, {
    params: {
      date_et: dateEt,
      // Initial Today load skips same-weekday baseline (eager second day build).
      // Pass include_baseline: 1 when UI needs comparison deltas.
      include_baseline: 0,
      ...params,
    },
    timeout: 120000,
    signal: config.signal,
  });

export const getManagementWfFolderSessionOrders = (sessionId, dateEt, params = {}) =>
  axios.get(
    `${API_BASE}/api/management/performance/wf-folder/sessions/${encodeURIComponent(sessionId)}/orders`,
    { params: { date_et: dateEt, ...params }, timeout: 45000 },
  );

export const getManagementWfFolderUnmapped = (dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/performance/wf-folder/unmapped`, {
    params: { date_et: dateEt, ...params },
    timeout: 45000,
  });

export const getManagementWfFolderDestinations = (dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/performance/wf-folder/destinations`, {
    params: { date_et: dateEt, ...params },
    timeout: 30000,
  });

export const postManagementWfFolderAttributionMove = (body) =>
  axios.post(`${API_BASE}/api/management/performance/wf-folder/attribution/move`, body, {
    timeout: 60000,
  });

export const postManagementWfFolderAttributionReset = (body) =>
  axios.post(`${API_BASE}/api/management/performance/wf-folder/attribution/reset`, body, {
    timeout: 60000,
  });

export const putManagementFolderAutoApprove = (body) =>
  axios.put(`${API_BASE}/api/management/performance/FOLDER/auto-approve`, body, {
    timeout: 30000,
  });

export const postManagementFolderAdjustment = (body) =>
  axios.post(`${API_BASE}/api/management/performance/wf-folder/adjustments`, body, {
    timeout: 60000,
  });

export const postManagementFolderAdjustmentPublication = (adjustmentKey, body) =>
  axios.post(
    `${API_BASE}/api/management/performance/wf-folder/adjustments/${encodeURIComponent(adjustmentKey)}/publication`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceApproveSession = (roleKey, sessionId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/sessions/${encodeURIComponent(sessionId)}/approve`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceApproveEmployeeDay = (roleKey, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/employees/approve-day`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceExcludeEmployeeDay = (roleKey, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/employees/exclude-day`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceIncludeEmployeeDay = (roleKey, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/employees/include-day`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceOverrideSession = (roleKey, sessionId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/sessions/${encodeURIComponent(sessionId)}/override`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceExcludeSession = (roleKey, sessionId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/sessions/${encodeURIComponent(sessionId)}/exclude`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceIncludeSession = (roleKey, sessionId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/sessions/${encodeURIComponent(sessionId)}/include`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceApproveDay = (roleKey, dateEt, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/days/${encodeURIComponent(dateEt)}/approve`,
    body,
    { timeout: 120000 }
  );

export const postManagementPerformanceUnapproveSession = (roleKey, sessionId, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/sessions/${encodeURIComponent(sessionId)}/unapprove`,
    body,
    { timeout: 60000 }
  );

export const postManagementPerformanceEditEmployeeDay = (roleKey, body = {}) =>
  axios.post(
    `${API_BASE}/api/management/performance/${encodeURIComponent(roleKey)}/employees/edit-day`,
    body,
    { timeout: 120000 }
  );

export const getManagementFolderBenchmark = () =>
  axios.get(`${API_BASE}/api/management/performance/FOLDER/benchmark`, { timeout: 30000 });

export const putManagementFolderBenchmark = (body) =>
  axios.put(`${API_BASE}/api/management/performance/FOLDER/benchmark`, body, { timeout: 30000 });

export const getRinseDashboardMeta = () =>
  axios.get(`${API_BASE}/api/rinse-dashboard/meta`, { timeout: 30000 });

export const getRinseDashboardOverview = (params = {}) =>
  axios.get(`${API_BASE}/api/rinse-dashboard/performance/overview`, {
    params,
    timeout: 60000,
  });

export const getRinseDashboardRoles = (params = {}) =>
  axios.get(`${API_BASE}/api/rinse-dashboard/performance/roles`, {
    params,
    timeout: 60000,
  });

export const getRinseDashboardRole = (roleKey, params = {}) =>
  axios.get(`${API_BASE}/api/rinse-dashboard/performance/roles/${encodeURIComponent(roleKey)}`, {
    params,
    timeout: 60000,
  });

export const getRinseDashboardDaily = (params = {}) =>
  axios.get(`${API_BASE}/api/rinse-dashboard/performance/daily`, {
    params,
    timeout: 60000,
  });

export const getRinseDashboardEmployees = (params = {}) =>
  axios.get(`${API_BASE}/api/rinse-dashboard/performance/employees`, { params, timeout: 60000 });

export const getRinseDashboardEmployee = (employeeId, params = {}) =>
  axios.get(
    `${API_BASE}/api/rinse-dashboard/performance/employees/${encodeURIComponent(employeeId)}`,
    { params, timeout: 60000 }
  );

export const getRinseDashboardEmployeeRole = (employeeId, roleKey, params = {}) =>
  axios.get(
    `${API_BASE}/api/rinse-dashboard/performance/employees/${encodeURIComponent(employeeId)}/roles/${encodeURIComponent(roleKey)}`,
    { params, timeout: 60000 }
  );

export const getManagementRevenue = (dateEt) =>
  axios.get(`${API_BASE}/api/management/revenue`, { params: { date_et: dateEt } });

export const getManagementRevenueBootstrap = (dateEt) =>
  axios.get(`${API_BASE}/api/management/revenue/bootstrap`, { params: { date_et: dateEt } });

export const getManagementRevenueDaily = (dateEt) =>
  axios.get(`${API_BASE}/api/management/revenue/daily`, { params: { date_et: dateEt } });

export const getManagementRevenueDhsBoard = (dateEt) =>
  axios.get(`${API_BASE}/api/management/revenue/dhs-board`, { params: { date_et: dateEt } });

export const postManagementRevenueDhsManualPickup = (body) =>
  axios.post(`${API_BASE}/api/management/revenue/dhs-manual-pickup`, body);

export const getManagementRevenueCashTab = (dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/cash-tab`, {
    params: { date_et: dateEt, ...params },
  });

export const getManagementRevenueStreamTab = (stream, dateEt, params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/stream-tab`, {
    params: { stream, date_et: dateEt, ...params },
  });

export const getTeamStatus = (dateEt) =>
  axios.get(`${API_BASE}/api/team-status`, { params: { date_et: dateEt }, timeout: 30000 });

export const getTeamStatusWeek = (dateEt) =>
  axios.get(`${API_BASE}/api/team-status/week`, { params: { date_et: dateEt }, timeout: 30000 });

export const getTeamStatusUpcoming = (dateEt) =>
  axios.get(`${API_BASE}/api/team-status/upcoming`, {
    params: dateEt ? { date_et: dateEt } : {},
    timeout: 30000,
  });

export const saveManagementRevenueNonRinse = (body) =>
  axios.put(`${API_BASE}/api/management/revenue/non-rinse`, body);

export const saveManagementRevenueWf = (body) =>
  axios.put(`${API_BASE}/api/management/revenue/wf`, body);

export const createManagementCashPayout = (body) =>
  axios.post(`${API_BASE}/api/management/revenue/cash-payouts`, body);

export const updateManagementCashPayout = (payoutId, body) =>
  axios.put(`${API_BASE}/api/management/revenue/cash-payouts/${payoutId}`, body);

export const deleteManagementCashPayout = (payoutId) =>
  axios.delete(`${API_BASE}/api/management/revenue/cash-payouts/${payoutId}`);

export const getManagementCashActivity = (params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/cash-activity`, { params });

export const getManagementRevenueDashboard = (params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/dashboard`, { params });

export const getManagementRevenueAccounts = () =>
  axios.get(`${API_BASE}/api/management/revenue/accounts`);

export const saveManagementRevenueAccount = (body) =>
  axios.post(`${API_BASE}/api/management/revenue/accounts`, body);

export const saveManagementRevenueDhs = (body) =>
  axios.put(`${API_BASE}/api/management/revenue/dhs`, body);

export const getManagementRevenueMissingWork = (params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/missing-work`, { params });

export const createManagementRevenueDisposition = (body) =>
  axios.post(`${API_BASE}/api/management/revenue/dispositions`, body);

export const reverseManagementRevenueDisposition = (dispositionId) =>
  axios.post(`${API_BASE}/api/management/revenue/dispositions/${dispositionId}/reverse`);

export const getManagementRevenueSchedulePreview = (accountId, params = {}) =>
  axios.get(`${API_BASE}/api/management/revenue/accounts/${accountId}/schedule-preview`, { params });

export const saveManagementRevenueAccountSchedule = (accountId, body) =>
  axios.post(`${API_BASE}/api/management/revenue/accounts/${accountId}/schedule`, body);

/* —— Management Issues —— */
export const getManagementIssuesTaxonomy = () =>
  axios.get(`${API_BASE}/api/management/issues/taxonomy`, { timeout: 15000 });

export const searchManagementIssuesBags = (q) =>
  axios.get(`${API_BASE}/api/management/issues/bag-search`, {
    params: { q },
    timeout: 10000,
  });

export const getManagementIssuesOrderContext = (bagId, orderInstanceId) =>
  axios.get(`${API_BASE}/api/management/issues/order-context`, {
    params: { bag_id: bagId, order_instance_id: orderInstanceId },
    timeout: 15000,
  });

export const getManagementIssues = (params = {}) =>
  axios.get(`${API_BASE}/api/management/issues`, { params, timeout: 20000 });

export const reconcileTaskOccurrences = (body = {}) =>
  axios.post(`${API_BASE}/api/management/task-occurrences`, body);

export const getFacilityMachines = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/facility-machines`, { params, ...config });

export const getFacilityMachine = (code, config = {}) =>
  axios.get(`${API_BASE}/api/facility-machines/${encodeURIComponent(code)}`, config);

export const patchFacilityMachine = (code, body) =>
  axios.patch(`${API_BASE}/api/facility-machines/${encodeURIComponent(code)}`, body);

export const getIssuesRegister = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/management/issues/register`, { params, timeout: 20000, ...config });

export const createManagementIssue = (body) =>
  axios.post(`${API_BASE}/api/management/issues`, body, { timeout: 20000 });

export const getManagementIssue = (issueId, params = {}) =>
  axios.get(`${API_BASE}/api/management/issues/${issueId}`, {
    params,
    timeout: 15000,
  });

export const patchManagementIssue = (issueId, body) =>
  axios.patch(`${API_BASE}/api/management/issues/${issueId}`, body, {
    timeout: 20000,
  });

export const linkManagementIssueBag = (issueId, body) =>
  axios.post(`${API_BASE}/api/management/issues/${issueId}/link-bag`, body, {
    timeout: 20000,
  });

export const putManagementIssueAttributions = (issueId, body) =>
  axios.put(`${API_BASE}/api/management/issues/${issueId}/attributions`, body, {
    timeout: 20000,
  });

export const getManagementIssuesDashboardByIssue = (params = {}) =>
  axios.get(`${API_BASE}/api/management/issues/dashboard/by-issue`, {
    params,
    timeout: 20000,
  });

export const getManagementIssuesDashboardByEmployee = (params = {}) =>
  axios.get(`${API_BASE}/api/management/issues/dashboard/by-employee`, {
    params,
    timeout: 20000,
  });

export const getManagementIssuesEmployeeDrill = (params = {}) =>
  axios.get(`${API_BASE}/api/management/issues/dashboard/employee`, {
    params,
    timeout: 20000,
  });

export const getDailyOperationsMeta = () =>
  axios.get(`${API_BASE}/api/daily-operations/meta`);

export const getDailyOperationsDay = (opsDate, params) =>
  axios.get(`${API_BASE}/api/daily-operations/days/${opsDate}`, { params });

export const getDailyOperationsCompareFinance = (opsDate) =>
  axios.get(`${API_BASE}/api/daily-operations/days/${opsDate}/compare-finance`);

export const getDailyOperationsWfReviewQueue = (opsDate, params = {}) =>
  axios.get(`${API_BASE}/api/daily-operations/days/${opsDate}/wf-review`, { params });

export const getDailyOperationsWfReviewDetail = (opsDate, bagId) =>
  axios.get(`${API_BASE}/api/daily-operations/days/${opsDate}/wf-review/${encodeURIComponent(bagId)}`);

export const previewDailyOperationsWfReview = (opsDate, bagId, body) =>
  axios.post(
    `${API_BASE}/api/daily-operations/days/${opsDate}/wf-review/${encodeURIComponent(bagId)}/preview`,
    body
  );

export const saveDailyOperationsWfReview = (opsDate, bagId, body) =>
  axios.put(
    `${API_BASE}/api/daily-operations/days/${opsDate}/wf-review/${encodeURIComponent(bagId)}`,
    body
  );

export const undoDailyOperationsWfReview = (opsDate, bagId, body) =>
  axios.post(
    `${API_BASE}/api/daily-operations/days/${opsDate}/wf-review/${encodeURIComponent(bagId)}/undo`,
    body
  );

export const getDailyOperationsHdProduction = (opsDate, params = {}) =>
  axios.get(`${API_BASE}/api/daily-operations/days/${opsDate}/hd-production`, { params });

export const getDailyOperationsHdProductionDetail = (opsDate, bagId) =>
  axios.get(
    `${API_BASE}/api/daily-operations/days/${opsDate}/hd-production/${encodeURIComponent(bagId)}`
  );

export const saveDailyOperationsHdProduction = (opsDate, bagId, body) =>
  axios.put(
    `${API_BASE}/api/daily-operations/days/${opsDate}/hd-production/${encodeURIComponent(bagId)}`,
    body
  );

export const undoDailyOperationsHdProduction = (opsDate, bagId, body) =>
  axios.post(
    `${API_BASE}/api/daily-operations/days/${opsDate}/hd-production/${encodeURIComponent(bagId)}/undo`,
    body
  );

export const exportDailyOperationsHdProductionUrl = (opsDate) =>
  `${API_BASE}/api/daily-operations/days/${opsDate}/hd-production/export`;

export const getSupervisorDay = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/day`, { params, timeout: 60000, ...config });

export const getSupervisorOverview = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/overview`, { params, timeout: 60000, ...config });

export const getSupervisorEmployee = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/employee`, { params, timeout: 60000, ...config });

export const getSupervisorEmployeeActivity = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/employee-activity`, { params, timeout: 60000, ...config });

export const getSupervisorFoldingReference = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/folding-reference`, { params, timeout: 60000, ...config });

export const getSupervisorAttributionDestinations = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/attribution/destinations`, { params, timeout: 30000, ...config });

export const postSupervisorAttributionMove = (body) =>
  axios.post(`${API_BASE}/api/supervisor/attribution/move`, body, { timeout: 60000 });

export const getSupervisorRinseReportingPreview = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/rinse-reporting/preview`, { params, timeout: 60000 });

export const saveSupervisorRinseReportingAdjustment = (body) =>
  axios.post(`${API_BASE}/api/supervisor/rinse-reporting/adjustments`, body);

export const approveSupervisorRinseReporting = (body) =>
  axios.post(`${API_BASE}/api/supervisor/rinse-reporting/approve`, body);

export const getSupervisorEmployeeSessions = (params = {}, config = {}) =>
  axios.get(`${API_BASE}/api/supervisor/employee-sessions`, { params, timeout: 60000, ...config });

export const saveSupervisorSessionDecision = (sessionId, body) =>
  axios.post(`${API_BASE}/api/supervisor/sessions/${encodeURIComponent(sessionId)}/decision`, body);

export const createSupervisorAdjustment = (body) =>
  axios.post(`${API_BASE}/api/supervisor/adjustments`, body);

export const reverseSupervisorAdjustment = (id, body) =>
  axios.post(`${API_BASE}/api/supervisor/adjustments/${id}/reverse`, body);

export const saveSupervisorTarget = (body) =>
  axios.post(`${API_BASE}/api/supervisor/targets`, body);

export const getSupervisorQualityWeek = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/quality/week`, { params });

export const getSupervisorInvestigation = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/investigation`, { params, timeout: 60000 });

export const getSupervisorEmployeeQuality = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/employee-quality`, { params, timeout: 60000 });

export const getSupervisorQualityTypes = () =>
  axios.get(`${API_BASE}/api/supervisor/quality/types`);

export const saveSupervisorQualityType = (body) =>
  axios.post(`${API_BASE}/api/supervisor/quality/types`, body);

export const getSupervisorQualityWeights = () =>
  axios.get(`${API_BASE}/api/supervisor/quality/weights`);

export const saveSupervisorQualityWeights = (body) =>
  axios.post(`${API_BASE}/api/supervisor/quality/weights`, body);

export const saveSupervisorQualityAssignment = (body) =>
  axios.post(`${API_BASE}/api/supervisor/quality/assignments`, body);

export const reverseSupervisorQualityAssignment = (id, body) =>
  axios.post(`${API_BASE}/api/supervisor/quality/assignments/${id}/reverse`, body);

export const getSupervisorTrainingTemplates = () =>
  axios.get(`${API_BASE}/api/supervisor/training/templates`);

export const saveSupervisorTrainingTemplate = (body) =>
  axios.post(`${API_BASE}/api/supervisor/training/templates`, body);

export const getSupervisorTrainingAssignments = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/training/assignments`, { params });

export const saveSupervisorTrainingAssignments = (body) =>
  axios.post(`${API_BASE}/api/supervisor/training/assignments`, body);

export const updateSupervisorTrainingProgress = (id, body) =>
  axios.post(`${API_BASE}/api/supervisor/training/assignments/${id}/progress`, body);

export const getSupervisorScoringPolicy = () =>
  axios.get(`${API_BASE}/api/supervisor/scoring/policy`);

export const getSupervisorRoles = () =>
  axios.get(`${API_BASE}/api/supervisor/roles`);

export const getSupervisorRinseSummary = (params = {}) =>
  axios.get(`${API_BASE}/api/supervisor/rinse-summary`, { params, timeout: 60000 });

export const getPinTraining = (hubToken) =>
  axios.post(`${API_BASE}/api/public/attendance/pin-training`, { hub_token: hubToken }, { timeout: 30000 });

export const savePinTrainingProgress = (body) =>
  axios.post(`${API_BASE}/api/public/attendance/pin-training/progress`, body, { timeout: 30000 });

export { API_BASE };

/* Session productivity (ca3eaa8b) */

