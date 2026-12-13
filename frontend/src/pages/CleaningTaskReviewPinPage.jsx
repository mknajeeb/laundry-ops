import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Collapse,
  Stack,
  Typography,
} from "@mui/material";
import {
  attendancePinCleaningTasksApprove,
  attendancePinCleaningTasksReject,
  attendancePinCleaningTasksReview,
} from "../api";
import TaskVerificationReviewCard from "../components/tasks/TaskVerificationReviewCard";
import TaskReviewQueueExtras from "../components/tasks/TaskReviewQueueExtras";
import { formatDashboardTime } from "../components/tasks/taskDashboardFormat";
import { OpsMobileShell, OpsStatusChip, OPS_MOBILE } from "../opsMobile";
import MobilePinHeader from "../opsMobile/MobilePinHeader";
import { useI18n } from "../i18n/I18nContext";
import { easternIsoDate } from "../utils/foldingEasternDate";
import {
  clearPinHubSession,
  loadPinHubSession,
  pinHubMenuPath,
} from "../utils/pinHubSession";

function shiftIsoDate(iso, days) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  const next = new Date(year, (month || 1) - 1, (day || 1) + days);
  const mm = String(next.getMonth() + 1).padStart(2, "0");
  const dd = String(next.getDate()).padStart(2, "0");
  return `${next.getFullYear()}-${mm}-${dd}`;
}

export function FacilityProgress({ progress, date, onShift }) {
  const tasks = progress?.tasks || [];
  return (
    <Box sx={{ mb: 2, p: 1.25, border: "1px solid #dbe3ef", borderRadius: 2, bgcolor: "#fff" }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1 }}>
        <Button size="small" onClick={() => onShift?.(-7)}>Previous week</Button>
        <Typography fontWeight={800}>Cleaning progress · {progress?.week_start || date}</Typography>
        <Button size="small" onClick={() => onShift?.(7)}>Next week</Button>
      </Stack>
      {!tasks.length ? (
        <Typography variant="body2">No recurring facility tasks for this week.</Typography>
      ) : (
        tasks.map((task) => (
          <Box key={task.task_code} sx={{ py: 0.75, borderTop: "1px solid #eef2f7" }}>
            <Typography fontWeight={800}>{task.name || task.task_code}</Typography>
            <Typography variant="body2">
              {`Required ${task.required || 0} · Completed ${task.completed || 0} · Verified ${task.verified || 0} · Pending ${task.pending_verification || 0} · Skipped ${task.skipped || 0} · Remaining ${task.remaining || 0}`}
            </Typography>
            {task.overdue ? <Typography variant="body2" color="error">{`${task.overdue} overdue`}</Typography> : null}
            <Typography variant="caption" component="div">
              {(task.assignees || []).length ? `Assigned employees: ${task.assignees.join(", ")}` : "Unassigned"}
            </Typography>
            {(task.machines || []).length ? (
              <Typography variant="caption" component="div">
                {(task.machines || [])
                  .map((machine) => {
                    const state = machine.excluded ? `Excluded${machine.reason ? ` (${machine.reason})` : ""}` : machine.remaining ? "Due" : "Completed";
                    return `${machine.display_number || machine.machine_code} ${state}`;
                  })
                  .join(" · ")}
              </Typography>
            ) : null}
          </Box>
        ))
      )}
      {(progress?.exclusions || []).length ? (
        <Typography variant="caption" component="div" sx={{ mt: 1 }}>
          {`Excluded machines: ${progress.exclusions.map((row) => `${row.machine_code} (${row.reason || "excluded"})`).join(", ")}`}
        </Typography>
      ) : null}
    </Box>
  );
}

function ReviewGroup({ label, count, startOpen, children }) {
  const [open, setOpen] = useState(startOpen);
  return (
    <Box>
      <Button
        fullWidth
        onClick={() => setOpen((value) => !value)}
        sx={{ justifyContent: "space-between", textTransform: "none", fontWeight: 800, px: 0, color: OPS_MOBILE.navy }}
      >
        <span>
          {label} ({count})
        </span>
        <span>{open ? "−" : "+"}</span>
      </Button>
      <Collapse in={open}>{children}</Collapse>
    </Box>
  );
}

function sanitizeSlug(raw) {
  if (!raw) return "";
  try {
    return decodeURIComponent(String(raw))
      .toLowerCase()
      .replace(/[^a-z0-9-]/g, "")
      .slice(0, 64);
  } catch {
    return "";
  }
}

function reviewClock(value) {
  const text = formatDashboardTime(value);
  return text === "—" ? null : text;
}

/**
 * PIN Task Review — independently granted review of completed and ongoing work.
 */
export default function CleaningTaskReviewPinPage() {
  const { t } = useI18n();
  const { orgSlug: routeSlug } = useParams();
  const navigate = useNavigate();
  const slug = sanitizeSlug(routeSlug);
  const hub = useMemo(() => loadPinHubSession(), []);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [queue, setQueue] = useState(null);
  const [notice, setNotice] = useState("");
  const [progressDate, setProgressDate] = useState(() => easternIsoDate());

  const goHub = useCallback(() => {
    navigate(pinHubMenuPath(slug || hub?.organization_slug || ""), { replace: true });
  }, [navigate, slug, hub?.organization_slug]);

  const lock = useCallback(() => {
    clearPinHubSession();
    navigate(`/pin/${encodeURIComponent(slug || hub?.organization_slug || "")}`, { replace: true });
  }, [navigate, slug, hub?.organization_slug]);

  const load = useCallback(async () => {
    if (!hub?.token || !slug) {
      setError(t("tasks.pin.enterPin"));
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    setNotice("");
    try {
      const res = await attendancePinCleaningTasksReview(slug, hub.pin, {
        hubToken: hub.token,
        progress_date: progressDate,
      });
      const body = res?.data || {};
      if (!body.ok) throw new Error(body.error || t("tasks.pin.loadReview"));
      setQueue(body);
    } catch (e) {
      setQueue(null);
      setError(e?.response?.data?.error || e?.message || t("tasks.pin.loadReview"));
    } finally {
      setLoading(false);
    }
  }, [hub, slug, t, progressDate]);

  useEffect(() => {
    load();
  }, [load]);

  const approveIds = async (ids, approveAll = false, supervisorRemark = "") => {
    const list = (ids || []).filter(Boolean);
    if (!list.length) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await attendancePinCleaningTasksApprove(slug, hub.pin, {
        hubToken: hub.token,
        activity_ids: list,
        approve_all: approveAll,
        supervisor_remark: supervisorRemark || "",
      });
      const body = res?.data || {};
      if (!body.ok) throw new Error(body.error || t("tasks.pin.approveFailed"));
      setNotice(approveAll ? t("tasks.pin.assignmentVerified") : t("tasks.pin.verifiedNotice"));
      await load();
    } catch (e) {
      setError(e?.response?.data?.error || e?.message || t("tasks.pin.approveFailed"));
    } finally {
      setBusy(false);
    }
  };

  const rejectIds = async (ids, rejectReason) => {
    const list = (ids || []).filter(Boolean);
    if (!list.length) return;
    if (String(rejectReason || "").trim().length < 3) {
      setError(t("tasks.pin.reasonRequired"));
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await attendancePinCleaningTasksReject(slug, hub.pin, {
        hubToken: hub.token,
        activity_ids: list,
        reason: rejectReason,
      });
      const body = res?.data || {};
      if (!body.ok) throw new Error(body.error || t("tasks.pin.rejectFailed"));
      setNotice(list.length > 1 ? t("tasks.pin.assignmentRedo") : t("tasks.pin.itemCorrection"));
      await load();
    } catch (e) {
      setError(e?.response?.data?.error || e?.message || t("tasks.pin.rejectFailed"));
    } finally {
      setBusy(false);
    }
  };

  const reviewCards = queue?.verification_cards || [];
  const endOfDayClose = Array.isArray(queue?.shift_end?.end_of_day_close)
    ? queue.shift_end.end_of_day_close
    : (queue?.shift_end?.blocking_close || []).filter(
        (row) => String(row?.category_code || row?.activity?.category_code || "") === "end_of_day"
      );
  const sections = [
    [t("tasks.pin.excused"), queue?.excused || []],
    [t("tasks.pin.inProgress"), queue?.in_progress || []],
    [t("tasks.pin.status.overdue"), queue?.overdue || []],
    [t("tasks.pin.notStarted"), queue?.not_started || []],
    [t("tasks.pin.approved"), queue?.approved || []],
    [t("tasks.pin.rejectedRedo"), queue?.rejected || []],
  ];

  if (!hub?.token) {
    return (
      <OpsMobileShell maxWidth={880}>
        <Alert severity="warning">{t("tasks.pin.enterPin")}</Alert>
        <Button onClick={lock}>{t("tasks.pin.backToPin")}</Button>
      </OpsMobileShell>
    );
  }

  return (
    <OpsMobileShell maxWidth={880}>
      <MobilePinHeader
        title={t("tasks.pin.reviewTitle")}
        onBack={goHub}
        onLock={lock}
        backLabel={t("nav.home")}
        identity={hub.employee_first_name || hub.employee_name || ""}
      />
      {queue ? (
        <FacilityProgress
          progress={queue.facility_progress}
          date={progressDate}
          onShift={(days) => setProgressDate((day) => shiftIsoDate(day, days))}
        />
      ) : null}
      {notice ? (
        <Alert severity="success" sx={{ mb: 1.5 }}>
          {notice}
        </Alert>
      ) : null}
      {error ? (
        <Alert severity="error" sx={{ mb: 1.5 }}>
          {error}
        </Alert>
      ) : null}
      {loading ? (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      ) : queue ? (
        <Stack spacing={2}>
          <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap>
            {[
              [t("tasks.dashboard.waiting"), reviewCards.length],
              [t("tasks.pin.inProgress"), (queue?.in_progress || []).length],
              [t("tasks.pin.status.overdue"), (queue?.overdue || []).length],
              [t("tasks.pin.approved"), (queue?.approved || []).length],
              [t("tasks.pin.rejectedRedo"), (queue?.rejected || []).length],
            ].map(([label, count]) => (
              <Box
                key={label}
                sx={{
                  px: 1.25,
                  py: 0.75,
                  borderRadius: `${OPS_MOBILE.radius.button}px`,
                  bgcolor: "#fff",
                  border: `2px solid ${OPS_MOBILE.border}`,
                  minWidth: 88,
                  boxShadow: "0 8px 18px -16px rgba(22, 25, 43, 0.6)",
                }}
              >
                <Typography variant="caption" color="text.secondary" display="block" sx={{ lineHeight: 1.1 }}>
                  {label}
                </Typography>
                <Typography sx={{ fontWeight: 800, lineHeight: 1.2 }}>{count}</Typography>
              </Box>
            ))}
          </Stack>
          {endOfDayClose.length ? (
            <Typography variant="body2" color="text.secondary">
              {t("tasks.pin.blockingClose", {
                count: endOfDayClose.length,
                plural: endOfDayClose.length === 1 ? "" : "s",
              })}
            </Typography>
          ) : null}
          <Box>
            <Typography sx={{ fontWeight: 800, mb: 1, color: OPS_MOBILE.navy }}>
              {t("tasks.pin.pendingApprovals", { count: reviewCards.length })}
            </Typography>
            <Stack spacing={1}>
              {reviewCards.length ? (
                reviewCards.map((card) => (
                  <TaskVerificationReviewCard
                    key={card.assignment_key}
                    card={card}
                    busy={busy}
                    onApproveAll={(ids, extra) => approveIds(ids, extra?.section ? false : true, extra?.remark || "")}
                    onNeedsRedo={(ids, redoReason) => rejectIds(ids, redoReason)}
                    onRejectItem={(id, itemReason) => rejectIds([id], itemReason)}
                  />
                ))
              ) : (
                <Typography variant="body2" color="text.secondary">
                  {t("tasks.pin.none")}
                </Typography>
              )}
            </Stack>
          </Box>
          {sections.map(([label, rows], index) => (
            <ReviewGroup
              key={label}
              label={label}
              count={rows.length}
              startOpen={index === 0 || index === 1 || index === 4}
            >
              <Stack spacing={1}>
                {rows.length ? (
                  rows.map((row) => {
                    const act = row.activity;
                    const id = act?.id;
                    return (
                      <Box
                        key={`${row.responsibility_id}-${id || "none"}`}
                        sx={{
                          p: 1.75,
                          borderRadius: `${OPS_MOBILE.radius.card}px`,
                          border: `2px solid ${OPS_MOBILE.border}`,
                          bgcolor: "#fff",
                          boxShadow: "0 10px 24px -18px rgba(22, 25, 43, 0.55)",
                        }}
                      >
                        <Stack direction="row" alignItems="flex-start" spacing={1}>
                        <Typography sx={{ fontWeight: 900, color: OPS_MOBILE.navy, flex: 1 }}>
                          {row.role_label || row.role} · {row.employee_name}
                        </Typography>
                        <OpsStatusChip label={row.status || ""} tone={row.status === "approved" ? "success" : row.status === "rejected" || row.status === "overdue" ? "danger" : row.status === "in_progress" ? "warning" : "info"} />
                        </Stack>
                        {row.activity_group_label ? (
                          <Typography variant="caption" color="text.secondary" display="block">
                            {row.activity_group_label}
                          </Typography>
                        ) : null}
                        <Typography variant="body2" color="text.secondary">
                          {row.status === "excused" ? `${t("tasks.pin.excused")} · ` : ""}
                          {row.timing_label ? t("tasks.pin.scheduled", { time: row.timing_label }) : t("tasks.pin.anytime")}
                          {act?.started_at
                            ? ` · ${t("tasks.pin.started", { time: reviewClock(act.started_at) || "—" })}`
                            : ` · ${t("tasks.pin.notStarted")}`}
                          {act?.ended_at && reviewClock(act.ended_at) !== reviewClock(act.started_at)
                            ? ` · ${t("tasks.pin.finished", { time: reviewClock(act.ended_at) })}`
                            : ""}
                        </Typography>
                        {act?.rejection_reason ? (
                          <Typography variant="caption" color="error" display="block" sx={{ mt: 0.5 }}>
                            {act.rejection_reason}
                          </Typography>
                        ) : null}
                      </Box>
                    );
                  })
                ) : (
                  <Typography variant="body2" color="text.secondary">
                    {t("tasks.pin.none")}
                  </Typography>
                )}
              </Stack>
            </ReviewGroup>
          ))}
        </Stack>
      ) : null}
      {queue ? (
        <TaskReviewQueueExtras
          slug={slug}
          pin={hub.pin}
          hubToken={hub.token}
          reviewCards={reviewCards}
          onUpdated={load}
        />
      ) : null}
    </OpsMobileShell>
  );
}
