import { useEffect, useState } from "react";
import { Alert, Box, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";
import { getSupervisorInvestigation } from "../api";

const cardSx = {
  bgcolor: "#fff",
  border: "1px solid #e6e8ef",
  borderRadius: 2,
  p: 1.5,
};

function people(rows) {
  return (rows || []).map((row) => row.employee_name || row.user_id).filter(Boolean).join(", ") || "—";
}

export default function InvestigationBoard({ date }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    getSupervisorInvestigation({ date }, { signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) setData(res.data);
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.code === "ERR_CANCELED") return;
        setError(err?.response?.data?.error || "Could not load investigations");
      });
    return () => controller.abort();
  }, [date]);

  if (error) return <Alert severity="error">{error}</Alert>;
  if (!data) return <Typography color="text.secondary">Loading investigations…</Typography>;

  return (
    <Box sx={cardSx}>
      <Typography sx={{ fontWeight: 800, mb: 0.5 }}>Investigation board</Typography>
      <Typography sx={{ fontSize: 13, color: "#64748b", mb: 1 }}>
        One company incident stays one record. The person who reported a Lost & Found item is not treated as responsible. Unconfirmed incidents stay quality-neutral.
      </Typography>
      <Stack direction="row" spacing={2} sx={{ mb: 1, flexWrap: "wrap" }}>
        <Typography sx={{ fontSize: 13 }}>Incidents {data.counts?.incidents ?? 0}</Typography>
        <Typography sx={{ fontSize: 13 }}>Confirmed {data.counts?.confirmed ?? 0}</Typography>
        <Typography sx={{ fontSize: 13 }}>Unconfirmed {data.counts?.unconfirmed ?? 0}</Typography>
        <Typography sx={{ fontSize: 13 }}>Quality-neutral {data.counts?.quality_neutral ?? 0}</Typography>
      </Stack>
      {(data.incidents || []).length === 0 ? (
        <Typography color="text.secondary">No incidents in this review window.</Typography>
      ) : (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small">
            <TableHead>
              <TableRow>
                {["Date", "Source", "Reference", "Reporter", "Investigator", "Confirmed responsible", "Unconfirmed", "External", "Quality", "Training"].map((label) => (
                  <TableCell key={label} sx={{ fontWeight: 800 }}>{label}</TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {data.incidents.map((row) => (
                <TableRow key={row.incident_key}>
                  <TableCell>{row.business_date || "—"}</TableCell>
                  <TableCell>{row.source}</TableCell>
                  <TableCell>{row.reference || row.category || "—"}</TableCell>
                  <TableCell>{row.reporter_name || "—"}</TableCell>
                  <TableCell>{row.investigator_name || "—"}</TableCell>
                  <TableCell>{people(row.confirmed_employees)}</TableCell>
                  <TableCell>{people(row.unconfirmed_employees)}</TableCell>
                  <TableCell>{row.external_responsibility ? "Yes" : "—"}</TableCell>
                  <TableCell>{row.quality_effect === "confirmed" ? "Counts" : "Neutral"}</TableCell>
                  <TableCell>{(row.training || []).length ? `${row.training.length} corrective` : "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Box>
  );
}
