import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import { useI18n } from "../i18n/I18nContext";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  FormControlLabel,
  IconButton,
  MenuItem,
  Paper,
  Select,
  Stack,
  Switch,
  Tab,
  Tabs,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
  useMediaQuery,
  useTheme,
} from "@mui/material";
import AddCircleOutlineIcon from "@mui/icons-material/AddCircleOutline";
import PersonAddAlt1OutlinedIcon from "@mui/icons-material/PersonAddAlt1Outlined";
import AttachMoneyOutlinedIcon from "@mui/icons-material/AttachMoneyOutlined";
import ChevronLeftIcon from "@mui/icons-material/ChevronLeft";
import ChevronRightIcon from "@mui/icons-material/ChevronRight";
import FileDownloadOutlinedIcon from "@mui/icons-material/FileDownloadOutlined";
import PersonOffOutlinedIcon from "@mui/icons-material/PersonOffOutlined";
import PrintIcon from "@mui/icons-material/Print";
import {
  bulkSetWeeklyScheduleEmployer,
  cascadeWeeklySchedule,
  createWeeklyScheduleEntry,
  assignWeeklyScheduleTasks,
  createWeeklyScheduleResponsibility,
  deleteWeeklyScheduleEntry,
  deleteWeeklyScheduleResponsibility,
  moveWeeklyScheduleTask,
  reorderWeeklyScheduleTasks,
  disableWeeklyScheduleTemplate,
  duplicateWeeklyScheduleEntry,
  previewWeeklyScheduleCopy,
  copyWeeklyScheduleShift,
  enableWeeklyScheduleTemplate,
  getWeeklySchedule,
  moveWeeklyScheduleEntry,
  setWeeklyScheduleExclusion,
  updateWeeklyScheduleEntry,
  updateWeeklyScheduleDisplaySettings,
  updateWeeklyScheduleResponsibility,
} from "../api";
import { VEEWASH_DASHBOARD } from "../theme/veewashDashboard";
import WeeklyScheduleCascadeDialog from "../components/weeklySchedule/WeeklyScheduleCascadeDialog";
import WeeklyScheduleCopyShiftDialog from "../components/weeklySchedule/WeeklyScheduleCopyShiftDialog";
import AssignTasksDialog from "../components/weeklySchedule/AssignTasksDialog";
import BreaksTasksPlanner, { BreaksTasksPlannerPrint } from "../components/weeklySchedule/BreaksTasksPlanner";
import TaskMoveDialog from "../components/weeklySchedule/TaskMoveDialog";
import WeeklyScheduleEntryDialog from "../components/weeklySchedule/WeeklyScheduleEntryDialog";
import WeeklyScheduleManageRolesDialog from "../components/weeklySchedule/WeeklyScheduleManageRolesDialog";
import WeeklyScheduleTimeRoleView, {
  HourlyCoverageControls,
} from "../components/weeklySchedule/WeeklyScheduleTimeRoleView";
import WeeklyScheduleHoursSummary from "../components/weeklySchedule/WeeklyScheduleHoursSummary";
import WeeklyScheduleBreaksTasksView from "../components/weeklySchedule/WeeklyScheduleBreaksTasksView";
import WeeklyScheduleBreaksByTimeView, { BreaksViewToggle } from "../components/weeklySchedule/WeeklyScheduleBreaksByTimeView";
import { BREAKS_VIEW, buildBreaksByTime } from "../components/weeklySchedule/weeklyScheduleBreaksByTime";
import WeeklyScheduleResponsibilityChip from "../components/weeklySchedule/WeeklyScheduleResponsibilityChip";
import { parseTaskDrag, reorderIds, TASK_DRAG_TYPE } from "../components/weeklySchedule/weeklyScheduleTaskMove";
import { mergeScheduleMutation } from "../components/weeklySchedule/applyResponsibilityUpdate";
import {
  ASSIGNMENT_KIND,
  buildHourlyCoverage,
  coverageColumns,
  filterCoverageHours,
} from "../components/weeklySchedule/weeklyScheduleTimeBlocks";
import WeeklyScheduleDayHeader from "../components/weeklySchedule/WeeklyScheduleDayHeader";
import WeeklyScheduleEmployeeCell from "../components/weeklySchedule/WeeklyScheduleEmployeeCell";
import WeeklyScheduleShiftCard from "../components/weeklySchedule/WeeklyScheduleShiftCard";
import WeeklyScheduleSummaryBar from "../components/weeklySchedule/WeeklyScheduleSummaryBar";
import {
  ENTITY_TAB,
  addableEmployeesForEmployerTab,
  countEmployeesForEmployerTab,
  defaultNewShiftEntity,
  filterEmployeesByEmployerTab,
  filterEntriesByEmployerTab,
  pickDefaultEmployerTab,
  shiftEntityChoicesForEmployee,
  visibleEntityTabs,
  SHIFT_EMPLOYER_AFFILIATION,
} from "../components/weeklySchedule/weeklyScheduleEmployerTabs";
import { entityLabel } from "../payroll/businessEntity";
import {
  DAY_LABELS,
  formatWeekRange,
  currentWeekStart,
  normalizeWeekStart,
  shiftWeek,
} from "../components/weeklySchedule/weeklyScheduleDates";
import {
  downloadScheduleCsv,
  exportWeeklyScheduleCsv,
  exportWeeklyScheduleHourlyCsv,
} from "../components/weeklySchedule/weeklyScheduleExport";
import {
  PLANNER_SECTION,
  buildEmployeeRows,
  buildTaskGroups,
  dayBreaks,
  plannerCsv,
  weekBreakSummary,
} from "../components/weeklySchedule/breaksTasksPlannerModel";
import WeeklySchedulePrintTable from "../components/weeklySchedule/WeeklySchedulePrintTable";
import WeeklyScheduleTimeRolePrint from "../components/weeklySchedule/WeeklyScheduleTimeRolePrint";
import WeeklyScheduleBreaksTasksPrint from "../components/weeklySchedule/WeeklyScheduleBreaksTasksPrint";
import WeeklyScheduleBreaksByTimePrint from "../components/weeklySchedule/WeeklyScheduleBreaksByTimePrint";
import WeeklyScheduleSummaryPrint from "../components/weeklySchedule/WeeklyScheduleSummaryPrint";
import WeeklyScheduleViewTabs from "../components/weeklySchedule/WeeklyScheduleViewTabs";
import {
  filterEntriesByDayView,
  filterEntriesByRoles,
  noneSelectedIn,
  readStoredSelection,
  SCHEDULE_VIEW_ALL,
  scheduleViewSummaryLabel,
  SELECTION_STORAGE,
  visibleDayIndices,
  writeStoredSelection,
} from "../components/weeklySchedule/weeklyScheduleViewFilters";
import {
  buildBreaksTasksGrid,
  filterBreaksGridByEmployee,
  filterResponsibilitiesByTaskSelection,
  gridTasksByDay,
  taskRoleOptions,
} from "../components/weeklySchedule/weeklyScheduleBreaksGrid";
import { noRolesSelectedText, summaryTextLines } from "../components/weeklySchedule/weeklyScheduleSummaryLines";
import { openWeeklySchedulePrintWindow } from "../components/weeklySchedule/weeklySchedulePrint";
import "../components/weeklySchedule/weeklySchedulePrint.css";
import {
  computeFilteredDaySummaries,
  computeWeekSummary,
  scheduleCellBackground,
  scheduleEntryKey,
  isScheduleTask,
  scheduleRoleCatalog,
  setScheduleRoleCatalog,
  setScheduleRoleGroups,
  entryRoleAssignments,
  sortRoles,
  summarizeRoleSelection,
  summarizeSelectedRoleHours,
  withDisplayedTotals,
} from "../components/weeklySchedule/weeklyScheduleRoles";

const VIEW_MODE = { EMPLOYEE: "employee", TIME_ROLE: "time_role", BREAKS_TASKS: "breaks_tasks" };

function NoRolesNotice({ text, onSelectAll }) {
  return (
    <Alert
      severity="info"
      className="no-print"
      data-no-roles-selected
      action={
        <Button color="inherit" size="small" onClick={onSelectAll} sx={{ fontWeight: 800 }}>
          Select all
        </Button>
      }
    >
      {`${text}—Select all to show employees and hours.`}
    </Alert>
  );
}


/** Day header totals: client summaries (selection-aware) or the week payload's day totals as a fallback. */
function daySummary(day) {
  return {
    people: Number(day?.people ?? day?.employee_count ?? 0),
    hours: Number(day?.hours ?? day?.total_hours ?? 0),
    gross_hours: Number(day?.gross_hours ?? 0),
    break_hours: Number(day?.break_hours ?? 0),
    unscheduled_break_hours: Number(day?.unscheduled_break_hours ?? 0),
    roles: Array.isArray(day?.roles) ? day.roles : [],
  };
}

function ScheduleDayCell({
  employee,
  dow,
  dayLabel,
  cellEntries,
  roleFilter = null,
  entryScopes = null,
  dropTarget,
  setDropTarget,
  excluded,
  canEdit,
  openCreate,
  handleDrop,
  draggingId,
  setDraggingId,
  duplicatingId,
  showRoleLabels,
  showBreakMinutes,
  scheduleEndTimeEnabled,
  openEdit,
  handleDelete,
  handleDuplicate,
  onCopyShift,
  handleSetEmployer,
  organizationSlug = null,
  compact = false,
  cellResponsibilities = [],
  openEditResponsibility,
  employeesById = {},
  scheduleEntries = [],
  draggingTaskId = null,
  onTaskDragStart,
  onTaskDragEnd,
  onTaskDrop,
  onMoveTask,
}) {
  const { t } = useI18n();
  const cellKey = `${employee.user_id}:${dow}`;
  const isDropTarget = dropTarget === cellKey;
  const isEmpty = cellEntries.length === 0 && cellResponsibilities.length === 0;
  const canAddShift = !excluded && canEdit;
  const cellBg = scheduleCellBackground({
    entries: cellEntries,
    excluded,
    isDropTarget,
  });

  return (
    <Box
      onClick={(e) => {
        if (!canAddShift || isEmpty) return;
        if (!e.target.closest("[data-shift-card], [data-task-card]")) {
          openCreate(employee.user_id, dow);
        }
      }}
      onDragOver={(e) => {
        if (excluded || !canEdit) return;
        e.preventDefault();
        setDropTarget(cellKey);
      }}
      onDragLeave={() => {
        if (dropTarget === cellKey) setDropTarget(null);
      }}
      onDrop={(e) => {
        if (excluded || !canEdit) return;
        e.preventDefault();
        const taskRaw = e.dataTransfer.getData(TASK_DRAG_TYPE);
        if (taskRaw) {
          onTaskDrop?.(taskRaw, { userId: employee.user_id, day: dow });
          return;
        }
        const entryId = e.dataTransfer.getData("text/plain");
        handleDrop(employee.user_id, dow, entryId);
      }}
      sx={{
        px: 0.55,
        py: 0.55,
        minHeight: compact ? 0 : 44,
        borderBottom: compact ? "none" : "1px solid #e2e8f0",
        borderLeft: compact ? "none" : "1px solid #e2e8f0",
        background: cellBg,
        opacity: excluded ? 0.85 : 1,
        transition: "background-color 0.12s ease",
        cursor: canAddShift && !isEmpty ? "pointer" : "default",
        borderRadius: compact ? 1.5 : 0,
        border: compact ? "1px solid #e8eef2" : undefined,
        "&:hover .schedule-cell-add": canAddShift && isEmpty
          ? { opacity: 1, borderColor: "rgba(0, 151, 178, 0.35)" }
          : {},
      }}
    >
      {compact ? (
        <Typography
          variant="overline"
          sx={{ display: "block", mb: 0.5, fontWeight: 800, letterSpacing: "0.08em", fontSize: "0.65rem" }}
        >
          {dayLabel}
        </Typography>
      ) : null}
      {cellEntries.map((entry) => (
        <WeeklyScheduleShiftCard
          key={entry.id}
          entry={entry}
          employee={employee}
          roleFilter={roleFilter}
          roleScope={entryScopes?.get(scheduleEntryKey(entry)) || null}
          dragging={draggingId === entry.id}
          muted={excluded}
          showRoleLabels={showRoleLabels}
          showBreakMinutes={showBreakMinutes}
          scheduleEndTimeEnabled={scheduleEndTimeEnabled}
          onEdit={canEdit ? openEdit : undefined}
          onDelete={canEdit ? handleDelete : undefined}
          onDuplicate={canEdit ? handleDuplicate : undefined}
          onCopyShift={canEdit ? onCopyShift : undefined}
          onSetEmployer={canEdit ? handleSetEmployer : undefined}
          organizationSlug={organizationSlug}
          duplicating={duplicatingId === entry.id}
          onDragStart={canEdit ? (e) => setDraggingId(e.id) : undefined}
          onDragEnd={canEdit ? () => setDraggingId(null) : undefined}
        />
      ))}
      {cellResponsibilities.map((item) => (
        <WeeklyScheduleResponsibilityChip
          key={`r${item.id}`}
          item={item}
          employeesById={employeesById}
          scheduleEntries={scheduleEntries}
          onClick={canEdit && !excluded ? openEditResponsibility : undefined}
          onMove={canEdit && !excluded ? onMoveTask : undefined}
          draggable={canEdit && !excluded}
          dragging={Number(draggingTaskId) === Number(item.id)}
          onDragStart={onTaskDragStart}
          onDragEnd={onTaskDragEnd}
          onDropOnCard={(raw) => onTaskDrop?.(raw, { userId: employee.user_id, day: dow, beforeId: item.id })}
        />
      ))}
      {canAddShift && isEmpty ? (
        <Box
          className="schedule-cell-add"
          role="button"
          tabIndex={0}
          onClick={() => openCreate(employee.user_id, dow)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              openCreate(employee.user_id, dow);
            }
          }}
          sx={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 0.5,
            minHeight: 36,
            borderRadius: 1.25,
            border: "1.5px dashed #d8e2ea",
            bgcolor: "transparent",
            color: "text.secondary",
            opacity: 0.55,
            transition: "opacity 0.12s ease, border-color 0.12s ease, background-color 0.12s ease",
            cursor: "pointer",
            "&:hover": {
              opacity: 1,
              borderColor: "rgba(0, 151, 178, 0.35)",
              bgcolor: "rgba(0, 151, 178, 0.04)",
            },
          }}
        >
          <AddCircleOutlineIcon sx={{ fontSize: 15 }} />
          <Typography variant="caption" sx={{ fontWeight: 600, whiteSpace: "nowrap" }}>
            {t("weeklySchedule.addShift")}
          </Typography>
        </Box>
      ) : null}
    </Box>
  );
}

export default function WeeklySchedulePage() {
  const { t } = useI18n();
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down("md"));
  const isTablet = useMediaQuery(theme.breakpoints.between("md", "lg"));

  const [weekStart, setWeekStart] = useState(() => currentWeekStart());
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [copyShiftEntry, setCopyShiftEntry] = useState(null);
  const [editingEntry, setEditingEntry] = useState(null);
  const [dialogDefaults, setDialogDefaults] = useState({ userId: null, day: 0 });
  const [editingResponsibility, setEditingResponsibility] = useState(null);
  const [dialogError, setDialogError] = useState("");
  const [responsibilityConflicts, setResponsibilityConflicts] = useState([]);
  const [viewMode, setViewMode] = useState(VIEW_MODE.EMPLOYEE);
  const [plannerSection, setPlannerSection] = useState(PLANNER_SECTION.TIMELINE);
  const [plannerDay, setPlannerDay] = useState(1);
  const [assignSeed, setAssignSeed] = useState(null);
  const [rolesOpen, setRolesOpen] = useState(false);
  const [draggingId, setDraggingId] = useState(null);
  const [draggingTaskId, setDraggingTaskId] = useState(null);
  const [dropTarget, setDropTarget] = useState(null);
  const [assignOpen, setAssignOpen] = useState(false);
  const [assignSaving, setAssignSaving] = useState(false);
  const [assignError, setAssignError] = useState("");
  const [taskMove, setTaskMove] = useState(null);
  const [taskMoveSaving, setTaskMoveSaving] = useState(false);
  const [taskMoveError, setTaskMoveError] = useState("");
  const [taskBusy, setTaskBusy] = useState("");
  const [taskNotice, setTaskNotice] = useState("");
  const [showExcluded, setShowExcluded] = useState(false);
  const [showCost, setShowCost] = useState(false);
  const [costSaving, setCostSaving] = useState(false);
  const [excludeSavingUserId, setExcludeSavingUserId] = useState(null);
  const [duplicatingId, setDuplicatingId] = useState(null);
  const [bulkEmployerSaving, setBulkEmployerSaving] = useState(false);
  const [cascadeOpen, setCascadeOpen] = useState(false);
  const [templateSaving, setTemplateSaving] = useState(false);
  const [employerTab, setEmployerTab] = useState(ENTITY_TAB.RINSE_EXCLUSIVE);
  // One role selection for every view (null = all roles, [] = none): employee grid, hourly matrix,
  // breaks & tasks, summaries, print, and export. Saved per organization so a deliberate choice
  // survives week and tab changes; nothing saved means all roles.
  const [roleSelection, setRoleSelection] = useState(null);
  // Task types shown in Breaks & tasks (null = all); independent of the role selection.
  const [taskSelection, setTaskSelection] = useState(null);
  const [breaksView, setBreaksView] = useState(BREAKS_VIEW.EMPLOYEE);
  const [breaksEmployeeQuery, setBreaksEmployeeQuery] = useState("");
  const [breakInterval, setBreakInterval] = useState(30);
  const [dayViewTab, setDayViewTab] = useState(SCHEDULE_VIEW_ALL);
  const [showCoverageNames, setShowCoverageNames] = useState(true);
  const [coverageRange, setCoverageRange] = useState({ fromHour: null, toHour: null });
  const printContentRef = useRef(null);
  const stickyHeaderRef = useRef(null);

  const display = data?.display || {};
  const canEdit = display.can_edit_schedule !== false;
  const canManageExclusions = display.can_manage_exclusions !== false;
  const showRoleLabels = display.show_role_labels !== false;
  const hideLaborHours = display.hide_labor_hours === true || data?.hide_labor_hours === true;
  const showBreakMinutes =
    display.show_break_clock === true ||
    (!hideLaborHours && display.show_break_minutes !== false);
  const showEmployeeRates = !hideLaborHours && display.show_employee_rates !== false;
  const costAllowed = !hideLaborHours && display.show_estimated_cost !== false;
  const canConfigureSharing = display.can_configure_sharing !== false;
  const lockEmployerTab = display.lock_employer_tab === true;
  const hideEmployerTabs = display.hide_employer_tabs === true;
  const minWeekStart = display.min_week_start || null;
  const canViewPastWeeks = display.can_view_past_weeks !== false;
  const lockedEmployerTab = display.employer_tab || ENTITY_TAB.RINSE_EXCLUSIVE;
  const entityScope = data?.entity_scope || {};
  const organizationSlug = entityScope.organization_slug || null;
  const entityTabs = visibleEntityTabs(entityScope);
  const scheduleEndTimeEnabled = display.schedule_end_time_enabled !== false;
  const hiddenScheduleRoles = display.hidden_schedule_roles || [];
  const daysOnly = !scheduleEndTimeEnabled;

  // Registered during render so every child (chips, filters, dialogs) sees the org's role settings.
  const roleCatalog = useMemo(() => {
    setScheduleRoleCatalog(data?.role_catalog);
    return scheduleRoleCatalog();
  }, [data?.role_catalog]);
  const roleGroups = useMemo(() => {
    setScheduleRoleGroups(data?.role_groups);
    return data?.role_groups || [];
  }, [data?.role_groups]);

  useEffect(() => {
    if (data?.display) {
      setShowCost(data.display.show_estimated_cost !== false);
    }
  }, [data?.display?.show_estimated_cost]);

  const handleCostToggle = async () => {
    const next = !showCost;
    setShowCost(next);
    if (!canConfigureSharing) return;
    setCostSaving(true);
    try {
      await updateWeeklyScheduleDisplaySettings({ show_estimated_cost_default: next });
    } catch {
      setShowCost(!next);
    } finally {
      setCostSaving(false);
    }
  };

  const load = useCallback(async (week) => {
    setLoading(true);
    setError("");
    try {
      const res = await getWeeklySchedule({ week_start: week });
      setData(res.data);
      setWeekStart(res.data?.week_start || week);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to load weekly schedule");
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(weekStart);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const dayTotals = data?.totals?.day_totals || [];

  useEffect(() => {
    if (lockEmployerTab) {
      setEmployerTab(lockedEmployerTab);
      return;
    }
    if (data?.employees?.length || data?.entries?.length) {
      setEmployerTab(pickDefaultEmployerTab(entityScope, data.employees, data.entries));
    }
  }, [data?.week_start, lockEmployerTab, lockedEmployerTab, entityScope?.organization_slug]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (lockEmployerTab) return;
    if (entityTabs.length && !entityTabs.includes(employerTab)) {
      setEmployerTab(pickDefaultEmployerTab(entityScope, data?.employees, data?.entries));
    }
  }, [entityTabs, employerTab, lockEmployerTab, entityScope, data?.employees, data?.entries]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    setDayViewTab(SCHEDULE_VIEW_ALL);
  }, [data?.week_start, employerTab]);

  const selectionScope = organizationSlug || "default";
  useEffect(() => {
    if (!data) return;
    setRoleSelection(readStoredSelection(SELECTION_STORAGE.ROLES, selectionScope));
    setTaskSelection(readStoredSelection(SELECTION_STORAGE.TASKS, selectionScope));
  }, [selectionScope, Boolean(data)]); // eslint-disable-line react-hooks/exhaustive-deps
  const updateRoleSelection = useCallback(
    (next) => {
      setRoleSelection(next);
      writeStoredSelection(SELECTION_STORAGE.ROLES, selectionScope, next);
    },
    [selectionScope],
  );
  const selectAllRoles = useCallback(() => updateRoleSelection(null), [updateRoleSelection]);
  const updateTaskSelection = useCallback(
    (next) => {
      setTaskSelection(next);
      writeStoredSelection(SELECTION_STORAGE.TASKS, selectionScope, next);
    },
    [selectionScope],
  );
  const roleFilter = Array.isArray(roleSelection) ? roleSelection : null;

  const tabEntries = useMemo(
    () => filterEntriesByEmployerTab(data?.entries || [], employerTab, data?.employees || [], organizationSlug),
    [data?.entries, data?.employees, employerTab, organizationSlug],
  );

  const shiftTabEmployees = useMemo(
    () => filterEmployeesByEmployerTab(data?.employees || [], employerTab, data?.entries || [], organizationSlug),
    [data?.employees, data?.entries, employerTab, organizationSlug],
  );

  const addableForTab = useMemo(
    () =>
      addableEmployeesForEmployerTab(
        data?.employees || [],
        employerTab,
        data?.entries || [],
        organizationSlug,
      ),
    [data?.employees, data?.entries, employerTab, organizationSlug],
  );

  /** Daily responsibilities follow the employee's tab (they carry no shift employer of their own). */
  const tabResponsibilities = useMemo(() => {
    const ids = new Set([...shiftTabEmployees, ...addableForTab].map((e) => Number(e.user_id)));
    return (data?.daily_responsibilities || []).filter(
      (item) => item.unassigned_occurrence || ids.has(Number(item.user_id)),
    );
  }, [data?.daily_responsibilities, shiftTabEmployees, addableForTab]);

  const tabEmployees = useMemo(() => {
    const ids = new Set(shiftTabEmployees.map((e) => Number(e.user_id)));
    const extra = addableForTab.filter(
      (e) => !ids.has(Number(e.user_id)) && tabResponsibilities.some((r) => Number(r.user_id) === Number(e.user_id)),
    );
    if (!extra.length) return shiftTabEmployees;
    return [...shiftTabEmployees, ...extra].sort((a, b) =>
      String(a.display_name || "").localeCompare(String(b.display_name || "")),
    );
  }, [shiftTabEmployees, addableForTab, tabResponsibilities]);

  /** Every shift on the shown days; hours always come from these so hidden roles keep their share. */
  const dayEntries = useMemo(() => filterEntriesByDayView(tabEntries, dayViewTab), [tabEntries, dayViewTab]);
  /** Shifts holding a selected role — the cards shown in the employee grid. */
  const viewEntries = useMemo(() => filterEntriesByRoles(dayEntries, roleFilter), [dayEntries, roleFilter]);

  const viewResponsibilities = useMemo(
    () =>
      tabResponsibilities.filter(
        (item) => dayViewTab === SCHEDULE_VIEW_ALL || Number(item.day_of_week) === Number(dayViewTab),
      ),
    [tabResponsibilities, dayViewTab],
  );

  /** With a role selection, only employees assigned a selected role (tasks never bring someone in). */
  const viewEmployees = useMemo(() => {
    if (!roleFilter && dayViewTab === SCHEDULE_VIEW_ALL) {
      return tabEmployees;
    }
    const userIds = new Set(
      [...viewEntries, ...(roleFilter ? [] : viewResponsibilities)].map((item) => Number(item.user_id)),
    );
    return tabEmployees.filter((employee) => userIds.has(Number(employee.user_id)));
  }, [tabEmployees, viewEntries, viewResponsibilities, roleFilter, dayViewTab]);

  const responsibilitiesByCell = useMemo(() => {
    const map = {};
    for (const item of viewResponsibilities) {
      const key = `${item.user_id}:${item.day_of_week}`;
      if (!map[key]) map[key] = [];
      map[key].push(item);
    }
    for (const key of Object.keys(map)) {
      map[key].sort((a, b) => (Number(a.display_order) || 0) - (Number(b.display_order) || 0) || Number(a.id) - Number(b.id));
    }
    return map;
  }, [viewResponsibilities]);

  const visibleDayColumns = useMemo(() => visibleDayIndices(dayViewTab), [dayViewTab]);
  const visibleDayLabels = useMemo(
    () => visibleDayColumns.map((dow) => DAY_LABELS[dow]),
    [visibleDayColumns],
  );
  const scheduleViewLabel = useMemo(
    () => scheduleViewSummaryLabel(roleFilter || [], dayViewTab),
    // roleCatalog: role labels come from the registered catalog.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [roleFilter, dayViewTab, roleCatalog],
  );

  const entriesByCell = useMemo(() => {
    const map = {};
    for (const entry of viewEntries) {
      const key = `${entry.user_id}:${entry.day_of_week}`;
      if (!map[key]) map[key] = [];
      map[key].push(entry);
    }
    return map;
  }, [viewEntries]);

  const tabUserIds = useMemo(
    () => viewEmployees.map((employee) => employee.user_id),
    [viewEmployees],
  );

  const weekSummary = useMemo(
    () =>
      data
        ? computeWeekSummary(data, {
            includeExcluded: showExcluded,
            userIds: tabUserIds,
            entries: dayEntries,
            daysOnly,
            roles: roleFilter,
          })
        : null,
    // roleCatalog: role order and labels come from the registered catalog.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, showExcluded, tabUserIds, dayEntries, daysOnly, roleFilter, roleCatalog],
  );

  const filteredDaySummaries = useMemo(
    () =>
      data
        ? computeFilteredDaySummaries(data, {
            userIds: tabUserIds,
            includeExcluded: showExcluded,
            entries: dayEntries,
            roles: roleFilter,
          })
        : [],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data, tabUserIds, showExcluded, dayEntries, roleFilter, roleCatalog],
  );

  const visibleEmployees = useMemo(() => {
    const shown = showExcluded ? viewEmployees : viewEmployees.filter((e) => !e.excluded);
    return withDisplayedTotals(shown, dayEntries, { roles: roleFilter });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewEmployees, showExcluded, dayEntries, roleFilter, roleCatalog]);

  const visibleUserIds = useMemo(
    () => new Set(visibleEmployees.map((e) => Number(e.user_id))),
    [visibleEmployees],
  );
  /** All shifts of the shown employees on the shown days (input to every role-scoped calculation). */
  const timeViewEntries = useMemo(
    () => dayEntries.filter((entry) => visibleUserIds.has(Number(entry.user_id))),
    [dayEntries, visibleUserIds],
  );
  const entryScopes = useMemo(
    () => (roleFilter ? summarizeRoleSelection(timeViewEntries, { roles: roleFilter }).entryScopes : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [timeViewEntries, roleFilter, roleCatalog],
  );
  const timeViewResponsibilities = useMemo(
    () => viewResponsibilities.filter((item) => visibleUserIds.has(Number(item.user_id))),
    [viewResponsibilities, visibleUserIds],
  );
  const employeesById = useMemo(
    () => Object.fromEntries((data?.employees || []).map((e) => [e.user_id, e])),
    [data?.employees],
  );
  const hoursSummary = useMemo(
    () =>
      summarizeSelectedRoleHours(
        timeViewEntries,
        new Map((data?.employees || []).map((e) => [Number(e.user_id), e])),
        roleFilter,
      ),
    // roleCatalog: role order, labels, and task/role type come from the registered catalog.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [timeViewEntries, data?.employees, roleFilter, roleCatalog],
  );
  const shiftCategoryChoices = useCallback(
    (userId) => shiftEntityChoicesForEmployee(employeesById[userId], organizationSlug),
    [employeesById, organizationSlug],
  );
  const scheduleTemplate = data?.schedule_template || null;
  const hiddenRolesSetting = display.hidden_schedule_roles;
  const coverageRoleOptions = useMemo(() => {
    const hidden = new Set(hiddenRolesSetting || []);
    const codes = new Set(
      roleCatalog
        .filter((role) => role.active !== false && role.uses_time_slots !== false && !hidden.has(role.code))
        .map((role) => role.code),
    );
    for (const entry of tabEntries) {
      for (const assignment of entryRoleAssignments(entry)) {
        if (assignment.role && !isScheduleTask(assignment.role)) codes.add(assignment.role);
      }
    }
    return sortRoles([...codes]);
  }, [roleCatalog, hiddenRolesSetting, tabEntries]);
  const coverageAllHours = useMemo(
    () =>
      buildHourlyCoverage(timeViewEntries, {
        dayIndices: visibleDayColumns,
        employeesById,
        responsibilities: timeViewResponsibilities,
        roles: roleFilter,
        timingEntries: tabEntries,
      }),
    // roleCatalog + roleGroups: column order and labels come from the registered catalog.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [timeViewEntries, tabEntries, visibleDayColumns, employeesById, timeViewResponsibilities, roleFilter, roleCatalog, roleGroups],
  );
  const coverageMatrixColumns = useMemo(
    () => (roleFilter ? sortRoles(roleFilter) : coverageColumns(coverageAllHours)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [roleFilter, coverageAllHours, roleCatalog],
  );
  const coverageHourBounds = useMemo(() => {
    const hours = coverageAllHours.flatMap((day) => day.hours.map((row) => row.hour));
    return hours.length ? { min: Math.min(...hours), max: Math.max(...hours) } : null;
  }, [coverageAllHours]);
  const coverageDays = useMemo(
    () => filterCoverageHours(coverageAllHours, coverageRange),
    [coverageAllHours, coverageRange],
  );

  /** Every role code a selection can hold (all employer tabs), so toggles keep other tabs' choices. */
  const roleUniverse = useMemo(() => {
    const codes = new Set(roleCatalog.filter((role) => role.uses_time_slots !== false).map((role) => role.code));
    for (const entry of data?.entries || []) {
      for (const assignment of entryRoleAssignments(entry)) {
        if (assignment.role) codes.add(assignment.role);
      }
    }
    return sortRoles([...codes]);
  }, [roleCatalog, data?.entries]);
  /** Roles that can be picked in the current tab (the role chips and checkboxes). */
  const viewRoleCodes = useMemo(() => {
    const codes = new Set(coverageRoleOptions);
    for (const entry of tabEntries) {
      for (const assignment of entryRoleAssignments(entry)) {
        if (assignment.role) codes.add(assignment.role);
      }
    }
    return [...codes];
  }, [coverageRoleOptions, tabEntries]);
  const noRolesSelected = noneSelectedIn(roleSelection, viewRoleCodes);
  const noRolesText = noRolesSelected ? noRolesSelectedText(roleSelection) : "";

  /** Tasks for Breaks & tasks: every employee in the tab on the shown days, filtered by task type only. */
  const gridResponsibilities = useMemo(() => {
    const hidden = new Set(
      showExcluded ? [] : tabEmployees.filter((employee) => employee.excluded).map((employee) => Number(employee.user_id)),
    );
    return filterResponsibilitiesByTaskSelection(
      viewResponsibilities.filter((item) => !hidden.has(Number(item.user_id))),
      taskSelection,
    );
  }, [viewResponsibilities, tabEmployees, showExcluded, taskSelection]);
  const gridTaskOptions = useMemo(
    () => taskRoleOptions(viewResponsibilities),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [viewResponsibilities, roleCatalog],
  );
  /** Eligible resources for this employer tab, including people with no shift and no role. */
  const breaksRoster = useMemo(() => {
    const byId = new Map();
    const add = (employee) => {
      if (!employee || employee.user_id == null) return;
      if (!showExcluded && employee.excluded) return;
      byId.set(Number(employee.user_id), employee);
    };
    shiftTabEmployees.forEach(add);
    addableForTab.forEach(add);
    for (const item of tabResponsibilities) {
      add(employeesById[item.user_id] || employeesById[String(item.user_id)]);
    }
    return [...byId.values()];
  }, [shiftTabEmployees, addableForTab, tabResponsibilities, employeesById, showExcluded]);
  const breaksRosterIds = useMemo(
    () => new Set(breaksRoster.map((employee) => Number(employee.user_id))),
    [breaksRoster],
  );
  /** Shifts and tasks for day chips. The role selection and the selected day are not inputs. */
  const breaksScopeEntries = useMemo(
    () => tabEntries.filter((entry) => breaksRosterIds.has(Number(entry.user_id))),
    [tabEntries, breaksRosterIds],
  );
  const plannerResponsibilities = useMemo(
    () =>
      tabResponsibilities.filter(
        (item) => item.unassigned_occurrence || breaksRosterIds.has(Number(item.user_id)),
      ),
    [tabResponsibilities, breaksRosterIds],
  );
  const plannerTimeline = useMemo(
    () => dayBreaks(breaksScopeEntries, employeesById, plannerDay),
    [breaksScopeEntries, employeesById, plannerDay],
  );
  const plannerWeek = useMemo(
    () => weekBreakSummary(breaksScopeEntries, employeesById),
    [breaksScopeEntries, employeesById],
  );
  const plannerTasks = useMemo(
    () => buildTaskGroups(plannerResponsibilities, employeesById),
    [plannerResponsibilities, employeesById],
  );
  const plannerEmployees = useMemo(
    () =>
      buildEmployeeRows({
        employees: breaksRoster,
        entries: breaksScopeEntries,
        responsibilities: plannerResponsibilities,
        day: plannerDay,
        employeesById,
      }),
    [breaksRoster, breaksScopeEntries, plannerResponsibilities, plannerDay, employeesById],
  );
  const breaksScopeResponsibilities = useMemo(
    () =>
      filterResponsibilitiesByTaskSelection(
        tabResponsibilities.filter((item) => breaksRosterIds.has(Number(item.user_id))),
        taskSelection,
      ),
    [tabResponsibilities, breaksRosterIds, taskSelection],
  );
  const breaksEntries = useMemo(
    () => dayEntries.filter((entry) => breaksRosterIds.has(Number(entry.user_id))),
    [dayEntries, breaksRosterIds],
  );
  const breaksCoverage = useMemo(
    () =>
      buildHourlyCoverage(breaksEntries, {
        dayIndices: visibleDayColumns,
        employeesById,
        responsibilities: gridResponsibilities,
        roles: null,
        timingEntries: breaksEntries,
      }),
    // role catalog supplies labels inside coverage; the grid itself is not role-filtered.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [breaksEntries, visibleDayColumns, employeesById, gridResponsibilities, roleCatalog],
  );
  const breaksTasksGrid = useMemo(() => {
    const includeBreaks = showBreakMinutes && scheduleEndTimeEnabled;
    return buildBreaksTasksGrid({
      days: includeBreaks ? breaksCoverage : [],
      dayIndices: visibleDayColumns,
      shiftEntries: breaksEntries,
      timingEntries: breaksEntries,
      responsibilities: gridResponsibilities,
      employeesById,
      roster: breaksRoster,
      includeBreaks,
      taskTypes: taskSelection,
    });
  }, [
    breaksCoverage,
    visibleDayColumns,
    breaksEntries,
    gridResponsibilities,
    employeesById,
    breaksRoster,
    showBreakMinutes,
    scheduleEndTimeEnabled,
    taskSelection,
  ]);
  /** Breaks by time uses the same unfiltered coverage as the employee grid. */
  const breaksByTime = useMemo(() => {
    const includeBreaks = showBreakMinutes && scheduleEndTimeEnabled;
    return buildBreaksByTime({
      days: includeBreaks ? breaksCoverage : [],
      dayIndices: visibleDayColumns,
      interval: breakInterval,
      includeBreaks,
    });
  }, [breaksCoverage, visibleDayColumns, breakInterval, showBreakMinutes, scheduleEndTimeEnabled]);
  const breaksTasksByDay = useMemo(() => gridTasksByDay(breaksTasksGrid), [breaksTasksGrid]);
  const printableBreaksGrid = useMemo(
    () =>
      viewMode === VIEW_MODE.BREAKS_TASKS && breaksView === BREAKS_VIEW.EMPLOYEE
        ? filterBreaksGridByEmployee(breaksTasksGrid, breaksEmployeeQuery)
        : breaksTasksGrid,
    [viewMode, breaksView, breaksTasksGrid, breaksEmployeeQuery],
  );
  const canExportSchedule =
    viewMode === VIEW_MODE.BREAKS_TASKS ? printableBreaksGrid.rows.length > 0 : visibleEmployees.length > 0;

  const addableEmployees = useMemo(() => {
    const ids = new Set(tabEmployees.map((e) => Number(e.user_id)));
    return addableForTab.filter((e) => !ids.has(Number(e.user_id)));
  }, [addableForTab, tabEmployees]);

  const excludedCount = useMemo(
    () => viewEmployees.filter((e) => e.excluded).length,
    [viewEmployees],
  );

  const employeeColWidth = isTablet ? "minmax(180px, 195px)" : "minmax(185px, 200px)";
  const dayColWidth = isTablet ? "minmax(148px, 1fr)" : "minmax(158px, 1fr)";
  const gridMinWidth = isTablet
    ? 195 + visibleDayColumns.length * 148
    : 200 + visibleDayColumns.length * 158;

  const handleExcludeToggle = async (employee, excluded) => {
    setExcludeSavingUserId(employee.user_id);
    setError("");
    try {
      const res = await setWeeklyScheduleExclusion({
        week_start: weekStart,
        user_id: employee.user_id,
        excluded,
      });
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to update exclusion");
    } finally {
      setExcludeSavingUserId(null);
    }
  };

  const openCreate = (userId, day, extras = {}) => {
    setEditingEntry(null);
    setEditingResponsibility(null);
    setDialogError("");
    setDialogDefaults({ userId, day, ...extras });
    setDialogOpen(true);
  };

  const openEdit = (entry) => {
    setEditingEntry(entry);
    setEditingResponsibility(null);
    setDialogError("");
    setDialogDefaults({ userId: entry.user_id, day: entry.day_of_week });
    setDialogOpen(true);
  };

  const openEditResponsibility = (item) => {
    setEditingEntry(null);
    setEditingResponsibility(item);
    setDialogError("");
    setDialogDefaults({ userId: item.user_id, day: item.day_of_week, kind: ASSIGNMENT_KIND.RESPONSIBILITY });
    setDialogOpen(true);
  };

  const openCreateFromTimeView = ({ day, role, startTime, endTime, kind }) => {
    openCreate(null, day, { role, startTime, endTime, kind, pickEmployee: true });
  };

  const pickerEmployees = useMemo(
    () =>
      [...tabEmployees.filter((e) => !e.excluded), ...addableEmployees].sort((a, b) =>
        String(a.display_name || "").localeCompare(String(b.display_name || "")),
      ),
    [tabEmployees, addableEmployees],
  );

  const handleSave = async (form) => {
    setSaving(true);
    setDialogError("");
    const { kind, ...body } = form;
    const savingTask = kind === ASSIGNMENT_KIND.RESPONSIBILITY;
    if (savingTask) {
      setTaskBusy(editingResponsibility?.id ? "Saving task…" : "Saving assignment…");
      setTaskNotice("");
    }
    try {
      let res;
      if (savingTask) {
        res = editingResponsibility?.id
          ? await updateWeeklyScheduleResponsibility(editingResponsibility.id, body)
          : await createWeeklyScheduleResponsibility({ week_start: weekStart, ...body });
        setData((prev) => mergeScheduleMutation(prev, res.data));
        setTaskNotice(editingResponsibility?.id ? "Task saved." : "Task assigned.");
      } else if (editingEntry?.id) {
        res = await updateWeeklyScheduleEntry(editingEntry.id, body);
        setData(res.data);
      } else {
        res = await createWeeklyScheduleEntry({
          week_start: weekStart,
          ...body,
          employer_affiliation:
            body.employer_affiliation || defaultNewShiftEntity(employeesById[body.user_id], organizationSlug),
        });
        setData(res.data);
      }
      setDialogOpen(false);
      setResponsibilityConflicts([]);
    } catch (e) {
      const payload = e?.response?.data || {};
      setDialogError(payload.error || "Failed to save assignment");
      setResponsibilityConflicts(payload.code === "item_responsibility" ? payload.items || [] : []);
      if (savingTask) setTaskNotice("");
    } finally {
      setSaving(false);
      if (savingTask) setTaskBusy("");
    }
  };

  const handleDialogDelete = async () => {
    if (editingResponsibility?.id) {
      const shared = (editingResponsibility.user_ids || []).length > 1;
      if (!window.confirm(shared ? "Remove this task for everyone assigned to it?" : "Remove this task?")) return;
      setSaving(true);
      setDialogError("");
      setTaskBusy("Removing task…");
      setTaskNotice("");
      try {
        const res = await deleteWeeklyScheduleResponsibility(editingResponsibility.id);
        setData((prev) => mergeScheduleMutation(prev, res.data));
        setTaskNotice("Task removed.");
        setDialogOpen(false);
      } catch (e) {
        setDialogError(e?.response?.data?.error || "Failed to remove task");
        setTaskNotice("");
      } finally {
        setSaving(false);
        setTaskBusy("");
      }
      return;
    }
    if (editingEntry?.id) {
      if (!window.confirm("Delete this shift?")) return;
      setSaving(true);
      setDialogError("");
      try {
        const res = await deleteWeeklyScheduleEntry(editingEntry.id);
        setData(res.data);
        setDialogOpen(false);
      } catch (e) {
        setDialogError(e?.response?.data?.error || "Failed to delete shift");
      } finally {
        setSaving(false);
      }
    }
  };

  const handleCatalogChange = (roles) => {
    setData((prev) => (prev ? { ...prev, role_catalog: roles } : prev));
  };

  const handleGroupsChange = (groups) => {
    setData((prev) => (prev ? { ...prev, role_groups: groups } : prev));
  };

  const handleDelete = async (entry) => {
    if (!window.confirm("Delete this shift?")) return;
    setError("");
    try {
      const res = await deleteWeeklyScheduleEntry(entry.id);
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to delete shift");
    }
  };

  const handleDuplicate = async (entry) => {
    setDuplicatingId(entry.id);
    setError("");
    try {
      const res = await duplicateWeeklyScheduleEntry(entry.id, {
        day_of_week: entry.day_of_week,
        user_id: entry.user_id,
      });
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to duplicate shift");
    } finally {
      setDuplicatingId(null);
    }
  };

  const handleSetEmployer = async (entry, employerAffiliation) => {
    setError("");
    try {
      const res = await updateWeeklyScheduleEntry(entry.id, { employer_affiliation: employerAffiliation });
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to update shift employer");
    }
  };

  const handleTaskDrop = async (raw, target) => {
    const parsed = parseTaskDrag(raw);
    setDraggingTaskId(null);
    setDropTarget(null);
    if (!parsed || !target) return;
    const item = (data?.daily_responsibilities || []).find((row) => Number(row.id) === Number(parsed.id));
    if (!item) return;
    const sameCell = Number(item.user_id) === Number(target.userId) && Number(item.day_of_week) === Number(target.day);
    if (sameCell && target.beforeId && Number(target.beforeId) !== Number(item.id)) {
      const cell = responsibilitiesByCell[`${target.userId}:${target.day}`] || [];
      const ordered = reorderIds(cell.map((row) => row.id), item.id, target.beforeId);
      setError("");
      setTaskBusy("Saving task order…");
      setTaskNotice("");
      try {
        const res = await reorderWeeklyScheduleTasks({
          week_start: weekStart,
          day_of_week: target.day,
          user_id: target.userId,
          ordered_ids: ordered,
        });
        setData((prev) => mergeScheduleMutation(prev, res.data));
        setTaskNotice("Task order saved.");
      } catch (e) {
        setError(e?.response?.data?.error || "Failed to reorder tasks");
        setTaskNotice("");
      } finally {
        setTaskBusy("");
      }
      return;
    }
    if (sameCell) return;
    setTaskMoveError("");
    setTaskMove({ item, day: target.day, userId: target.userId });
  };

  const handleConfirmTaskMove = async (body) => {
    if (!taskMove?.item?.id) return;
    setTaskMoveSaving(true);
    setTaskMoveError("");
    setTaskBusy("Saving move…");
    setTaskNotice("");
    try {
      const res = await moveWeeklyScheduleTask(taskMove.item.id, body);
      setData((prev) => mergeScheduleMutation(prev, res.data));
      setTaskNotice("Task moved.");
      setTaskMove(null);
    } catch (e) {
      setTaskMoveError(e?.response?.data?.error || "Failed to move task");
      setTaskNotice("");
    } finally {
      setTaskMoveSaving(false);
      setTaskBusy("");
    }
  };

  const handleAssignTasks = async (body) => {
    setAssignSaving(true);
    setAssignError("");
    setTaskBusy("Saving assignment…");
    setTaskNotice("");
    try {
      const res = await assignWeeklyScheduleTasks({ week_start: weekStart, ...body });
      setData((prev) => mergeScheduleMutation(prev, res.data));
      const warnings = res.data?.assigned_tasks?.timing_warnings || [];
      setTaskNotice(warnings.length ? `Tasks assigned. ${warnings.join(" ")}` : "Tasks assigned.");
      setAssignOpen(false);
      setAssignSeed(null);
    } catch (e) {
      setAssignError(e?.response?.data?.error || "Failed to assign tasks");
      setTaskNotice("");
    } finally {
      setAssignSaving(false);
      setTaskBusy("");
    }
  };

  const handleSaveBreak = async (entry, patch) => {
    if (!entry?.id) return false;
    setAssignSaving(true);
    setAssignError("");
    try {
      const res = await updateWeeklyScheduleEntry(entry.id, {
        break_slots: patch.break_slots,
        unscheduled_break_minutes: patch.unscheduled_break_minutes,
      });
      setData(res.data);
      return true;
    } catch (e) {
      setAssignError(e?.response?.data?.error || "Failed to save break");
      return false;
    } finally {
      setAssignSaving(false);
    }
  };

  const handleDrop = async (userId, dayOfWeek, entryId) => {
    if (!entryId) return;
    setError("");
    try {
      const res = await moveWeeklyScheduleEntry(entryId, { user_id: userId, day_of_week: dayOfWeek });
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to move shift");
    } finally {
      setDraggingId(null);
      setDropTarget(null);
    }
  };

  const changeWeek = (delta) => {
    const next = shiftWeek(weekStart, delta);
    if (delta < 0 && minWeekStart && next < minWeekStart) return;
    setWeekStart(next);
    load(next);
  };

  const canGoToPreviousWeek = canViewPastWeeks && (!minWeekStart || weekStart > minWeekStart);

  const openEmployeeView = (employee) => {
    const url = `/performance/weekly-schedule/employee/${employee.user_id}?week_start=${weekStart}`;
    window.open(url, "_blank", "noopener,noreferrer");
  };

  const handlePrint = () => {
    if (printContentRef.current) {
      openWeeklySchedulePrintWindow(printContentRef.current, { title: t("nav.weeklySchedule") });
    }
  };

  const handleExport = () => {
    const viewSuffix = scheduleViewLabel ? ` - ${scheduleViewLabel}` : "";
    if (viewMode === VIEW_MODE.BREAKS_TASKS) {
      downloadScheduleCsv(
        plannerCsv({
          section: plannerSection,
          day: plannerDay,
          weekStart,
          timeline: plannerTimeline,
          tasks: plannerTasks,
          employees: plannerEmployees,
          week: plannerWeek,
        }),
        `breaks-tasks-${weekStart}-${plannerSection}.csv`,
      );
      return;
    }
    if (viewMode !== VIEW_MODE.EMPLOYEE) {
      exportWeeklyScheduleHourlyCsv({
        days: coverageDays,
        weekStart,
        columns: coverageMatrixColumns,
        tabLabel: `${entityLabel(employerTab)}${viewSuffix}`,
        hoursSummary,
      });
      return;
    }
    exportWeeklyScheduleCsv({
      employees: visibleEmployees,
      entries: viewEntries,
      weekStart,
      tabLabel: `${entityLabel(employerTab)}${viewSuffix}`,
      showRoleLabels,
      scheduleEndTimeEnabled,
      showBreaks: showBreakMinutes,
      dayLabels: visibleDayLabels,
      dayIndices: visibleDayColumns,
      daySummaries: filteredDaySummaries,
      responsibilities: timeViewResponsibilities,
      roleFilter,
      entryScopes,
    });
  };

  const handleBulkMoveToRinseExclusive = async () => {
    if (
      !window.confirm(
        t("weeklySchedule.moveAllConfirm"),
      )
    ) {
      return;
    }
    setBulkEmployerSaving(true);
    setError("");
    try {
      const res = await bulkSetWeeklyScheduleEmployer({
        week_start: weekStart,
        employer_affiliation: SHIFT_EMPLOYER_AFFILIATION.RINSE_EXCLUSIVE,
      });
      setData(res.data);
      setEmployerTab(ENTITY_TAB.RINSE_EXCLUSIVE);
      const skipped = res.data?.entries_skipped || [];
      if (skipped.length) {
        setError(`Moved ${res.data?.entries_updated || 0} shifts. Skipped ${skipped.length} (None-affiliated) shift(s).`);
      }
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to move shifts to Rinse Exclusive");
    } finally {
      setBulkEmployerSaving(false);
    }
  };

  const handleEnableTemplate = async () => {
    const res = await enableWeeklyScheduleTemplate(weekStart);
    setData(res.data);
    return res.data?.cascade;
  };

  const handleCopySelected = async (targetWeeks) => {
    const res = await cascadeWeeklySchedule({ source_week_start: weekStart, target_weeks: targetWeeks });
    setData(res.data);
    return res.data?.cascade;
  };

  const handleStopTemplate = async () => {
    const res = await disableWeeklyScheduleTemplate(weekStart);
    setData(res.data);
    return res.data?.cascade;
  };

  const stopTemplateFromBanner = async () => {
    if (!window.confirm("Stop the ongoing template? Later weeks keep their current planned assignments.")) return;
    setTemplateSaving(true);
    setError("");
    try {
      await handleStopTemplate();
    } catch (e) {
      setError(e?.response?.data?.error || "Failed to stop the template");
    } finally {
      setTemplateSaving(false);
    }
  };

  const showToolbarChips =
    (excludedCount > 0 && canManageExclusions) || costAllowed;

  const cellProps = {
    roleFilter,
    entryScopes,
    dropTarget,
    setDropTarget,
    canEdit,
    openCreate,
    handleDrop,
    draggingId,
    setDraggingId,
    duplicatingId,
    showRoleLabels,
    showBreakMinutes,
    scheduleEndTimeEnabled,
    openEdit,
    handleDelete,
    handleDuplicate,
    onCopyShift: canEdit ? setCopyShiftEntry : undefined,
    handleSetEmployer,
    organizationSlug,
    openEditResponsibility,
    employeesById,
    scheduleEntries: data?.entries || [],
    draggingTaskId,
    onTaskDragStart: (item) => setDraggingTaskId(item.id),
    onTaskDragEnd: () => setDraggingTaskId(null),
    onTaskDrop: handleTaskDrop,
    onMoveTask: (item) => {
      setTaskMoveError("");
      setTaskMove({ item, day: item.day_of_week, userId: item.user_id });
    },
  };

  return (
    <Box
      className="weekly-schedule-print-root"
      sx={{
        p: { xs: 0, md: 0.5 },
        bgcolor: VEEWASH_DASHBOARD.pageBackground,
        width: "100%",
        maxWidth: "100%",
        minWidth: 0,
        boxSizing: "border-box",
        flex: 1,
        minHeight: 0,
        display: "flex",
        flexDirection: "column",
        overflow: "hidden",
      }}
    >
      <Paper
        className="weekly-schedule-print-area"
        elevation={0}
        sx={{
          borderRadius: { xs: 0, md: 3 },
          overflow: "hidden",
          width: "100%",
          maxWidth: "100%",
          minWidth: 0,
          flex: 1,
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
          border: { xs: "none", md: `1px solid ${VEEWASH_DASHBOARD.snapshotBorder}` },
          boxShadow: { xs: "none", md: "0 8px 30px rgba(15, 23, 42, 0.06)" },
        }}
      >
        <Box
          ref={stickyHeaderRef}
          className="no-print weekly-schedule-sticky-header"
          sx={{
            flexShrink: 0,
            bgcolor: "#fff",
            borderBottom: `1px solid ${VEEWASH_DASHBOARD.snapshotBorder}`,
            borderRadius: { md: "12px 12px 0 0" },
          }}
        >
          <Box
            sx={{
              px: { xs: 1.25, md: 1.5 },
              py: { xs: 0.5, md: 0.65 },
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 1,
              flexWrap: "wrap",
            }}
          >
            <Stack direction="row" spacing={1.25} alignItems="baseline" flexWrap="wrap" useFlexGap sx={{ minWidth: 0 }}>
              <Typography
                variant="subtitle1"
                fontWeight={800}
                sx={{ letterSpacing: "-0.02em", color: VEEWASH_DASHBOARD.primaryBlueDark, lineHeight: 1.2 }}
              >
                {t("nav.weeklySchedule")}
              </Typography>
              {hideEmployerTabs ? (
                <Typography variant="body2" sx={{ color: "text.secondary", fontWeight: 600, lineHeight: 1.2 }}>
                  {entityLabel(employerTab)}
                </Typography>
              ) : null}
            </Stack>
            <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap>
              <Stack
                direction="row"
                spacing={0.25}
                alignItems="center"
                sx={{
                  border: `1px solid ${VEEWASH_DASHBOARD.snapshotBorder}`,
                  borderRadius: 999,
                  bgcolor: VEEWASH_DASHBOARD.primaryBlueLight,
                  px: 0.25,
                  py: 0.125,
                }}
              >
                <IconButton
                  size="small"
                  onClick={() => changeWeek(-1)}
                  disabled={!canGoToPreviousWeek}
                  sx={{
                    color: VEEWASH_DASHBOARD.primaryBlueDark,
                    opacity: canGoToPreviousWeek ? 1 : 0.4,
                  }}
                >
                  <ChevronLeftIcon fontSize="small" />
                </IconButton>
                <Typography
                  variant="body2"
                  sx={{
                    minWidth: { xs: 160, md: 200 },
                    textAlign: "center",
                    fontWeight: 700,
                    color: VEEWASH_DASHBOARD.primaryBlueDark,
                    fontSize: "0.8125rem",
                  }}
                >
                  {formatWeekRange(weekStart)}
                </Typography>
                <IconButton
                  size="small"
                  onClick={() => changeWeek(1)}
                  sx={{ color: VEEWASH_DASHBOARD.primaryBlueDark }}
                >
                  <ChevronRightIcon fontSize="small" />
                </IconButton>
              </Stack>
              <ToggleButtonGroup
                size="small"
                exclusive
                value={viewMode}
                onChange={(_, value) => {
                  if (!value) return;
                  setViewMode(value);
                }}
                sx={{
                  height: 30,
                  "& .MuiToggleButton-root": {
                    px: 1,
                    py: 0.25,
                    fontWeight: 700,
                    fontSize: "0.74rem",
                    textTransform: "none",
                  },
                }}
              >
                <ToggleButton value={VIEW_MODE.EMPLOYEE}>{t("weeklySchedule.byEmployee")}</ToggleButton>
                <ToggleButton value={VIEW_MODE.TIME_ROLE}>{t("weeklySchedule.byTimeRole")}</ToggleButton>
                <ToggleButton value={VIEW_MODE.BREAKS_TASKS}>{t("weeklySchedule.breaksTasks")}</ToggleButton>
              </ToggleButtonGroup>
              {canEdit && addableEmployees.length ? (
                <Select
                  size="small"
                  displayEmpty
                  value=""
                  onChange={(e) => {
                    const uid = Number(e.target.value);
                    if (!uid) return;
                    openCreate(uid, visibleDayColumns[0] ?? 0);
                  }}
                  startAdornment={<PersonAddAlt1OutlinedIcon sx={{ fontSize: 16, mr: 0.5, color: "text.secondary" }} />}
                  sx={{
                    minWidth: 168,
                    fontWeight: 700,
                    fontSize: "0.78rem",
                    height: 30,
                    "& .MuiSelect-select": { py: 0.35 },
                  }}
                  renderValue={() => t("weeklySchedule.addEmployee")}
                >
                  {addableEmployees.map((emp) => (
                    <MenuItem key={emp.user_id} value={emp.user_id}>
                      {emp.display_name || `User #${emp.user_id}`}
                    </MenuItem>
                  ))}
                </Select>
              ) : null}
              {canEdit ? (
                <Button
                  size="small"
                  variant="outlined"
                  component={RouterLink}
                  to="/performance/user-mapping"
                  sx={{ fontWeight: 700, py: 0.35 }}
                >
                  {t("weeklySchedule.userMapping")}
                </Button>
              ) : null}
              {canEdit ? (
                <Button
                  size="small"
                  variant="contained"
                  onClick={() => {
                    setAssignError("");
                    setAssignSeed(null);
                    setAssignOpen(true);
                  }}
                  sx={{ fontWeight: 800, py: 0.35 }}
                >
                  {t("weeklySchedule.assignBreaksTasks")}
                </Button>
              ) : null}
              {canEdit ? (
                <Button
                  size="small"
                  variant="outlined"
                  onClick={() => setRolesOpen(true)}
                  sx={{ fontWeight: 700, py: 0.35 }}
                >
                  {t("weeklySchedule.rolesTasks")}
                </Button>
              ) : null}
              {canEdit ? (
                <Button
                  size="small"
                  variant="outlined"
                  disabled={bulkEmployerSaving || !data?.entries?.length}
                  onClick={handleBulkMoveToRinseExclusive}
                  sx={{ fontWeight: 700, py: 0.35 }}
                >
                  {bulkEmployerSaving ? t("weeklySchedule.moving") : t("weeklySchedule.moveAll")}
                </Button>
              ) : null}
              {canEdit ? (
                <Button
                  size="small"
                  variant="outlined"
                  disabled={!data?.entries?.length && !data?.daily_responsibilities?.length}
                  onClick={() => setCascadeOpen(true)}
                  sx={{ fontWeight: 700, py: 0.35 }}
                >
                  {t("weeklySchedule.copyFuture")}
                </Button>
              ) : null}
              <Button
                size="small"
                variant="outlined"
                startIcon={<FileDownloadOutlinedIcon />}
                onClick={handleExport}
                disabled={!canExportSchedule}
                sx={{ fontWeight: 700, py: 0.35 }}
              >
                {t("weeklySchedule.exportExcel")}
              </Button>
              <Button
                size="small"
                variant="contained"
                startIcon={<PrintIcon />}
                onClick={handlePrint}
                disabled={!canExportSchedule}
                sx={{
                  fontWeight: 700,
                  py: 0.35,
                  bgcolor: VEEWASH_DASHBOARD.primaryBlue,
                  "&:hover": { bgcolor: VEEWASH_DASHBOARD.primaryBlueDark },
                }}
              >
                {t("weeklySchedule.print")}
              </Button>
            </Stack>
          </Box>

              {!hideEmployerTabs ? (
            <Box sx={{ px: 1.25, pt: 0, pb: 0, borderTop: `1px solid ${VEEWASH_DASHBOARD.snapshotBorder}` }}>
              <Tabs
                value={employerTab}
                onChange={(_, value) => setEmployerTab(value)}
                sx={{
                  minHeight: 30,
                  "& .MuiTab-root": {
                    minHeight: 30,
                    py: 0.25,
                    fontWeight: 700,
                    fontSize: "0.78rem",
                    textTransform: "none",
                  },
                }}
              >
                {entityTabs.map((tabKey) => (
                  <Tab
                    key={tabKey}
                    value={tabKey}
                    label={`${entityLabel(tabKey)} (${countEmployeesForEmployerTab(
                      data?.employees || [],
                      tabKey,
                      data?.entries || [],
                      organizationSlug,
                    )})`}
                  />
                ))}
              </Tabs>
            </Box>
          ) : null}

          {!loading && data ? (
            <WeeklyScheduleViewTabs
              entries={viewMode === VIEW_MODE.BREAKS_TASKS ? breaksScopeEntries : tabEntries}
              selectedRoles={viewMode === VIEW_MODE.BREAKS_TASKS ? null : roleSelection}
              onSelectedRolesChange={updateRoleSelection}
              dayTab={dayViewTab}
              onDayTabChange={setDayViewTab}
              hiddenRoles={hiddenScheduleRoles}
              roleCatalog={roleCatalog}
              responsibilities={viewMode === VIEW_MODE.BREAKS_TASKS ? breaksScopeResponsibilities : tabResponsibilities}
              hideRoles={viewMode !== VIEW_MODE.EMPLOYEE}
              roleUniverse={roleUniverse}
              dayCountMode={viewMode === VIEW_MODE.BREAKS_TASKS ? "activity" : "employees"}
            />
          ) : null}

          {showToolbarChips ? (
            <Box
              sx={{
                px: 1.25,
                py: 0.35,
                borderTop: `1px solid ${VEEWASH_DASHBOARD.snapshotBorder}`,
                display: "flex",
                alignItems: "center",
                gap: 0.75,
                flexWrap: "wrap",
              }}
            >
              {excludedCount > 0 && canManageExclusions ? (
                <Chip
                  icon={<PersonOffOutlinedIcon />}
                  label={showExcluded ? `Showing excluded (${excludedCount})` : `Show excluded (${excludedCount})`}
                  onClick={() => setShowExcluded((v) => !v)}
                  color={showExcluded ? "warning" : "default"}
                  variant={showExcluded ? "filled" : "outlined"}
                  size="small"
                  sx={{ fontWeight: 700 }}
                />
              ) : null}
              {costAllowed ? (
                <Chip
                  icon={<AttachMoneyOutlinedIcon />}
                  label={showCost ? "Hide cost" : "Show cost"}
                  onClick={handleCostToggle}
                  disabled={costSaving}
                  variant={showCost ? "filled" : "outlined"}
                  color={showCost ? "primary" : "default"}
                  size="small"
                  sx={{ fontWeight: 700 }}
                />
              ) : null}
            </Box>
          ) : null}
        </Box>

        <Box
          sx={{
            flex: 1,
            minHeight: 0,
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
            p: { xs: 0.75, md: 0.85 },
          }}
        >
          {excludedCount > 0 && !showExcluded && canManageExclusions ? (
            <Alert
              severity="info"
              className="no-print"
              sx={{ mb: 1.25, borderRadius: 2, flexShrink: 0 }}
              action={
                <Button color="inherit" size="small" onClick={() => setShowExcluded(true)} sx={{ fontWeight: 700 }}>
                  Show excluded ({excludedCount})
                </Button>
              }
            >
              {excludedCount} employee{excludedCount === 1 ? "" : "s"} excluded from this week&apos;s schedule. Toggle
              &quot;Show excluded&quot; to review and include them.
            </Alert>
          ) : null}
          {scheduleTemplate?.enabled ? (
            <Alert
              severity={scheduleTemplate.is_source ? "success" : "info"}
              sx={{ mb: 1.25, borderRadius: 2, flexShrink: 0 }}
              className="no-print"
              action={
                canEdit ? (
                  <Stack direction="row" spacing={0.5}>
                    {scheduleTemplate.follows_template ? (
                      <Button
                        color="inherit"
                        size="small"
                        sx={{ fontWeight: 700 }}
                        onClick={() => {
                          setWeekStart(scheduleTemplate.source_week_start);
                          load(scheduleTemplate.source_week_start);
                        }}
                      >
                        Open template week
                      </Button>
                    ) : null}
                    <Button
                      color="inherit"
                      size="small"
                      sx={{ fontWeight: 700 }}
                      disabled={templateSaving}
                      onClick={stopTemplateFromBanner}
                    >
                      {templateSaving ? "Stopping…" : "Stop"}
                    </Button>
                  </Stack>
                ) : null
              }
            >
              {scheduleTemplate.is_source
                ? "Propagation on: this week is the ongoing template. Additions, edits, and deletions here are copied to every later week automatically."
                : scheduleTemplate.follows_template
                  ? `Propagation on: this week follows the template week of ${formatWeekRange(
                      scheduleTemplate.source_week_start,
                    )}. Changes to that week replace this week's planned assignments.`
                  : `Propagation on from the template week of ${formatWeekRange(scheduleTemplate.source_week_start)} to all later weeks.`}
            </Alert>
          ) : null}
          {data?.carried_forward_from ? (
            <Alert severity="info" sx={{ mb: 1.25, borderRadius: 2, flexShrink: 0 }} className="no-print">
              Schedule copied from the week of{" "}
              {formatWeekRange(normalizeWeekStart(data.carried_forward_from))}. Edit shifts here as needed.
            </Alert>
          ) : null}
          {!loading && data && (viewMode === VIEW_MODE.BREAKS_TASKS || scheduleViewLabel) ? (
            <Typography
              variant="caption"
              className="no-print"
              sx={{ display: "block", mb: 0.5, px: 0.25, color: "text.secondary", fontWeight: 600 }}
            >
              {viewMode === VIEW_MODE.BREAKS_TASKS
                ? `View: ${entityLabel(employerTab)} · Breaks & tasks`
                : `View: ${entityLabel(employerTab)} · ${scheduleViewLabel}`}
              {employerTab === ENTITY_TAB.COMBINED ? " (admin)" : ""}
            </Typography>
          ) : null}

          {taskBusy ? (
            <Alert
              severity="info"
              icon={<CircularProgress size={16} />}
              sx={{ mb: 1.25, flexShrink: 0 }}
              className="no-print"
            >
              {taskBusy}
            </Alert>
          ) : taskNotice ? (
            <Alert
              severity="success"
              onClose={() => setTaskNotice("")}
              sx={{ mb: 1.25, flexShrink: 0 }}
              className="no-print"
            >
              {taskNotice}
            </Alert>
          ) : null}
          {error ? (
            <Alert severity="error" sx={{ mb: 1.25, flexShrink: 0 }} className="no-print">
              {error}
            </Alert>
          ) : null}
          {loading ? (
            <Stack alignItems="center" py={6} className="no-print" sx={{ flex: 1 }}>
              <CircularProgress size={32} />
            </Stack>
          ) : (
            <>
              {viewMode === VIEW_MODE.BREAKS_TASKS ? null : (
              <Box sx={{ flexShrink: 0 }}>
                <WeeklyScheduleSummaryBar
                  summary={weekSummary}
                  showCost={showCost && costAllowed}
                  showBreaks={showBreakMinutes}
                  hideLaborHours={hideLaborHours}
                  compact
                  noRolesSelected={noRolesSelected}
                  noRolesText={noRolesText}
                  onSelectAllRoles={selectAllRoles}
                />
              </Box>
              )}

              <Box
                sx={{
                  flex: 1,
                  minHeight: 0,
                  overflow: "auto",
                  WebkitOverflowScrolling: "touch",
                  width: "100%",
                  maxWidth: "100%",
                }}
                className="weekly-schedule-grid-scroll"
              >
                {viewMode === VIEW_MODE.BREAKS_TASKS ? (
                  <BreaksTasksPlanner
                    weekStart={weekStart}
                    day={plannerDay}
                    onDayChange={setPlannerDay}
                    section={plannerSection}
                    onSectionChange={setPlannerSection}
                    employees={breaksRoster}
                    employeesById={employeesById}
                    entries={breaksScopeEntries}
                    responsibilities={plannerResponsibilities}
                    onReconcileOccurrence={async (request) => {
                      const reason = window.prompt(request.action === "skip" ? "Reason for skipping this occurrence" : "Reason for rescheduling");
                      if (!reason) return;
                      let dayOfWeek = request.day;
                      if (request.action === "reschedule") {
                        const next = window.prompt("New day (0=Sun … 6=Sat)", String(request.day < 0 ? 1 : request.day));
                        if (next == null || next === "") return;
                        dayOfWeek = Number(next);
                      }
                      const { reconcileTaskOccurrences } = await import("../api");
                      await reconcileTaskOccurrences({
                        week_start: weekStart,
                        action: request.action,
                        recurrence_key: request.recurrenceKey,
                        reason,
                        day_of_week: dayOfWeek,
                      });
                      await load(weekStart);
                    }}
                    canEdit={canEdit}
                    onSaveBreak={handleSaveBreak}
                    onEditEntry={openEdit}
                    onEditResponsibility={openEditResponsibility}
                    onAssign={(seed) => {
                      setAssignSeed(seed || null);
                      setAssignError("");
                      setAssignOpen(true);
                    }}
                    onMoveTask={(item) => setTaskMove({ item, day: item.day, userId: item.members?.[0]?.userId })}
                  />
                ) : viewMode === VIEW_MODE.TIME_ROLE ? (
                  <>
                    <HourlyCoverageControls
                      roleOptions={coverageRoleOptions}
                      selectedRoles={roleSelection}
                      onSelectedRolesChange={updateRoleSelection}
                      roleUniverse={roleUniverse}
                      showNames={showCoverageNames}
                      onShowNamesChange={setShowCoverageNames}
                      fromHour={coverageRange.fromHour}
                      toHour={coverageRange.toHour}
                      hourBounds={coverageHourBounds}
                      onHourRangeChange={setCoverageRange}
                    />
                    {noRolesSelected ? (
                      <NoRolesNotice text={noRolesText} onSelectAll={selectAllRoles} />
                    ) : (
                      <>
                        <WeeklyScheduleHoursSummary
                          summary={hoursSummary}
                          scopeLabel={scheduleViewLabel}
                          showBreaks={showBreakMinutes && scheduleEndTimeEnabled}
                        />
                        <WeeklyScheduleTimeRoleView
                          weekStart={weekStart}
                          days={coverageDays}
                          columns={coverageMatrixColumns}
                          showNames={showCoverageNames}
                          endTimeEnabled={scheduleEndTimeEnabled}
                          canEdit={canEdit}
                          showBreaks={showBreakMinutes}
                          onEditEntry={openEdit}
                          onEditResponsibility={openEditResponsibility}
                          onAdd={openCreateFromTimeView}
                        />
                      </>
                    )}
                  </>
                ) : noRolesSelected ? (
                  <NoRolesNotice text={noRolesText} onSelectAll={selectAllRoles} />
                ) : isMobile ? (
                  <Stack spacing={1.5} className="weekly-schedule-mobile-stack" sx={{ pb: 2 }}>
                  {(visibleEmployees || []).map((employee) => {
                    const excluded = Boolean(employee.excluded);
                    return (
                      <Paper
                        key={employee.user_id}
                        elevation={0}
                        sx={{
                          borderRadius: 2.5,
                          border: "1px solid #e2e8f0",
                          overflow: "hidden",
                          bgcolor: "#fff",
                        }}
                      >
                        <WeeklyScheduleEmployeeCell
                          employee={employee}
                          excluded={excluded}
                          canManageExclusions={canManageExclusions}
                          excludeSaving={excludeSavingUserId === employee.user_id}
                          onExcludeToggle={handleExcludeToggle}
                          showCost={showCost}
                          showRates={showEmployeeRates}
                          costAllowed={costAllowed}
                          daysOnly={daysOnly}
                          showBreaks={showBreakMinutes}
                          onViewSchedule={openEmployeeView}
                        />
                        <Box sx={{ px: 1.25, pb: 1.25, display: "grid", gap: 0.75 }}>
                          {visibleDayColumns.map((dow) => {
                            const dayLabel = DAY_LABELS[dow];
                            const cellKey = `${employee.user_id}:${dow}`;
                            const cellEntries = entriesByCell[cellKey] || [];
                            const cellResponsibilities = responsibilitiesByCell[cellKey] || [];
                            if (!cellEntries.length && !cellResponsibilities.length && excluded) return null;
                            return (
                              <ScheduleDayCell
                                key={cellKey}
                                employee={employee}
                                dow={dow}
                                dayLabel={dayLabel}
                                cellEntries={cellEntries}
                                cellResponsibilities={cellResponsibilities}
                                excluded={excluded}
                                compact
                                {...cellProps}
                              />
                            );
                          })}
                        </Box>
                      </Paper>
                    );
                  })}
                </Stack>
              ) : (
                <Box
                  sx={{
                    width: "100%",
                    minWidth: 0,
                    pb: 1,
                  }}
                  className="weekly-schedule-screen-grid"
                >
                  <Box
                    sx={{
                      display: "grid",
                      gridTemplateColumns: `${employeeColWidth} repeat(${visibleDayColumns.length}, ${dayColWidth})`,
                      minWidth: gridMinWidth,
                      gap: 0,
                      border: "1px solid #e2e8f0",
                      borderRadius: 2.5,
                      overflow: "visible",
                      bgcolor: "#fff",
                    }}
                  >
                    <Box
                      sx={{
                        px: 1.15,
                        py: 0.85,
                        bgcolor: "#f8fafc",
                        borderBottom: "1px solid #e2e8f0",
                        position: "sticky",
                        left: 0,
                        top: 0,
                        zIndex: 5,
                        display: "flex",
                        alignItems: "flex-end",
                      }}
                    >
                      <Typography
                        variant="overline"
                        fontWeight={800}
                        color="text.secondary"
                        sx={{ letterSpacing: "0.1em", fontSize: "0.68rem" }}
                      >
                        Employee
                      </Typography>
                    </Box>
                    {visibleDayColumns.map((dow) => {
                      const label = DAY_LABELS[dow];
                      return (
                      <Box
                        key={label}
                        sx={{
                          borderBottom: "1px solid #e2e8f0",
                          borderLeft: "1px solid #e2e8f0",
                          position: "sticky",
                          top: 0,
                          zIndex: 3,
                          bgcolor: "#f8fafc",
                        }}
                      >
                        <WeeklyScheduleDayHeader
                          dayLabel={label}
                          summary={daySummary(filteredDaySummaries[dow] || dayTotals[dow])}
                          daysOnly={daysOnly}
                          showBreaks={showBreakMinutes}
                          compact
                        />
                      </Box>
                    );})}

                    {(visibleEmployees || []).map((employee) => {
                      const excluded = Boolean(employee.excluded);
                      return (
                        <Box key={employee.user_id} sx={{ display: "contents" }}>
                          <WeeklyScheduleEmployeeCell
                            employee={employee}
                            excluded={excluded}
                            canManageExclusions={canManageExclusions}
                            excludeSaving={excludeSavingUserId === employee.user_id}
                            onExcludeToggle={handleExcludeToggle}
                            showCost={showCost}
                            showRates={showEmployeeRates}
                            costAllowed={costAllowed}
                            daysOnly={daysOnly}
                            showBreaks={showBreakMinutes}
                            onViewSchedule={openEmployeeView}
                          />
                          {visibleDayColumns.map((dow) => {
                            const dayLabel = DAY_LABELS[dow];
                            const cellKey = `${employee.user_id}:${dow}`;
                            const cellEntries = entriesByCell[cellKey] || [];
                            return (
                              <ScheduleDayCell
                                key={cellKey}
                                employee={employee}
                                dow={dow}
                                dayLabel={dayLabel}
                                cellEntries={cellEntries}
                                cellResponsibilities={responsibilitiesByCell[cellKey] || []}
                                excluded={excluded}
                                {...cellProps}
                              />
                            );
                          })}
                        </Box>
                      );
                    })}
                  </Box>
                </Box>
              )}
              </Box>
            </>
          )}
        </Box>
      </Paper>

      {!loading && data ? (
        <Box
          ref={printContentRef}
          className="weekly-schedule-print-document"
          aria-hidden
          sx={{
            position: "absolute",
            left: -10000,
            top: 0,
            width: "11in",
            pointerEvents: "none",
          }}
        >
          <div className="weekly-schedule-print-doc-header">
            <div className="weekly-schedule-print-doc-title">
              {t("nav.weeklySchedule")} — {entityLabel(employerTab)}
              {viewMode === VIEW_MODE.TIME_ROLE ? ` — ${t("weeklySchedule.hourlyByRole")}` : ""}
              {viewMode === VIEW_MODE.BREAKS_TASKS ? ` — ${t(`weeklySchedule.planner.${plannerSection === "tasks" ? "tasks" : plannerSection === "employees" ? "employees" : "timeline"}`)}` : ""}
              {viewMode === VIEW_MODE.BREAKS_TASKS || !scheduleViewLabel ? "" : ` — ${scheduleViewLabel}`}
            </div>
            <div className="weekly-schedule-print-doc-subtitle">{formatWeekRange(weekStart)}</div>
            {viewMode === VIEW_MODE.BREAKS_TASKS ? null : (
            <WeeklyScheduleSummaryPrint
              summary={weekSummary}
              showBreaks={showBreakMinutes}
              hideLaborHours={hideLaborHours}
              noRolesText={noRolesText}
            />
            )}
          </div>
          {viewMode === VIEW_MODE.BREAKS_TASKS ? (
            <BreaksTasksPlannerPrint
              section={plannerSection}
              day={plannerDay}
              timeline={plannerTimeline}
              tasks={plannerTasks}
              employeeRows={plannerEmployees}
              week={plannerWeek}
              employees={breaksRoster}
            />
          ) : viewMode !== VIEW_MODE.EMPLOYEE ? (
            <WeeklyScheduleTimeRolePrint
              days={coverageDays}
              weekStart={weekStart}
              columns={coverageMatrixColumns}
              showNames={showCoverageNames}
              hoursSummary={hoursSummary}
              showBreaks={showBreakMinutes}
            />
          ) : (
            <WeeklySchedulePrintTable
              employees={visibleEmployees}
              entries={viewEntries}
              dayLabels={visibleDayLabels}
              dayIndices={visibleDayColumns}
              daySummaries={filteredDaySummaries}
              showRoleLabels={showRoleLabels}
              daysOnly={daysOnly}
              showBreaks={showBreakMinutes}
              responsibilities={timeViewResponsibilities}
              roleFilter={roleFilter}
              entryScopes={entryScopes}
            />
          )}
        </Box>
      ) : null}

      <AssignTasksDialog
        open={assignOpen && canEdit}
        onClose={() => setAssignOpen(false)}
        onAssign={handleAssignTasks}
        onSaveBreak={handleSaveBreak}
        saving={assignSaving}
        error={assignError}
        weekStart={weekStart}
        employees={pickerEmployees}
        entries={tabEntries}
        responsibilities={plannerResponsibilities}
        defaultDays={assignSeed?.day != null ? [assignSeed.day] : []}
        defaultUserIds={assignSeed?.userIds || []}
        defaultRole={assignSeed?.role || ""}
        defaultTiming={assignSeed?.timingMode || ""}
        defaultStart={assignSeed?.startTime || ""}
      />
      <TaskMoveDialog
        open={Boolean(taskMove) && canEdit}
        item={taskMove?.item}
        weekStart={weekStart}
        employees={pickerEmployees}
        employeesById={employeesById}
        scheduleEntries={data?.entries || []}
        initialDay={taskMove?.day}
        initialUserId={taskMove?.userId}
        saving={taskMoveSaving}
        error={taskMoveError}
        onClose={() => setTaskMove(null)}
        onConfirm={handleConfirmTaskMove}
      />
      <WeeklyScheduleEntryDialog
        open={dialogOpen && canEdit}
        onClose={() => setDialogOpen(false)}
        onSave={handleSave}
        onDelete={editingEntry?.id || editingResponsibility?.id ? handleDialogDelete : undefined}
        saving={saving}
        error={dialogError}
        entry={editingEntry}
        responsibility={editingResponsibility}
        defaultUserId={dialogDefaults.userId}
        defaultDay={dialogDefaults.day}
        defaultKind={dialogDefaults.kind}
        defaultRole={dialogDefaults.role}
        defaultStartTime={dialogDefaults.startTime}
        defaultEndTime={dialogDefaults.endTime}
        employees={dialogDefaults.pickEmployee ? pickerEmployees : undefined}
        taskEmployees={pickerEmployees}
        scheduleEntries={data?.entries || []}
        employeesById={employeesById}
        scheduleEndTimeEnabled={scheduleEndTimeEnabled}
        weekStart={weekStart}
        shiftCategoryChoices={shiftCategoryChoices}
        categoryLabel={entityLabel}
        dailyResponsibilities={data?.daily_responsibilities}
        responsibilityConflicts={responsibilityConflicts}
      />
      <WeeklyScheduleManageRolesDialog
        open={rolesOpen && canEdit}
        onClose={() => setRolesOpen(false)}
        roles={roleCatalog}
        groups={roleGroups}
        onCatalogChange={handleCatalogChange}
        onGroupsChange={handleGroupsChange}
      />
      <WeeklyScheduleCopyShiftDialog
        open={Boolean(copyShiftEntry) && canEdit}
        entry={copyShiftEntry}
        employeeName={
          employeesById[copyShiftEntry?.user_id]?.display_name ||
          employeesById[String(copyShiftEntry?.user_id || "")]?.display_name
        }
        responsibilities={data?.daily_responsibilities || []}
        employees={pickerEmployees}
        onClose={() => setCopyShiftEntry(null)}
        onPreview={async (body) => {
          const res = await previewWeeklyScheduleCopy(copyShiftEntry.id, body);
          return res.data;
        }}
        onCopy={async (body) => {
          const res = await copyWeeklyScheduleShift(copyShiftEntry.id, body);
          setData(res.data);
          return res.data?.copy;
        }}
      />
      <WeeklyScheduleCascadeDialog
        open={cascadeOpen && canEdit}
        onClose={() => setCascadeOpen(false)}
        sourceWeekStart={weekStart}
        template={scheduleTemplate}
        onEnableTemplate={handleEnableTemplate}
        onCopySelected={handleCopySelected}
        onStopTemplate={handleStopTemplate}
      />
    </Box>
  );
}
