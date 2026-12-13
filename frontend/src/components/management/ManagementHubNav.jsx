import { NavLink, useNavigate } from "react-router-dom";
import { Box } from "@mui/material";
import { useI18n } from "../../i18n/I18nContext";
import { VEEWASH_DASHBOARD } from "../../theme/veewashDashboard";
import { SUPERVISOR_MANAGEMENT_NAV } from "../../supervisor/pilotAccess";
import { isTenantModuleEnabled, userSatisfiesRoleGate } from "../../utils/platformAccess";
import { useAuth } from "../../context/AuthContext";
import { canAccessRecordingEquipment, RECORDING_EQUIPMENT_ROUTES } from "../../constants/recordingEquipmentAccess";
import { recordingEquipmentParentRedirect } from "../../constants/tenantNav";

/** Hub compartments. Only Rinse WF (+ transitional Today landing) are live. */
export const HUB_DESTINATIONS = [
  { to: "/management", id: "today", label: "Today", enabled: true },
  { to: "/management/rinse-wf", id: "rinse_wf", label: "Rinse WF", enabled: true, moduleKey: "scoreboard" },
  { to: "/management/rinse-hd", id: "rinse_hd", label: "Rinse HD", enabled: true, moduleKey: "scoreboard" },
  { to: "/management/supervisor", id: "supervisor", label: "Supervisor", enabled: SUPERVISOR_MANAGEMENT_NAV },
  { to: "/management/labor", id: "labor", label: "Labor", enabled: false, moduleKey: "payroll" },
  { to: "/management/task-library", id: "task_library", label: "Task Library", enabled: true, moduleKey: "tasks" },
  { to: "/management/tasks", id: "tasks", label: "Task Review", enabled: true, moduleKey: "task_review" },
  { to: "/management/revenue", id: "revenue", label: "Revenue", enabled: true, moduleKey: "finance" },
  { to: "/management/issues", id: "issues", label: "Issues", enabled: true, moduleKey: "issues" },
  { to: RECORDING_EQUIPMENT_ROUTES.management, id: "recording_equipment", label: "Recording Equipment", enabled: true, moduleKey: "recording_equipment" },
  { to: "/management/rinse-flow", id: "rinse_flow", label: "Rinse Flow", enabled: false, moduleKey: "scoreboard" },
  { to: "/management/analysis", id: "analysis", label: "Analysis", enabled: false },
  { to: "/management/bag-search", id: "bag_search", label: "Bag Search", enabled: false },
];

export const MANAGEMENT_BUCKETS = ["rinse_wf", "rinse_hd", "non_rinse"];

function hubDestinationAuthorized(item, user, hasPerm) {
  if (item.id === "recording_equipment") return canAccessRecordingEquipment(user, hasPerm, "view");
  return userSatisfiesRoleGate(user, item.roles) &&
    (!item.moduleKey || isTenantModuleEnabled(user, item.moduleKey));
}

export function hubDestinationVisible(item, user, hasPerm) {
  return !!item?.enabled && hubDestinationAuthorized(item, user, hasPerm);
}

export default function ManagementHubNav({ activeId = "today", shellUser }) {
  const navigate = useNavigate();
  const { t } = useI18n();
  const { user: bootstrapUser, hasPerm } = useAuth();
  const user = shellUser ?? bootstrapUser;
  const equipmentOnly = activeId === "recording_equipment" &&
    recordingEquipmentParentRedirect("/management", user, hasPerm);
  const destinations = HUB_DESTINATIONS.filter((item) =>
    (!equipmentOnly || item.id === activeId) && hubDestinationAuthorized(item, user, hasPerm));
  return (
    <Box
      component="nav"
      sx={{
        position: "sticky",
        top: 0,
        zIndex: 8,
        bgcolor: "#fff",
        borderBottom: "1px solid #e5e7eb",
        mx: { xs: -1.5, sm: -2 },
        px: { xs: 1, sm: 1.5 },
      }}
    >
      <Box
        sx={{
          display: "flex",
          gap: 0.5,
          overflowX: "auto",
          py: 0.75,
          WebkitOverflowScrolling: "touch",
          "&::-webkit-scrollbar": { display: "none" },
        }}
      >
        {destinations.map((item) => {
          const selected = item.id === activeId;
          const sx = {
            flex: "0 0 auto",
            px: 1.25,
            py: 0.75,
            borderRadius: 999,
            fontSize: 13,
            fontWeight: selected ? 800 : 600,
            letterSpacing: 0.2,
            textDecoration: "none",
            whiteSpace: "nowrap",
            border: "1px solid",
            borderColor: selected ? VEEWASH_DASHBOARD.primaryBlue : "#e5e7eb",
            color: item.enabled
              ? selected
                ? VEEWASH_DASHBOARD.primaryBlueDark
                : "#334155"
              : "#94a3b8",
            bgcolor: selected ? VEEWASH_DASHBOARD.primaryBlueLight : item.enabled ? "#fff" : "#f8fafc",
            cursor: item.enabled ? "pointer" : "default",
            pointerEvents: item.enabled ? "auto" : "none",
          };
          if (!item.enabled) {
            return (
              <Box key={item.id} component="span" sx={sx} aria-disabled="true">
                {t(`shell.hub.${item.id}`)}
              </Box>
            );
          }
          return (
            <Box
              key={item.id}
              component={NavLink}
              to={item.to}
              onClick={(e) => {
                e.preventDefault();
                navigate(item.to);
              }}
              sx={sx}
            >
              {t(`shell.hub.${item.id}`)}
            </Box>
          );
        })}
      </Box>
    </Box>
  );
}
