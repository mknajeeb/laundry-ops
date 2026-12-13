import { useEffect, useId, useState } from "react";
import { Alert, Box, Button, LinearProgress, Paper, Stack, Typography } from "@mui/material";
import { getRecordingEquipmentReservationHistory } from "../../api";
import { useI18n } from "../../i18n/I18nContext";
import { formatIsoEtWall } from "../../utils/rinseTimeFormat";
import { recordingAssignmentModeKey } from "../../utils/recordingEquipment";

export default function RecordingReservationAudit({ phoneNumber }) {
  const { t } = useI18n();
  const titleId = useId();
  const [query, setQuery] = useState(null);
  const [result, setResult] = useState(null);
  const cursor = query?.cursors.at(-1);
  const page = result?.query === query ? result : null;
  const next = page?.next;
  const assignee = (name, id) => name || (id != null ? `#${id}` : t("pinMgmt.unassigned"));

  useEffect(() => {
    if (!query) return undefined;
    const request = new AbortController();
    getRecordingEquipmentReservationHistory(phoneNumber, query.cursors.at(-1), request.signal)
      .then(({ data }) => {
        if (!request.signal.aborted) {
          setResult({ query, history: data.history ?? [], next: data.next_before_id });
        }
      })
      .catch(() => {
        if (!request.signal.aborted) setResult({ query, failed: true });
      });
    return () => request.abort();
  }, [phoneNumber, query]);

  return (
    <Stack component="section" aria-labelledby={titleId} width="100%" spacing={0.75} aria-busy={Boolean(query && !page)}>
      <Typography id={titleId} component="h3" variant="subtitle2">{t("recordingEquipment.reservationHistory")}</Typography>
      {!query ? (
        <Button type="button" size="small" sx={{ alignSelf: "flex-start" }} onClick={() => setQuery({ cursors: [null] })}>
          {t("recordingEquipment.showReservationHistory")}
        </Button>
      ) : !page ? (
        <LinearProgress aria-label={t("recordingEquipment.loading")} />
      ) : page.failed ? (
        <Alert severity="error" action={
          <Button type="button" color="inherit" onClick={() => setQuery({ cursors: query.cursors })}>
            {t("recordingEquipment.retry")}
          </Button>
        }>{t("recordingEquipment.reservationHistoryError")}</Alert>
      ) : page.history.length === 0 ? (
        <Typography color="text.secondary">{t("recordingEquipment.emptyReservationHistory")}</Typography>
      ) : (
        <Stack component="ol" spacing={0.75} sx={{ listStyle: "none", p: 0, m: 0 }}>
          {page.history.map((change) => (
            <Paper key={change.id} component="li" variant="outlined" sx={{ p: 1, overflowWrap: "anywhere" }}>
              <Typography variant="body2" fontWeight={700}>{formatIsoEtWall(change.changed_at)}</Typography>
              <Typography variant="body2">{t("recordingEquipment.changedBy")}: {change.changed_by_name || "—"}</Typography>
              <Box component="dl" sx={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.4fr)", gap: 0.5, my: 0.5 }}>
                <Typography component="dt" variant="body2" color="text.secondary">{t("recordingEquipment.previousReservation")}</Typography>
                <Typography component="dd" variant="body2" sx={{ m: 0 }}>
                  {assignee(change.previous_employee_name, change.previous_employee_id)} · {t(recordingAssignmentModeKey(change.previous_fixed_assignment))}
                </Typography>
                <Typography component="dt" variant="body2" color="text.secondary">{t("recordingEquipment.updatedReservation")}</Typography>
                <Typography component="dd" variant="body2" sx={{ m: 0 }}>
                  {assignee(change.assigned_employee_name, change.assigned_employee_id)} · {t(recordingAssignmentModeKey(change.fixed_assignment))}
                </Typography>
              </Box>
            </Paper>
          ))}
        </Stack>
      )}
      {query && (query.cursors.length > 1 || (next != null && next !== cursor)) ? (
        <Stack direction="row" spacing={1}>
          <Button type="button" size="small" disabled={!page || query.cursors.length < 2}
            onClick={() => setQuery({ cursors: query.cursors.slice(0, -1) })}>{t("recordingEquipment.newer")}</Button>
          <Button type="button" size="small" disabled={next == null || query.cursors.includes(next)}
            onClick={() => setQuery({ cursors: [...query.cursors, next] })}>{t("recordingEquipment.older")}</Button>
        </Stack>
      ) : null}
    </Stack>
  );
}
