import { useState } from "react";
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  Radio,
  RadioGroup,
  Stack,
  Typography,
} from "@mui/material";
import SettingsOutlined from "@mui/icons-material/SettingsOutlined";
import { employeePushStatusKey, pushRefreshNoteKey } from "../onesignalUser";
import { OPS_MOBILE } from "./tokens";

const DEVICE_CHOICES = [
  ["personal_employee", "mobileOps.device.personalEmployee"],
  ["personal_management", "mobileOps.device.personalManagement"],
  ["shared_operational", "mobileOps.device.shared"],
];

export function PinNotificationStatus({ summaryKey, onSettings, t }) {
  const statusKey = employeePushStatusKey(summaryKey);
  const color = statusKey === "mobileOps.pushStatusConnected"
    ? OPS_MOBILE.success
    : ["mobileOps.pushStatusOff", "mobileOps.pushStatusChecking"].includes(statusKey)
      ? OPS_MOBILE.muted
      : OPS_MOBILE.danger;
  return (
    <Stack
      data-testid="phone-push-status"
      direction="row"
      alignItems="center"
      justifyContent="space-between"
      spacing={0.75}
      sx={{
        minHeight: 44,
        pl: 1.25,
        border: `1px solid ${OPS_MOBILE.border}`,
        borderRadius: `${OPS_MOBILE.radius.button}px`,
        bgcolor: OPS_MOBILE.surface,
      }}
    >
      <Typography sx={{ fontSize: "0.8125rem", fontWeight: 700, color }} role="status">
        {t("mobileOps.pushRow")}{" · "}{t(statusKey)}
      </Typography>
      <IconButton
        aria-label={t("mobileOps.pushSettings")}
        data-testid="phone-push-settings"
        onClick={onSettings}
        sx={{ color: OPS_MOBILE.navy, width: 44, height: 44, flexShrink: 0 }}
      >
        <SettingsOutlined fontSize="small" />
      </IconButton>
    </Stack>
  );
}

export function PinNotificationSettings({
  checking,
  deviceClass,
  onClose,
  onRefresh,
  onSaveClass,
  onTest,
  phonePush,
  setupOffered,
  summaryKey,
  t,
}) {
  const [draft, setDraft] = useState(null);
  const [message, setMessage] = useState(null);
  const [testing, setTesting] = useState(false);
  const selected = draft ?? deviceClass;
  const held = summaryKey === "mobileOps.pushHeld" || summaryKey === "mobileOps.pushIdentityMismatch";
  const blocked = summaryKey === "mobileOps.pushBlocked";
  const connected = summaryKey === "mobileOps.pushLinkedEmployee";
  const canSave = Boolean(selected && selected !== phonePush?.serverDeviceClass && !held && !blocked);
  const refreshLabel = connected || blocked ? "mobileOps.pushCheck" : "mobileOps.pushReconnect";
  const note = phonePush?.reason === "wrong_origin"
    ? "mobileOps.pushNoteWrongOrigin"
    : pushRefreshNoteKey(summaryKey);
  const busy = checking || testing;

  const save = async () => {
    setMessage(null);
    const saved = await onSaveClass(selected);
    if (saved) setDraft(null);
    setMessage(saved ? "mobileOps.pushClassSaved" : "mobileOps.pushClassNotSaved");
  };
  const test = async () => {
    setTesting(true);
    setMessage(null);
    try {
      const sent = await onTest();
      setMessage(sent ? "mobileOps.pushTestSent" : "mobileOps.pushTestFailed");
    } finally {
      setTesting(false);
    }
  };

  return (
    <Dialog
      open
      fullWidth
      maxWidth="xs"
      onClose={onClose}
      aria-labelledby="pin-notification-settings-title"
    >
      <DialogTitle id="pin-notification-settings-title">
        {t(setupOffered ? "mobileOps.pushSetupTitle" : "mobileOps.pushSettings")}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={1.5}>
          <Typography role="status" variant="subtitle2">
            {t("mobileOps.pushRow")}{" · "}{t(employeePushStatusKey(summaryKey))}
          </Typography>
          {note ? <Typography variant="body2">{t(note)}</Typography> : null}
          <Box component="fieldset" sx={{ border: 0, m: 0, p: 0, minWidth: 0 }}>
            <Typography component="legend" variant="subtitle2">{t("mobileOps.pushDeviceType")}</Typography>
            <Typography variant="body2" color="text.secondary">
              {t(setupOffered ? "mobileOps.pushSetupBody" : "mobileOps.pushDeviceTypeHelp")}
            </Typography>
            <RadioGroup
              aria-label={t("mobileOps.pushDeviceType")}
              value={selected}
              onChange={(event) => {
                setDraft(event.target.value);
                setMessage(null);
              }}
            >
              {DEVICE_CHOICES.map(([value, key]) => (
                <FormControlLabel
                  key={value}
                  value={value}
                  control={<Radio size="small" />}
                  label={t(key)}
                  disabled={busy || held || blocked}
                />
              ))}
            </RadioGroup>
            <Button
              variant="contained"
              size="small"
              disabled={busy || !canSave}
              onClick={() => void save()}
              data-testid="phone-push-save-class"
            >
              {t("mobileOps.pushSaveDeviceType")}
            </Button>
          </Box>
          {phonePush?.lastVerifiedAt ? (
            <Typography variant="body2" color="text.secondary">
              {t("mobileOps.pushLastVerified", { time: phonePush.lastVerifiedAt })}
            </Typography>
          ) : null}
          <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
            <Button
              aria-label={t(connected || blocked ? "mobileOps.pushRefresh" : refreshLabel)}
              data-testid="phone-push-refresh"
              disabled={busy || held || !deviceClass}
              onClick={() => {
                setMessage(null);
                onRefresh();
              }}
              size="small"
              variant="outlined"
            >
              {t(refreshLabel)}
            </Button>
            <Button disabled={busy || !connected} onClick={() => void test()} size="small">
              {t("mobileOps.pushTest")}
            </Button>
          </Stack>
          {message ? (
            <Alert severity={["mobileOps.pushTestFailed", "mobileOps.pushClassNotSaved"].includes(message) ? "warning" : "success"}>
              {t(message)}
            </Alert>
          ) : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>
          {t(setupOffered ? "mobileOps.pushSetupLater" : "mobileOps.pushSettingsClose")}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
