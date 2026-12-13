import { Box, Stack } from "@mui/material";
import BusinessOutlinedIcon from "@mui/icons-material/BusinessOutlined";
import { useI18n } from "../i18n/I18nContext";
import { resolveOrgLogoUrl } from "../utils/resolveOrgLogoUrl";
import OpsRoleChoiceCard from "./OpsRoleChoiceCard";

/**
 * Customer step after a role is chosen. Shown only when that role has customers.
 */
export default function AttendanceCustomerList({
  customers = [],
  onSelect,
  currentCustomerId = null,
  pendingCustomerId = null,
  pending = false,
}) {
  const { t } = useI18n();
  return (
    <Stack aria-label={t("mobileOps.selectCustomer")} sx={{ width: "100%", maxWidth: { xs: 440, sm: 520, md: 880 }, mx: "auto" }}>
      <Box
          sx={{
            display: "grid",
            gridTemplateColumns: {
              xs: "1fr",
              md: customers.length <= 1 ? "minmax(0, 440px)" : `repeat(${Math.min(customers.length, 3)}, minmax(0, 1fr))`,
            },
            justifyContent: "center",
            gap: { xs: 3, sm: 3.25, md: 2.75 },
          }}
      >
        {customers.map((customer) => {
          const current = currentCustomerId != null && Number(currentCustomerId) === Number(customer.id);
          const busy = pending && pendingCustomerId != null && Number(pendingCustomerId) === Number(customer.id);
          return (
            <OpsRoleChoiceCard
              key={customer.id}
              title={customer.name}
              caption={current ? t("mobileOps.current") : t("mobileOps.tapToSelect")}
              icon={BusinessOutlinedIcon}
              logoSrc={customer.logo_url ? resolveOrgLogoUrl(customer.logo_url) : null}
              current={current}
              label={current ? `${customer.name}, ${t("mobileOps.current")}` : customer.name}
              disabled={current}
              pending={pending}
              busy={busy}
              onClick={() => onSelect?.(customer)}
            />
          );
        })}
      </Box>
    </Stack>
  );
}
