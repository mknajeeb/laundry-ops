import { wallEpochMs } from "../payroll/timeRecordGaps";

export function scanOutsideSessions(scan, records) {
  const stamp = wallEpochMs(scan?.time_et);
  if (stamp == null) return false;
  const segments = (records || []).flatMap((record) => record.role_segments || []);
  if (!segments.length) return true;
  return !segments.some((segment) => {
    const start = wallEpochMs(segment.started_at);
    const end = wallEpochMs(segment.ended_at);
    if (start == null) return false;
    const close = end == null ? Number.POSITIVE_INFINITY : end;
    return stamp >= start && stamp <= close;
  });
}
