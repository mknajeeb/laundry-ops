import OpsStatusChip from "../opsMobile/OpsStatusChip";
import { useI18n } from "../i18n/I18nContext";

const TONES = {
  active: "info",
  available: "success",
  in_use: "warning",
  overdue: "danger",
  inactive: "default",
  returned: "info",
  unavailable: "default",
  unknown: "default",
};

export default function RecordingPhoneStatus({ status }) {
  const { t } = useI18n();
  return (
    <OpsStatusChip
      component="span"
      tone={TONES[status]}
      label={Object.hasOwn(TONES, status)
        ? t(`recordingEquipment.status.${status === "unknown" ? "unavailable" : status}`) : "—"}
    />
  );
}
