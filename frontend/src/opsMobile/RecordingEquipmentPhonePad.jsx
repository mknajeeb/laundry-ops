import { Box } from "@mui/material";
import { useI18n } from "../i18n/I18nContext";
import OpsNumberPad from "./OpsNumberPad";
import {
  RECORDING_PHONE_NUMBERS, recordingPhoneAvailable, recordingPhoneStatus,
} from "./recordingEquipment";

const markers = {
  available: { glyph: "✓", color: "#17633c" },
  occupied: { glyph: "●", color: "#8c4c0c" },
  reserved: { glyph: "◆", color: "#633b96" },
  inactive: { glyph: "–", color: "#515964" },
};

const withMarkerSx = { display: "inline-flex", alignItems: "center", gap: 0.5 };
const hiddenLabelSx = {
  position: "absolute", width: "1px", height: "1px",
  overflow: "hidden", clipPath: "inset(50%)", whiteSpace: "nowrap",
};

function PhoneMarker({ state }) {
  const { glyph, color } = markers[state];
  return (
    <Box component="span" aria-hidden="true" sx={{
      display: "inline-grid", placeItems: "center", width: 15, height: 15,
      borderRadius: "50%", bgcolor: color, color: "#fff", fontSize: 10, lineHeight: 1,
    }}>
      {glyph}
    </Box>
  );
}

export default function RecordingEquipmentPhonePad({ status, value, onChange, saving }) {
  const { t } = useI18n();
  const label = (state) => t(`recordingEquipment.pinPhone.${state}`);
  return (
    <>
      <OpsNumberPad
        label={t("recordingEquipment.phone")}
        options={RECORDING_PHONE_NUMBERS}
        value={value}
        onChange={onChange}
        isDisabled={(number) => saving || !recordingPhoneAvailable(status, number)}
        formatNumber={(number) => {
          const state = recordingPhoneStatus(status, number);
          return (
            <Box component="span" sx={withMarkerSx}>
              {number}<PhoneMarker state={state} />
              <Box component="span" sx={hiddenLabelSx}>, {label(state)}</Box>
            </Box>
          );
        }}
        sx={{
          display: "grid", gridTemplateColumns: "repeat(5, minmax(0, 1fr))", gap: 0.75,
          "& .MuiButton-root": { minWidth: 0, px: 0.25 },
        }}
      />
      <Box component="ul" sx={{
        display: "flex", flexWrap: "wrap", alignItems: "center", gap: "4px 12px",
        m: 0, mt: 1, p: 0, listStyle: "none", typography: "caption", color: "text.secondary",
      }}>
        {Object.keys(markers).map((state) => (
          <Box component="li" key={state} sx={withMarkerSx}>
            <PhoneMarker state={state} />{label(state)}
          </Box>
        ))}
      </Box>
    </>
  );
}
