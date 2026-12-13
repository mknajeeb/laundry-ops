import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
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
import { Backspace } from "@mui/icons-material";
import {
  attendancePinBreakResume,
  attendancePinSwitchRole,
  createTaskTrackingSwitchIdempotencyKey,
  getPublicOrgBranding,
  getPublicOrganizationsForAttendance,
} from "../api";
import { dedicatedEmployeeSlug } from "../companyOrigins";
import {
  OpsMobileShell,
  OpsSwitchRoleFlow,
  OPS_MOBILE,
} from "../opsMobile";
import {
  createSwitchRoleController,
  ROLE_SUCCESS_DELAY_MS,
} from "../opsMobile/createSwitchRoleController";
import { openRoleFlowEmployeeError } from "../opsMobile/switchRoleFlowHelpers";
import { useI18n } from "../i18n/I18nContext";
import OpsLocaleToggle from "../opsMobile/OpsLocaleToggle";
import { applyAttendancePwaManifest } from "../utils/attendancePwaManifest";
import { applyAppIconFromOrganizationLogo } from "../utils/appIcon";
import {
  clearPinHubAppSession,
  clearPinHubSession,
  loadPinHubSession,
  pinHubMenuPath,
  takePinHubPinForSlug,
} from "../utils/pinHubSession";
import { resolveOrgLogoUrl } from "../utils/resolveOrgLogoUrl";
import { VEEWASH_LOGO_URL } from "../theme/veewashBrand";
import { WASHPRO_LOGO_SX, washproCompanyLogoSrc } from "../opsMobile/companyLogos";
import TenantLogo from "../components/TenantLogo";

const PIN_LEN = 4;
const STORAGE_KEY = "washpro_attendance_org_slug";
const SUCCESS_DELAY_MS = ROLE_SUCCESS_DELAY_MS;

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
  if (slug === "veewash") return VEEWASH_LOGO_URL;
  if (slug === "washpro") {
    return washproCompanyLogoSrc(brandingLogoUrl, resolveOrgLogoUrl);
  }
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
    color: OPS_MOBILE.navy,
    border: `1px solid ${alpha(OPS_MOBILE.blue, 0.22)}`,
    bgcolor: alpha("#fff", 0.92),
    "&:hover": { bgcolor: alpha(OPS_MOBILE.cobalt, 0.12) },
    "&.Mui-disabled": { opacity: 0.45 },
  };
}

/**
 * Mobile PIN role switch — full-screen cards via shared OpsSwitchRoleFlow.
 * Routes: /attendance/role, /attendance/role/:orgSlug
 */
export default function AttendanceRoleSwitchPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const fromHub = searchParams.get("from") === "hub";
  const resumeFromBreak = searchParams.get("mode") === "resume";
  const { orgSlug: orgSlugParam } = useParams();
  const routeSlug = useMemo(() => sanitizeSlug(orgSlugParam), [orgSlugParam]);
  const hostSlug = useMemo(
    () => dedicatedEmployeeSlug(window.location.origin, window.location.pathname),
    [],
  );

  const roleApi = resumeFromBreak ? attendancePinBreakResume : attendancePinSwitchRole;
  const customerRef = useRef(null);
  const [customerPrompt, setCustomerPrompt] = useState(null);
  const switchApi = useCallback((org, pinValue, body) => {
    const customerId = customerRef.current;
    return roleApi(org, pinValue, customerId ? { ...body, customer_id: customerId } : body);
  }, [roleApi]);

  const [selectedSlug, setSelectedSlug] = useState("");
  const [orgs, setOrgs] = useState([]);
  const [orgsLoading, setOrgsLoading] = useState(!routeSlug && !hostSlug);
  const slug = routeSlug || hostSlug || selectedSlug;

  const [pin, setPin] = useState("");
  const [pendingPin, setPendingPin] = useState("");
  // from=hub: skip PIN keypad flash — show opening until select/unavailable.
  const [phase, setPhase] = useState(fromHub ? "opening" : "pin"); // opening | pin | select | success | unavailable
  const [selectionTree, setSelectionTree] = useState([]);
  const [currentCategoryId, setCurrentCategoryId] = useState(null);
  const [currentRoleId, setCurrentRoleId] = useState(null);
  const [firstName, setFirstName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [flowError, setFlowError] = useState("");
  const [pending, setPending] = useState(false);
  const [pendingCategoryId, setPendingCategoryId] = useState(null);
  const [pendingRoleId, setPendingRoleId] = useState(null);
  const [successLabel, setSuccessLabel] = useState("");
  const [successBody, setSuccessBody] = useState(null);
  const [branding, setBranding] = useState(null);
  const [unavailableMessage, setUnavailableMessage] = useState("");
  const { t } = useI18n();

  const punchInFlightRef = useRef(false);
  const prevPinLenRef = useRef(0);
  const hubPinUsedRef = useRef(false);
  const controllerRef = useRef(null);

  const pinDigits = useMemo(() => String(pin || "").replace(/\D/g, "").slice(0, PIN_LEN), [pin]);
  const logoSrc = attendanceLogoSrc(slug, branding?.logo_url);

  const goPinLauncher = useCallback(
    ({ lock = false } = {}) => {
      if (lock) {
        clearPinHubSession();
        clearPinHubAppSession();
      }
      navigate(pinHubMenuPath(slug), { replace: true });
    },
    [navigate, slug],
  );

  const onBack = useCallback(() => {
    // Preserve unlocked PIN hub session.
    navigate(pinHubMenuPath(slug), { replace: true });
  }, [navigate, slug]);

  const onLock = useCallback(() => {
    goPinLauncher({ lock: true });
  }, [goPinLauncher]);

  useLayoutEffect(() => {
    return applyAttendancePwaManifest(routeSlug || selectedSlug, "role");
  }, [routeSlug, selectedSlug]);

  useEffect(() => {
    if (routeSlug || hostSlug) return;
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      const s = sanitizeSlug(saved);
      if (s && s !== "role") {
        navigate(`/attendance/role/${encodeURIComponent(s)}`, { replace: true });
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

  const applySelectionBody = useCallback((body, cleanPin) => {
    const tree = Array.isArray(body.selection_tree) ? body.selection_tree : [];
    setPendingPin(cleanPin);
    setSelectionTree(tree);
    setFirstName(body.employee_first_name || "");
    setCurrentCategoryId(
      body.current_category_id != null ? Number(body.current_category_id) : null,
    );
    setCurrentRoleId(body.current_role_id != null ? Number(body.current_role_id) : null);
    setFlowError("");
    setPending(false);
    setPendingCategoryId(null);
    setPendingRoleId(null);
    setSuccessLabel("");
    setPhase("select");
    setPin("");
    prevPinLenRef.current = 0;
  }, []);

  const openPickerFromPin = useCallback(
    async (digits, opts = {}) => {
      if (!slug || punchInFlightRef.current) return;
      const clean = String(digits || "").replace(/\D/g, "");
      const hubToken = opts.hubToken ? String(opts.hubToken) : "";
      if (!hubToken && clean.length !== PIN_LEN) return;
      punchInFlightRef.current = true;
      setLoading(true);
      setError("");
      try {
        const res = await roleApi(slug, clean, {
          ...(hubToken ? { hubToken } : {}),
        });
        const status = res?.status ?? 0;
        const body = res?.data && typeof res.data === "object" ? res.data : {};
        if (status >= 200 && status < 300 && body.ok && body.needs_selection) {
          applySelectionBody(body, clean || "hub");
          return;
        }
        setUnavailableMessage(openRoleFlowEmployeeError(body, status));
        setPhase("unavailable");
        setPendingPin(clean || "hub");
        setFirstName(body.employee_first_name || loadPinHubSession()?.employee_first_name || "");
        setPin("");
        prevPinLenRef.current = 0;
      } catch (e) {
        setUnavailableMessage(
          openRoleFlowEmployeeError(e?.response?.data, e?.response?.status, {
            network: !e?.response,
            timeout: e?.code === "ECONNABORTED",
          }),
        );
        setPhase("unavailable");
        setPin("");
        prevPinLenRef.current = 0;
      } finally {
        punchInFlightRef.current = false;
        setLoading(false);
      }
    },
    [slug, applySelectionBody, roleApi],
  );

  useEffect(() => {
    if (!slug || phase !== "pin" || loading) return;
    const len = pinDigits.length;
    if (len < PIN_LEN) {
      prevPinLenRef.current = len;
      return;
    }
    if (len === PIN_LEN && prevPinLenRef.current < PIN_LEN) {
      prevPinLenRef.current = PIN_LEN;
      void openPickerFromPin(pinDigits);
    }
  }, [slug, pinDigits, openPickerFromPin, phase, loading]);

  /** From /pin hub: reuse hub selection_tree when present (instant UI); else hub_token open. */
  useEffect(() => {
    if (!fromHub || !slug || hubPinUsedRef.current) return;
    if (phase !== "opening" && phase !== "pin") return;
    const hub = loadPinHubSession();
    const hubPin = takePinHubPinForSlug(slug);
    const hubToken = hub?.token && hub?.organization_slug === slug ? String(hub.token) : "";
    if (!hubToken && (!hubPin || hubPin.length !== PIN_LEN)) {
      hubPinUsedRef.current = true;
      setPhase("unavailable");
      return;
    }
    hubPinUsedRef.current = true;
    if (hub?.employee_first_name) setFirstName(hub.employee_first_name);

    const cachedTree = Array.isArray(hub?.selection_tree) ? hub.selection_tree : null;
    const att = hub?.attendance && typeof hub.attendance === "object" ? hub.attendance : null;
    if (
      cachedTree &&
      cachedTree.length &&
      att?.clocked_in === true &&
      (resumeFromBreak ? att?.on_break === true : att?.on_break !== true)
    ) {
      applySelectionBody(
        {
          selection_tree: cachedTree,
          employee_first_name: hub.employee_first_name || "",
          current_category_id: resumeFromBreak ? null : att.current_category_id,
          current_role_id: resumeFromBreak ? null : att.current_role_id,
        },
        hubPin || "hub",
      );
      // Soft-refresh tree/current in background; mutate still validates server-side.
      void openPickerFromPin(hubPin || "", { hubToken }).catch(() => {});
      return;
    }

    void openPickerFromPin(hubPin || "", { hubToken });
  }, [fromHub, slug, phase, openPickerFromPin, applySelectionBody, resumeFromBreak]);

  // Bind controller whenever selection context is ready.
  // Keep the same controller through the success confirmation so the 5s timer
  // (and Done → dismissSuccess) are not torn down by the phase change.
  useEffect(() => {
    if (!pendingPin || !slug) {
      controllerRef.current?.dispose?.();
      controllerRef.current = null;
      return undefined;
    }
    if (phase !== "select" && phase !== "success") {
      return undefined;
    }
    if (phase === "success" && controllerRef.current) {
      return undefined;
    }
    if (phase !== "select") {
      return undefined;
    }
    const hubToken =
      fromHub && loadPinHubSession()?.organization_slug === slug
        ? String(loadPinHubSession()?.token || "")
        : "";
    const controller = createSwitchRoleController({
      selectionTree,
      currentCategoryId,
      currentRoleId,
      pin: pendingPin === "hub" ? "" : pendingPin,
      hubToken,
      slug,
      switchRoleApi: switchApi,
      createIdempotencyKey: createTaskTrackingSwitchIdempotencyKey,
      successDelayMs: SUCCESS_DELAY_MS,
      employeeErrorFn: () =>
        resumeFromBreak ? t("mobileOps.error.resume") : t("mobileOps.error.switch"),
      onSuccess: () => {
        // After confirmation: clear hub session and return to PIN pad for next employee.
        goPinLauncher({ lock: true });
      },
    });
    controllerRef.current = controller;
    const unsub = controller.subscribe((snap) => {
      setPending(snap.pending);
      setPendingCategoryId(snap.pendingCategoryId);
      setPendingRoleId(snap.pendingRoleId);
      setFlowError(
        snap.error
          ? resumeFromBreak
            ? t("mobileOps.error.resume")
            : t("mobileOps.error.switch")
          : "",
      );
      setSuccessLabel(snap.successLabel);
      setSuccessBody(snap.successBody || null);
      if (snap.phase === "success") setPhase("success");
    });
    return () => {
      unsub();
      // Preserve timer + dismissSuccess while confirmation is visible.
      if (controller.getState().phase === "success") {
        return;
      }
      controller.dispose?.();
      if (controllerRef.current === controller) {
        controllerRef.current = null;
      }
    };
    // Recreate when assignment context changes; role/category taps go through controller.
    // phase is included so we enter bind on select, but success reuses the controller above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    phase,
    pendingPin,
    slug,
    selectionTree,
    currentCategoryId,
    currentRoleId,
    goPinLauncher,
    switchApi,
    resumeFromBreak,
    t,
  ]);

  const appendDigit = (d) => {
    if (loading || phase !== "pin") return;
    setError("");
    setPin((prev) => `${String(prev).replace(/\D/g, "")}${d}`.slice(0, PIN_LEN));
  };
  const pinBackspace = () => {
    if (loading || phase !== "pin") return;
    setPin((prev) => String(prev || "").slice(0, -1));
  };
  const pinClear = () => {
    if (loading || phase !== "pin") return;
    setPin("");
    prevPinLenRef.current = 0;
  };

  if (phase === "opening") {
    return (
      <OpsMobileShell>
        <Stack spacing={2} alignItems="center" sx={{ py: 6 }}>
          <CircularProgress size={36} />
          <Typography sx={{ fontWeight: 700, color: OPS_MOBILE.muted }}>
            {t("mobileOps.openingRole")}
          </Typography>
        </Stack>
      </OpsMobileShell>
    );
  }

  if (phase === "select" && customerPrompt) {
    const customers = customerPrompt.customers || [];
    return (
      <OpsMobileShell>
        <Stack spacing={1.25} sx={{ p: 2 }}>
          <Button
            onClick={() => {
              customerRef.current = null;
              setCustomerPrompt(null);
            }}
            sx={{ alignSelf: "flex-start", textTransform: "none", fontWeight: 800 }}
          >
            {t("mobileOps.back")}
          </Button>
          <Typography sx={{ fontWeight: 900, color: OPS_MOBILE.navy, fontSize: "1.2rem" }}>
            {customerPrompt.roleLabel || customerPrompt.comboLabel}
          </Typography>
          <Typography variant="body2" color="text.secondary">Choose the customer for this role.</Typography>
          {customers.map((customer) => (
            <Button
              key={customer.id}
              fullWidth
              onClick={() => {
                customerRef.current = customer.id;
                const chosen = customerPrompt;
                setCustomerPrompt(null);
                controllerRef.current?.selectCombo(chosen);
              }}
              sx={{
                minHeight: 64,
                justifyContent: "flex-start",
                textTransform: "none",
                fontWeight: 800,
                color: OPS_MOBILE.navy,
                bgcolor: "#fff",
                border: `1px solid ${OPS_MOBILE.border}`,
                gap: 1.25,
              }}
            >
              {customer.logo_url ? (
                <Box
                  component="img"
                  src={resolveOrgLogoUrl(customer.logo_url)}
                  alt=""
                  sx={{
                    height: 36,
                    width: "auto",
                    maxWidth: 72,
                    objectFit: "contain",
                    objectPosition: "left center",
                    backgroundColor: "transparent",
                    flexShrink: 0,
                  }}
                />
              ) : null}
              {customer.name}
            </Button>
          ))}
        </Stack>
      </OpsMobileShell>
    );
  }

  if (phase === "select" || phase === "success" || phase === "unavailable") {
    return (
      <OpsSwitchRoleFlow
        employeeName={firstName}
        organizationSlug={slug}
        title={resumeFromBreak ? t("mobileOps.tile.resumeWork") : t("mobileOps.changeRole")}
        selectionTree={selectionTree}
        onSelectCombo={(combo) => {
          customerRef.current = null;
          const customers = Array.isArray(combo?.customers) ? combo.customers : [];
          if (customers.length) {
            setCustomerPrompt(combo);
            return;
          }
          controllerRef.current?.selectCombo(combo);
        }}
        currentCategoryId={currentCategoryId}
        currentRoleId={currentRoleId}
        pending={pending}
        pendingCategoryId={pendingCategoryId}
        pendingRoleId={pendingRoleId}
        error={flowError}
        onClearError={() => {
          setFlowError("");
          controllerRef.current?.clearError();
        }}
        onRetry={() => controllerRef.current?.clearError()}
        onBack={onBack}
        onLock={onLock}
        onSuccessDone={() => controllerRef.current?.dismissSuccess()}
        unavailable={phase === "unavailable"}
        unavailableMessage={unavailableMessage || t("mobileOps.roleUnavailable")}
        success={phase === "success"}
        successLabel={successLabel}
        successBody={successBody}
      />
    );
  }

  // Direct-navigation PIN entry (standalone role PWA without hub session).
  return (
    <OpsMobileShell showLocaleToggle>
      <Paper
        elevation={0}
        sx={{
          width: "100%",
          borderRadius: `${OPS_MOBILE.radius.card}px`,
          p: { xs: 2, sm: 2.5 },
          bgcolor: alpha("#fff", 0.96),
          boxShadow: `0 8px 28px -16px ${alpha(OPS_MOBILE.navy, 0.35)}`,
        }}
      >
        <Stack spacing={2} alignItems="center">
          {logoSrc ? (
            <Box
              component="img"
              src={logoSrc}
              alt={slug === "washpro" ? "Washpro" : slug === "veewash" ? "VeeWash" : ""}
              sx={
                slug === "washpro"
                  ? WASHPRO_LOGO_SX
                  : { height: 40, width: "auto", maxWidth: "60%", objectFit: "contain" }
              }
            />
          ) : slug === "washpro" ? (
            <Box component="img" src={washproCompanyLogoSrc(null)} alt="Washpro" sx={WASHPRO_LOGO_SX} />
          ) : (
            <TenantLogo size={40} />
          )}
          <Typography sx={{ fontWeight: 900, fontSize: "1.35rem", color: OPS_MOBILE.navy }}>
            {t("mobileOps.tile.role")}
          </Typography>

          {!routeSlug && !hostSlug && (
            <FormControl fullWidth size="small">
              <InputLabel id="role-org">{t("mobileOps.organization")}</InputLabel>
              <Select
                labelId="role-org"
                label={t("mobileOps.organization")}
                value={selectedSlug}
                disabled={orgsLoading}
                onChange={(e) => {
                  const s = sanitizeSlug(e.target.value);
                  setSelectedSlug(s);
                  if (s) navigate(`/attendance/role/${encodeURIComponent(s)}`, { replace: true });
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
            <Alert severity="error" sx={{ width: "100%" }} onClose={() => setError("")}>
              {error}
            </Alert>
          ) : null}

          <Stack direction="row" spacing={1.25} justifyContent="center">
            {Array.from({ length: PIN_LEN }).map((_, i) => (
              <Box
                key={i}
                sx={{
                  width: 14,
                  height: 14,
                  borderRadius: "50%",
                  bgcolor: i < pinDigits.length ? OPS_MOBILE.blue : alpha(OPS_MOBILE.navy, 0.15),
                }}
              />
            ))}
          </Stack>

          {loading ? <CircularProgress size={28} /> : null}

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
                  <Button key={key} disabled={loading || !pinDigits} onClick={pinClear} sx={digitKeySx()}>
                    C
                  </Button>
                );
              }
              if (key === "⌫") {
                return (
                  <IconButton
                    key={key}
                    disabled={loading || !pinDigits}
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
                  onClick={() => appendDigit(key)}
                  sx={digitKeySx()}
                >
                  {key}
                </Button>
              );
            })}
          </Box>

          <Button
            onClick={onBack}
            sx={{ textTransform: "none", fontWeight: 800, minHeight: OPS_MOBILE.touchMin }}
          >
            PIN
          </Button>
        </Stack>
      </Paper>
    </OpsMobileShell>
  );
}
