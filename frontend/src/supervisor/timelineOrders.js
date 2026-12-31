import { wallEpochMs } from "../payroll/timeRecordGaps";

function intervalContains(event, stamp) {
  if (stamp == null || event?.startMs == null) return false;
  const end = event.endMs == null ? Number.POSITIVE_INFINITY : event.endMs;
  return stamp >= event.startMs && stamp <= end;
}

export function completionInRecord(order, record) {
  const stamp = wallEpochMs(order?.completion_at);
  const clockIn = wallEpochMs(record?.clock_in_at);
  const clockOut = wallEpochMs(record?.clock_out_at);
  if (stamp == null || clockIn == null) return false;
  if (stamp < clockIn) return false;
  if (clockOut != null && stamp > clockOut) return false;
  return true;
}

export function ordersForAttendanceRecord(orders, record, records) {
  return (orders || []).filter((order) => {
    if (completionInRecord(order, record)) return true;
    const covered = (records || []).some((row) => completionInRecord(order, row));
    return !covered && records?.[0]?.id === record?.id;
  });
}

export function orderException(order, event, record) {
  const stamp = wallEpochMs(order?.completion_at);
  const clockIn = wallEpochMs(record?.clock_in_at);
  const clockOut = wallEpochMs(record?.clock_out_at);
  if (stamp != null && clockIn != null && stamp < clockIn) return "Outside attendance";
  if (stamp != null && clockOut != null && stamp > clockOut) return "Outside attendance";
  if (!event) return "Outside a recorded interval";
  if (event.kind === "break") return "Completed during a break";
  if (event.kind === "gap") return "Completed during unallocated time";
  if (event.kind === "task") return "Completed during a task";
  if (event.kind === "session" && !event.folding) return "Completed during a non-folding session";
  if (order?.primary_category === "outside_session") return "Outside a recorded folding session";
  return "";
}

export function placeOrdersOnTimeline(events, orders, record) {
  const placed = (events || []).map((event) => ({ ...event, orders: [] }));
  const loose = [];
  for (const order of orders || []) {
    const stamp = wallEpochMs(order?.completion_at);
    const host = placed.find((event) => intervalContains(event, stamp));
    const exception = orderException(order, host, record);
    const row = { ...order, exception };
    if (host) host.orders.push(row);
    else loose.push(row);
  }
  return { events: placed, loose };
}

export function referenceForBag(reference, bagId) {
  return (reference?.bags || []).find((row) => String(row.bag_id) === String(bagId)) || null;
}
