import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import axios from "axios";
import { getWashproApiBase } from "../api";
import "./operationsPlanner.css";
import "./plannerSurface.css";
import {
  BREAK_OVERLAP_CAP,
  DAY_NAMES,
  DAY_ORDER,
  autoScrollDelta,
  breakAccounting,
  clockMinutes,
  entriesForPeriod,
  hourCoverage,
  minutesToClock,
  movedShift,
  overlappingBreakCount,
  periodLabel,
  pointerToMinutes,
  roleCoverage,
  shiftHours,
  taskRollup,
} from "./plannerModel";
import { scheduleCsv } from "./scheduleExport";
import { companyDisplayName, startsAtLabel } from "./plannerClipboard";
import { employeeWeekHtml, employeeWeekModel, employeeWeekPdf, employeeWeekSvg, teamScheduleHtml } from "./plannerScheduleDocument";
import PlannerWorkspace from "./PlannerWorkspace";
import { asList, draftOperations, operationsWereSaved, relocateShift, selectionAfterSave, shiftKey, splitHalves, untouchedAdd } from "./plannerGeometry";
import { copyDay, copyEmployeeDay, copyEmployeeWeek, copiedShift, entryShift } from "./plannerCopy";
import PlannerScheduleCopyDialog from "./PlannerScheduleCopyDialog";
import PlannerShiftSaveScope, { conflictsByWeek } from "./PlannerShiftSaveScope";
import SchedulingRoleMaintenance from "./SchedulingRoleMaintenance";
import { laborComparison } from "./plannerLabor";
import { draftIsUnchanged, explainSaveError, interpretSaveResponse, patternCells, recurrenceSavedNotice, removedTaskIds, reviewLines, scheduleMonday, scopedSaveNotice, scopeDecision, staffingChanges, taskChanges } from "./plannerReview";
import { draftSaveIssues } from "./plannerSaveValidation";
import { refreshPlannerTaskDraft } from "./plannerTaskSections";
import { createPlannerWeekLoader } from "./plannerWeekLoader";
import { recordDraft, redoDraftHistory, undoDraftHistory } from "./draftHistory";
import { setScheduleRoleCatalog } from "../components/weeklySchedule/weeklyScheduleRoles";
import { useAuth } from "../context/AuthContext";
import { useI18n } from "../i18n/I18nContext";

const LENSES = [
  ["schedule", "Schedule"],
  ["timeline", "Timeline"],
  ["coverage", "Coverage"],
  ["breaks", "Breaks"],
  ["tasks", "Tasks"],
];

function api(path, config = {}) {
  return axios({ baseURL: getWashproApiBase(), url: path, ...config });
}

function localPlannerPreview() {
  if (!import.meta.env.DEV) return "";
  const mode = new URLSearchParams(window.location.search).get("preview");
  return ["1", "veewash", "coverage"].includes(mode) ? mode : "";
}

function easternToday(now = new Date()) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now).map((part) => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

function easternMonday(now = new Date()) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York",
    weekday: "short",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now).map((part) => [part.type, part.value]));
  const weekday = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 }[parts.weekday];
  const offset = weekday === 0 ? -6 : 1 - weekday;
  return new Date(Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day) + offset)).toISOString().slice(0, 10);
}

function shiftIso(iso, days) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year) return "";
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return date.toISOString().slice(0, 10);
}

function download(filename, contents, type) {
  const blob = new Blob([contents], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

async function copyCard(svg) {
  try {
    const blob = new Blob([svg], { type: "image/svg+xml" });
    const url = URL.createObjectURL(blob);
    const image = new Image();
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = reject;
      image.src = url;
    });
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    canvas.getContext("2d").drawImage(image, 0, 0);
    URL.revokeObjectURL(url);
    const png = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": png })]);
    return "copied";
  } catch {
    download("schedule.svg", svg, "image/svg+xml");
    return "downloaded";
  }
}

export default function OperationsPlannerV2Page() {
  const { user } = useAuth();
  const { locale } = useI18n();
  const [flags, setFlags] = useState(null);
  const [week, setWeek] = useState("");
  const [mode, setMode] = useState("week");
  const [lens, setLens] = useState("schedule");
  const [day, setDay] = useState(1);
  const [payload, setPayload] = useState(null);
  const [reviewTasks, setReviewTasks] = useState([]);
  const [error, setError] = useState("");
  const draftFieldsRef = useRef(null);
  const [notice, setNotice] = useState("");
  const [scopeOutcome, setScopeOutcome] = useState("");
  const [full, setFull] = useState(false);
  const [pending, setPending] = useState(null);
  const [scope, setScope] = useState("this_week");
  const [publishedChoice, setPublishedChoice] = useState(null);
  const [exceptionChoice, setExceptionChoice] = useState(null);
  const [stopTemplate, setStopTemplate] = useState(false);
  const [selectedWeeks, setSelectedWeeks] = useState([]);
  const [laterChoice, setLaterChoice] = useState(null);
  const [drag, setDrag] = useState(null);
  const [dragPreview, setDragPreview] = useState("");
  const [pickedEmployees, setPickedEmployees] = useState([]);
  const [draftBundle, setDraftBundle] = useState(null);
  const [history, setHistory] = useState([]);
  const [future, setFuture] = useState([]);
  const [selectedKey, setSelectedKey] = useState("");
  const [editorOpen, setEditorOpen] = useState(false);
  const [leavePrompt, setLeavePrompt] = useState("");
  const [pinOpen, setPinOpen] = useState(false);
  const [clipboard, setClipboard] = useState(null);
  const [lifecycle, setLifecycle] = useState(null);
  const [copyJob, setCopyJob] = useState(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [shareEmployee, setShareEmployee] = useState("");
  const [shareTasks, setShareTasks] = useState(true);
  const [shareBreaks, setShareBreaks] = useState(true);
  const [assignNonce, setAssignNonce] = useState(0);
  const [shiftRemoval, setShiftRemoval] = useState(null);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [conflict, setConflict] = useState("");
  const seenWeekRef = useRef("");
  const fullscreenScroll = useRef(null);
  const commandRef = useRef(null);

  const { load, invalidate: invalidateWeekLoad } = useMemo(() => createPlannerWeekLoader({
    getFlags: async () => localPlannerPreview()
      ? { manager_pilot: true, employee_pilot: false, paystub_access: false }
      : (await api("/operations-planner/v2/status")).data.flags,
    getWeek: async (start) => {
      const preview = localPlannerPreview();
      if (preview === "coverage") return coveragePreviewPayload();
      if (preview === "veewash") return (await import("./fixtures/veewash-2027-01-04.json")).default;
      if (preview === "1") return previewPayload();
      return (await api("/operations-planner/v2/week", { params: start ? { week_start: start } : {} })).data;
    },
    onFlags: setFlags,
    onDisabled: () => {
      setPayload(null);
      setError("Operations Planner is turned off for this company.");
    },
    onWeek: (data, start) => {
      setPayload(data);
      if (!start && data?.planner?.week_monday) setWeek((current) => current || data.planner.week_monday);
    },
  }), []);

  useEffect(() => invalidateWeekLoad, [invalidateWeekLoad]);

  useEffect(() => {
    setScheduleRoleCatalog(payload?.role_catalog || null);
  }, [payload]);

  useEffect(() => {
    if (lens !== "tasks") return undefined;
    if (import.meta.env.DEV && new URLSearchParams(window.location.search).get("preview")) return undefined;
    const monday = week || payload?.planner?.week_monday;
    if (!monday) return undefined;
    let cancelled = false;
    api("/operations-planner/v2/task-review", { params: { week_start: monday } })
      .then((response) => {
        if (!cancelled) setReviewTasks(response.data?.tasks || []);
      })
      .catch(() => {
        if (!cancelled) setReviewTasks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [lens, week, payload]);

  useEffect(() => {
    load(week, {
      onError: (err) => {
        const data = err.response?.data;
        if (data?.code === "migration_required") {
          setError(`The planner migration has not been applied (${(data.missing || []).join(", ")}). Apply backend/sql/operations_planner_v2.sql. This page does not create tables.`);
          return;
        }
        setError(data?.error || err.message);
      },
    });
  }, [load, week]);

  useEffect(() => {
    function closeMenus(event) {
      if (event.target.closest?.(".menu")) {
        document.querySelectorAll(".ops-v2 .menu[open]").forEach((menu) => {
          if (!menu.contains(event.target)) menu.removeAttribute("open");
        });
        if (event.target.closest(".menu button")) {
          window.setTimeout(() => {
            document.querySelectorAll(".ops-v2 .menu[open]").forEach((menu) => menu.removeAttribute("open"));
          }, 0);
        }
        return;
      }
      document.querySelectorAll(".ops-v2 .menu[open]").forEach((menu) => menu.removeAttribute("open"));
    }
    document.addEventListener("mousedown", closeMenus);
    return () => document.removeEventListener("mousedown", closeMenus);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (full) root.setAttribute("data-ops-planner-fullscreen", "1");
    else root.removeAttribute("data-ops-planner-fullscreen");
    return () => root.removeAttribute("data-ops-planner-fullscreen");
  }, [full]);

  useLayoutEffect(() => {
    const mem = fullscreenScroll.current;
    if (!mem) return undefined;
    const restore = () => applyFullscreenScroll();
    restore();
    const frame = window.requestAnimationFrame(restore);
    return () => window.cancelAnimationFrame(frame);
  }, [full]);

  function applyFullscreenScroll() {
    const mem = fullscreenScroll.current;
    if (!mem) return;
    const board = document.querySelector(".ops-v2 .board");
    const week = document.querySelector('.ops-v2 [aria-label="Week schedule"]');
    if (board) {
      board.scrollLeft = mem.x;
      board.scrollTop = mem.y;
    }
    if (week) {
      week.scrollLeft = mem.weekX;
      week.scrollTop = mem.weekY;
    }
  }

  function toggleFull() {
    if (!full) {
      const board = document.querySelector(".ops-v2 .board");
      const week = document.querySelector('.ops-v2 [aria-label="Week schedule"]');
      fullscreenScroll.current = {
        x: board?.scrollLeft || 0,
        y: board?.scrollTop || 0,
        weekX: week?.scrollLeft || 0,
        weekY: week?.scrollTop || 0,
      };
    }
    setFull((value) => !value);
    window.requestAnimationFrame(() => window.requestAnimationFrame(applyFullscreenScroll));
    window.setTimeout(applyFullscreenScroll, 80);
  }

  useEffect(() => {
    function onKey(event) {
      const cmd = commandRef.current;
      if (!cmd || cmd.blocked) return;
      const tag = String(event.target?.tagName || "");
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target?.isContentEditable) return;
      const meta = event.metaKey || event.ctrlKey;
      const key = event.key.toLowerCase();
      const chosen = cmd.entries.find((entry) => shiftKey(entry) === cmd.selectedKey);
      if (meta && key === "z" && !event.shiftKey) {
        event.preventDefault();
        cmd.undoDraft();
      } else if (meta && (key === "y" || (key === "z" && event.shiftKey))) {
        event.preventDefault();
        cmd.redoDraft();
      } else if (meta && key === "c" && chosen) {
        event.preventDefault();
        cmd.copyShift(chosen);
      } else if (meta && key === "v" && cmd.clipboard) {
        event.preventDefault();
        cmd.pasteShift(
          chosen ? Number(chosen.user_id) : cmd.employees[0]?.user_id,
          chosen ? Number(chosen.day_of_week) : cmd.day,
        );
      } else if ((event.key === "Delete" || event.key === "Backspace") && chosen) {
        event.preventDefault();
        cmd.removeShift(chosen);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const employees = payload?.employees || [];
  const loadedEntries = useMemo(() => (payload?.entries || []).map(entryShift), [payload]);
  const loadedRequirements = payload?.planner?.staffing_requirements || [];
  const loadedTasks = payload?.daily_responsibilities || [];
  const entries = draftBundle ? draftBundle.entries : loadedEntries;
  const requirements = draftBundle ? draftBundle.requirements : loadedRequirements;
  const responsibilities = draftBundle ? draftBundle.tasks : loadedTasks;
  useEffect(() => {
    const monday = payload?.planner?.week_monday || "";
    if (monday && monday !== seenWeekRef.current) {
      seenWeekRef.current = monday;
      setDraftBundle(null);
      setHistory([]);
      setFuture([]);
      setSelectedKey("");
      setEditorOpen(false);
      setScopeOutcome("");
    }
  }, [payload]);
  const visibleEntries = entriesForPeriod(entries, { mode, day });
  const planner = payload?.planner || {};
  const period = periodLabel(mode, payload?.week_label || week, DAY_NAMES[day]);

  function rowsFor(list) {
    return list.map((entry) => {
      const person = employees.find((employee) => Number(employee.user_id) === Number(entry.user_id));
      const slot = (entry.break_slots || []).map((item) => `${item.start_time}–${item.end_time}${item.timed === false ? " untimed" : ""}`).join("; ");
      const breaks = slot || (Number(entry.break_minutes) > 0 ? `${entry.break_minutes} min, no clock time` : "");
      return {
        employee: person?.display_name || `Employee ${entry.user_id}`,
        day: DAY_NAMES[entry.day_of_week],
        start: entry.start_time,
        end: entry.end_time,
        role: entry.role,
        breaks,
        tasks: "",
        when: `${DAY_NAMES[entry.day_of_week]} ${entry.start_time}–${entry.end_time}`,
        detail: `${entry.role} ${breaks}`.trim(),
        name: person?.display_name || `Employee ${entry.user_id}`,
      };
    });
  }

  async function saveFlags(next) {
    const response = await api("/operations-planner/v2/settings", { method: "PUT", data: next });
    setFlags(response.data.flags);
    await load(week);
  }

  function queueChange(command) {
    setScope("this_week");
    setPublishedChoice(null);
    setExceptionChoice(null);
    setLaterChoice(null);
    setStopTemplate(false);
    setPending({ command });
    setError("");
  }

  function currentBundle() {
    return { entries, requirements, tasks: responsibilities };
  }

  function bundleSignature(bundle) {
    const source = bundle || { entries: loadedEntries, requirements: loadedRequirements, tasks: loadedTasks };
    return JSON.stringify({
      entries: source.entries,
      requirements: source.requirements,
      tasks: source.tasks,
    });
  }

  function withoutUntouched(bundle) {
    if (!bundle?.entries?.some(untouchedAdd)) return bundle;
    return { ...bundle, entries: bundle.entries.filter((entry) => !untouchedAdd(entry)) };
  }

  function releaseUntouchedAdds() {
    if (!draftBundle?.entries?.some(untouchedAdd)) return;
    let nextHistory = history.map((item) => withoutUntouched(item));
    const nextFuture = future.map((item) => withoutUntouched(item));
    let nextDraft = withoutUntouched(draftBundle);
    while (nextHistory.length && bundleSignature(nextDraft) === bundleSignature(nextHistory[nextHistory.length - 1])) {
      nextHistory = nextHistory.slice(0, -1);
    }
    if (bundleSignature(nextDraft) === bundleSignature(null)) nextDraft = null;
    setHistory(nextHistory);
    setFuture(nextFuture);
    setDraftBundle(nextDraft);
    if (!nextDraft) setNotice("");
  }

  function applyHistory(step, label) {
    setHistory(step.history);
    setFuture(step.future);
    setDraftBundle(step.draft);
    if (label) setNotice(label);
    setScopeOutcome("");
    setError("");
  }

  function applyDraft(next, label) {
    const patch = Array.isArray(next) ? { entries: next } : next;
    const current = currentBundle();
    applyHistory(
      recordDraft(history, future, draftBundle ? current : null, { ...current, ...patch }),
      label || "Draft updated. Nothing is saved.",
    );
  }

  function undoDraft() {
    if (!history.length) return;
    applyHistory(undoDraftHistory(history, future, draftBundle), "Undid the last draft change.");
  }

  function redoDraft() {
    if (!future.length) return;
    applyHistory(redoDraftHistory(history, future, draftBundle), "Redid the draft change.");
  }

  function discardDraft() {
    setDraftBundle(null);
    setHistory([]);
    setFuture([]);
    setPending(null);
    setSelectedKey("");
    setEditorOpen(false);
    setNotice("");
  }

  function navigateWeek(next) {
    invalidateWeekLoad();
    setError("");
    setWeek(next);
  }

  function requestWeek(next) {
    if (snapshot || saving || savingRef.current) return;
    if (!next || next === (week || planner.week_monday || "")) return;
    if (draftBundle) {
      setLeavePrompt(next);
      return;
    }
    navigateWeek(next);
  }

  function openEditor(entry) {
    if (!entry) return;
    releaseUntouchedAdds();
    setSelectedKey(shiftKey(entry));
    setDay(Number(entry.day_of_week));
    setEditorOpen(true);
  }

  function closeEditor() {
    setEditorOpen(false);
    releaseUntouchedAdds();
  }

  function reviewBundle(kind) {
    if (kind === "requirements") {
      queueChange({ action: "save_staffing_requirements", requirements });
      return;
    }
    queueChange({
      action: "assign_tasks",
      tasks: responsibilities.filter((task) => task.draft || task.remove || task.changed),
    });
  }

  function reviewDraft(options = {}) {
    const closeAfter = Boolean(options.closeAfter);
    const taskPayload = responsibilities.filter((task) => task.draft || task.remove || task.changed);
    const issues = [
      ...draftSaveIssues(loadedEntries, entries, taskPayload, employees),
      ...(draftFieldsRef.current?.() || []),
    ];
    if (issues.length) {
      setConflict("");
      setNotice("");
      setError(`${issues.join(" ")} Nothing was saved. Your draft is still here.`);
      return;
    }
    const working = entries.filter((entry) => !untouchedAdd(entry)).map((entry) => {
      const shift = { ...entry };
      delete shift.initialRoleInheritsShift;
      return shift;
    });
    if (working.length !== entries.length) releaseUntouchedAdds();
    const operations = draftOperations(loadedEntries, working);
    const tasks = taskChanges(loadedTasks, responsibilities);
    const staffing = staffingChanges(loadedRequirements, requirements);
    if (!operations.length && !tasks.length && !staffing.length) {
      setDraftBundle(null);
      setHistory([]);
      setFuture([]);
      setError("");
      if (closeAfter) setEditorOpen(false);
      setNotice("Nothing in this draft is different from the saved week.");
      return;
    }
    const decision = scopeDecision(loadedEntries, working, planner.recurring_cells || []);
    const command = {
      action: "apply_shift_set",
      operations,
      scopeMode: operations.length ? "choice" : "this_week_only",
      recordException: decision.recurring,
      scopeReason: decision.reason,
      cells: patternCells(loadedEntries, working),
      lines: reviewLines(loadedEntries, working, employees),
      taskLines: tasks,
      taskPayload,
      staffingLines: staffing,
      hoursBefore: laborComparison(loadedEntries, employees),
      hoursAfter: laborComparison(working, employees),
    };
    if (command.scopeMode !== "choice") {
      send("/operations-planner/v2/apply", command, { closeAfter, baseline: loadedEntries });
      return;
    }
    setScope("this_week");
    setSelectedWeeks([]);
    setPublishedChoice(null);
    setExceptionChoice(null);
    setLaterChoice(null);
    setStopTemplate(false);
    setPending({ command, closeAfter });
    setError("");
  }

  function moveDraft(entry, userId, dayOfWeek) {
    const next = { ...relocateShift(entry, entry.start_time, Number(dayOfWeek)), user_id: Number(userId) };
    applyDraft(entries.map((item) => (shiftKey(item) === shiftKey(entry) ? next : item)), "Moved the shift in the draft. Not saved.");
    setSelectedKey(shiftKey(next));
  }

  function runCopy(job) {
    if (!job) return;
    if (job.kind === "shift") {
      const id = `draft-${Date.now()}`;
      applyDraft([...entries, copiedShift(job.entry, { userId: job.userId, dayOfWeek: job.toDay ?? job.day, id })], "Copied the shift into the draft. Not saved.");
      setSelectedKey(id);
    } else if (job.kind === "employee-day") {
      applyDraft(copyEmployeeDay(entries, job.userId, job.fromDay, job.toDay), "Copied that employee's day. Not saved.");
    } else if (job.kind === "employee-week") {
      applyDraft(copyEmployeeWeek(entries, job.userId, job.toUser), "Copied that employee's week onto another employee. Tasks were not copied. Not saved.");
    } else if (job.kind === "day") {
      applyDraft(copyDay(entries, job.fromDay, job.toDay), "Copied the day. Tasks were not copied. Not saved.");
    }
    setCopyJob(null);
  }

  function openScheduleCopy() {
    if (draftBundle) {
      setError("Save or discard this week's draft before copying the saved schedule.");
      return;
    }
    if (!snapshot && !weekPending && planner.week_monday) {
      setError("");
      setCopyJob({ kind: "week", source: planner.week_monday });
    }
  }

  function addShift(userId, dayOfWeek) {
    const id = `draft-${Date.now()}`;
    const schedulable = employees.filter((employee) => employee.assignable !== false);
    const chosen = Number(userId) || schedulable[0]?.user_id;
    const chosenDay = Number.isFinite(Number(dayOfWeek)) ? Number(dayOfWeek) : day;
    if (!chosen) {
      setError("Choose an employee before adding a shift.");
      return;
    }
    const kept = entries.filter((entry) => !untouchedAdd(entry));
    const openEnded = payload?.display?.org_settings?.planner_shift_end_default === "flexible";
    applyDraft([...kept, {
      id,
      user_id: chosen,
      day_of_week: chosenDay,
      start_time: "",
      end_time: "",
      flexible_end: openEnded,
      role: "",
      break_minutes: 0,
      break_slots: [],
      role_assignments: [],
    }], openEnded ? "Added a draft shift with no fixed end. Not saved." : "Added a draft shift. Not saved.");
    setSelectedKey(String(id));
    setDay(chosenDay);
    setEditorOpen(true);
  }

  async function saveShiftEndDefault(value) {
    const next = value === "flexible" ? "flexible" : "fixed";
    try {
      await api("/rinse/shift-analysis/weekly-schedule/display-settings", {
        method: "PUT",
        data: { planner_shift_end_default: next },
      });
      setNotice(next === "flexible"
        ? "New shifts have no fixed end time. Saved schedules were not changed."
        : "New shifts use a fixed end time. Saved schedules were not changed.");
      await reloadWeek();
    } catch (err) {
      setError(err.response?.data?.error || err.message || "Could not save the shift end default.");
    }
  }

  function copyShift(entry) {
    if (!entry) return;
    setClipboard({ ...entry });
    setNotice(`Copied ${entry.role || "shift"} ${String(entry.start_time).slice(0, 5)}–${String(entry.end_time).slice(0, 5)}. Paste places a new draft shift. Copy image is a picture of the schedule, not this shift.`);
  }

  function pasteShift(userId, dayOfWeek) {
    if (!clipboard) return;
    const id = `draft-${Date.now()}`;
    applyDraft([...entries, {
      ...clipboard,
      id,
      user_id: Number(userId) || clipboard.user_id,
      day_of_week: Number.isFinite(Number(dayOfWeek)) ? Number(dayOfWeek) : clipboard.day_of_week,
    }], "Pasted a draft copy. Not saved.");
    setSelectedKey(String(id));
  }

  function duplicateShift(entry) {
    const index = DAY_ORDER.indexOf(Number(entry.day_of_week));
    const nextDay = DAY_ORDER[(index + 1) % DAY_ORDER.length];
    setCopyJob({ kind: "shift", entry, userId: Number(entry.user_id), fromDay: Number(entry.day_of_week), toDay: nextDay, toUser: Number(entry.user_id), target: shiftIso(week, 7) });
  }

  function splitShift(entry) {
    const halves = splitHalves(entry);
    if (!halves) {
      setNotice("This shift is too short to split.");
      return;
    }
    const second = { ...halves.second, id: `draft-${Date.now()}` };
    applyDraft(
      entries.flatMap((item) => (shiftKey(item) === shiftKey(entry) ? [halves.first, second] : [item])),
      "Split the shift in the draft. Both halves are saved together.",
    );
    setSelectedKey(shiftKey(halves.first));
  }

  function removeShift(entry) {
    applyDraft(entries.filter((item) => shiftKey(item) !== shiftKey(entry)), "Removed the shift from the draft. Not saved.");
    setSelectedKey("");
    setEditorOpen(false);
    setShiftRemoval(null);
  }

  function reloadWeek() {
    setConflict("");
    setError("");
    setNotice("");
    setPending(null);
    discardDraft();
    load(week);
  }

  function settlePersistedTasks(loaded, removedIds, savedNotice) {
    const baseline = {
      entries: (loaded?.entries || []).map(entryShift),
      requirements: loaded?.planner?.staffing_requirements || [],
      tasks: loaded?.daily_responsibilities || [],
    };
    if (!draftBundle) {
      setNotice(savedNotice);
      setError("");
      return;
    }
    const refreshed = (bundle) => refreshPlannerTaskDraft(bundle, baseline.tasks, removedIds);
    const next = refreshed(draftBundle);
    const nextHistory = history.map(refreshed);
    const nextFuture = future.map(refreshed);
    if (draftIsUnchanged(baseline, next)) {
      setDraftBundle(null);
      setHistory([]);
      setFuture([]);
      setNotice(savedNotice);
      setError("");
      return;
    }
    setDraftBundle(next);
    setHistory(nextHistory);
    setFuture(nextFuture);
    setNotice(`${savedNotice} Other unsaved changes are still in this draft.`);
    setError("");
  }

  async function saveRecurrence(body) {
    const occurrence = Boolean(body?.occurrence);
    const response = await api(occurrence ? "/operations-planner/v2/task-recurrence/occurrence" : "/operations-planner/v2/task-recurrence", {
      method: "POST",
      data: body,
      validateStatus: () => true,
    });
    if (response.status >= 400) {
      const error = response.data?.error || (body?.preview ? "The recurring change could not be checked." : "The recurring assignment was not saved.");
      if (!body?.preview) setError(error);
      return { ...response.data, ok: false, error };
    }
    if (body?.preview) return response.data;
    const savedNotice = recurrenceSavedNotice(body?.action)
      || (occurrence
        ? "Updated the recurring assignment. Completed work was left in history."
        : "Saved the recurring assignment. Other task definitions were left unchanged.");
    const beforeTasks = responsibilities;
    try {
      const loaded = await load(week, { refreshFlags: false });
      if (!loaded) throw new Error("Could not reload the assigned tasks.");
      const removed = removedTaskIds(beforeTasks, loaded?.daily_responsibilities || [], response.data?.remove_ids);
      settlePersistedTasks(loaded, removed, savedNotice);
    } catch {
      setNotice(`${savedNotice} Reload the page if this week does not show it yet.`);
    }
    return response.data;
  }

  function tasksKept(data, payload) {
    const saved = data?.daily_responsibilities || [];
    const creates = (payload || []).filter((task) => task.draft && !task.remove);
    const updates = (payload || []).filter((task) => task.changed && !task.draft && !task.remove);
    const removals = (payload || []).filter((task) => task.remove && !task.draft && task.id);
    if (removals.some((task) => saved.some((row) => String(row.id) === String(task.id)))) return false;
    return [...creates, ...updates].every((task) => saved.some((row) => (
      Number(row.user_id) === Number(task.user_id)
      && Number(row.day_of_week) === Number(task.day_of_week)
      && String(row.role) === String(task.role)
      && (task.timing_mode !== "specific_time" || (
        String(row.start_time || "").slice(0, 5) === String(task.start_time || "").slice(0, 5)
        && String(row.end_time || "").slice(0, 5) === String(task.end_time || "").slice(0, 5)
      ))
      && (task.timing_mode === "specific_time"
        ? true
        : (row.estimated_minutes == null || row.estimated_minutes === "" ? null : Number(row.estimated_minutes))
          === (task.estimated_minutes == null || task.estimated_minutes === "" ? null : Number(task.estimated_minutes)))
    )));
  }

  function serverKept(data, operations, baseline = loadedEntries) {
    return operationsWereSaved(data?.entries, operations, baseline);
  }

  async function send(path, command = pending?.command, { closeAfter = Boolean(pending?.closeAfter), baseline = loadedEntries } = {}) {
    if (snapshot) {
      setError("This snapshot does not write. Cancel restores the loaded week.");
      return;
    }
    if (!command) {
      setError("There is no save ready. Change the week, then save again.");
      return;
    }
    if (savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setNotice("");
    setScopeOutcome("");
    const action = command.action;
    let committedScope = "";
    try {
    if (action === "save_staffing_requirements" || action === "assign_tasks") {
      const target = action === "save_staffing_requirements"
        ? { path: "/operations-planner/v2/staffing-requirements", method: "PUT", data: { requirements: command.requirements } }
        : {
          path: "/operations-planner/v2/task-assignments",
          method: "POST",
          data: {
            week_start: week,
            tasks: (command.tasks || []).filter((task) => task.draft && !task.remove),
            updates: (command.tasks || []).filter((task) => task.changed && !task.draft && !task.remove && task.id),
            removals: (command.tasks || []).filter((task) => task.remove && !task.draft && task.id).map((task) => task.id),
          },
        };
      const response = await api(target.path, { method: target.method, data: target.data, validateStatus: () => true });
      const outcome = interpretSaveResponse(response.status, response.data);
      if (!outcome.saved) {
        setNotice("");
        setError(explainSaveError(outcome.error || "This save did not go through."));
        setConflict(outcome.conflict || "");
        return;
      }
      setConflict("");
      const reloadedTasks = await load(week, { refreshFlags: false });
      if (action === "assign_tasks" && !tasksKept(reloadedTasks, command.tasks || [])) {
        setNotice("");
        setError("The server task list does not match this edit. Your draft is still here.");
        setConflict("tasks");
        return;
      }
      setDraftBundle(null);
      setHistory([]);
      setFuture([]);
      setPending(null);
      setNotice(action === "assign_tasks"
        ? `Saved ${response.data.inserted || 0} assignment${response.data.inserted === 1 ? "" : "s"}. Completed records were left as stored.`
        : "Saved the staffing requirements.");
      return;
    }
    const requestedScope = command.scopeMode === "choice" ? (scope || "this_week") : "this_week";
    if (action === "apply_shift_set" && requestedScope !== "this_week" && command.scopeMode !== "choice") {
      setNotice("");
      setError(command.scopeReason || "This save stays on this week.");
      return;
    }
    const operations = command.operations || [];
    const exceptionThisWeek = Boolean(command.recordException) && requestedScope === "this_week";
    const scoped = action === "apply_shift_set" && requestedScope !== "this_week" && operations.length;
    const scopedPreview = scoped && pending?.preview?.preview?.token;
    const repeating = action === "apply_shift_set" && exceptionThisWeek && operations.length;
    const body = {
      ...(scoped ? {
        action: "apply_scoped_shift_set", cells: command.cells,
        preview: !scopedPreview, preview_token: scopedPreview || undefined,
        conflict_choices: pending?.choices || {},
      } : repeating ? { action: "apply_cell_scopes", cells: command.cells } : command),
      scope: requestedScope,
      week_start: week,
      anchor: week,
      expected_schedule_token: payload?.planner?.schedule_token,
      selected_weeks: selectedWeeks,
      include_published: publishedChoice,
      replace_exceptions: exceptionChoice,
      replace_later_patterns: laterChoice,
      stop_legacy_template: stopTemplate,
    };
    let response = { status: 200, data: { ok: true } };
    if (operations.length) {
      response = await api(path, { method: "POST", data: body, validateStatus: () => true });
      if (scoped && (body.preview || !response.data?.ok)) {
        const samePreview = scopedPreview && response.data?.preview?.token === scopedPreview;
        setPending({ command, closeAfter, preview: response.data?.preview ? response.data : null, choices: samePreview ? pending.choices : {} });
        setError(body.preview && response.data?.ok ? "" : explainSaveError(response.data?.error));
        if (response.data?.code === "schedule_changed") setConflict("schedule_changed");
        return;
      }
      const outcome = interpretSaveResponse(response.status, response.data);
      if (outcome.confirm) {
        setPending({ command, closeAfter, preview: response.data });
        setNotice("");
        setError("");
        return;
      }
      if (!outcome.saved) {
        setPending(null);
        setNotice("");
        setError(explainSaveError(outcome.error));
        setConflict(outcome.conflict || "conflict");
        return;
      }
      if (scoped) {
        committedScope = scopedSaveNotice(response.data);
        setScopeOutcome(committedScope);
      }
    }
    const taskPayload = command.taskPayload || [];
    if (taskPayload.length) {
      const taskResponse = await api("/operations-planner/v2/task-assignments", {
        method: "POST",
        data: {
          week_start: week,
          tasks: taskPayload.filter((task) => task.draft && !task.remove),
          updates: taskPayload.filter((task) => task.changed && !task.draft && !task.remove && task.id),
          removals: taskPayload.filter((task) => task.remove && !task.draft && task.id).map((task) => task.id),
        },
        validateStatus: () => true,
      });
      if (taskResponse.status >= 400 || taskResponse.data?.ok === false) {
        setPending(null);
        const refreshed = committedScope ? await load(week, { refreshFlags: false }) : null;
        if (refreshed) {
          setDraftBundle({ entries: (refreshed.entries || []).map(entryShift), requirements, tasks: responsibilities });
          setHistory([]);
          setFuture([]);
        }
        setError(`${taskResponse.data?.error || "The task assignments were not saved."} ${committedScope ? "Your task changes are still in the draft." : ""}`);
        setConflict("tasks");
        return;
      }
    }
    const reloaded = await load(week, { refreshFlags: false });
    if (taskPayload.length && !tasksKept(reloaded, taskPayload)) {
      setPending(null);
      setError("The server task list does not match this edit. Your draft is still here.");
      setConflict("tasks");
      return;
    }
    const kept = serverKept(reloaded, operations, baseline);
    const wroteSource = !scoped || response.data.current_week_saved;
    if (operations.length && wroteSource && !kept.ok && !response.data?.skipped_weeks?.includes(week)) {
      const days = [...new Set(kept.missing.map((op) => DAY_NAMES[Number(op.day_of_week)] || "A shift"))];
      setPending(null);
      if (!committedScope) setNotice("");
      setError(`${days.join(", ")} did not come back on the saved week. Your draft is still here. Reload only if you want to discard it.`);
      setConflict("mismatch");
      return;
    }
    setDraftBundle(null);
    setHistory([]);
    setFuture([]);
    setPending(null);
    setConflict("");
    setError("");
    if (closeAfter) {
      setEditorOpen(false);
    } else if (editorOpen) {
      const selectedDraft = entries.find((entry) => shiftKey(entry) === selectedKey);
      const nextKey = selectionAfterSave(selectedDraft, reloaded?.entries, wroteSource);
      setSelectedKey(nextKey);
      if (!nextKey) setEditorOpen(false);
    }
    if (!scoped) setNotice(response.data?.republish_required?.length ? "Saved. Published weeks went back to draft and need approval." : "Saved.");
    } catch (failure) {
      if (committedScope) {
        setPending(null);
      }
      setError(committedScope
        ? "The shift save committed, but the follow-up could not be verified. Reload the week before retrying."
        : failure.response?.data?.error || failure.message || "Could not verify the save. Your draft is still here.");
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  function targetsFor(userId) {
    const ids = pickedEmployees.map(Number).filter(Boolean);
    if (!ids.includes(Number(userId))) ids.unshift(Number(userId));
    return ids;
  }

  function onDrop(event, userId, dayOfWeek) {
    event.preventDefault();
    if (!drag?.shift) return;
    if (drag.kind && !["move", "timeline"].includes(drag.kind)) {
      const lane = event.currentTarget.querySelector?.(".ops-lane")?.getBoundingClientRect() || event.currentTarget.getBoundingClientRect();
      const minutes = pointerToMinutes(event.clientX, lane);
      if (minutes != null) resizeEntry(drag.shift, drag.kind, minutes, drag.index || 0);
      setDrag(null);
      setDragPreview("");
      return;
    }
    const copy = event.altKey || drag.copy;
    const lane = event.currentTarget.getBoundingClientRect();
    const minutes = pointerToMinutes(event.clientX, lane);
    const startTime = drag.kind === "timeline" && minutes != null ? minutesToClock(minutes) : drag.shift.start_time;
    const next = drag.shift.flexible_end ? relocateShift(drag.shift, startTime, dayOfWeek) : movedShift(drag.shift, { dayOfWeek, startTime });
    const userIds = copy ? targetsFor(userId) : [Number(userId)];
    queueChange({
      action: copy ? "copy" : "move",
      user_id: Number(userId),
      user_ids: userIds,
      from_user_id: drag.shift.user_id,
      from_day_of_week: drag.shift.day_of_week,
      day_of_week: dayOfWeek,
      previous_shift: drag.shift,
      shift: { ...next, user_id: Number(userId) },
    });
    setDrag(null);
    setDragPreview("");
  }

  function resizeEntry(entry, kind, minutes, index = 0) {
    const clock = minutesToClock(minutes);
    if (!clock) return;
    if (kind === "shift-move") {
      const next = entry.flexible_end ? relocateShift(entry, clock) : movedShift(entry, { dayOfWeek: entry.day_of_week, startTime: clock });
      queueChange({
        action: "move",
        user_id: Number(entry.user_id),
        user_ids: [Number(entry.user_id)],
        from_user_id: Number(entry.user_id),
        from_day_of_week: Number(entry.day_of_week),
        day_of_week: Number(entry.day_of_week),
        previous_shift: entry,
        shift: next,
      });
      return;
    }
    const next = {
      ...entry,
      role_assignments: (entry.role_assignments || []).map((item) => ({ ...item })),
      break_slots: (entry.break_slots || []).map((item) => ({ ...item })),
    };
    if (kind === "shift-start") next.start_time = clock;
    if (kind === "shift-end") {
      next.end_time = clock;
      next.flexible_end = false;
    }
    if (kind === "segment-start" || kind === "segment-end") {
      next.role_assignments = next.role_assignments.map((item, itemIndex) => (
        itemIndex === index ? { ...item, [kind === "segment-start" ? "start_time" : "end_time"]: clock } : item
      ));
    }
    if (kind === "break-start" || kind === "break-end") {
      next.break_slots = next.break_slots.map((item, itemIndex) => (
        itemIndex === index ? { ...item, [kind === "break-start" ? "start_time" : "end_time"]: clock } : item
      ));
    }
    editShift(entry, next);
  }

  function editShift(shift, next) {
    queueChange({
      action: "upsert",
      user_id: Number(shift.user_id),
      user_ids: targetsFor(shift.user_id),
      day_of_week: Number(next.day_of_week ?? shift.day_of_week),
      shift: { ...shift, ...next, user_id: Number(shift.user_id) },
    });
  }

  function onDragOver(event) {
    event.preventDefault();
    const board = event.currentTarget.closest(".ops-board");
    if (!board) return;
    const delta = autoScrollDelta(event.clientY, board.getBoundingClientRect());
    if (delta) board.scrollTop += delta;
  }

  const exportRows = rowsFor(visibleEntries);
  const preview = pending?.preview?.preview || pending?.preview;
  const snapshot = Boolean(payload?.snapshot);
  const canSubmitSave = !(saving || snapshot
    || [...conflictsByWeek(preview?.conflicts)].some(([stamp]) => !pending?.choices?.[stamp])
    || (scope === "selected_weeks" && !selectedWeeks.length)
    || (Boolean(preview?.token) && planner.legacy_template && !stopTemplate));
  const labor = laborComparison(entries, employees);
  const breakTotals = breakAccounting(entries);
  const scheduledCount = new Set(entries.map((entry) => Number(entry.user_id))).size;
  const flexibleCount = entries.filter((entry) => entry.flexible_end).length;
  const unsplitCount = entries.filter((entry) => !entry.flexible_end && !asList(entry.role_assignments).length).length;
  const coverageLabel = loadedRequirements.length ? "Set" : "Not set";
  const statusName = snapshot ? "snapshot" : (planner.status || "draft");
  const unpublishedChanges = Boolean(planner.unpublished_changes);
  const displayStatus = unpublishedChanges ? "unpublished" : statusName;
  const badgeLabel = snapshot ? "Published snapshot" : statusName === "published" && !unpublishedChanges ? "Published" : "Draft";
  const monday = week || planner.week_monday || "";
  const loadedMonday = planner.week_monday || "";
  const weekPending = Boolean(week && loadedMonday && week !== loadedMonday);
  commandRef.current = {
    undoDraft,
    redoDraft,
    copyShift,
    pasteShift,
    removeShift,
    entries,
    selectedKey,
    clipboard,
    employees,
    day,
    blocked: Boolean(pending || copyJob || lifecycle || leavePrompt || pinOpen || shareOpen || shiftRemoval || snapshot),
  };

  const selectedEntry = entries.find((entry) => shiftKey(entry) === selectedKey);
  const primary = lens === "tasks"
    ? { label: "Assign task", run: () => setAssignNonce((value) => value + 1) }
    : lens === "breaks"
      ? {
        label: "Add break",
        run: () => {
          if (!selectedEntry) {
            setNotice("Select a shift, then add the break on that shift.");
            return;
          }
          openEditor(selectedEntry);
        },
      }
      : lens === "coverage"
        ? null
        : { label: "Add shift", run: () => addShift(employees[0]?.user_id, mode === "day" ? day : 1) };

  function scheduleFor(employee) {
    return employeeWeekModel({
      employeeName: employee?.display_name || "Employee",
      orgName: companyDisplayName(user?.organization_name),
      locale,
      weekStart: monday,
      status: displayStatus,
      publishedRevision: planner.published_revision,
      entries: entries.filter((entry) => Number(entry.user_id) === Number(employee?.user_id)),
      tasks: responsibilities.filter((task) => Number(task.user_id) === Number(employee?.user_id) && !task.remove),
      roleChoices: payload?.role_catalog || planner.role_choices,
      includeTasks: shareTasks,
      includeBreaks: shareBreaks,
    });
  }

  function openPrint(html) {
    const popup = window.open("", "_blank");
    if (!popup) {
      setNotice("Allow pop-ups to print the schedule.");
      return;
    }
    popup.document.write(html);
    popup.document.close();
    popup.focus();
    popup.print();
  }

  return (
    <div className={`ops-planner ops-v2 ${full ? "fullscreen" : ""}`}>
      <header className="top">
        <div className="planner-bar">
        <div className="brand">
          <span className="mark" aria-hidden="true">
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none"><path d="M2 6.5 4.5 9 10 3" stroke="white" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </span>
          <strong>Operations Planner</strong>
          <em>{companyDisplayName(user?.organization_name)}</em>
        </div>
        <div className="when-week">
          <button type="button" aria-label="Previous week" disabled={snapshot} onClick={() => requestWeek(shiftIso(monday, -7))}>‹</button>
          <span>{payload?.week_label || period}</span>
          <button type="button" aria-label="Next week" disabled={snapshot} onClick={() => requestWeek(shiftIso(monday, 7))}>›</button>
          <button type="button" disabled={snapshot} onClick={() => requestWeek(easternMonday())}>Today</button>
        </div>
        <span className={`status-pill ${unpublishedChanges ? "unpublished" : statusName}`}>{payload && !weekPending ? badgeLabel : "Loading week…"}</span>
        <div className="spacer" />
        <button type="button" className="btn primary" disabled={!draftBundle || saving || snapshot} onClick={() => reviewDraft()}>{saving ? "Saving…" : "Save draft"}</button>
        <details className="menu">
          <summary>Review</summary>
          <div className="menu-panel" onClick={(event) => { if (event.target.closest("button")) event.currentTarget.closest("details")?.removeAttribute("open"); }}>
            <p className="menu-note">Save draft writes this week. Approve marks a saved draft ready. Publish is what employees can see.</p>
            {!weekPending && payload ? <p className="menu-note">
              Saved status: {statusName}. {planner.revision ? `Working revision ${planner.revision}. ` : ""}
              {planner.published_revision != null ? `Published revision ${planner.published_revision}.` : "No published revision."}
            </p> : null}
            {draftBundle ? <p className="menu-note">Save your changes before approving or publishing.</p> : null}
            <button type="button" disabled={!payload || weekPending || saving || draftBundle || snapshot || statusName === "approved" || (statusName === "published" && !unpublishedChanges)} onClick={() => setLifecycle("approve")}>Approve week</button>
            <button type="button" disabled={!payload || weekPending || saving || draftBundle || snapshot || statusName !== "approved"} onClick={() => setLifecycle("publish")}>Publish week</button>
          </div>
        </details>
        <details className="menu">
          <summary>Share</summary>
          <div className="menu-panel" onClick={(event) => { if (event.target.closest("button")) event.currentTarget.closest("details")?.removeAttribute("open"); }}>
            <p className="menu-note">Employee schedule is a visual week. Print week is the whole team. CSV is the data export.</p>
            <button type="button" disabled={!payload || weekPending} onClick={() => { setShareEmployee(String(selectedEntry?.user_id || employees[0]?.user_id || "")); setShareOpen(true); }}>Employee schedule</button>
            <button type="button" disabled={!payload || weekPending} onClick={() => openPrint(teamScheduleHtml({
              orgName: companyDisplayName(user?.organization_name),
              locale,
              weekStart: monday,
              status: displayStatus,
              publishedRevision: planner.published_revision,
              employees,
              entries,
              tasks: responsibilities,
              roleChoices: payload?.role_catalog || planner.role_choices,
              includeTasks: false,
              includeBreaks: true,
            }))}>Print week</button>
            <button type="button" disabled={!payload || weekPending} onClick={() => download(`schedule-${week || "week"}.csv`, scheduleCsv(exportRows), "text/csv")}>CSV</button>
          </div>
        </details>
        </div>
        <nav className="tabs" aria-label="Planner sections">
          {LENSES.map(([id, label]) => (
            <button key={id} type="button" aria-pressed={lens === id} onClick={() => {
              if (id === "coverage" || id === "tasks" || id === "timeline") {
                const chosen = entries.find((entry) => shiftKey(entry) === selectedKey);
                if (chosen) setDay(Number(chosen.day_of_week));
              }
              setLens(id);
            }}>{label}</button>
          ))}
        </nav>
        <div className="planner-tools">
        <div className="seg" role="group" aria-label="Day or week">
          <button type="button" aria-pressed={mode === "day"} onClick={() => {
            const chosen = entries.find((entry) => shiftKey(entry) === selectedKey);
            if (chosen) setDay(Number(chosen.day_of_week));
            setMode("day");
          }}>Day</button>
          <button type="button" aria-pressed={mode === "week"} onClick={() => setMode("week")}>Week</button>
        </div>
        {mode === "day" ? (
          <div className="days" role="group" aria-label="Day">
            {DAY_ORDER.map((value) => {
              const offset = value === 0 ? 6 : value - 1;
              const date = Number(String(shiftIso(monday, offset)).slice(8, 10));
              return (
                <button key={value} type="button" aria-pressed={day === value} onClick={() => setDay(value)}>
                  {DAY_NAMES[value].slice(0, 3)} {Number.isFinite(date) ? date : ""}
                </button>
              );
            })}
          </div>
        ) : null}
        {primary ? <button type="button" className="btn primary" onClick={primary.run}>{primary.label}</button> : null}
        <details className="menu">
          <summary>More</summary>
          <div className="menu-panel" onClick={(event) => { if (event.target.closest("button")) event.currentTarget.closest("details")?.removeAttribute("open"); }}>
            <button type="button" disabled={snapshot || weekPending || !planner.week_monday} onClick={openScheduleCopy}>Copy Schedule</button>
            <button type="button" onClick={toggleFull}>{full ? "Exit full screen" : "Full screen"}</button>
            <label>Week starting <input aria-label="Week starting" type="date" value={monday} disabled={snapshot} onChange={(event) => requestWeek(event.target.value)} /></label>
            {flags && !flags.manager_pilot ? <button type="button" onClick={() => saveFlags({ manager_pilot: true }).catch((err) => setError(err.response?.data?.error || err.message))}>Enable manager pilot</button> : null}
          </div>
        </details>
        {!snapshot ? <button type="button" className="btn" onClick={() => setPinOpen(true)}>Planner Settings</button> : null}
        </div>
      </header>
      {unpublishedChanges ? (
        <p className="ops-note ops-warn" role="status">
          This working schedule has assignments that are not in the last published revision. Employees will not see them until you publish a new revision.
          <button type="button" className="btn primary" disabled={Boolean(draftBundle || saving || weekPending)} onClick={() => setLifecycle(statusName === "approved" ? "publish" : "approve")}>Review</button>
        </p>
      ) : null}
      {payload && lens === "schedule" ? (
        <details className="warnings">
          <summary>{(breakTotals.unscheduledCount || unsplitCount || labor.overlapHours > 0) ? "Warnings" : "Schedule checks"}</summary>
          <div>
            {flexibleCount && !labor.scheduleGross ? <span>Hours not determined</span> : (
              <>
                <span>{labor.assignmentGross.toFixed(1)}h assignment gross</span>
                <span>{labor.uniqueGross.toFixed(1)}h unique working</span>
                <span>{labor.scheduleGross.toFixed(1)}h schedule gross</span>
                <span>{labor.scheduleNet.toFixed(1)}h schedule net</span>
                <span>{labor.scheduleBreak.toFixed(1)}h breaks</span>
              </>
            )}
            <span>{scheduledCount} scheduled</span>
            <span>Coverage {coverageLabel}</span>
            {flexibleCount ? <span>{flexibleCount === 1 ? "1 shift has" : `${flexibleCount} shifts have`} no fixed end. Those hours are not included.</span> : null}
            {breakTotals.unscheduledCount ? <span>{breakTotals.unscheduledCount} breaks have no clock time</span> : null}
            {unsplitCount ? <span>{unsplitCount} shifts have no role split</span> : null}
            {labor.overlapHours > 0 ? <span>{labor.overlapHours.toFixed(1)}h overlap</span> : null}
          </div>
        </details>
      ) : null}
      {flags === null && !error ? <p className="ops-note">Loading the schedule…</p> : null}
      {error && (!editorOpen || !selectedEntry || lens === "tasks" || weekPending || !payload) ? (
        <p className="ops-note ops-warn" role="alert">
          {error}
          {conflict === "schedule_changed" ? <button type="button" className="btn" onClick={reloadWeek}>Reload week</button> : null}
        </p>
      ) : null}
      {notice ? <p className="ops-note">{notice}</p> : null}
      {scopeOutcome && (!editorOpen || !selectedEntry || lens === "tasks") ? <p className="ops-note" role="status">{scopeOutcome}</p> : null}
      {planner.schedule_copy_conflicts?.some((item) => !item.scoped_shift_save) && !weekPending ? (
        <p className="ops-note ops-warn" role="status">A repeating schedule copy was not applied to this week because an existing schedule or assignment would conflict. Existing records were left unchanged.</p>
      ) : null}
      {planner.schedule_copy_conflicts?.some((item) => item.scoped_shift_save) && !weekPending ? (
        <div className="ops-note ops-warn" role="status">
          A repeating shift could not fill this week. Existing records were left unchanged. This does not undo a saved recurring pattern.
          <ul>{planner.schedule_copy_conflicts.filter((item) => item.scoped_shift_save).map((item) => (
            <li key={`${item.week}-${item.user_id}-${item.day_of_week}`}>
              {item.week} · {employees.find((employee) => Number(employee.user_id) === Number(item.user_id))?.display_name || `Employee ${item.user_id}`}
              {` · ${DAY_NAMES[item.day_of_week]} · ${item.kind === "shift" ? "existing shift" : item.kind.replaceAll("_", " ")}`}
            </li>
          ))}</ul>
        </div>
      ) : null}
      {weekPending ? <p className="ops-note">Loading the schedule…</p> : payload ? (
        <PlannerWorkspace
          lens={lens}
          mode={mode}
          day={day}
          weekStart={monday}
          employees={employees}
          entries={entries}
          tasks={responsibilities}
          requirements={requirements}
          planner={planner}
          selectedKey={selectedKey}
          dirty={Boolean(draftBundle)}
          saving={saving}
          canUndo={history.length > 0}
          canRedo={future.length > 0}
          editorOpen={editorOpen}
          onSelect={setSelectedKey}
          onEdit={openEditor}
          onCloseEditor={closeEditor}
          onCommit={applyDraft}
          onUndo={undoDraft}
          onRedo={redoDraft}
          onDiscard={discardDraft}
          onReview={reviewDraft}
          onReviewBundle={reviewBundle}
          onAdd={addShift}
          onCopy={copyShift}
          onPaste={pasteShift}
          canPaste={Boolean(clipboard)}
          onDuplicate={duplicateShift}
          onSplit={splitShift}
          onRemove={(entry) => setShiftRemoval(entry)}
          assignRequest={assignNonce}
          onOpenDay={(value) => { setLens("schedule"); setDay(Number(value)); }}
          onMode={setMode}
          onDay={setDay}
          weekLabel={payload?.week_label || period}
          orgName={companyDisplayName(user?.organization_name)}
          onNotice={setNotice}
          reviewTasks={reviewTasks}
          onOpenWeek={(value) => requestWeek(value)}
          onSaveRecurrence={saveRecurrence}
          onMove={moveDraft}
          onCopyRequest={(kind, target) => {
            if (kind === "week") {
              openScheduleCopy();
              return;
            }
            const chosen = target?.entry || entries.find((entry) => shiftKey(entry) === selectedKey);
            if (!chosen && kind !== "day") return;
            const fromDay = Number.isFinite(Number(target?.day)) ? Number(target.day) : (chosen ? Number(chosen.day_of_week) : day);
            const userId = Number(target?.userId) || (chosen ? Number(chosen.user_id) : employees[0]?.user_id);
            setCopyJob({
              kind,
              entry: chosen,
              userId,
              fromDay,
              toDay: DAY_ORDER[(DAY_ORDER.indexOf(fromDay) + 1) % 7],
              toUser: employees.find((employee) => Number(employee.user_id) !== Number(userId))?.user_id || "",
            });
          }}
          catalog={payload?.role_catalog || []}
          roleChoices={payload?.planner?.role_choices}
          saveError={error}
          saveNotice={scopeOutcome}
          saveConflict={conflict}
          draftFieldsRef={draftFieldsRef}
          onReload={reloadWeek}
        />
      ) : null}
      {lifecycle && !snapshot ? (
        <div className="ops-dialog-back">
          <form className="ops-dialog" onSubmit={(event) => {
            event.preventDefault();
            if (saving || draftBundle || weekPending) return;
            const path = lifecycle === "approve" ? "/operations-planner/v2/weeks/approve" : "/operations-planner/v2/weeks/publish";
            setSaving(true);
            api(path, { method: "POST", data: { weeks: [monday] } }).then(async () => {
              setLifecycle(null);
              await load(monday);
            }).catch((err) => {
              setLifecycle(null);
              setError(err.response?.data?.error || err.message);
            }).finally(() => setSaving(false));
          }}>
            <h2>{lifecycle === "approve" ? "Approve this week?" : "Publish this week?"}</h2>
            <p>{lifecycle === "approve"
              ? "Approval marks this saved draft ready to publish. Employees still see the last published week."
              : "Publishing stores this approved week as the schedule employees can open. A later draft does not replace it until you publish again."}</p>
            <p>Week of {monday}. Current status {statusName}{planner.revision ? `, revision ${planner.revision}` : ""}. {scheduledCount} scheduled employees. Schedule net {labor.scheduleNet.toFixed(1)} hours.</p>
            <div className="dialog-actions">
              <button type="button" className="btn" onClick={() => setLifecycle(null)}>Cancel</button>
              <button type="submit" className="btn primary">Confirm {lifecycle}</button>
            </div>
          </form>
        </div>
      ) : null}
      {leavePrompt ? (
        <div className="ops-dialog-back">
          <form className="ops-dialog" onSubmit={(event) => {
            event.preventDefault();
            const next = leavePrompt;
            setLeavePrompt("");
            setDraftBundle(null);
            setHistory([]);
            setFuture([]);
            setPending(null);
            setEditorOpen(false);
            navigateWeek(next);
            setNotice("Discarded unsaved edits and opened the other week.");
          }}>
            <h2>Keep the unsaved schedule?</h2>
            <p>This week has edits that are not saved. Opening another week leaves those edits here until you discard them.</p>
            <div className="dialog-actions">
              <button type="button" className="btn" onClick={() => setLeavePrompt("")}>Stay on this week</button>
              <button type="submit" className="btn primary">Discard and switch</button>
            </div>
          </form>
        </div>
      ) : null}
      {shiftRemoval ? (
        <div className="ops-dialog-back">
          <form className="ops-dialog" onSubmit={(event) => { event.preventDefault(); removeShift(shiftRemoval); }}>
            <h2>Remove this shift from the draft?</h2>
            <p>{names(employees, shiftRemoval.user_id)} · {DAY_NAMES[shiftRemoval.day_of_week]} {shiftRemoval.flexible_end ? startsAtLabel(shiftRemoval.start_time, locale) : `${String(shiftRemoval.start_time || "").slice(0, 5)}–${String(shiftRemoval.end_time || "").slice(0, 5)}`}. Nothing is written until you save. Saving then asks which weeks to change. Completed task history is not deleted.</p>
            <div className="dialog-actions">
              <button type="button" className="btn" onClick={() => setShiftRemoval(null)}>Cancel</button>
              <button type="submit" className="btn danger">Remove from draft</button>
            </div>
          </form>
        </div>
      ) : null}
      {shareOpen ? (
        <ShareSchedule
          employees={employees}
          employeeId={shareEmployee}
          onEmployee={setShareEmployee}
          includeTasks={shareTasks}
          includeBreaks={shareBreaks}
          onTasks={setShareTasks}
          onBreaks={setShareBreaks}
          model={scheduleFor(employees.find((employee) => String(employee.user_id) === String(shareEmployee)) || employees[0])}
          onClose={() => setShareOpen(false)}
          onPrint={(model) => openPrint(employeeWeekHtml(model))}
          onPdf={(model) => download(`schedule-${model.employeeName}.pdf`, employeeWeekPdf(model), "application/pdf")}
          onImage={async (model) => {
            const result = await copyCard(employeeWeekSvg(model));
            setNotice(result === "copied" ? "Copied the schedule image." : "Downloaded the schedule image.");
          }}
        />
      ) : null}
      {pinOpen && !snapshot ? (
        <div className="ops-dialog-back">
          <div className="ops-dialog pin-box" role="dialog" aria-modal="true" aria-labelledby="planner-settings-title">
            <h2 id="planner-settings-title">Planner Settings</h2>
            <label>
              Default end time for new shifts
              <select
                aria-label="Default shift end"
                value={payload?.display?.org_settings?.planner_shift_end_default === "flexible" ? "flexible" : "fixed"}
                onChange={(event) => saveShiftEndDefault(event.target.value)}
              >
                <option value="fixed">Fixed end time</option>
                <option value="flexible">No fixed end time</option>
              </select>
            </label>
            <p className="quiet">Applies to new shifts only. Saved schedules are not changed.</p>
            <h3>Employee schedule and hours access</h3>
            <AccessEditor employees={employees} onSaved={() => load(week)} onError={setError} />
            <SchedulingRoleMaintenance api={api} onSaved={() => load(week).catch((err) => setError(err.response?.data?.error || err.message))} />
            {planner.legacy_template ? <p className="ops-warn">The old repeating template is still on. A recurring save will ask to stop it.</p> : null}
            <button type="button" className="btn" onClick={() => setPinOpen(false)}>Close</button>
          </div>
        </div>
      ) : null}
      {copyJob?.kind === "week" ? (
        <PlannerScheduleCopyDialog
          source={copyJob.source}
          nextWeek={shiftIso(copyJob.source, 7)}
          employees={employees}
          onClose={() => setCopyJob(null)}
          onCheck={async (body) => {
            const response = await api("/operations-planner/v2/copy-schedule", { method: "POST", data: body, validateStatus: () => true });
            return response.data;
          }}
          onCopied={(result) => {
            setCopyJob(null);
            setNotice(result.future
              ? `Saved a repeating schedule starting ${result.weeks[0]}. Nothing was published.`
              : `Copied the schedule to ${result.weeks.join(", ")}. Nothing was published.`);
          }}
        />
      ) : copyJob ? (
        <div className="ops-dialog-back">
          <form className="ops-dialog" onSubmit={(event) => { event.preventDefault(); runCopy(copyJob); }}>
            <h2>{copyJob.kind === "day" ? "Copy this day" : copyJob.kind === "employee-week" ? "Copy this employee's week" : copyJob.kind === "employee-day" ? "Copy this employee's day" : "Duplicate this shift"}</h2>
            <p>The copy stays in the draft. Completed tasks and pay records are not copied. Nothing is written until you save changes.</p>
            {copyJob.kind !== "day" ? (
              <label>Employee
                <select aria-label="Copy target employee" value={String(copyJob.kind === "employee-week" ? copyJob.toUser : copyJob.userId)} onChange={(event) => setCopyJob({ ...copyJob, userId: Number(event.target.value), toUser: Number(event.target.value) })}>
                  {employees.filter((employee) => employee.assignable !== false).map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
                </select>
              </label>
            ) : null}
            {copyJob.kind !== "employee-week" ? (
              <label>Day
                <select aria-label="Copy target day" value={String(copyJob.toDay)} onChange={(event) => setCopyJob({ ...copyJob, toDay: Number(event.target.value), day: Number(event.target.value) })}>
                  {DAY_ORDER.map((value) => <option key={value} value={value}>{DAY_NAMES[value]}</option>)}
                </select>
              </label>
            ) : null}
            <div style={{ display: "flex", gap: 8 }}>
              <button type="submit" className="btn primary">Copy into draft</button>
              <button type="button" className="btn" onClick={() => setCopyJob(null)}>Cancel</button>
            </div>
          </form>
        </div>
      ) : null}
      {pending ? (
        <div className="ops-dialog-back">
          <form className="ops-dialog" role="dialog" aria-modal="true" aria-labelledby="planner-save-title"
            onSubmit={(event) => { event.preventDefault(); if (canSubmitSave) send("/operations-planner/v2/apply"); }}>
            <h2 id="planner-save-title">{pending.command.action === "apply_shift_set" ? "Save which weeks?" : "Save this draft?"}</h2>
            <p>Saving writes the draft. It does not approve or publish the week. Employees keep seeing the last published schedule.</p>
            {pending.command.action === "apply_shift_set" ? null : (
              <p>
                {pending.command.action === "save_staffing_requirements"
                  ? `${(pending.command.requirements || []).length} staffing interval${(pending.command.requirements || []).length === 1 ? "" : "s"}. Hours without an interval stay unconfigured.`
                  : pending.command.action === "assign_tasks"
                    ? `${(pending.command.tasks || []).length} new assignment${(pending.command.tasks || []).length === 1 ? "" : "s"}. Completed records are not rewritten.`
                    : `${pending.command.action} · employee ${pending.command.user_id} · ${DAY_NAMES[pending.command.day_of_week] || ""}`}
              </p>
            )}
            {pending.command.action === "assign_tasks" || pending.command.action === "save_staffing_requirements" ? (
              <ul className="review-list">
                {(pending.command.taskLines || []).map((line, index) => (
                  <li key={`task-${index}`}>{line.kind} · {line.detail}</li>
                ))}
                {(pending.command.staffingLines || []).map((line, index) => (
                  <li key={`staff-${index}`}>{line.detail}</li>
                ))}
              </ul>
            ) : null}
            {snapshot ? <p>Confirm is off for this snapshot. Cancel restores the loaded week, including fields this edit did not change.</p> : null}
            {pending.command.action === "apply_shift_set" && (pending.command.operations || []).length ? (
              <PlannerShiftSaveScope
                scope={scope} weeks={selectedWeeks} earliest={scheduleMonday(easternToday())}
                preview={preview} employees={employees} disabled={saving} choices={pending.choices}
                onChoice={(stamp, choice) => setPending({ ...pending, choices: { ...pending.choices, [stamp]: choice } })}
                onScope={(value) => {
                  setScope(value);
                  setPublishedChoice(null);
                  setExceptionChoice(null);
                  setLaterChoice(null);
                  setPending({ ...pending, preview: null, choices: {} });
                  setError("");
                }}
                onWeeks={(value) => {
                  setSelectedWeeks(value);
                  setPending({ ...pending, preview: null, choices: {} });
                  setError("");
                }}
              />
            ) : <p>This task or staffing change is saved on the week of {week}.</p>}
            {pending.command.taskPayload?.length ? <p>Task edits apply only to the open week. Task recurrence is managed separately.</p> : null}
            {pending.preview?.code === "scope_preview_changed" ? <p role="status">A schedule changed. Review the refreshed preview and confirm again.</p> : null}
            {error ? <p className="ops-warn" role="alert">{error}</p> : null}
            {preview?.shift ? <p>{preview.shift.start_time}–{preview.shift.end_time} · {(preview.shift.roles || []).join(", ")} · {preview.shift.net_hours} net hours</p> : null}
            {preview?.approved_or_published_weeks?.length ? (
              <fieldset>
                <legend>Approved or published weeks: {preview.approved_or_published_weeks.join(", ")}</legend>
                <button type="button" className={publishedChoice === true ? "active" : ""} onClick={() => setPublishedChoice(true)}>Update them and require a new approval</button>
                <button type="button" className={publishedChoice === false ? "active" : ""} onClick={() => setPublishedChoice(false)}>Leave them unchanged</button>
              </fieldset>
            ) : null}
            {preview?.later_pattern_weeks?.length ? (
              <fieldset>
                <legend>A later schedule already starts on {preview.later_pattern_weeks.join(", ")}</legend>
                <button type="button" className={laterChoice === false ? "active" : ""} onClick={() => setLaterChoice(false)}>Keep that later schedule</button>
                <button type="button" className={laterChoice === true ? "active" : ""} onClick={() => setLaterChoice(true)}>Replace that later schedule</button>
              </fieldset>
            ) : null}
            {preview?.exception_weeks?.length ? (
              <fieldset>
                <legend>Weeks with a one-time exception: {preview.exception_weeks.join(", ")}</legend>
                <button type="button" className={exceptionChoice === true ? "active" : ""} onClick={() => setExceptionChoice(true)}>Replace those exceptions</button>
                <button type="button" className={exceptionChoice === false ? "active" : ""} onClick={() => setExceptionChoice(false)}>Keep those exceptions</button>
              </fieldset>
            ) : null}
            {planner.legacy_template && (scope !== "this_week" || pending.command.recordException) ? (
              <label>
                <input type="checkbox" checked={stopTemplate} onChange={(event) => setStopTemplate(event.target.checked)} /> Stop the old template
              </label>
            ) : null}
            <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
              <button type="submit" className="btn primary" disabled={!canSubmitSave}>
                {saving ? "Working…" : scope !== "this_week" && !preview?.token ? "Preview changes" : "Save"}
              </button>
              <button type="button" className="btn" disabled={saving} onClick={() => setPending(null)}>Cancel</button>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}

function ShareSchedule({ employees, employeeId, onEmployee, includeTasks, includeBreaks, onTasks, onBreaks, model, onClose, onPrint, onPdf, onImage }) {
  if (!model) return null;
  const svg = employeeWeekSvg(model);
  return (
    <div className="ops-dialog-back">
      <div className="ops-dialog share-dialog">
        <h2>Employee schedule</h2>
        <p>{model.status} week of {model.weekLabel}. Pay, rates, and personal records are not included.</p>
        <label>Employee
          <select aria-label="Schedule employee" value={String(employeeId || "")} onChange={(event) => onEmployee(event.target.value)}>
            {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
          </select>
        </label>
        <label className="check"><input type="checkbox" checked={includeBreaks} onChange={(event) => onBreaks(event.target.checked)} /> Show timed breaks</label>
        <label className="check"><input type="checkbox" checked={includeTasks} onChange={(event) => onTasks(event.target.checked)} /> Show assigned tasks</label>
        <div className="schedule-preview" dangerouslySetInnerHTML={{ __html: svg.replace(/^<\?xml[^>]*>/, "") }} />
        <div className="dialog-actions">
          <button type="button" className="btn" onClick={onClose}>Close</button>
          <button type="button" className="btn" onClick={() => onPrint(model)}>Print</button>
          <button type="button" className="btn" onClick={() => onPdf(model)}>PDF</button>
          <button type="button" className="btn primary" onClick={() => onImage(model)}>Copy image</button>
        </div>
      </div>
    </div>
  );
}

function AccessEditor({ employees, onSaved, onError }) {
  const [rows, setRows] = useState(null);
  const [query, setQuery] = useState("");
  useEffect(() => {
    let cancel = false;
    api("/operations-planner/v2/employee-access")
      .then((response) => {
        if (!cancel) setRows(response.data.access || []);
      })
      .catch(() => {
        if (!cancel) onError("Employee access could not be loaded.");
      });
    return () => {
      cancel = true;
    };
  }, []);
  const byId = new Map((rows || []).map((row) => [Number(row.user_id), row]));
  const shown = employees.filter((employee) => String(employee.display_name || "").toLowerCase().includes(query.trim().toLowerCase()));

  function save(employee, patch) {
    const current = byId.get(Number(employee.user_id)) || { schedule_enabled: false, hours_enabled: false };
    const next = { ...current, ...patch };
    api(`/operations-planner/v2/employees/${employee.user_id}/access`, {
      method: "PUT",
      data: {
        schedule_enabled: Boolean(next.schedule_enabled),
        hours_enabled: Boolean(next.hours_enabled),
      },
    }).then((response) => {
      setRows((list) => {
        const without = list.filter((row) => Number(row.user_id) !== Number(employee.user_id));
        return [...without, { user_id: Number(employee.user_id), ...response.data.access }];
      });
      onSaved();
    }).catch((err) => onError(err.response?.data?.error || err.message));
  }

  return (
    <div className="access-list">
      <p>Schedule grants employees PIN access to their own published schedule. Hours controls access to their own recorded hours. Drafts, pay and other employees’ schedules stay private. These settings do not change clock-in or task permissions.</p>
      <input aria-label="Find employee access" placeholder="Search employees" value={query} onChange={(event) => setQuery(event.target.value)} />
      <ul>
        {rows ? shown.map((employee) => {
          const access = byId.get(Number(employee.user_id)) || {};
          return (
            <li key={employee.user_id}>
              <strong>{employee.display_name}</strong>
              <label><input type="checkbox" checked={Boolean(access.schedule_enabled)} onChange={(event) => save(employee, { schedule_enabled: event.target.checked })} /> Schedule</label>
              <label><input type="checkbox" checked={Boolean(access.hours_enabled)} onChange={(event) => save(employee, { hours_enabled: event.target.checked })} /> Hours</label>
            </li>
          );
        }) : null}
      </ul>
    </div>
  );
}

function names(employees, userId) {
  return employees.find((employee) => Number(employee.user_id) === Number(userId))?.display_name || `Employee ${userId}`;
}

function DayTimeline({ employees, entries, day, preview, onResize, onPreview, onDragStart, onDragOver, onDrop }) {
  const hours = [];
  for (let hour = 6; hour <= 21; hour += 1) hours.push(hour);
  return (
    <div className="ops-timeline">
      <div className="ops-timeline-hours"><span /><div>{hours.map((hour) => <span key={hour}>{hour}</span>)}</div></div>
      {preview ? <p className="ops-preview">{preview}</p> : null}
      {employees.map((employee) => (
        <div
          key={employee.user_id}
          className="ops-timeline-row"
          onDragOver={(event) => {
            event.preventDefault();
            onDragOver(event);
          }}
          onDrop={(event) => onDrop(event, Number(employee.user_id), day)}
        >
          <strong>{employee.display_name}</strong>
          <div className="ops-lane">
            {entries.filter((entry) => Number(entry.user_id) === Number(employee.user_id)).map((entry) => (
              <ShiftBar
                key={`${entry.user_id}-${entry.start_time}`}
                entry={entry}
                onResize={onResize}
                onPreview={onPreview}
                onDragStart={onDragStart}
              />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function trackPointer(event, onMove, onEnd) {
  event.preventDefault();
  event.stopPropagation();
  const lane = event.currentTarget.closest(".ops-lane")?.getBoundingClientRect();
  if (!lane) return;
  const move = (pointer) => {
    const minutes = pointerToMinutes(pointer.clientX, lane);
    if (minutes != null) onMove(minutes);
  };
  const finish = (pointer) => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", finish);
    const minutes = pointerToMinutes(pointer.clientX, lane);
    if (minutes != null) onEnd(minutes);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", finish);
}

function ShiftBar({ entry, onResize, onPreview, onDragStart }) {
  function nudge(kind, delta, index = 0) {
    const source = kind.startsWith("segment")
      ? entry.role_assignments?.[index]
      : kind.startsWith("break")
        ? entry.break_slots?.[index]
        : entry;
    const field = kind.endsWith("end") ? "end_time" : "start_time";
    const current = clockMinutes(source?.[field] || entry.start_time);
    if (current == null) return;
    onResize(entry, kind, current + delta, index);
  }
  return (
    <div className={`ops-bar role-${entry.role || "fold"}`} style={barStyle(entry.start_time, entry.end_time)} draggable onDragStart={() => onDragStart(entry, "timeline")}>
      <button
        type="button"
        className="ops-handle start"
        aria-label={`Change shift start for ${entry.start_time}`}
        onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`Start ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "shift-start", minutes))}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft") nudge("shift-start", -15);
          if (event.key === "ArrowRight") nudge("shift-start", 15);
        }}
      />
      <span className="ops-bar-label" />
      <button
        type="button"
        className="ops-handle end"
        aria-label={`Change shift end for ${entry.end_time}`}
        draggable
        onDragStart={(event) => {
          event.stopPropagation();
          event.dataTransfer?.setData("text/plain", "shift-end");
          onDragStart(entry, "shift-end");
        }}
        onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`End ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "shift-end", minutes))}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft") nudge("shift-end", -15);
          if (event.key === "ArrowRight") nudge("shift-end", 15);
        }}
      />
      {(entry.role_assignments || []).map((segment, index) => (
        <span key={`${segment.role}-${segment.start_time}`} className="ops-segment" style={pieceStyle(entry, segment)}>
          <button type="button" aria-label={`Change ${segment.role} start`} onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`${segment.role} start ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "segment-start", minutes, index))} onKeyDown={(event) => { if (event.key === "ArrowLeft") nudge("segment-start", -15, index); if (event.key === "ArrowRight") nudge("segment-start", 15, index); }} />
          <em>{segment.role}</em>
          <button type="button" aria-label={`Change ${segment.role} end`} onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`${segment.role} end ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "segment-end", minutes, index))} onKeyDown={(event) => { if (event.key === "ArrowLeft") nudge("segment-end", -15, index); if (event.key === "ArrowRight") nudge("segment-end", 15, index); }} />
        </span>
      ))}
      {(entry.break_slots || []).map((slot, index) => (
        <span key={`${slot.start_time}-${index}`} className="ops-break-chip" style={pieceStyle(entry, slot)}>
          <button type="button" aria-label={`Change break start ${slot.start_time}`} onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`Break start ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "break-start", minutes, index))} onKeyDown={(event) => { if (event.key === "ArrowLeft") nudge("break-start", -15, index); if (event.key === "ArrowRight") nudge("break-start", 15, index); }} />
          <button type="button" aria-label={`Change break end ${slot.end_time}`} onPointerDown={(event) => trackPointer(event, (minutes) => onPreview(`Break end ${minutesToClock(minutes)}`), (minutes) => onResize(entry, "break-end", minutes, index))} onKeyDown={(event) => { if (event.key === "ArrowLeft") nudge("break-end", -15, index); if (event.key === "ArrowRight") nudge("break-end", 15, index); }} />
        </span>
      ))}
    </div>
  );
}

export function DevPlannerShell() {
  const [hidden, setHidden] = useState(false);
  useEffect(() => {
    const root = document.documentElement;
    const sync = () => setHidden(root.getAttribute("data-ops-planner-fullscreen") === "1");
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-ops-planner-fullscreen"] });
    return () => observer.disconnect();
  }, []);
  return (
    <div className="ops-dev-shell">
      {hidden ? null : <nav className="ops-dev-nav" aria-label="Main menu">Schedule</nav>}
      <OperationsPlannerV2Page />
    </div>
  );
}

function pieceStyle(shift, piece) {
  const open = clockMinutes(shift.start_time);
  let close = clockMinutes(shift.end_time);
  const begin = clockMinutes(piece.start_time);
  let finish = clockMinutes(piece.end_time);
  if (open == null || close == null || begin == null || finish == null || close === open) return { left: "0%", width: "0%" };
  if (close <= open) close += 24 * 60;
  return {
    left: `${Math.max(0, ((begin - open) / (close - open)) * 100)}%`,
    width: `${Math.max(4, ((finish - begin) / (close - open)) * 100)}%`,
  };
}

function barStyle(start, end) {
  if (!start) return { left: "0%", width: "0%" };
  const open = 6 * 60;
  const span = 16 * 60;
  const begin = ((Number(String(start).slice(0, 2)) * 60 + Number(String(start).slice(3, 5))) - open) / span;
  if (!end) return { left: `${Math.max(0, begin) * 100}%`, width: "8%" };
  const finish = ((Number(String(end).slice(0, 2)) * 60 + Number(String(end).slice(3, 5))) - open) / span;
  return { left: `${Math.max(0, begin) * 100}%`, width: `${Math.max(2, (finish - begin) * 100)}%` };
}

function TimeEditor({ employees, day, picked, onToggle, onEdit }) {
  const [userId, setUserId] = useState(employees[0] ? String(employees[0].user_id) : "");
  const [start, setStart] = useState("08:00");
  const [end, setEnd] = useState("16:00");
  const [role, setRole] = useState("fold");
  const [breakStart, setBreakStart] = useState("12:00");
  const [breakEnd, setBreakEnd] = useState("12:30");
  return (
    <form
      className="ops-editor"
      onSubmit={(event) => {
        event.preventDefault();
        onEdit(
          { user_id: Number(userId), day_of_week: day, start_time: start, end_time: end, role, break_slots: [], role_assignments: [] },
          {
            start_time: start,
            end_time: end,
            role,
            role_assignments: [{ role, start_time: start, end_time: end }],
            break_slots: [{ start_time: breakStart, end_time: breakEnd, timed: true }],
          },
        );
      }}
    >
      <p>Keyboard edit. Saving asks which weeks to update. Check extra employees to apply the same times.</p>
      <select value={userId} onChange={(event) => setUserId(event.target.value)}>
        {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
      </select>
      <label>Start <input type="time" step="900" value={start} onChange={(event) => setStart(event.target.value)} /></label>
      <label>End <input type="time" step="900" value={end} onChange={(event) => setEnd(event.target.value)} /></label>
      <label>Role <input value={role} onChange={(event) => setRole(event.target.value)} /></label>
      <label>Break <input type="time" step="900" value={breakStart} onChange={(event) => setBreakStart(event.target.value)} /></label>
      <label>Until <input type="time" step="900" value={breakEnd} onChange={(event) => setBreakEnd(event.target.value)} /></label>
      {employees.map((employee) => (
        <label key={employee.user_id}>
          <input
            type="checkbox"
            checked={picked.map(String).includes(String(employee.user_id))}
            onChange={(event) => {
              const id = String(employee.user_id);
              onToggle(event.target.checked ? [...picked, id] : picked.filter((item) => item !== id));
            }}
          />
          {employee.display_name}
        </label>
      ))}
      <button type="submit" className="primary">Save times</button>
    </form>
  );
}

function RoleBoard({ entries, employees, settings, onAssign, onHeadcount }) {
  const roles = [...new Set([
    ...settings.map((row) => row.role),
    ...entries.flatMap((entry) => (entry.role_assignments || []).map((item) => item.role).concat(entry.role)),
  ].filter(Boolean))];
  const hours = [];
  for (let hour = 6; hour <= 21; hour += 1) hours.push(hour);
  return (
    <div>
      {roles.map((role) => {
        const setting = settings.find((row) => row.role === role) || {};
        return (
          <div
            key={role}
            className="lane"
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              const raw = event.dataTransfer.getData("text/plain");
              if (!raw) return;
              onAssign(JSON.parse(raw), role);
            }}
          >
            <div className="ops-role-head">
            <strong>{role}</strong>
            <label>
              Required
              <input
                type="number"
                min="0"
                defaultValue={setting.required_headcount ?? ""}
                onBlur={(event) => onHeadcount(role, { required_headcount: event.target.value })}
              />
            </label>
            </div>
            <div className="ops-hours">
              {hours.map((hour) => {
                const required = setting.hourly_headcount?.[String(hour)] ?? setting.required_headcount;
                const cell = roleCoverage(entries, role, hour, required);
                return (
                  <div key={hour} className="ops-hour-card">
                    <strong>{hour}:00</strong>
                    <div>Required {cell.required ?? "—"}</div>
                    <div>Confirmed {cell.scheduled.length}</div>
                    <div>Active {cell.available.length}</div>
                    <div>On break {cell.onBreak.length}</div>
                    {cell.flexibleCount ? <div>Flexible (end ?) {cell.flexibleCount}</div> : null}
                    <div>{cell.shortage ? `Short ${cell.shortage}` : cell.surplus ? `Extra ${cell.surplus}` : "Covered"}</div>
                    <input
                      aria-label={`${role} required at ${hour}`}
                      type="number"
                      min="0"
                      defaultValue={setting.hourly_headcount?.[String(hour)] ?? ""}
                      onBlur={(event) => onHeadcount(role, {
                        hourly_headcount: { ...(setting.hourly_headcount || {}), [hour]: event.target.value },
                      })}
                    />
                  </div>
                );
              })}
            </div>
            {entries.filter((entry) => entry.role === role || (entry.role_assignments || []).some((item) => item.role === role)).map((entry) => (
              <button
                key={`${role}-${entry.user_id}-${entry.start_time}`}
                type="button"
                draggable
                onDragStart={(event) => event.dataTransfer.setData("text/plain", JSON.stringify(entry))}
              >
                {names(employees, entry.user_id)} {entry.flexible_end || !entry.end_time ? startsAtLabel(entry.start_time) : `${entry.start_time}–${entry.end_time}`}
              </button>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function BreakBoard({ entries, employees, onMove, onCopyPattern }) {
  const hours = [];
  for (let hour = 6; hour <= 21; hour += 1) hours.push(hour);
  const overlap = overlappingBreakCount(entries);
  return (
    <div>
      {overlap > BREAK_OVERLAP_CAP ? <p className="ops-warn">{overlap} people have a timed break at the same time. The limit is {BREAK_OVERLAP_CAP}.</p> : <p>Timed breaks overlap by {overlap}. Active coverage excludes people on a timed break.</p>}
      <div className="ops-break-grid">
        {hours.map((hour) => {
          const cell = hourCoverage(entries, hour);
          return (
            <div
              key={hour}
              className="hour-cell"
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => {
                const raw = event.dataTransfer.getData("text/plain");
                if (!raw) return;
                onMove(JSON.parse(raw), `${String(hour).padStart(2, "0")}:00`);
              }}
            >
              <strong>{hour}:00</strong>
              <div>{cell.available.length} active · {cell.scheduled.length} scheduled · {cell.onBreak.length} on break</div>
              {cell.onBreak.map((entry) => (
                <button
                  key={entry.user_id}
                  type="button"
                  draggable
                  onDragStart={(event) => event.dataTransfer.setData("text/plain", JSON.stringify(entry))}
                >
                  {names(employees, entry.user_id)}
                </button>
              ))}
            </div>
          );
        })}
      </div>
      {entries.filter((entry) => (entry.break_slots || []).length).map((entry) => (
        <button key={`copy-${entry.user_id}-${entry.day_of_week}`} type="button" onClick={() => onCopyPattern(entry)}>
          Apply {names(employees, entry.user_id)} break to checked employees
        </button>
      ))}
    </div>
  );
}

function TaskBoard({ tasks, employees, entries, day, onEdit }) {
  const [userId, setUserId] = useState(employees[0] ? String(employees[0].user_id) : "");
  const [role, setRole] = useState("");
  const byPerson = new Map();
  for (const task of tasks) {
    const key = Number(task.user_id);
    if (!byPerson.has(key)) byPerson.set(key, []);
    byPerson.get(key).push(task);
  }
  return (
    <div>
      <form
        className="ops-editor"
        onSubmit={(event) => {
          event.preventDefault();
          const entry = entries.find((item) => String(item.user_id) === String(userId) && Number(item.day_of_week) === Number(day));
          if (!entry || !role.trim()) return;
          const activity = role.trim().startsWith("agroup_");
          const current = tasks
            .filter((task) => String(task.user_id) === String(userId) && Number(task.day_of_week) === Number(day))
            .map((task) => ({
              role: task.role,
              name: task.role,
              user_ids: task.user_ids || [Number(task.user_id)],
              execution_mode: task.assignment_group_id || String(task.role || "").startsWith("agroup_") ? "shared" : "individual",
            }));
          onEdit(entry, {
            tasks: [...current.filter((task) => task.role !== role.trim()), {
              role: role.trim(),
              name: role.trim(),
              user_ids: [Number(userId)],
              execution_mode: activity ? "shared" : "individual",
            }],
          });
        }}
      >
        <p>Assign an existing task role. Completed work stays on the employee record. Shared activity groups keep the grouping configured in Task Management.</p>
        <select value={userId} onChange={(event) => setUserId(event.target.value)}>
          {employees.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.display_name}</option>)}
        </select>
        <input value={role} onChange={(event) => setRole(event.target.value)} placeholder="Existing task role code" />
        <button type="submit">Assign task</button>
      </form>
      {[...byPerson.entries()].map(([personId, rows]) => {
        const rollup = taskRollup(rows);
        return (
          <div key={personId} className="lane">
            <strong>{names(employees, personId)}</strong>
            <div>
              <div>{rollup.people.completed} completed · {rollup.people.inProgress} in progress · {rollup.people.pending} pending · {rollup.people.awaiting} awaiting verification · {rollup.people.verified} verified</div>
              {rows.map((row) => (
                <div key={row.id || `${row.role}-${row.user_id}`}>{row.role || row.name} · {row.assignment_group_id ? "shared" : "individual"} · {row.status || "pending"}</div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function coveragePreviewPayload() {
  const names = ["Amina Cole", "Luis Ortega", "Priya Shah", "Noah Bennett", "Elena Vasquez", "Chris Dalton", "Maya Chen", "Owen Brooks", "Imani Brooks", "Jonah Hale", "Rosa Nguyen", "Samir Patel"];
  const breaks = [
    ["10:00", "10:30"],
    ["10:00", "10:30"],
    ["10:00", "10:30"],
    ["10:15", "10:45"],
    ["10:15", "10:45"],
    ["10:00", "11:00"],
    null,
    null,
  ];
  const employees = names.map((display_name, index) => ({ user_id: index + 1, display_name }));
  const fold = breaks.map((_, index) => ({
    id: index + 1,
    user_id: index + 1,
    day_of_week: 1,
    start_time: "06:00",
    end_time: "14:00",
    role: "fold",
    break_slots: breaks[index] ? [{ start_time: breaks[index][0], end_time: breaks[index][1], timed: true }] : [],
    role_assignments: [{ role: "fold", start_time: "06:00", end_time: "14:00" }],
  }));
  return {
    week_label: "Nov 9–15, 2026",
    employees,
    entries: [
      ...fold,
      { id: 90, user_id: 1, day_of_week: 1, start_time: "08:00", end_time: "12:00", role: "fold", break_slots: [], role_assignments: [{ role: "fold", start_time: "08:00", end_time: "12:00" }] },
      { id: 91, user_id: 2, day_of_week: 2, start_time: "05:00", end_time: "15:00", role: "wash,fold", break_minutes: 60, break_slots: [{ start_time: "08:30", end_time: "09:30", timed: true }], role_assignments: [{ role: "wash", start_time: "05:00", end_time: "09:00" }, { role: "fold", start_time: "09:00", end_time: "15:00" }] },
      { id: 92, user_id: 3, day_of_week: 3, start_time: "08:00", end_time: "16:00", role: "wash,fold", break_minutes: 30, break_slots: null, role_assignments: [{ role: "wash", start_time: "08:00", end_time: "12:00" }, { role: "fold", start_time: "12:00", end_time: "16:00" }] },
      { id: 93, user_id: 9, day_of_week: 1, start_time: "05:00", end_time: "13:00", role: "wash", break_slots: [{ start_time: "07:00", end_time: "07:30", timed: true }], role_assignments: [{ role: "wash", start_time: "05:00", end_time: "13:00" }] },
      { id: 94, user_id: 10, day_of_week: 1, start_time: "05:00", end_time: "13:00", role: "wash", break_slots: [{ start_time: "07:00", end_time: "07:30", timed: true }], role_assignments: [{ role: "wash", start_time: "05:00", end_time: "13:00" }] },
      { id: 95, user_id: 11, day_of_week: 1, start_time: "05:00", end_time: "13:00", role: "wash", break_slots: [{ start_time: "07:15", end_time: "07:45", timed: true }], role_assignments: [{ role: "wash", start_time: "05:00", end_time: "13:00" }] },
      { id: 96, user_id: 12, day_of_week: 1, start_time: "05:00", end_time: "13:00", role: "wash", break_slots: [], role_assignments: [{ role: "wash", start_time: "05:00", end_time: "13:00" }] },
    ],
    daily_responsibilities: [
      { id: 11, user_id: 1, day_of_week: 1, role: "floor_cleaning", status: "completed", timing_mode: "anytime" },
      { id: 12, user_id: 2, day_of_week: 1, role: "floor_cleaning", status: "in_progress", timing_mode: "anytime", assignment_group_id: "g1" },
    ],
    role_catalog: [
      { code: "floor_cleaning", name: "Floor Cleaning", kind: "task", uses_time_slots: false, active: true, display_order: 210, short_code: "FLR" },
    ],
    planner: {
      week_monday: "2026-11-09",
      status: "draft",
      revision: 1,
      flags: { manager_pilot: true },
      role_settings: [
        { role: "fold", required_headcount: 6, hourly_headcount: { 10: 6 }, show_on_rinse_dashboard: true, visible_to_rinse: true },
      ],
    },
  };
}

function previewPayload() {
  return {
    week_label: "Nov 9–15, 2026",
    employees: [
      { user_id: 7, display_name: "Amina Cole" },
      { user_id: 8, display_name: "Luis Ortega" },
      { user_id: 9, display_name: "Priya Shah" },
    ],
    entries: [
      { id: 1, user_id: 7, day_of_week: 1, start_time: "08:00", end_time: "16:00", role: "wash", break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }], role_assignments: [{ role: "wash", start_time: "08:00", end_time: "12:00" }, { role: "fold", start_time: "12:30", end_time: "16:00" }] },
      { id: 2, user_id: 8, day_of_week: 1, start_time: "09:00", end_time: "17:00", role: "fold", break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }], role_assignments: [{ role: "fold", start_time: "09:00", end_time: "17:00" }] },
      { id: 3, user_id: 9, day_of_week: 1, start_time: "10:00", end_time: "18:00", role: "fold", break_slots: [{ start_time: "13:00", end_time: "13:30", timed: true }], role_assignments: [{ role: "fold", start_time: "10:00", end_time: "18:00" }] },
      { id: 4, user_id: 7, day_of_week: 2, start_time: "05:00", end_time: "13:30", role: "sort,weigher", break_minutes: 30, break_slots: [{ start_time: "10:00", end_time: "10:30", timed: true }], role_assignments: [{ role: "weigher", start_time: "05:00", end_time: "06:00" }, { role: "sort", start_time: "06:00", end_time: "10:00" }] },
      { id: 5, user_id: 8, day_of_week: 3, start_time: "08:00", end_time: "16:30", role: "attendant", break_slots: [{ minutes: 30 }, { minutes: 30 }], role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }] },
      { id: 6, user_id: 8, day_of_week: 3, start_time: "08:00", end_time: "16:00", role: "attendant", break_slots: [{ minutes: 30 }], role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }] },
    ],
    daily_responsibilities: [
      { id: 11, user_id: 7, day_of_week: 1, role: "floor_cleaning", status: "completed", timing_mode: "anytime", estimated_minutes: 20, assignment_group_id: "g1", execution_mode: "shared" },
      { id: 12, user_id: 8, day_of_week: 1, role: "floor_cleaning", status: "in_progress", timing_mode: "anytime", estimated_minutes: 20, assignment_group_id: "g1", execution_mode: "shared" },
      { id: 13, user_id: 9, day_of_week: 1, role: "drop_off_customer", status: "assigned", timing_mode: "specific_time", start_time: "09:00", end_time: "09:15", execution_mode: "individual" },
      { id: 14, user_id: 9, day_of_week: 4, role: "agroup_washer_and_floor_cleaning", timing_mode: "anytime", estimated_minutes: 30, execution_mode: "individual", status: "assigned" },
      { id: 15, user_id: 7, day_of_week: 2, role: "floor_cleaning", status: "pending_verification", timing_mode: "anytime", estimated_minutes: 15, execution_mode: "individual" },
      { id: 16, user_id: 8, day_of_week: 2, role: "drop_off_customer", status: "approved", timing_mode: "specific_time", start_time: "11:00", end_time: "11:20", execution_mode: "individual" },
    ],
    role_catalog: [
      { code: "floor_cleaning", name: "Floor Cleaning", kind: "task", uses_time_slots: false, active: true, display_order: 210, short_code: "FLR" },
      { code: "drop_off_customer", name: "Drop Off Customer", kind: "task", uses_time_slots: false, active: true, display_order: 220, short_code: "DRP" },
      { code: "agroup_washer_and_floor_cleaning", name: "Washer and floor cleaning", kind: "task", uses_time_slots: false, active: true, display_order: 230 },
    ],
    planner: {
      week_monday: "2026-11-09",
      status: "draft",
      revision: 3,
      flags: { manager_pilot: true },
      role_settings: [
        { role: "wash", required_headcount: 1, hourly_headcount: { 8: 1, 12: 1 }, show_on_rinse_dashboard: false, visible_to_rinse: false },
        { role: "fold", required_headcount: 2, hourly_headcount: { 12: 2 }, show_on_rinse_dashboard: true, visible_to_rinse: true },
      ],
    },
  };
}
