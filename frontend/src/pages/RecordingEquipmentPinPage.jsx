import { useEffect, useRef, useState } from "react";
import { Navigate, useNavigate, useParams } from "react-router-dom";
import { Alert, Box, Button, LinearProgress, Stack, Typography } from "@mui/material";
import {
  checkInPinRecordingEquipment,
  checkOutPinRecordingEquipment,
  getPinRecordingEquipment,
  suspendPinPushDevice,
} from "../api";
import { useI18n } from "../i18n/I18nContext";
import { readDeviceClass, releaseSharedDeviceNotifications } from "../onesignalUser";
import MobilePinHeader from "../opsMobile/MobilePinHeader";
import OpsMobileShell from "../opsMobile/OpsMobileShell";
import RecordingEquipmentPhonePad from "../opsMobile/RecordingEquipmentPhonePad";
import RecordingEquipmentReturnConfirmation from "../opsMobile/RecordingEquipmentReturnConfirmation";
import {
  activeRecordingAssignment,
  ambiguousRecordingFailure,
  createRecordingActionState,
  recordingPhoneAvailable,
} from "../opsMobile/recordingEquipment";
import {
  clearRecordingPinCredentials, confirmedRecordingCollection, confirmedRecordingReturn,
} from "../opsMobile/recordingEquipmentConfirmation";
import { loadPinHubSession, pinHubMenuPath } from "../utils/pinHubSession";
import { formatFriendlyEtWall } from "../utils/rinseTimeFormat";

const primarySx = { minHeight: 52, borderRadius: 2, textTransform: "none", fontWeight: 800 };

function endEquipmentPinSession(token) {
  if (!clearRecordingPinCredentials(token)) return false;
  if (readDeviceClass() === "shared_operational") {
    suspendPinPushDevice({ hub_token: token }).catch(() => {});
    releaseSharedDeviceNotifications();
  }
  return true;
}

function EquipmentSession({ slug, token, employeeName, returnOnly, onConfirmed }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const [status, setStatus] = useState(null);
  const [selected, setSelected] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadVersion, setLoadVersion] = useState(0);
  const [saving, setSaving] = useState(false);
  const [errorKey, setErrorKey] = useState("");
  const action = useRef(null);
  const mounted = useRef(false);
  const home = pinHubMenuPath(slug);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const request = new AbortController();
    getPinRecordingEquipment(token, request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) setStatus(data);
      })
      .catch((error) => {
        if (!request.signal.aborted) {
          setStatus(null);
          setErrorKey(error?.response?.status === 401 ? "lostFound.pinAgain" : "recordingEquipment.loadError");
        }
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [token, loadVersion]);

  const reload = () => {
    setLoading(true);
    setLoadVersion((version) => version + 1);
  };
  const lock = () => {
    endEquipmentPinSession(token);
    navigate(home, { replace: true });
  };

  const assignment = activeRecordingAssignment(status);
  const canCollect = !returnOnly && recordingPhoneAvailable(status, selected);
  const sessionIsCurrent = () => mounted.current && loadPinHubSession()?.token === token;
  const applyAction = async () => {
    if (loading || saving || action.current?.pending || (!assignment && !canCollect) || !sessionIsCurrent()) return;
    action.current ??= createRecordingActionState();
    setSaving(true);
    setErrorKey("");
    try {
      const { data } = await action.current.run({
        assignment,
        phoneNumber: selected,
        checkIn: (number, id) => checkInPinRecordingEquipment(token, number, id),
        checkOut: (id) => checkOutPinRecordingEquipment(token, id),
      });
      if (!sessionIsCurrent()) return;
      const receipt = assignment
        ? confirmedRecordingReturn(assignment, data, employeeName)
        : confirmedRecordingCollection(selected, data, employeeName);
      if (receipt) onConfirmed(receipt, assignment ? "return" : "collection");
      else setErrorKey("recordingEquipment.uncertain");
    } catch (error) {
      if (!sessionIsCurrent()) return;
      const code = error?.response?.status;
      if (ambiguousRecordingFailure(error)) {
        setErrorKey("recordingEquipment.uncertain");
      } else if (code === 401) {
        setStatus(null);
        setErrorKey("lostFound.pinAgain");
      } else if (code === 409 || code === 403 || code === 404) {
        setSelected(null);
        setErrorKey(["phone_unavailable", "phone_inactive", "phone_reserved"].includes(error?.response?.data?.code)
          ? "recordingEquipment.phoneUnavailable"
          : "recordingEquipment.changed");
        reload();
      } else {
        setErrorKey("recordingEquipment.saveError");
      }
    } finally {
      if (sessionIsCurrent()) setSaving(false);
    }
  };

  const phoneLabel = t("recordingEquipment.phone");
  return (
    <OpsMobileShell>
      <MobilePinHeader
        title={t("shell.hub.recording_equipment")}
        organizationSlug={slug}
        backLabel={t("nav.home")}
        onBack={() => navigate(home)}
        onLock={lock}
      />
      {errorKey ? <Alert severity="error">{t(errorKey)}</Alert> : null}
      {loading ? <LinearProgress aria-label={t("recordingEquipment.loading")} /> : null}
      {!loading && !status ? (
        <Button onClick={errorKey === "lostFound.pinAgain" ? lock : () => {
          setErrorKey("");
          reload();
        }}>
          {t(errorKey === "lostFound.pinAgain" ? "nav.home" : "recordingEquipment.retry")}
        </Button>
      ) : null}
      {!loading && status && (assignment || !returnOnly) ? (
        <Stack spacing={1.5}>
          {assignment ? (
            <Box>
              <Typography component="p" variant="h5" sx={{ fontWeight: 800 }}>
                {phoneLabel} {assignment.phone_number}
              </Typography>
              <Typography color="text.secondary">
                {t("recordingEquipment.collectedAt")}: {formatFriendlyEtWall(assignment.collected_at)}
              </Typography>
            </Box>
          ) : (
            <Box>
              <Typography component="h2" sx={{ fontWeight: 800, mb: 0.75 }}>{phoneLabel}</Typography>
              {status.can_check_in !== true ? (
                <Alert severity="info" sx={{ mb: 1 }}>{t("mobileOps.kioskClockFirst")}</Alert>
              ) : null}
              <RecordingEquipmentPhonePad
                status={status}
                value={selected}
                saving={saving}
                onChange={(number) => {
                  if (action.current?.pending) return;
                  action.current?.selecting(number);
                  setSelected(number);
                  setErrorKey("");
                }}
              />
            </Box>
          )}
          <Button
            variant="contained"
            disabled={saving || (!assignment && !canCollect)}
            onClick={() => void applyAction()}
            sx={primarySx}
          >
            {t(saving
              ? "recordingEquipment.saving"
              : assignment ? "recordingEquipment.return" : "recordingEquipment.collect")}
          </Button>
        </Stack>
      ) : null}
    </OpsMobileShell>
  );
}

function RecordingEquipmentRoute({ slug }) {
  const [confirmation, setConfirmation] = useState(null);
  if (confirmation) return <RecordingEquipmentReturnConfirmation {...confirmation} slug={slug} />;

  const hub = loadPinHubSession();
  if (!hub?.token || hub.organization_slug !== slug) return <Navigate to={pinHubMenuPath(slug)} replace />;
  return (
    <EquipmentSession
      key={hub.token}
      slug={slug}
      token={hub.token}
      employeeName={hub.employee_name || hub.employee_first_name}
      returnOnly={hub.attendance?.on_break === true}
      onConfirmed={(receipt, kind) => {
        if (endEquipmentPinSession(hub.token)) setConfirmation({ receipt, kind });
      }}
    />
  );
}

export default function RecordingEquipmentPinPage() {
  const { orgSlug } = useParams();
  const slug = String(orgSlug || "").trim().toLowerCase();
  return <RecordingEquipmentRoute key={slug} slug={slug} />;
}
