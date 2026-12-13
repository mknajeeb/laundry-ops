import { Box, Button } from "@mui/material";
import { alpha } from "@mui/material/styles";
import { OPS_MOBILE } from "./tokens";

/** Touch-sized identifier choices for Report Issue and equipment collection. */
export default function OpsNumberPad({
  label,
  options,
  value,
  onChange,
  formatNumber = (number) => number,
  isDisabled = () => false,
  sx,
}) {
  return (
    <Box role="group" aria-label={label} sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, ...sx }}>
      {options.map((number) => {
        const selected = value === number;
        return (
          <Button
            key={number}
            type="button"
            disabled={isDisabled(number)}
            onClick={() => onChange(number)}
            aria-pressed={selected}
            sx={{
              minWidth: 48,
              minHeight: 44,
              px: 1.1,
              borderRadius: `${OPS_MOBILE.radius.button}px`,
              fontWeight: 800,
              textTransform: "none",
              color: selected ? "#fff" : OPS_MOBILE.navy,
              bgcolor: selected ? OPS_MOBILE.cobalt : "#fff",
              border: `2px solid ${selected ? OPS_MOBILE.cobalt : alpha(OPS_MOBILE.blue, 0.28)}`,
            }}
          >
            {formatNumber(number)}
          </Button>
        );
      })}
    </Box>
  );
}
