import { useEffect, useState } from "react";
import {
  Alert, Box, Button, LinearProgress, Paper, Stack, Table, TableBody,
  TableCell, TableContainer, TableHead, TableRow, Typography,
} from "@mui/material";
import { getManagementRecordingEquipment } from "../api";
import ManagementHubNav from "../components/management/ManagementHubNav";
import { useI18n } from "../i18n/I18nContext";
import { RECORDING_PHONE_NUMBERS } from "../opsMobile/recordingEquipment";
import { VEEWASH_DASHBOARD } from "../theme/veewashDashboard";
import { formatIsoEtWall } from "../utils/rinseTimeFormat";

export default function ManagementRecordingEquipmentPage() {
  const { t } = useI18n();
  const [cursors, setCursors] = useState([null]);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const cursor = cursors.at(-1);

  useEffect(() => {
    const request = new AbortController();
    getManagementRecordingEquipment(cursor, request.signal)
      .then(({ data: result }) => {
        if (!request.signal.aborted) setData(result);
      })
      .catch(() => {
        if (!request.signal.aborted) {
          setData(null);
          setFailed(true);
        }
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [cursor, retry]);

  const startLoad = () => {
    setLoading(true);
    setFailed(false);
  };
  const goOlder = () => {
    const next = data?.next_before_id;
    if (loading || next == null || next === cursor) return;
    startLoad();
    setCursors((pages) => pages.at(-1) === cursor ? [...pages, next] : pages);
  };
  const goNewer = () => {
    if (loading || cursors.length < 2) return;
    startLoad();
    setCursors((pages) => pages.at(-1) === cursor ? pages.slice(0, -1) : pages);
  };
  const byPhone = new Map((data?.current ?? []).map((assignment) => [assignment.phone_number, assignment]));
  const phone = t("recordingEquipment.phone");

  return (
    <Box className="page" sx={{
      width: "100%", maxWidth: 1000, minHeight: "100%", mx: "auto",
      px: { xs: 1.5, sm: 2 }, pb: 3, bgcolor: VEEWASH_DASHBOARD.pageBackground,
    }}>
      <ManagementHubNav activeId="recording_equipment" />
      <Stack spacing={2} sx={{ mt: 2 }}>
        <Typography component="h1" variant="h5" sx={{ fontWeight: 800 }}>
          {t("shell.hub.recording_equipment")}
        </Typography>
        {loading ? <LinearProgress aria-label={t("recordingEquipment.loading")} /> : null}
        {failed ? (
          <Alert severity="error" action={<Button color="inherit" onClick={() => {
            startLoad();
            setRetry((n) => n + 1);
          }}>{t("recordingEquipment.retry")}</Button>}>
            {t("recordingEquipment.loadError")}
          </Alert>
        ) : null}
        {data ? (
          <Box component="section" aria-labelledby="recording-current">
            <Typography id="recording-current" component="h2" variant="h6">
              {t("recordingEquipment.current")}
            </Typography>
            <Box component="ul" sx={{
              display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
              listStyle: "none", p: 0, m: 0, gap: 0.75,
            }}>
              {RECORDING_PHONE_NUMBERS.map((number) => {
                const assignment = byPhone.get(number);
                return (
                  <Paper component="li" key={number} variant="outlined" sx={{ p: 1 }}>
                    <Typography sx={{ fontWeight: 700 }}>{phone} {number}</Typography>
                    <Typography variant="body2">
                      {assignment ? assignment.employee_name : t("recordingEquipment.available")}
                    </Typography>
                    {assignment ? (
                      <Typography variant="caption" color="text.secondary">
                        {formatIsoEtWall(assignment.collected_at)}
                      </Typography>
                    ) : null}
                  </Paper>
                );
              })}
            </Box>
          </Box>
        ) : null}
        {data || cursors.length > 1 ? (
          <Box component="section" aria-labelledby="recording-history">
            <Typography id="recording-history" component="h2" variant="h6">
              {t("recordingEquipment.history")}
            </Typography>
            {!loading && data?.history.length ? (
              <TableContainer component={Paper} variant="outlined">
                <Table size="small" aria-labelledby="recording-history">
                  <TableHead>
                    <TableRow>
                      <TableCell>{phone}</TableCell>
                      <TableCell>{t("pinMgmt.employee")}</TableCell>
                      <TableCell>{t("recordingEquipment.collectedAt")}</TableCell>
                      <TableCell>{t("recordingEquipment.returnedAt")}</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {data.history.map((assignment) => (
                      <TableRow key={assignment.id}>
                        <TableCell>{assignment.phone_number}</TableCell>
                        <TableCell>{assignment.employee_name}</TableCell>
                        <TableCell>{formatIsoEtWall(assignment.collected_at)}</TableCell>
                        <TableCell>
                          {assignment.returned_at
                            ? formatIsoEtWall(assignment.returned_at)
                            : t("recordingEquipment.notReturned")}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            ) : !loading && data ? (
              <Typography color="text.secondary">{t("recordingEquipment.emptyHistory")}</Typography>
            ) : null}
            <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
              <Button variant="outlined" disabled={loading || cursors.length < 2} onClick={goNewer}>
                {t("recordingEquipment.newer")}
              </Button>
              <Button variant="outlined" disabled={loading || data?.next_before_id == null} onClick={goOlder}>
                {t("recordingEquipment.older")}
              </Button>
            </Stack>
          </Box>
        ) : null}
      </Stack>
    </Box>
  );
}
