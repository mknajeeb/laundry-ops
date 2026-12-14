import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Box, Button, Typography } from "@mui/material";
import { useNavigate } from "react-router-dom";
import { useI18n } from "../i18n/I18nContext";
import { pinHubMenuPath } from "../utils/pinHubSession";
import MobilePinHeader from "./MobilePinHeader";
import OpsMobileShell from "./OpsMobileShell";
import {
  formatRecordingReturnDuration, formatRecordingReturnTime, RECORDING_RETURN_CONFIRMATION_SECONDS,
  startRecordingReturnCountdown,
} from "./recordingEquipmentConfirmation";

export default function RecordingEquipmentReturnConfirmation({ receipt, slug, kind = "return" }) {
  const { t, locale } = useI18n();
  const navigate = useNavigate();
  const [seconds, setSeconds] = useState(RECORDING_RETURN_CONFIRMATION_SECONDS);
  const cancelCountdown = useRef(null);
  const locked = useRef(false);
  const pinPath = pinHubMenuPath(slug);

  const lock = useCallback(() => {
    if (locked.current) return;
    locked.current = true;
    cancelCountdown.current?.();
    navigate(pinPath, { replace: true });
  }, [navigate, pinPath]);

  useEffect(() => {
    const stop = startRecordingReturnCountdown(setSeconds, lock);
    cancelCountdown.current = stop;
    return () => {
      stop();
      cancelCountdown.current = null;
    };
  }, [lock]);

  const isCollection = kind === "collection";
  const fields = [
    ["recordingEquipment.pinReturn.employee", receipt.employee_name || "—"],
    ["recordingEquipment.phone", receipt.phone_number],
    ["recordingEquipment.collectedAt", formatRecordingReturnTime(receipt.collected_at, locale)],
  ];
  if (!isCollection) {
    fields.push(
      ["recordingEquipment.returnedAt", formatRecordingReturnTime(receipt.returned_at, locale)],
      ["recordingEquipment.pinReturn.duration", formatRecordingReturnDuration(receipt.duration_seconds, t)],
    );
  }

  return (
    <OpsMobileShell>
      <MobilePinHeader
        title={t("shell.hub.recording_equipment")}
        organizationSlug={slug}
        identity={receipt.employee_name || ""}
        onLock={lock}
      />
      <Alert severity="success">{t(isCollection ? "recordingEquipment.collected" : "recordingEquipment.returned")}</Alert>
      <Box component="dl" sx={{ m: 0, py: 0.5 }}>
        {fields.map(([key, value]) => (
          <Box key={key} sx={{ py: 0.5 }}>
            <Typography component="dt" variant="body2" color="text.secondary">{t(key)}</Typography>
            <Typography component="dd" sx={{ m: 0, fontWeight: 700, overflowWrap: "anywhere" }}>{value}</Typography>
          </Box>
        ))}
      </Box>
      <Typography role="timer" color="text.secondary">
        {t("recordingEquipment.pinReturn.countdown", { seconds })}
      </Typography>
      <Button
        autoFocus
        variant="contained"
        onClick={lock}
        sx={{ minHeight: 52, borderRadius: 2, textTransform: "none", fontWeight: 800 }}
      >
        {t("recordingEquipment.pinReturn.lock")}
      </Button>
    </OpsMobileShell>
  );
}
