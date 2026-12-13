import { useEffect, useState } from "react";
import { Alert, Box, Button, Stack, TextField, Typography } from "@mui/material";
import {
  attendancePinCleaningTasksApprove,
  attendancePinCleaningTasksChecklistRejectItem,
  attendancePinCleaningTasksChecklistVerify,
  attendancePinCleaningTasksReject,
  attendancePinCleaningTasksVerifyQueue,
  attendancePinResolveUnassignedVerification,
} from "../../api";
import { useI18n } from "../../i18n/I18nContext";
import { formatCompletionInput } from "../../opsMobile/TaskCompletionInputs";
import { taskStatusLabel } from "./taskEmployeeI18n";

const cardStyle = { p: 1.5, border: "1px solid #dbe3ef", borderRadius: 2, bgcolor: "#fff" };

function ReasonAction({ label, reasonLabel, disabled, onSubmit }) {
  const { t } = useI18n();
  const [reason, setReason] = useState(null);
  if (reason === null) {
    return <Button size="small" disabled={disabled} onClick={() => setReason("")}>{label}</Button>;
  }
  return (
    <Stack spacing={0.75} sx={{ mt: 0.75 }}>
      <TextField size="small" label={reasonLabel} value={reason} onChange={(e) => setReason(e.target.value)} />
      <Stack direction="row">
        <Button size="small" disabled={disabled || reason.trim().length < 3} onClick={async () => {
          if (await onSubmit(reason.trim())) setReason(null);
        }}>{label}</Button>
        <Button size="small" onClick={() => setReason(null)}>{t("tasks.pin.cancel")}</Button>
      </Stack>
    </Stack>
  );
}

function ActivityEvidence({ item }) {
  const { t } = useI18n();
  const evidence = formatCompletionInput(item.completion_input);
  return (
    <>
      <Typography variant="body2">
        {t("tasks.pin.completedBy", { name: item.employee_name || `User #${item.user_id}` })}
        {(item.original_business_date || item.business_date) ? ` · ${item.original_business_date || item.business_date}` : ""}
      </Typography>
      {evidence ? <Typography variant="caption" display="block">{t("tasks.pin.input", { value: evidence })}</Typography> : null}
    </>
  );
}

/** Separate, on-demand review work that is not represented by today's assignment cards. */
export default function TaskReviewQueueExtras({ slug, pin, hubToken, reviewCards, onUpdated }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [queue, setQueue] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    attendancePinCleaningTasksVerifyQueue(slug, pin, { hubToken }).then((res) => {
      if (!res?.data?.ok) throw new Error(res?.data?.error || t("tasks.pin.loadReview"));
      if (active) setQueue(res.data);
    }).catch((e) => {
      if (active) {
        setQueue(null);
        setError(e?.response?.data?.error || e.message || t("tasks.pin.loadReview"));
      }
    });
    return () => { active = false; };
  }, [open, slug, pin, hubToken, t, version]);

  const mutate = async (call, payload, fallback) => {
    setBusy(true);
    setError("");
    try {
      const { data } = await call(slug, pin, { hubToken, ...payload });
      if (!data?.ok) throw new Error(data?.error || fallback);
      setQueue(null);
      setVersion((previous) => previous + 1);
      void onUpdated?.();
      return true;
    } catch (e) {
      setError(e?.response?.data?.error || e.message || fallback);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const inCards = new Set(reviewCards.flatMap((card) => card.pending_activity_ids || []).map(Number));
  const pending = (queue?.pending_verification || []).filter((item) => !inCards.has(Number(item.id)));
  const awaiting = queue?.awaiting_schedule_verifier || [];
  const checklists = queue?.checklists || [];
  const toggle = () => {
    setError("");
    setQueue(null);
    setOpen(!open);
  };
  const verifyChecklist = (cl, group_id) => mutate(attendancePinCleaningTasksChecklistVerify, {
    checklist_id: cl.checklist_id, business_date: cl.business_date, group_id,
  }, t("tasks.pin.checklistVerifyFailed"));

  return (
    <Box sx={{ mt: 2 }}>
      <Button aria-expanded={open} onClick={toggle} disabled={busy}>{t("tasks.pin.moreReviewWork")}</Button>
      {open ? (
        <Stack spacing={1}>
          {error ? <Alert severity="error">{error}</Alert> : null}
          {!queue && !error ? <Typography variant="body2">{t("common.loading")}</Typography> : null}
          {queue && !pending.length && !awaiting.length && !checklists.length ? (
            <Typography variant="body2">{t("tasks.pin.noneWaiting")}</Typography>
          ) : null}
          {pending.map((item) => (
            <Box key={item.id} sx={cardStyle}>
              <Typography fontWeight={800}>{item.role_label || item.role}</Typography>
              <ActivityEvidence item={item} />
              <Button size="small" disabled={busy} onClick={() => mutate(attendancePinCleaningTasksApprove,
                { activity_id: item.id }, t("tasks.pin.verifyFailed"))}>{t("tasks.pin.verify")}</Button>
              <ReasonAction label={t("tasks.pin.needsRedo")} reasonLabel={t("tasks.pin.rejectReasonRequired")} disabled={busy}
                onSubmit={(reason) => mutate(attendancePinCleaningTasksReject, { activity_id: item.id, reason }, t("tasks.pin.rejectFailed"))} />
            </Box>
          ))}
          {awaiting.length ? <Typography fontWeight={800}>{t("tasks.pin.awaitingVerifier")}</Typography> : null}
          {awaiting.map((item) => (
            <Box key={item.id} sx={cardStyle}>
              <Typography fontWeight={800}>{item.role_label || item.role}</Typography>
              <ActivityEvidence item={item} />
              <ReasonAction label={t("tasks.pin.resolveVerification")} reasonLabel={t("tasks.pin.resolveReason")} disabled={busy}
                onSubmit={(reason) => mutate(attendancePinResolveUnassignedVerification, { activity_id: item.id, reason }, t("tasks.pin.verifyFailed"))} />
            </Box>
          ))}
          {checklists.map((cl) => (
            <Box key={`${cl.checklist_id}-${cl.business_date}`} sx={cardStyle}>
              <Typography fontWeight={800}>{cl.checklist_name}</Typography>
              <Typography variant="body2">
                {t("tasks.pin.originalDate", { date: cl.business_date })} · {taskStatusLabel(t, cl.status)} ·{" "}
                {t("tasks.pin.requiredDone", { done: cl.required_done, total: cl.required_total })}
              </Typography>
              <Stack spacing={1} sx={{ mt: 1 }}>
                {((cl.groups || []).length ? cl.groups : [{ items: cl.items }]).map((group) => (
                  <Box key={group.group_id ?? group.group_name ?? "ungrouped"}>
                    {group.group_name ? <Typography fontWeight={700}>{group.group_name} · {group.required_done}/{group.required_total}</Typography> : null}
                    {(group.items || []).map((item) => (
                      <Box key={item.task_code} sx={{ pl: 1, mb: 0.75 }}>
                        <Typography variant="body2" fontWeight={700}>
                          {item.task_label} · {taskStatusLabel(t, item.status)}
                          {item.required ? "" : ` ${t("tasks.pin.optionalParen")}`}
                        </Typography>
                        {(item.activities || []).map((act) => (
                          <Box key={act.id} sx={{ pl: 1 }}>
                            <ActivityEvidence item={act} />
                            {(act.status === "pending_approval" || act.status === "pending_verification") ? (
                              <ReasonAction label={t("tasks.pin.flagItem")} reasonLabel={t("tasks.pin.rejectReason")} disabled={busy}
                                onSubmit={(reason) => mutate(attendancePinCleaningTasksChecklistRejectItem,
                                  { activity_id: act.id, reason }, t("tasks.pin.rejectItemFailed"))} />
                            ) : null}
                          </Box>
                        ))}
                      </Box>
                    ))}
                    {group.can_verify_group && group.group_id != null ? (
                      <Button size="small" disabled={busy} onClick={() => verifyChecklist(cl, group.group_id)}>{t("tasks.pin.verifyGroup")}</Button>
                    ) : null}
                  </Box>
                ))}
              </Stack>
              {cl.can_verify_all ? (
                <Button size="small" disabled={busy} onClick={() => verifyChecklist(cl)}>{t("tasks.pin.verifyChecklist")}</Button>
              ) : null}
            </Box>
          ))}
        </Stack>
      ) : null}
    </Box>
  );
}
