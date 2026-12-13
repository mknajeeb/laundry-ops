import { useState } from "react";
import { Box, Collapse, Stack, Typography } from "@mui/material";
import { alpha } from "@mui/material/styles";
import KeyboardArrowDownIcon from "@mui/icons-material/KeyboardArrowDown";
import LocalLaundryServiceOutlinedIcon from "@mui/icons-material/LocalLaundryServiceOutlined";
import SortOutlinedIcon from "@mui/icons-material/SortOutlined";
import CheckroomOutlinedIcon from "@mui/icons-material/CheckroomOutlined";
import LayersOutlinedIcon from "@mui/icons-material/LayersOutlined";
import { useI18n } from "../i18n/I18nContext";
import { OPS_MOBILE } from "./tokens";
import {
  translateCanonicalRoleLabel,
  translateCanonicalWorkLabel,
} from "./mobileOpsCopy";
import { WASHPRO_LOGO_FRAME, WASHPRO_LOGO_SRC } from "./companyLogos";
import AttendanceCustomerList from "./AttendanceCustomerList";
import OpsRoleChoiceCard from "./OpsRoleChoiceCard";
import {
  flattenRoleCombos,
  groupCombosByFamily,
  isCurrentRoleAssignment,
  resolvePrimaryRoleTap,
} from "./switchRoleFlowHelpers";

const ROLE_ICONS = {
  "Wash-Dry": LocalLaundryServiceOutlinedIcon,
  Sort: SortOutlinedIcon,
  Fold: LayersOutlinedIcon,
  "Hang Dry": CheckroomOutlinedIcon,
  "Wash-Dry-Fold": LocalLaundryServiceOutlinedIcon,
};

const FAMILY_LOGOS = {
  Rinse: {
    src: "/assets/role-family-rinse.png?v=nobg2",
    alt: "Rinse",
    height: { xs: 44, sm: 52 },
    maxWidth: { xs: 72, sm: 84 },
  },
  "Non-Rinse": {
    src: "/assets/role-family-veewash.png?v=nobg2",
    alt: "VeeWash",
    height: { xs: 40, sm: 46 },
    maxWidth: { xs: 120, sm: 140 },
  },
};

function logoForFamily(familyLabel, organizationSlug) {
  if (familyLabel === "Rinse") return FAMILY_LOGOS.Rinse;
  if (familyLabel === "Washpro" || String(organizationSlug || "").toLowerCase() === "washpro") {
    return {
      src: WASHPRO_LOGO_SRC,
      alt: "Washpro",
      height: WASHPRO_LOGO_FRAME.height,
      maxWidth: WASHPRO_LOGO_FRAME.maxWidth,
    };
  }
  return FAMILY_LOGOS[familyLabel] || null;
}

function expandKey(familyLabel, roleLabel) {
  return `${familyLabel}::${roleLabel}`;
}

/**
 * Shared family-first selector: work family → role → work type/customer when applicable.
 * Used by PIN Change Role, attendance clock-in, and break resume.
 * Presentation only — callers own punch/switch/resume semantics.
 */
export default function OpsRoleFirstSelector({
  selectionTree = [],
  organizationSlug = "",
  currentCategoryId = null,
  currentRoleId = null,
  currentCustomerId = null,
  currentCustomerName = "",
  markCurrent = true,
  pending = false,
  pendingCategoryId = null,
  pendingRoleId = null,
  pendingCustomerId = null,
  onSelectCombo,
  customerCombo = null,
  onSelectCustomer,
  defaultExpandedRole = null,
  emptyMessage = "Role selection isn’t available right now.",
  singleWorkTypeHint = "Tap to select",
  multiWorkTypeHint = "Tap to choose work type",
}) {
  const { t } = useI18n();
  const combos = flattenRoleCombos(selectionTree);
  const families = groupCombosByFamily(combos, {
    currentCategoryId,
    currentRoleId,
    organizationSlug,
  });
  const [expandedKey, setExpandedKey] = useState(defaultExpandedRole);
  const isCurrent = (combo) => markCurrent &&
    isCurrentRoleAssignment(combo.categoryId, combo.roleId, currentCategoryId, currentRoleId);
  const isBusy = (combo) => pending &&
    isCurrentRoleAssignment(combo.categoryId, combo.roleId, pendingCategoryId, pendingRoleId);
  const localizedRole = (label) => translateCanonicalRoleLabel(label, t);
  const localizedWork = (workType) => translateCanonicalWorkLabel(workType.label, t);
  const currentCaption = (workType) => {
    const customer = currentCustomerName || workType.combo.customers?.find(
      (option) => currentCustomerId != null && Number(option.id) === Number(currentCustomerId),
    )?.name;
    const work = [localizedWork(workType), customer].filter(Boolean).join(" · ");
    return work ? t("mobileOps.currentDot", { work }) : t("mobileOps.current");
  };

  const tapRole = (familyLabel, roleLabel, workTypes, groupKey) => {
    if (pending) return;
    const key = expandKey(familyLabel, groupKey ?? roleLabel);
    const result = resolvePrimaryRoleTap({
      workTypes,
      expandedRole: expandedKey === key ? roleLabel : null,
      roleLabel,
      currentCategoryId: markCurrent ? currentCategoryId : null,
      currentRoleId: markCurrent ? currentRoleId : null,
    });
    if (result.action === "switch" && result.combo) {
      onSelectCombo?.(result.combo);
      return;
    }
    if (result.action === "expand") setExpandedKey(key);
    if (result.action === "collapse") setExpandedKey(null);
  };

  const tapWorkType = (combo) => {
    if (pending) return;
    if (
      isCurrent(combo) && !combo.customers?.length
    ) {
      return;
    }
    onSelectCombo?.(combo);
  };

  if (customerCombo) {
    return (
      <AttendanceCustomerList
        customers={customerCombo.customers}
        currentCustomerId={isCurrent(customerCombo) ? currentCustomerId : null}
        pendingCustomerId={pendingCustomerId}
        pending={pending}
        onSelect={(customer) => onSelectCustomer?.(customerCombo, customer)}
      />
    );
  }

  if (!families.length) {
    return (
      <Typography sx={{ fontWeight: 700, color: OPS_MOBILE.muted, textAlign: "center" }}>
        {emptyMessage}
      </Typography>
    );
  }

  return (
    <Stack
      spacing={{ xs: 3.5, sm: 4 }}
      sx={{
        width: "100%",
        maxWidth: { xs: 440, sm: 520, md: 880 },
        mx: "auto",
      }}
    >
      {families.map((family) => {
        const logo = family.logoUrl
          ? { src: family.logoUrl, alt: family.familyLabel, height: { xs: 44, sm: 52 }, maxWidth: 140 }
          : family.familyLabel === "Rinse" || family.familyLabel === "Washpro" || family.familyLabel === "Non-Rinse"
            ? logoForFamily(family.familyLabel, organizationSlug)
            : null;
        return (
        <Box key={family.familyLabel} sx={{ width: "100%" }}>
          <Box
            sx={{
              display: "flex",
              alignItems: "center",
              justifyContent: { xs: "flex-start", md: "flex-start" },
              mb: { xs: 1.5, sm: 1.75 },
              px: 0.25,
            }}
          >
            {logo ? (
              <Box
                component="img"
                src={logo.src}
                alt={logo.alt}
                sx={{
                  height: logo.height,
                  maxWidth: logo.maxWidth,
                  width: "auto",
                  objectFit: "contain",
                  objectPosition: "left center",
                  display: "block",
                  backgroundColor: "transparent",
                  flexShrink: 0,
                }}
              />
            ) : (
              <Typography
                component="h2"
                sx={{
                  fontWeight: 900,
                  fontSize: { xs: "0.78rem", sm: "0.82rem" },
                  letterSpacing: "0.14em",
                  textTransform: "uppercase",
                  color: OPS_MOBILE.blue,
                }}
              >
                {family.familyLabel}
              </Typography>
            )}
          </Box>

          <Box
            sx={{
              display: "grid",
              gridTemplateColumns: {
                xs: "1fr",
                sm: "1fr",
                md:
                  family.roleGroups.length <= 1
                    ? "minmax(0, 440px)"
                    : family.roleGroups.length === 2
                      ? "1fr 1fr"
                      : "1fr 1fr 1fr",
              },
              justifyContent: "center",
              gap: { xs: 3, sm: 3.25, md: 2.75 },
              alignItems: "start",
            }}
          >
            {family.roleGroups.map((group) => {
              const key = expandKey(family.familyLabel, group.key ?? group.roleLabel);
              const isExpanded = expandedKey === key;
              const currentWorkType = group.workTypes.find(({ combo, nonRinseCombos }) =>
                [combo, ...(nonRinseCombos || [])].some(isCurrent),
              );
              const isCurrentRole = Boolean(currentWorkType);
              const caption = isCurrentRole ? currentCaption(currentWorkType) : null;
              const canExpand = group.workTypes.length > 1;
              const hasCustomers = group.workTypes[0]?.combo.customers?.length > 0;
              const pendingOnRole = group.workTypes.some(({ combo }) => isBusy(combo));
              const RoleIcon = ROLE_ICONS[group.roleLabel] || LocalLaundryServiceOutlinedIcon;

              return (
                <Box key={key} sx={{ minWidth: 0 }}>
                  <OpsRoleChoiceCard
                    title={localizedRole(group.roleLabel)}
                    caption={caption || (canExpand
                      ? multiWorkTypeHint
                      : hasCustomers ? t("mobileOps.tapToChooseCustomer") : singleWorkTypeHint)}
                    icon={RoleIcon}
                    current={isCurrentRole}
                    pending={pending}
                    busy={pendingOnRole}
                    disabled={isCurrentRole && !canExpand && !currentWorkType.combo.customers?.length}
                    onClick={() => tapRole(family.familyLabel, group.roleLabel, group.workTypes, group.key)}
                    expanded={canExpand ? isExpanded : undefined}
                    label={[`${logo?.alt || family.familyLabel} ${localizedRole(group.roleLabel)}`, caption].filter(Boolean).join(", ")}
                    trailing={canExpand ? (
                        <KeyboardArrowDownIcon
                          sx={{
                            fontSize: 28,
                            color: OPS_MOBILE.muted,
                            transform: isExpanded ? "rotate(180deg)" : "rotate(0deg)",
                            transition: "transform 180ms ease",
                          }}
                        />
                    ) : null}
                  />

                  <Collapse in={isExpanded} timeout={180} unmountOnExit>
                    <Stack
                      spacing={1.25}
                      sx={{
                        mt: 1.5,
                        p: { xs: 1.25, sm: 1.5 },
                        borderRadius: `${OPS_MOBILE.radius.card}px`,
                        bgcolor: alpha("#fff", 0.9),
                        border: `1px solid ${alpha(OPS_MOBILE.navy, 0.08)}`,
                      }}
                    >
                      {group.workTypes.map((wt) => (
                          <OpsRoleChoiceCard
                            key={wt.key}
                            title={localizedWork(wt)}
                            caption={isCurrent(wt.combo) ? currentCaption(wt) : wt.combo.customers?.length
                              ? t("mobileOps.tapToChooseCustomer") : undefined}
                            icon={RoleIcon}
                            current={isCurrent(wt.combo)}
                            pending={pending}
                            busy={isBusy(wt.combo)}
                            disabled={isCurrent(wt.combo) && !wt.combo.customers?.length}
                            onClick={() => tapWorkType(wt.combo)}
                          />
                      ))}
                    </Stack>
                  </Collapse>
                </Box>
              );
            })}
          </Box>
        </Box>
        );
      })}
    </Stack>
  );
}
