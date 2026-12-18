import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import PinOpsDashboardFlow from "../opsMobile/PinOpsDashboardFlow";
import PinPayrollFlow from "../opsMobile/PinPayrollFlow";
import PinScanChronologyFlow from "../opsMobile/PinScanChronologyFlow";

const SCAN = {
  weighing: {
    summary: { total_sessions: 0, total_stage_seconds: 0 },
    sessions: [
      {
        bag_id: "B1044",
        employee: "Ana Rivera",
        time_et: "2026-11-21 09:14:00",
        weight_lbs: 18.2,
        local_session_id: null,
        session_status: "unassigned",
      },
      {
        bag_id: "B1048",
        employee: "",
        time_et: "2026-11-21 09:22:00",
        weight_lbs: 11.5,
        local_session_id: null,
        session_status: "unassigned",
      },
    ],
    local_sessions: {
      summary: {
        total_scans: 2,
        unassigned_scans: 2,
        total_sessions: 0,
        total_hours: 0,
        scans_per_hour: null,
      },
      sessions: [],
    },
  },
  sorting: {
    summary: { total_sessions: 1, total_stage_seconds: 900 },
    sessions: [
      {
        bag_id: "B1044",
        employee: "Ana Rivera",
        sort_time_et: "2026-11-21 10:02:00",
        local_session_id: 4,
        session_status: "matched",
      },
    ],
    local_sessions: {
      summary: { total_scans: 1, unassigned_scans: 0, total_sessions: 1, total_hours: 1.5, scans_per_hour: 0.67 },
      sessions: [{ id: 4 }],
    },
  },
  washing: {
    summary: { total_sessions: 1, unique_bags_washed: 1, unique_machines_used: 1 },
    sessions: [
      {
        bag_id: "B1044",
        employee: "Luis Ortega",
        washer_rack: "Washer 3",
        wash_time_et: "2026-11-21 11:10:00",
        local_session_id: null,
        session_status: "unassigned",
      },
    ],
    local_sessions: {
      summary: { total_scans: 1, unassigned_scans: 1, total_sessions: 0, total_hours: 0 },
      sessions: [],
    },
  },
  drying: {
    summary: { total_sessions: 1, unique_machines_used: 1, most_used_machine: "Dryer 2" },
    sessions: [
      {
        bag_id: "B1044",
        employee: "Luis Ortega",
        dryer_rack: "Dryer 2",
        dry_time_et: "2026-11-21 12:05:00",
        local_session_id: 8,
        session_status: "matched",
      },
    ],
    local_sessions: {
      summary: { total_scans: 1, unassigned_scans: 0, total_sessions: 1, total_hours: 0.75, scans_per_hour: 1.33 },
      sessions: [{ id: 8 }],
    },
  },
  folder: {
    summary: { total_sessions: 1, complete_sessions: 0, incomplete_sessions: 1, total_stage_seconds: 0 },
    sessions: [
      {
        bag_id: "B1048",
        employee: "Sam Cole",
        start_et: "2026-11-21 13:40:00",
        status: "incomplete_open",
        weight_lbs: 11.5,
        local_session_id: null,
        session_status: "unassigned",
      },
    ],
    local_sessions: {
      summary: { total_scans: 1, unassigned_scans: 1, total_sessions: 0, total_hours: 0 },
      sessions: [],
    },
  },
  user_activity: {
    summary: {
      active_employees: 2,
      total_activities: 2,
      weighing_count: 0,
      sorting_sessions: 1,
      washer_loads: 1,
      dryer_loads: 0,
      folder_sessions: 0,
    },
    employee_groups: [
      {
        employee: "Ana Rivera",
        activities: [
          {
            employee: "Ana Rivera",
            activity_type: "sorting",
            activity_label: "Sorting",
            time_et: "2026-11-21 10:02:00",
            bag_id: "B1044",
            source: "scan",
          },
        ],
      },
      {
        employee: "Luis Ortega",
        activities: [
          {
            employee: "Luis Ortega",
            activity_type: "washing",
            activity_label: "Washing",
            time_et: "2026-11-21 11:10:00",
            bag_id: "B1044",
            machine_or_rack: "Washer 3",
            source: "scan",
          },
        ],
      },
    ],
  },
};

const PAYROLL = [
  {
    id: 11,
    batch_name: "1099 Nov 10",
    worker_category: "contractor_1099",
    worker_category_label: "1099",
    pay_period_start: "2026-11-10",
    pay_period_end: "2026-11-16",
    worker_count: 2,
    approved_hours: 40,
    gross_amount: 800,
    payroll_display: {
      display_status: "ready_to_pay",
      display_status_label: "Ready To Pay",
    },
    lines: [
      {
        id: 1, worker_name: "Ana Rivera", approved_hours: 24, gross_amount: 500, total_deductions: 0,
        obligation_amount: 500, paid_amount: 500, outstanding_amount: 0, payment_status: "paid",
        payments: [{ amount: 500, payment_date: "2026-11-15", payment_method: "cash" }],
      },
      {
        id: 2, worker_name: "Luis Ortega", approved_hours: 16, gross_amount: 300, total_deductions: 0,
        obligation_amount: 300, paid_amount: 100, outstanding_amount: 200, payment_status: "partial",
        payments: [{ amount: 100, payment_date: "2026-11-09", payment_method: "check" }],
        can_record_payment: true,
        payout_settlement: { net_payroll: 300, outstanding: 200 },
        payout_details: { payment: { method: "check", date: "2026-11-16", check_number: "EXAMPLE-001" } },
      },
    ],
  },
  {
    id: 12,
    batch_name: "W-2 Nov 10",
    worker_category: "w2",
    worker_category_label: "W-2",
    pay_period_start: "2026-11-10",
    pay_period_end: "2026-11-16",
    approved_hours: 80,
    gross_amount: 1600,
    payroll_display: {
      display_status: "ready_for_payroll",
      display_status_label: "Ready For Payroll",
    },
    lines: [{
      id: 3, worker_name: "Ana Rivera", approved_hours: 80, gross_amount: 1600, total_deductions: 200,
      obligation_amount: 1400, paid_amount: 0, outstanding_amount: 1400, payment_status: "unpaid", payments: [],
    }],
  },
  {
    id: 13,
    batch_name: "Temp Nov 3",
    worker_category: "temp",
    worker_category_label: "Temp",
    pay_period_start: "2026-11-03",
    pay_period_end: "2026-11-09",
    approved_hours: 4,
    gross_amount: 100,
    payroll_display: { display_status: "paid", display_status_label: "Paid" },
    lines: [{
      id: 4, worker_name: "Sam Cole", approved_hours: 4, gross_amount: 100, total_deductions: 0,
      obligation_amount: 100, paid_amount: 100, outstanding_amount: 0, payment_status: "paid",
      payments: [{ amount: 100, payment_date: "2026-11-11", payment_method: "zelle" }],
    }],
  },
];

function payrollPreview() {
  const batches = structuredClone(PAYROLL);
  const access = { details_allowed: true, payment_actions_allowed: true };
  const periods = [...new Map(batches.map(({ pay_period_start: start, pay_period_end: end }) =>
    [start, { start, end }])).values()];
  const sum = (rows, key) => rows.reduce((total, row) => total + (row[key] || 0), 0);
  const scopedEvents = (line, from, to) => line.payments.filter(({ payment_date: day }) => from <= day && day <= to);
  const tally = (items, basis, from, to) => {
    const lines = items.flatMap((item) => item.lines);
    const payments = basis === "paid" ? lines.flatMap((line) => scopedEvents(line, from, to))
      : lines.flatMap((line) => line.payments);
    const workers = basis === "paid" ? lines.filter((line) => scopedEvents(line, from, to).length) : lines;
    return {
      batch_count: items.length,
      worker_count: new Set(workers.map((line) => line.worker_name)).size,
      payroll_entry_count: workers.length,
      payment_count: payments.length,
      paid_amount: sum(payments, "amount"),
      ...(basis === "period" ? {
        approved_hours: sum(items, "approved_hours"),
        gross_amount: sum(items, "gross_amount"),
        obligation_amount: sum(lines, "obligation_amount"),
        outstanding_amount: sum(lines, "outstanding_amount"),
      } : {}),
    };
  };
  return {
    today: "2026-11-16",
    list: async ({ basis, from_date: from, to_date: to }) => {
      const items = batches.filter((batch) => basis === "period"
        ? batch.pay_period_start <= to && batch.pay_period_end >= from
        : batch.lines.some((line) => scopedEvents(line, from, to).length));
      return { data: {
        ...access,
        items: items.map(({ lines, ...batch }) => ({
          ...batch, payment_summary: tally([{ ...batch, lines }], basis, from, to),
        })),
        summary: tally(items, basis, from, to),
        periods: basis === "period" ? periods : [],
      } };
    },
    detail: async (id) => {
      const batch = batches.find((item) => item.id === id);
      return { data: { ...structuredClone(batch), ...access, payment_summary: tally([batch], "period") } };
    },
    record: async (id, { payments }) => {
      const batch = batches.find((item) => item.id === id);
      payments.forEach((payment) => {
        const line = batch.lines.find((item) => item.id === payment.line_id);
        const amount = payment.amount ?? line.outstanding_amount;
        line.payments.push({
          amount, payment_date: payment.payment_date, payment_method: payment.payment_method,
          payment_reference: payment.reference, check_number: payment.check_number,
        });
        line.paid_amount = Math.round((line.paid_amount + amount) * 100) / 100;
        line.outstanding_amount = Math.round((line.outstanding_amount - amount) * 100) / 100;
        line.payout_settlement.outstanding = line.outstanding_amount;
        line.payment_status = line.outstanding_amount ? "partially_paid" : "paid";
        line.can_record_payment = line.outstanding_amount > 0;
      });
      if (batch.lines.every((line) => line.payment_status === "paid")) {
        batch.payroll_display = { display_status: "paid", display_status_label: "Paid" };
      }
      return { data: { ok: true, batch_id: id, count: payments.length } };
    },
  };
}

export function DevPinScanPreviewPage() {
  return <PinScanChronologyFlow onBack={() => {}} onLock={() => {}} preview={SCAN} />;
}

export function DevPinPayrollPreviewPage() {
  const preview = useMemo(() => payrollPreview(), []);
  return (
    <PinPayrollFlow
      onBack={() => {}}
      onLock={() => {}}
      preview={preview}
    />
  );
}

export function DevPinDashboardPreviewPage() {
  const navigate = useNavigate();
  return (
    <PinOpsDashboardFlow
      onBack={() => {}}
      onLock={() => {}}
      onOpen={(module) => {
        if (module === "issues") navigate("/dev/pin-issues");
        else if (module === "scan") navigate("/dev/pin-scan");
        else if (module === "payroll") navigate("/dev/pin-payroll");
      }}
      preview={{
        today: "2026-11-21",
        issuesToday: 3,
        issuesOpenToday: 2,
        outstanding: 2,
        scans: 2,
        scansWithEmployee: 1,
        activities: 2,
        working: 1,
        workingNames: ["Maria Lopez"],
        pendingVerification: 1,
        completedTasks: 4,
        latestPayroll: {
          name: "W-2 Nov 10",
          payPeriodStart: "2026-11-10",
          payPeriodEnd: "2026-11-16",
          grossWages: 1600,
          payoutAmount: 1400,
        },
      }}
    />
  );
}
