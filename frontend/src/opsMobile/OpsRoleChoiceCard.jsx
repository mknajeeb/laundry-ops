import { Box, Button, CircularProgress, Typography } from "@mui/material";
import { alpha } from "@mui/material/styles";
import CheckIcon from "@mui/icons-material/Check";
import { OPS_MOBILE } from "./tokens";

/** Shared visual treatment for the two levels of the attendance picker. */
export default function OpsRoleChoiceCard({
  title, caption, icon: Icon, logoSrc, current = false, expanded, trailing,
  pending = false, busy = false, disabled = false, onClick, label,
}) {
  return (
    <Button
      fullWidth
      disabled={disabled || pending}
      onClick={onClick}
      aria-label={label}
      aria-expanded={expanded}
      aria-busy={busy || undefined}
      aria-current={current || undefined}
      sx={{
        display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1.5,
        minHeight: { xs: 84, sm: 92, md: 96 },
        px: { xs: 1.5, sm: 2 }, py: { xs: 1.25, sm: 1.5 },
        borderRadius: `${OPS_MOBILE.radius.card}px`,
        textTransform: "none", textAlign: "left", color: OPS_MOBILE.navy,
        bgcolor: current ? alpha(OPS_MOBILE.success, 0.12) : alpha("#fff", 0.96),
        border: `2px solid ${current
          ? alpha(OPS_MOBILE.success, 0.45)
          : expanded ? alpha(OPS_MOBILE.cobalt, 0.45) : alpha(OPS_MOBILE.navy, 0.1)}`,
        boxShadow: `0 8px 22px -18px ${alpha(OPS_MOBILE.navy, 0.35)}`,
        "&:hover": {
          bgcolor: current ? alpha(OPS_MOBILE.success, 0.16) : "#fff",
          borderColor: current ? alpha(OPS_MOBILE.success, 0.55) : alpha(OPS_MOBILE.cobalt, 0.4),
        },
        "&.Mui-disabled": { color: OPS_MOBILE.navy, opacity: pending && !busy ? 0.45 : 1 },
      }}
    >
      <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, minWidth: 0 }}>
        <Box sx={{
          width: { xs: 52, sm: 56 }, height: { xs: 52, sm: 56 }, borderRadius: 2,
          flexShrink: 0, display: "grid", placeItems: "center",
          bgcolor: current ? alpha(OPS_MOBILE.success, 0.16) : alpha(OPS_MOBILE.cobalt, 0.12),
          color: current ? OPS_MOBILE.success : OPS_MOBILE.blue,
        }}>
          {logoSrc ? (
            <Box component="img" src={logoSrc} alt="" sx={{ width: "85%", height: "85%", objectFit: "contain" }} />
          ) : Icon ? <Icon sx={{ fontSize: { xs: 30, sm: 32 } }} /> : null}
        </Box>
        <Box sx={{ minWidth: 0 }}>
          <Typography sx={{
            fontWeight: 900, fontSize: { xs: "1.32rem", sm: "1.42rem" },
            letterSpacing: "-0.03em", lineHeight: 1.1, overflowWrap: "anywhere",
          }}>
            {title}
          </Typography>
          {caption ? (
            <Typography sx={{
              fontWeight: 700, fontSize: { xs: "0.82rem", sm: "0.88rem" }, mt: 0.4,
              color: current ? OPS_MOBILE.success : OPS_MOBILE.muted,
            }}>
              {caption}
            </Typography>
          ) : null}
        </Box>
      </Box>
      {busy ? <CircularProgress size={22} /> : trailing || (current ? <CheckIcon sx={{ color: OPS_MOBILE.success }} /> : null)}
    </Button>
  );
}
