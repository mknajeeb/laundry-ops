import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Typography,
} from "@mui/material";
import { alpha } from "@mui/material/styles";
import {
  AccessTime,
  AssignmentTurnedIn,
  Backspace,
  DashboardOutlined,
  FreeBreakfast,
  Groups,
  Inventory2,
  LocalLaundryServiceOutlined,
  PaymentsOutlined,
  ReportProblemOutlined,
  Login,
  Logout,
  RequestQuote,
  SmartphoneOutlined,
  SwapHoriz,
  Timeline,
} from "@mui/icons-material";
import {
  attendancePinBreakResume,
  attendancePinBreakStart,
  attendancePinHub,
  authAttendancePinUnlock,
  getPublicOrgBranding,
  getPublicOrganizationsForAttendance,
  setAuthSession,
} from "../api";
import { dedicatedEmployeeSlug } from "../companyOrigins";
import { useI18n } from "../i18n/I18nContext";
import TenantLogo from "../components/TenantLogo";
import {
  OpsBreakModeScreen,
  OpsLauncherEmpty,
  OpsLauncherSections,
  OpsMobileShell,
  OpsTopBar,
  OPS_MOBILE,
  buildPinLauncherTiles,
  shapeWashproPinHomeTiles,
} from "../opsMobile";
import OpsLocaleToggle from "../opsMobile/OpsLocaleToggle";
import { VEEWASH_BRAND, VEEWASH_LOGO_URL } from "../theme/veewashBrand";
import { SUPERVISOR_PORTAL_PILOT } from "../supervisor/pilotAccess";
import { applyAppIconFromOrganizationLogo } from "../utils/appIcon";
import { applyAttendancePwaManifest } from "../utils/attendancePwaManifest";
import { saveMtlPinSession } from "../utils/maintenanceTaskListHelpers";
import { registerPinPushDevice, suspendPinPushDevice, testPinPushDevice } from "../api";
import {
  applyPinPushAssociation,
  clearOneSignalUser,
  compactPushStatus,
  personalDeviceBlocksForeignPin,
  readDeviceClass,
  readNotificationOwner,
  registrationFromServer,
  releaseSharedDeviceNotifications,
  registrationAttemptPlan,
  saveNotificationOwner,
} from "../onesignalUser";
import { PinNotificationSettings, PinNotificationStatus } from "../opsMobile/PinNotificationSettings.jsx";
import {
  dismissPinNotificationSetup,
  pinNotificationPassiveSource,
  pinNotificationSetupDismissed,
  pinNotificationSetupOffered,
} from "../opsMobile/pinNotificationSettings.js";
import { safePinIssuesPath } from "../opsMobile/pinIssuesDeepLink";
import { employeeIssueReportTile, employeeMayReportIssues, resumeNeedsRole } from "../opsMobile/employeeReleaseGates";
import { recordingReturnFromBreak } from "../opsMobile/recordingEquipment";
import {
  clearPinHubAppSession,
  clearPinHubSession,
  loadPinHubSession,
  markPinHubAppSession,
  pinHubSessionFromApi,
  savePinHubSession,
} from "../utils/pinHubSession";
import { resolveOrgLogoUrl } from "../utils/resolveOrgLogoUrl";
import { washproCompanyLogoSrc } from "../opsMobile/companyLogos";

const PIN_LEN = 4;
const STORAGE_KEY = "washpro_attendance_org_slug";
const VEEWASH_ATTENDANCE_LOGO = VEEWASH_LOGO_URL;

const VW = {
  navy: OPS_MOBILE.navy,
  blue: OPS_MOBILE.blue,
  cobalt: OPS_MOBILE.cobalt,
  mist: OPS_MOBILE.mist,
};

const TILE_ICONS = {
  clock: AccessTime,
  clock_in: Login,
  clock_out: Logout,
  role: SwapHoriz,
  break: FreeBreakfast,
  tasks: AssignmentTurnedIn,
  stock: Inventory2,
  revenue: RequestQuote,
  team: Groups,
  issue: ReportProblemOutlined,
  dashboard: DashboardOutlined,
  scan: Timeline,
  payroll: PaymentsOutlined,
  machines: LocalLaundryServiceOutlined,
  recording_equipment: SmartphoneOutlined,
};

function sanitizeSlug(raw) {
  if (!raw) return "";
  try {
    return decodeURIComponent(String(raw))
      .toLowerCase()
      .replace(/[^a-z0-9-]/g, "")
      .slice(0, 64);
  } catch {
    return "";
  }
}

function attendanceLogoSrc(orgSlug, brandingLogoUrl) {
  const slug = sanitizeSlug(orgSlug);
  if (slug === "veewash") return VEEWASH_ATTENDANCE_LOGO;
  if (slug === "washpro") return washproCompanyLogoSrc(brandingLogoUrl, resolveOrgLogoUrl);
  const trimmed =
    brandingLogoUrl != null && String(brandingLogoUrl).trim()
      ? String(brandingLogoUrl).trim()
      : "";
  return trimmed ? resolveOrgLogoUrl(trimmed) : null;
}

function digitKeySx() {
  return {
    minHeight: { xs: 52, sm: 48 },
    fontSize: "1.25rem",
    fontWeight: 700,
    borderRadius: 2,
    color: VW.navy,
    border: `1px solid ${alpha(VW.blue, 0.22)}`,
    bgcolor: alpha("#fff", 0.92),
    "&:hover": { bgcolor: alpha(VW.cobalt, 0.12) },
    "&.Mui-disabled": { opacity: 0.45 },
  };
}

function iconForTile(tile) {
  if (tile.id === "clock") {
    if (tile.label === "Clock Out") return TILE_ICONS.clock_out;
    if (tile.label === "Clock In") return TILE_ICONS.clock_in;
    return TILE_ICONS.clock;
  }
  return TILE_ICONS[tile.iconKey] || TILE_ICONS.tasks;
}

/**
 * Phone PIN hub — launcher for Role, Revenue & Cash, Hang Dry, Tasks, Stock, Clock.
 * Route: /pin/:orgSlug
 */
export default function EmployeePinHubPage({ onLoggedIn }) {
  const { t, locale } = useI18n();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { orgSlug: orgSlugParam } = useParams();
  const routeSlug = useMemo(() => sanitizeSlug(orgSlugParam), [orgSlugParam]);
  const hostSlug = useMemo(
    () => dedicatedEmployeeSlug(window.location.origin, window.location.pathname),
    [],
  );

  const [selectedSlug, setSelectedSlug] = useState("");
  const [orgs, setOrgs] = useState([]);
  const [orgsLoading, setOrgsLoading] = useState(!routeSlug && !hostSlug);
  const slug = routeSlug || hostSlug || selectedSlug;

  const [pin, setPin] = useState("");
  const [phase, setPhase] = useState("pin"); // pin | menu | break
  const [hub, setHub] = useState(null);
  const [loading, setLoading] = useState(false);
  const [featureLoading, setFeatureLoading] = useState("");
  const [error, setError] = useState("");
  const [phonePush, setPhonePush] = useState(null);
  const [phonePushChecking, setPhonePushChecking] = useState(false);
  const phonePushRequest = useRef(null);
  const [phoneSettingsOpen, setPhoneSettingsOpen] = useState(false);
  const [phoneSetupDismissed, setPhoneSetupDismissed] = useState(pinNotificationSetupDismissed);
  const [branding, setBranding] = useState(null);
  const [breakConfirmOpen, setBreakConfirmOpen] = useState(false);
  /** When clocked in, Clock tile asks Take Break vs End Shift (avoids mid-day clock-out loops). */
  const [clockOutIntentOpen, setClockOutIntentOpen] = useState(false);
  const [menuRefreshing, setMenuRefreshing] = useState(false);

  const punchInFlightRef = useRef(false);
  const prevPinLenRef = useRef(0);
  const nextOpenedRef = useRef(false);

  const pinClean = useMemo(() => String(pin || "").replace(/\D/g, "").slice(0, PIN_LEN), [pin]);
  const logoSrc = attendanceLogoSrc(slug, branding?.logo_url);

  const launcherTiles = useMemo(() => {
    const built = buildPinLauncherTiles({
      features: hub?.features,
      featureOrder: hub?.feature_order,
      attendance: hub?.attendance,
      t,
    });
    const tiles = built.map((tile) => ({
      ...tile,
      icon: iconForTile(tile),
    }));
    const reportDecision = hub?.token ? employeeIssueReportTile(hub, t) : null;
    if (reportDecision) {
      const reportTile = {
        id: "lost_found_report",
        label: t("lostFound.report"),
        color: slug === "veewash" ? VEEWASH_BRAND.primary : "#0e7490",
        iconKey: "issue",
        icon: ReportProblemOutlined,
        group: hub?.features?.issues?.allowed ? "management" : "work",
        disabled: reportDecision.disabled === true,
        disabledHelper: reportDecision.disabledHelper || "",
      };
      const clockAt = tiles.findIndex((tile) => tile.id === "clock");
      tiles.splice(clockAt === -1 ? tiles.length : clockAt, 0, reportTile);
      if (SUPERVISOR_PORTAL_PILOT) {
        tiles.splice(clockAt === -1 ? tiles.length : clockAt, 0, {
          id: "my_training",
          label: "My Training",
          color: slug === "veewash" ? VEEWASH_BRAND.primary : "#1d4ed8",
          iconKey: "checklist",
          icon: iconForTile({ iconKey: "checklist" }),
        });
      }
    }
    return shapeWashproPinHomeTiles(tiles, {
      organizationSlug: slug,
      attendance: hub?.attendance,
      t,
    }).map((tile) => ({
      ...tile,
      icon: tile.icon || iconForTile(tile),
    }));
  }, [hub, slug, t]);

  useLayoutEffect(() => {
    return applyAttendancePwaManifest(routeSlug || selectedSlug, "hub");
  }, [routeSlug, selectedSlug]);

  useEffect(() => {
    if (routeSlug || hostSlug) return;
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      const s = sanitizeSlug(saved);
      if (s && s !== "role" && s !== "maintenance" && s !== "pin") {
        navigate(`/pin/${encodeURIComponent(s)}`, { replace: true });
      }
    } catch {
      /* ignore */
    }
  }, [routeSlug, hostSlug, navigate]);

  useEffect(() => {
    if (routeSlug) {
      try {
        localStorage.setItem(STORAGE_KEY, routeSlug);
      } catch {
        /* ignore */
      }
    }
  }, [routeSlug]);

  useEffect(() => {
    if (routeSlug || hostSlug) return undefined;
    let cancelled = false;
    (async () => {
      setOrgsLoading(true);
      try {
        const res = await getPublicOrganizationsForAttendance();
        if (cancelled) return;
        setOrgs(Array.isArray(res.data?.organizations) ? res.data.organizations : []);
      } catch {
        if (!cancelled) setOrgs([]);
      } finally {
        if (!cancelled) setOrgsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [routeSlug]);

  useEffect(() => {
    if (!slug) {
      setBranding(null);
      return undefined;
    }
    let cancelled = false;
    (async () => {
      try {
        const res = await getPublicOrgBranding(slug);
        if (cancelled) return;
        setBranding(res.data || null);
        applyAppIconFromOrganizationLogo(res.data?.logo_url);
      } catch {
        if (!cancelled) setBranding(null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [slug]);

  const refreshPhonePush = useCallback(async (body, source = "pin_login", deviceClass = "") => {
    const pushRequest = { locked: false };
    phonePushRequest.current = pushRequest;
    if (body?.notifications_enabled !== true) {
      setPhonePush(null);
      setPhonePushChecking(false);
      return false;
    }
    const automatic = source === "pin_login" || source === "reopen";
    if (automatic) {
      source = pinNotificationPassiveSource({
        enabled: body.notifications_enabled,
        deviceClass: readDeviceClass(),
      });
      if (!source) {
        setPhonePush(null);
        setPhonePushChecking(false);
        return false;
      }
    }
    const employeeName = body?.employee_name || body?.employee_first_name || "";
    setPhonePush({ status: "registering", linked: false, employeeName });
    setPhonePushChecking(true);
    const stillCurrent = () => phonePushRequest.current === pushRequest;
    const token = body?.token || body?.hub_token;
    try {
      const local = await applyPinPushAssociation(body, {
        requestPermission: !automatic && (source === "reconnect" || source === "refresh"),
        readOnly: source === "status",
        canHandoffShared: source === "shared_pin" ? async (subscriptionId) => {
          if (!token || !stillCurrent()) return false;
          const res = await registerPinPushDevice({
            hub_token: token,
            subscription_id: subscriptionId,
            source: "shared_status",
          });
          return res?.data?.shared_handoff_allowed === true;
        } : undefined,
        isCurrent: stillCurrent,
      });
      if (!stillCurrent()) return false;
      if (local?.status === "held") {
        setPhonePush({
          status: "held",
          linked: false,
          notificationsOn: false,
          employeeName,
          deviceClass: readDeviceClass(),
        });
        setPhonePushChecking(false);
        return false;
      }
      const sync = local && typeof local === "object" ? local.sync : null;
      const showFailure = (status, reason) => {
        if (!stillCurrent()) return;
        setPhonePush({
          status,
          reason: reason || null,
          linked: false,
          notificationsOn: false,
          provider: "missing",
          localOptedIn: local?.localOptedIn === true,
          employeeName,
        });
        setPhonePushChecking(false);
      };
      if (!token) {
        showFailure("failed", "pin_required");
        return false;
      }
      if (!sync || (source !== "status" && sync.opted_in !== true)) {
        const reason = local?.reason || (sync ? "opted_out" : "subscription_pending");
        const kind = reason === "opted_out" || local?.status === "opted_out"
          ? "opted_out"
          : local?.status === "permission" || reason === "permission_required"
            ? "permission"
            : "failed";
        const diagnostic = kind === "permission"
          ? "permission_required"
          : ["subscription_pending", "login_failed", "sdk_timeout", "sdk_unavailable"].includes(reason)
            ? reason
            : "";
        if (diagnostic && !automatic) {
          try {
            await registerPinPushDevice({ hub_token: token, source, diagnostic });
          } catch {
            /* The visible status is the failure. A diagnostic miss is not a success. */
          }
        }
        showFailure(kind, reason);
        return false;
      }
      const payload = { hub_token: token, source, ...sync, ...(deviceClass ? { device_class: deviceClass } : {}) };
      let res = null;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, attempt === 1 ? 800 : 2000));
        if (!stillCurrent()) return false;
        try {
          res = await registerPinPushDevice(payload);
        } catch {
          res = { status: 0, data: { error: "network" } };
        }
        if (registrationAttemptPlan(res?.status) === "stop") break;
      }
      if (!stillCurrent()) {
        // A user can lock while a shared registration is already on the wire.
        if (pushRequest.locked && res?.data?.linked === true
          && res.data.device_class === "shared_operational" && source !== "status") {
          suspendPinPushDevice({ hub_token: token, subscription_id: sync.subscription_id }).catch(() => {});
          if (!phonePushRequest.current) clearOneSignalUser();
        }
        return false;
      }
      if (!res || res.status === 0 || res.status >= 500) {
        showFailure("failed", res?.data?.error || "registration_failed");
        return false;
      }
      if (res.status >= 400) {
        const reason = res.data?.error;
        showFailure(reason === "permission_required" ? "permission" : "failed", reason);
        return false;
      }
      const registered = registrationFromServer(res.data, local);
      if (registered.linked && body?.employee_id) saveNotificationOwner(body.employee_id);
      setPhonePush(registered);
      setPhonePushChecking(false);
      return registered.linked && registered.serverDeviceClass === deviceClass;
    } catch {
      if (stillCurrent()) {
        setPhonePush({ status: "failed", linked: false, employeeName });
        setPhonePushChecking(false);
      }
      return false;
    }
  }, []);

  const applyHubBody = useCallback(
    (body, cleanPin, pushSource) => {
      const attendance = body.attendance || null;
      const onBreak = attendance?.on_break === true;
      const sess = pinHubSessionFromApi(body, { pin: cleanPin, slug });
      savePinHubSession(sess);
      setHub(sess);
      refreshPhonePush(body, pushSource);
      // Server-authoritative: open shift_breaks → Break Mode, not the normal launcher.
      setPhase(onBreak ? "break" : "menu");
      setPin("");
      prevPinLenRef.current = 0;
    },
    [slug, refreshPhonePush],
  );

  const openHubFromPin = useCallback(
    async (digits) => {
      if (!slug || punchInFlightRef.current) return;
      const clean = String(digits || "").replace(/\D/g, "");
      if (clean.length !== PIN_LEN) return;
      punchInFlightRef.current = true;
      setLoading(true);
      setError("");
      try {
        const res = await attendancePinHub(slug, clean);
        const body = res?.data && typeof res.data === "object" ? res.data : {};
        if (res?.status >= 200 && res?.status < 300 && body.ok) {
          applyHubBody(body, clean);
          return;
        }
        setError(body.error || t("attendance.invalidPin") || "Invalid PIN");
        setPin("");
        prevPinLenRef.current = 0;
      } catch (e) {
        setError(e?.response?.data?.error || e?.message || t("mobileOps.error.openHub"));
        setPin("");
        prevPinLenRef.current = 0;
      } finally {
        punchInFlightRef.current = false;
        setLoading(false);
      }
    },
    [slug, t, applyHubBody],
  );

  // Restore hub session when present (e.g. Back from Role without switching).
  // Successful Role / Resume switch clears the hub session and lands on the PIN pad.
  useEffect(() => {
    if (!slug) return undefined;
    const existing = loadPinHubSession();
    if (!existing || existing.organization_slug !== slug) return undefined;
    setPhase(existing?.attendance?.on_break === true ? "break" : "menu");
    if (!existing.pin) {
      setHub(existing);
      refreshPhonePush(existing, "reopen");
      return undefined;
    }
    setMenuRefreshing(true);
    let cancelled = false;
    (async () => {
      try {
        const res = await attendancePinHub(slug, existing.pin);
        const body = res?.data && typeof res.data === "object" ? res.data : {};
        if (!cancelled && res?.status >= 200 && res?.status < 300 && body.ok) {
          applyHubBody(body, existing.pin, "reopen");
          return;
        }
        if (!cancelled) {
          setHub(existing);
          refreshPhonePush(existing, "reopen");
        }
      } catch {
        if (!cancelled) {
          setHub(existing);
          refreshPhonePush(existing, "reopen");
        }
      } finally {
        if (!cancelled) setMenuRefreshing(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [slug, applyHubBody, refreshPhonePush]);

  useEffect(() => {
    if (phase !== "pin") return;
    if (pinClean.length !== PIN_LEN) {
      prevPinLenRef.current = pinClean.length;
      return;
    }
    if (prevPinLenRef.current === PIN_LEN) return;
    prevPinLenRef.current = PIN_LEN;
    openHubFromPin(pinClean);
  }, [pinClean, phase, openHubFromPin]);

  const pinDigit = (d) => {
    if (loading || phase !== "pin") return;
    setError("");
    setPin((p) => `${String(p || "").replace(/\D/g, "")}${d}`.slice(0, PIN_LEN));
  };
  const pinBackspace = () => {
    setError("");
    setPin((p) => String(p || "").replace(/\D/g, "").slice(0, -1));
    prevPinLenRef.current = 0;
  };
  const pinClear = () => {
    setError("");
    setPin("");
    prevPinLenRef.current = 0;
  };

  const headerName = String(hub?.employee_first_name || hub?.employee_name || "").trim();
  const phoneEmployeeName =
    String(phonePush?.employeeName || hub?.employee_name || headerName).trim() ||
    t("mobileOps.phoneThisPerson");
  const phoneSummary = phonePushChecking
    ? { tone: "quiet", key: "mobileOps.pushRegistering", name: headerName, action: "reconnect" }
    : compactPushStatus(
        {
          status: phonePush?.status,
          linked: phonePush?.linked === true,
          provider: phonePush?.provider,
          localOptedIn: phonePush?.localOptedIn === true,
        },
        headerName,
        phonePush?.employeeName || "",
      );

  const phoneDeviceClass = readDeviceClass() || phonePush?.serverDeviceClass || "";
  const phoneOwnershipHeld = personalDeviceBlocksForeignPin(
    phoneDeviceClass,
    readNotificationOwner(),
    hub?.employee_id,
  ) || phoneSummary.key === "mobileOps.pushHeld";
  const showPhoneNotifications = phase === "menu" && hub?.notifications_enabled === true;
  const phoneSetupOffered = pinNotificationSetupOffered({
    enabled: showPhoneNotifications && phonePush?.status !== "blocked",
    deviceClass: phoneDeviceClass,
    dismissed: phoneSetupDismissed,
    ownershipHeld: phoneOwnershipHeld,
  });

  const pushIdentity = () => ({
    employee_id: hub?.employee_id,
    organization_id: hub?.organization_id,
    organization_slug: hub?.organization_slug,
    token: hub?.token,
    employee_name: phoneEmployeeName,
    notifications_enabled: hub?.notifications_enabled,
  });

  const refreshNotifications = () => {
    if (!hub?.token || !phoneDeviceClass || phoneOwnershipHeld || phonePushChecking) return;
    const source = phonePush?.status === "credential_reset"
      ? "reconnect"
      : phonePush?.status === "blocked" || phoneSummary.key === "mobileOps.pushLinkedEmployee"
        ? "check"
        : "refresh";
    refreshPhonePush(pushIdentity(), source, source === "check" ? "" : phoneDeviceClass);
  };

  const savePhoneDeviceClass = (deviceClass) => {
    if (!hub?.token || phoneOwnershipHeld || phonePushChecking) return false;
    setPhoneSettingsOpen(true);
    return refreshPhonePush(pushIdentity(), "reconnect", deviceClass);
  };

  const closePhoneSettings = () => {
    if (!phoneDeviceClass) {
      dismissPinNotificationSetup();
      setPhoneSetupDismissed(true);
    }
    setPhoneSettingsOpen(false);
  };

  const sendPhoneTest = async () => {
    if (!hub?.token || phoneOwnershipHeld || phoneSummary.key !== "mobileOps.pushLinkedEmployee") return false;
    try {
      const res = await testPinPushDevice({ hub_token: hub.token });
      return res?.data?.ok === true;
    } catch {
      return false;
    }
  };

  const lockSession = () => {
    // A shared phone stops the signed-in employee's alerts. A personal phone keeps them.
    if (readDeviceClass() === "shared_operational" && hub?.token) {
      suspendPinPushDevice({ hub_token: hub.token }).catch(() => {});
      releaseSharedDeviceNotifications();
    }
    clearPinHubSession();
    clearPinHubAppSession();
    setHub(null);
    if (phonePushRequest.current) phonePushRequest.current.locked = true;
    phonePushRequest.current = null;
    setPhonePush(null);
    setPhonePushChecking(false);
    setPhoneSettingsOpen(false);
    setPhase("pin");
    setPin("");
    setError("");
    prevPinLenRef.current = 0;
  };

  const openFeature = async (tile) => {
    const featureId = tile?.id || tile;
    if (!hub || !slug || featureLoading) return;
    // Break Mode does not re-open working apps. A pending equipment return is allowed.
    if (
      hub?.attendance?.on_break === true &&
      featureId !== "resume_work" &&
      featureId !== "lost_found_report" &&
      !(featureId === "recording_equipment" && recordingReturnFromBreak(hub.features?.recording_equipment))
    ) {
      setError(t("mobileOps.break.modeOnlyResume"));
      return;
    }
    setError("");
    setFeatureLoading(featureId);
    try {
      if (featureId === "clock") {
        if (slug === "washpro" || tile?.disabled || hub?.attendance?.allow_clock_from_hub === false) {
          return;
        }
        // Mid-shift Clock Out is the common mistake vs Take a Break (see Team Status
        // clock-out/in pairs with ~10s gaps and Breaks: 0m). Steer first.
        if (hub?.attendance?.clocked_in === true && hub?.attendance?.on_break !== true) {
          setFeatureLoading("");
          setClockOutIntentOpen(true);
          return;
        }
        navigate(`/attendance/${encodeURIComponent(slug)}?from=hub`);
        return;
      }
      if (featureId === "switch_role") {
        if (tile?.blockedReason === "on_break" || hub?.attendance?.on_break === true || tile?.disabled) {
          setError(tile?.disabledHelper || t("mobileOps.roleOnBreak"));
          return;
        }
        if (tile?.requiresClockIn) {
          setError(tile?.disabledHelper || t("mobileOps.clockInFirst"));
          return;
        }
        // Full-screen shared flow on /attendance/role (not an in-hub dialog).
        navigate(`/attendance/role/${encodeURIComponent(slug)}?from=hub`);
        return;
      }
      if (featureId === "resume_work") {
        if (hub?.attendance?.on_break !== true) {
          setError(t("mobileOps.break.notOnBreak"));
          return;
        }
        // While on break the hub marks Role allowed:false with blocked_reason
        // on_break. That still means VeeWash must pick a role. Only a company
        // with role tracking off (Washpro) ends the break immediately.
        if (!resumeNeedsRole(slug, hub?.features?.switch_role)) {
          const res = await attendancePinBreakResume(slug, hub.pin, { hubToken: hub.token });
          const body = res?.data && typeof res.data === "object" ? res.data : {};
          if (res?.status >= 200 && res?.status < 300 && body.ok && body.needs_selection) {
            navigate(`/attendance/role/${encodeURIComponent(slug)}?from=hub&mode=resume`);
            return;
          }
          if (!(res?.status >= 200 && res?.status < 300 && body.ok && body.on_break === false)) {
            throw new Error(body.error || t("mobileOps.break.endFailed"));
          }
          const hubRes = await attendancePinHub(slug, hub.pin);
          const hubBody = hubRes?.data && typeof hubRes.data === "object" ? hubRes.data : {};
          if (hubRes?.status >= 200 && hubRes?.status < 300 && hubBody.ok) {
            applyHubBody(hubBody, hub.pin);
            return;
          }
          const next = {
            ...hub,
            attendance: {
              ...(hub.attendance || {}),
              clocked_in: true,
              on_break: false,
              break_started_at: null,
            },
          };
          savePinHubSession(next);
          setHub(next);
          setPhase("menu");
          return;
        }
        navigate(`/attendance/role/${encodeURIComponent(slug)}?from=hub&mode=resume`);
        return;
      }
      if (featureId === "take_break") {
        if (hub?.attendance?.clocked_in !== true) {
          setError(t("mobileOps.clockInFirst"));
          return;
        }
        if (hub?.attendance?.on_break === true) {
          setError(t("mobileOps.break.alreadyOnBreak"));
          return;
        }
        setBreakConfirmOpen(true);
        return;
      }
      if (featureId === "lost_found_report") {
        if (tile?.disabled || !employeeMayReportIssues(hub)) {
          setError(tile?.disabledHelper || t("mobileOps.issuesCompanyOff"));
          return;
        }
        navigate(`/attendance/lost-found/${encodeURIComponent(slug)}`);
        return;
      }
      if (featureId === "recording_equipment") {
        const feature = hub.features?.recording_equipment;
        if (tile?.disabled || !feature?.allowed || feature.disabled || feature.hidden) return;
        navigate(`/attendance/recording-equipment/${encodeURIComponent(slug)}`);
        return;
      }
      if (featureId === "my_training") {
        if (hub?.is_system === true) return;
        navigate(`/attendance/training/${encodeURIComponent(slug)}`);
        return;
      }
      if (featureId === "cleaning_tasks") {
        if (tile?.disabled || hub?.features?.cleaning_tasks?.disabled) {
          setError(tile?.disabledHelper || t("mobileOps.kioskClockFirst"));
          return;
        }
        navigate(`/attendance/cleaning-tasks/${encodeURIComponent(slug)}?from=hub`);
        return;
      }
      if (featureId === "cleaning_task_review") {
        if (tile?.disabled || hub?.features?.cleaning_task_review?.disabled) {
          return;
        }
        navigate(`/attendance/cleaning-tasks/review/${encodeURIComponent(slug)}?from=hub`);
        return;
      }
      if (featureId === "checklist") {
        if (tile?.disabled || hub?.features?.checklist?.disabled) {
          return;
        }
        if (hub.maintenance_token) {
          saveMtlPinSession({
            token: hub.maintenance_token,
            organization_slug: hub.organization_slug || slug,
            organization_id: hub.organization_id,
            employee_id: hub.employee_id,
            employee_name: hub.employee_name,
            employee_first_name: hub.employee_first_name,
          });
        }
        navigate(`/attendance/maintenance/${encodeURIComponent(slug)}?from=hub`);
        return;
      }
      if (featureId === "checkout" || featureId === "rush_checkout") {
        const standard = hub?.features?.checkout;
        const rush = hub?.features?.rush_checkout;
        const standardOk = !!standard?.allowed && !standard?.disabled;
        const rushOk = !!rush?.allowed && !rush?.disabled;
        if (tile?.disabled || (!standardOk && !rushOk)) return;
        const moduleName = standardOk ? "checkout" : "rush_checkout";
        const res = await authAttendancePinUnlock(slug, hub.pin, {
          hubToken: hub.token,
          pinHubModule: moduleName,
        });
        const payload = res?.data || {};
        if (!payload?.token || !payload?.user) {
          throw new Error(payload?.error || "Could not open checkout");
        }
        markPinHubAppSession(slug, moduleName);
        setAuthSession(payload);
        onLoggedIn?.(payload.user);
        navigate("/checkout", { replace: true });
        return;
      }
      if (featureId === "inventory") {
        if (tile?.disabled || hub?.features?.inventory?.disabled) {
          return;
        }
        const res = await authAttendancePinUnlock(slug, hub.pin, {
          hubToken: hub.token,
          pinHubModule: "inventory",
        });
        const payload = res?.data || {};
        if (!payload?.token || !payload?.user) {
          throw new Error(payload?.error || "Could not unlock inventory");
        }
        markPinHubAppSession(slug, featureId);
        setAuthSession(payload);
        onLoggedIn?.(payload.user);
        navigate("/inventory", { replace: true });
        return;
      }
      if (featureId === "revenue_cost") {
        if (tile?.disabled || hub?.features?.revenue_cost?.disabled) {
          return;
        }
        const res = await authAttendancePinUnlock(slug, hub.pin, {
          hubToken: hub.token,
          pinHubModule: "revenue_cost",
        });
        const payload = res?.data || {};
        if (!payload?.token || !payload?.user) {
          throw new Error(payload?.error || "Could not unlock Revenue / Cash");
        }
        markPinHubAppSession(slug, featureId);
        setAuthSession(payload);
        onLoggedIn?.(payload.user);
        navigate("/revenue-cash", { replace: true });
        return;
      }
      const managementRoutes = {
        issues: "/pin-issues",
        ops_dashboard: "/pin-dashboard",
        scan_chronology: "/pin-scan",
        payroll: "/pin-payroll",
        machines: "/pin-machines",
      };
      if (managementRoutes[featureId]) {
        const feature = hub?.features?.[featureId];
        if (tile?.disabled || feature?.disabled || !feature?.allowed) {
          return;
        }
        const res = await authAttendancePinUnlock(slug, hub.pin, {
          hubToken: hub.token,
          pinHubModule: featureId,
        });
        const payload = res?.data || {};
        if (!payload?.token || !payload?.user) {
          throw new Error(payload?.error || "Could not open this PIN module");
        }
        markPinHubAppSession(slug, featureId);
        setAuthSession(payload);
        onLoggedIn?.(payload.user);
        const destination =
          featureId === "issues" ? safePinIssuesPath(tile?.destination) : "";
        navigate(destination || managementRoutes[featureId], { replace: true });
        return;
      }
      if (featureId === "my_schedule" || featureId === "my_hours" || featureId === "my_paystubs") {
        const feature = hub?.features?.[featureId];
        if (tile?.disabled || feature?.disabled || feature?.allowed === false) {
          return;
        }
        const destination = {
          my_schedule: "/pin/me/schedule",
          my_hours: "/pin/me/hours",
          my_paystubs: "/pin/me/paystubs",
        }[featureId];
        navigate(destination);
        return;
      }
      if (featureId === "team_status") {
        if (tile?.disabled || hub?.features?.team_status?.disabled) {
          return;
        }
        const res = await authAttendancePinUnlock(slug, hub.pin, {
          hubToken: hub.token,
          pinHubModule: "team_status",
        });
        const payload = res?.data || {};
        if (!payload?.token || !payload?.user) {
          throw new Error(payload?.error || t("mobileOps.team.unlockFailed"));
        }
        markPinHubAppSession(slug, featureId);
        setAuthSession(payload);
        onLoggedIn?.(payload.user);
        navigate("/team-status", { replace: true });
        return;
      }
    } catch (e) {
      setError(
        e?.response?.data?.error ||
          e?.message ||
          (!e?.response ? t("attendance.networkError") : "Could not open feature"),
      );
    } finally {
      setFeatureLoading("");
    }
  };

  const returnToReport = safePinIssuesPath(searchParams.get("next"));
  useEffect(() => {
    if (
      nextOpenedRef.current ||
      !returnToReport ||
      phase === "pin" ||
      !hub?.features?.issues?.allowed ||
      hub?.attendance?.on_break === true
    ) {
      return;
    }
    nextOpenedRef.current = true;
    openFeature({ id: "issues", destination: returnToReport });
  }, [returnToReport, phase, hub]);

  const confirmStartBreak = async () => {
    if (!hub || !slug) return;
    setBreakConfirmOpen(false);
    setFeatureLoading("take_break");
    setError("");
    try {
      const res = await attendancePinBreakStart(slug, hub.pin, { hubToken: hub.token });
      const body = res?.data || {};
      if (!body.ok) {
        throw new Error(body.error || t("mobileOps.break.startFailed"));
      }
      const breakStartedAt =
        body?.break?.break_start_at ||
        body?.break_started_at ||
        hub?.attendance?.break_started_at ||
        null;
      // Stay unlocked in Break Mode (do not return to PIN). Soft-refresh hub for gates/tree.
      try {
        const hubRes = await attendancePinHub(slug, hub.pin);
        const hubBody = hubRes?.data && typeof hubRes.data === "object" ? hubRes.data : {};
        if (hubRes?.status >= 200 && hubRes?.status < 300 && hubBody.ok) {
          applyHubBody(hubBody, hub.pin);
          return;
        }
      } catch {
        /* fall through to local break state */
      }
      const nextAtt = {
        ...(hub.attendance || {}),
        clocked_in: true,
        on_break: true,
        break_started_at: breakStartedAt,
        current_display_label: null,
      };
      const next = {
        ...hub,
        attendance: nextAtt,
        feature_order: ["resume_work"],
        features: {
          ...(hub.features || {}),
          resume_work: {
            allowed: true,
            label: "Resume Work",
            path: "/attendance/role",
            resume_from_break: true,
          },
        },
      };
      savePinHubSession(next);
      setHub(next);
      setPhase("break");
    } catch (e) {
      setError(
        e?.response?.data?.error || e?.message || t("mobileOps.break.startFailed"),
      );
    } finally {
      setFeatureLoading("");
    }
  };

  const goToSlugRoute = (s) => {
    const clean = sanitizeSlug(s);
    if (!clean) return;
    navigate(`/pin/${encodeURIComponent(clean)}`, { replace: true });
  };

  const identity =
    phase === "menu" || phase === "break"
      ? (hub?.employee_first_name || hub?.employee_name || "").trim()
      : "";

  const localeTag = locale === "es" ? "es-US" : "en-US";

  return (
    <OpsMobileShell showLocaleToggle={phase === "pin"}>
      {error && phase === "break" ? (
        <Alert
          severity="error"
          sx={{ width: "100%", mb: 1.5 }}
          onClose={() => setError("")}
        >
          {error}
        </Alert>
      ) : null}
      {phase === "break" && hub ? (
        <OpsBreakModeScreen
          employeeName={
            (hub.employee_name || hub.employee_first_name || "").trim() || identity
          }
          breakStartedAt={hub?.attendance?.break_started_at || null}
          localeTag={localeTag}
          onResume={() => void openFeature({ id: "resume_work" })}
          onReport={
            employeeMayReportIssues(hub)
              ? () => void openFeature({ id: "lost_found_report" })
              : undefined
          }
          onReturnEquipment={
            recordingReturnFromBreak(hub.features?.recording_equipment)
              ? () => void openFeature({ id: "recording_equipment" })
              : undefined
          }
          returnEquipmentLabel={t("recordingEquipment.return")}
          onLock={lockSession}
          resumeLabel={
            slug === "washpro" ? t("mobileOps.tile.endBreak") : t("mobileOps.tile.resumeWork")
          }
          reportLabel={t("lostFound.report")}
          lockLabel={t("mobileOps.lock")}
          title={t("mobileOps.break.modeTitle")}
          startedLabel={t("mobileOps.break.started")}
          elapsedPrefix={t("mobileOps.break.elapsedPrefix")}
          lockHint={t("mobileOps.break.lockHint")}
          logoSrc={logoSrc}
        />
      ) : (
      <Paper
        elevation={0}
        sx={{
          width: "100%",
          borderRadius: `${OPS_MOBILE.radius.card}px`,
          p: { xs: phase === "menu" ? 1.25 : 2, sm: 2.5 },
          bgcolor: alpha("#fff", 0.96),
          boxShadow: `0 8px 28px -16px ${alpha(VW.navy, 0.35)}`,
        }}
      >
        <Stack spacing={2} alignItems="stretch">
          {phase === "menu" ? (
            <OpsTopBar
              identity={identity}
              logoSrc={logoSrc}
              onLock={lockSession}
              lockLabel={t("mobileOps.lock")}
              right={<OpsLocaleToggle />}
            />
          ) : (
            <Stack spacing={1.25} alignItems="center">
              {logoSrc ? (
                <Box
                  component="img"
                  src={logoSrc}
                  alt=""
                  sx={{ height: 48, width: "auto", maxWidth: "70%", objectFit: "contain" }}
                />
              ) : (
                <TenantLogo size={48} />
              )}
              <Typography
                sx={{
                  fontWeight: 800,
                  fontSize: OPS_MOBILE.type.title,
                  color: VW.navy,
                  textAlign: "center",
                }}
              >
                {(branding?.display_name ||
                  (slug === "washpro" ? "Washpro" : slug === "veewash" ? "VeeWash" : ""))
                  ? `${branding?.display_name || (slug === "washpro" ? "Washpro" : "VeeWash")} ${t("mobileOps.titleSuffix")}`
                  : t("mobileOps.titleSuffix")}
              </Typography>
            </Stack>
          )}

          {!routeSlug && !hostSlug && (
            <FormControl fullWidth size="small">
              <InputLabel id="pin-hub-org">Organization</InputLabel>
              <Select
                labelId="pin-hub-org"
                label="Organization"
                value={selectedSlug}
                disabled={orgsLoading}
                onChange={(e) => {
                  const next = sanitizeSlug(e.target.value);
                  setSelectedSlug(next);
                  goToSlugRoute(next);
                }}
              >
                {(orgs || []).map((o) => (
                  <MenuItem key={o.slug} value={o.slug}>
                    {o.display_name || o.slug}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          )}

          {error ? (
            <Alert
              severity={
                error === t("mobileOps.clockInFirst") || error === t("mobileOps.roleOnBreak")
                  ? "info"
                  : "error"
              }
              sx={{ width: "100%" }}
              onClose={() => setError("")}
            >
              {error}
            </Alert>
          ) : null}

          {showPhoneNotifications ? (
            <PinNotificationStatus
              summaryKey={phoneSummary.key}
              onSettings={() => setPhoneSettingsOpen(true)}
              t={t}
            />
          ) : null}
          {showPhoneNotifications && phoneSettingsOpen ? (
            <PinNotificationSettings
              checking={phonePushChecking}
              deviceClass={phoneDeviceClass}
              onClose={closePhoneSettings}
              onRefresh={refreshNotifications}
              onSaveClass={savePhoneDeviceClass}
              onTest={sendPhoneTest}
              phonePush={phonePush}
              setupOffered={phoneSetupOffered}
              summaryKey={phoneSummary.key}
              t={t}
            />
          ) : null}

          {phase === "menu" && hub?.attendance?.clocked_in && hub.attendance.current_display_label ? (
            <Box sx={{ width: "100%", textAlign: "center", px: 0.5 }}>
              <Typography sx={{ fontWeight: 800, fontSize: "1rem", color: VW.navy }}>
                {t("mobileOps.currentRole")}: {hub.attendance.current_display_label}
              </Typography>
            </Box>
          ) : null}

          {phase === "pin" && (
            <Stack spacing={2} alignItems="center">
              <Stack direction="row" spacing={1.25} justifyContent="center">
                {Array.from({ length: PIN_LEN }).map((_, i) => (
                  <Box
                    key={i}
                    sx={{
                      width: 14,
                      height: 14,
                      borderRadius: "50%",
                      bgcolor: i < pinClean.length ? VW.blue : alpha(VW.navy, 0.15),
                    }}
                  />
                ))}
              </Stack>

              <Box
                sx={{
                  display: "grid",
                  gridTemplateColumns: "repeat(3, 1fr)",
                  gap: 1,
                  width: "100%",
                  maxWidth: 280,
                }}
              >
                {["1", "2", "3", "4", "5", "6", "7", "8", "9", "C", "0", "⌫"].map((key) => {
                  if (key === "C") {
                    return (
                      <Button key={key} disabled={loading || !pinClean} onClick={pinClear} sx={digitKeySx()}>
                        C
                      </Button>
                    );
                  }
                  if (key === "⌫") {
                    return (
                      <IconButton
                        key={key}
                        disabled={loading || !pinClean}
                        onClick={pinBackspace}
                        sx={digitKeySx()}
                      >
                        <Backspace fontSize="small" />
                      </IconButton>
                    );
                  }
                  return (
                    <Button
                      key={key}
                      disabled={loading || !slug}
                      onClick={() => pinDigit(key)}
                      sx={digitKeySx()}
                    >
                      {key}
                    </Button>
                  );
                })}
              </Box>
              {loading ? <CircularProgress size={28} /> : null}
            </Stack>
          )}

          {phase === "menu" && slug === "washpro" && hub?.attendance?.clocked_in !== true ? (
            <Alert severity="info" sx={{ width: "100%" }}>
              {t("mobileOps.kioskClockFirst")}
            </Alert>
          ) : null}

          {phase === "menu" &&
            (menuRefreshing ? (
              <CircularProgress size={28} />
            ) : launcherTiles.length > 0 ? (
              <OpsLauncherSections
                tiles={launcherTiles}
                t={t}
                busyId={featureLoading}
                disabled={!!featureLoading}
                onSelect={openFeature}
              />
            ) : (
              <OpsLauncherEmpty onLock={lockSession} />
            ))}
        </Stack>
      </Paper>
      )}

      <Dialog open={breakConfirmOpen} onClose={() => setBreakConfirmOpen(false)} fullWidth maxWidth="xs">
        <DialogTitle sx={{ fontWeight: 900, color: OPS_MOBILE.navy }}>
          {t("mobileOps.tile.takeBreak")}
        </DialogTitle>
        <DialogContent>
          <Typography sx={{ fontWeight: 650, color: OPS_MOBILE.muted }}>
            {slug === "washpro"
              ? t("mobileOps.break.confirmBodyWashpro")
              : t("mobileOps.break.confirmBody")}
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 2.5, pb: 2 }}>
          <Button onClick={() => setBreakConfirmOpen(false)} sx={{ textTransform: "none", fontWeight: 800 }}>
            {t("mobileOps.cancel")}
          </Button>
          <Button
            variant="contained"
            onClick={() => void confirmStartBreak()}
            sx={{
              textTransform: "none",
              fontWeight: 900,
              bgcolor: OPS_MOBILE.success,
              "&:hover": { bgcolor: "#0d9488" },
            }}
          >
            {t("mobileOps.break.start")}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={clockOutIntentOpen}
        onClose={() => setClockOutIntentOpen(false)}
        fullWidth
        maxWidth="xs"
      >
        <DialogTitle sx={{ fontWeight: 900, color: OPS_MOBILE.navy }}>
          {t("mobileOps.clockOutIntent.title")}
        </DialogTitle>
        <DialogContent>
          <Typography sx={{ fontWeight: 650, color: OPS_MOBILE.muted }}>
            {t("mobileOps.clockOutIntent.body")}
          </Typography>
        </DialogContent>
        <DialogActions
          sx={{
            px: 2.5,
            pb: 2,
            flexDirection: "column",
            alignItems: "stretch",
            gap: 1,
          }}
        >
          <Button
            variant="contained"
            onClick={() => {
              setClockOutIntentOpen(false);
              setBreakConfirmOpen(true);
            }}
            sx={{
              textTransform: "none",
              fontWeight: 900,
              bgcolor: OPS_MOBILE.success,
              "&:hover": { bgcolor: "#0d9488" },
            }}
          >
            {t("mobileOps.tile.takeBreak")}
          </Button>
          <Button
            variant="outlined"
            onClick={() => {
              setClockOutIntentOpen(false);
              navigate(`/attendance/${encodeURIComponent(slug)}?from=hub`);
            }}
            sx={{ textTransform: "none", fontWeight: 850, borderColor: alpha(OPS_MOBILE.navy, 0.25) }}
          >
            {t("mobileOps.clockOutIntent.endShift")}
          </Button>
          <Button
            onClick={() => setClockOutIntentOpen(false)}
            sx={{ textTransform: "none", fontWeight: 800 }}
          >
            {t("mobileOps.cancel")}
          </Button>
        </DialogActions>
      </Dialog>
    </OpsMobileShell>
  );
}
