import { Chip, Stack, Typography } from "@mui/material";
import { useI18n } from "../i18n/I18nContext";

export default function RecordingAssignedEmployee({ employee }) {
  const { t } = useI18n();
  return (
    <Stack component="span" direction="row" flexWrap="wrap" alignItems="center" gap={0.5}>
      <Typography component="span" variant="inherit" sx={{ overflowWrap: "anywhere", minWidth: 0 }}>
        {employee ? employee.name || `#${employee.id}` : t("pinMgmt.unassigned")}
      </Typography>
      {employee?.active === false ? (
        <Chip component="span" size="small" variant="outlined" label={t("recordingEquipment.inactiveEmployee")} />
      ) : null}
    </Stack>
  );
}
