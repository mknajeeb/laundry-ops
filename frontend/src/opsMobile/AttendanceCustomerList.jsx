import { Box, Button, Stack, Typography } from "@mui/material";
import { OPS_MOBILE } from "./tokens";

/**
 * Customer step after a role is chosen. Shown only when that role has customers.
 */
export default function AttendanceCustomerList({
  customers = [],
  onSelect,
  prompt = "Choose the customer for this role.",
}) {
  return (
    <Stack spacing={1.25}>
      <Typography variant="body2" color="text.secondary">
        {prompt}
      </Typography>
      {customers.map((customer) => (
        <Button
          key={customer.id}
          fullWidth
          onClick={() => onSelect?.(customer)}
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
              src={customer.logo_url}
              alt=""
              sx={{ width: 36, height: 36, objectFit: "contain" }}
            />
          ) : null}
          {customer.name}
        </Button>
      ))}
    </Stack>
  );
}
