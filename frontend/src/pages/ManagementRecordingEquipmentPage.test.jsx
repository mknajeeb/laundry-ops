import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { tenantShellNavItems } from "../constants/tenantNav";
import { I18nProvider } from "../i18n/I18nContext";
import {
  applyPartnerRecordingResponse, EMPTY_RECORDING_HISTORY_FILTERS, partnerRecordingParams,
} from "../utils/recordingEquipment";
import ManagementRecordingEquipmentPage, {
  PartnerRecordingEquipmentBoard, PartnerRecordingEquipmentHistory,
} from "./ManagementRecordingEquipmentPage";

const assignment = {
  id: "shared-assignment", phone_number: 8, employee_name: "Current Employee",
  recording_username: "recorder8", status: "in_use", collected_at: "2026-12-14T05:10:00Z",
  duration_seconds: 3660, serial_number: "private serial", returned_by_name: "private actor",
};
const phones = [
  { phone_number: 3, status: "overdue", assignment: null },
  { phone_number: 8, status: "in_use", recording_username: "recorder8", assigned_employee_name: "Fixed Employee", assignment },
  { phone_number: 20, status: "available", assignment: null },
];
const board = { phones, summary: { available: 9, in_use: 8, overdue: 2, inactive: 3, unavailable: 7 } };
const historyRequest = { filters: EMPTY_RECORDING_HISTORY_FILTERS, cursors: [null] };

function render(component) {
  vi.stubGlobal("localStorage", { getItem: () => "en" });
  return renderToStaticMarkup(<I18nProvider>{component}</I18nProvider>).replace(/<style[\s\S]*?<\/style>/g, "");
}

afterEach(() => vi.unstubAllGlobals());

it("uses the partner dashboard label and leaves legacy module routes unchanged", () => {
  const user = {
    organization_slug: "veewash", roles: ["RINSE"],
    partnerModules: { performance: true, recording_equipment: true },
  };
  expect(tenantShellNavItems(user).map(({ label, to }) => [label, to])).toEqual([
    ["Performance", "/rinse/performance"],
    ["Recording Equipment Dashboard", "/management/recording-equipment"],
  ]);
  expect(tenantShellNavItems({ ...user, organization_slug: "washpro" }).map(({ to }) => to))
    .not.toContain("/management/recording-equipment");
  const html = render(<ManagementRecordingEquipmentPage user={user} />);
  expect(html).toContain("Recording Equipment Dashboard");
  expect(html).toContain("Read only");
  expect(html).not.toContain("View assignment history");
});

it("shows authoritative totals and scoped phone states, separating the fixed assignee from the holder", () => {
  const html = render(<PartnerRecordingEquipmentBoard board={board} />);
  for (const [label, count] of [["Available", 9], ["In use", 8], ["Overdue", 2], ["Inactive", 3]]) {
    expect(html).toMatch(new RegExp(`${label}(?:(?!<\\/li>).)*<p[^>]*>${count}<\\/p>`));
  }
  const hiddenHolder = html.match(/Mobile Phone 3.*?(?=Mobile Phone 8)/)?.[0];
  expect(hiddenHolder).toContain("Details not shared");
  expect(hiddenHolder).not.toContain("No current holder");
  expect(html).toMatch(/Fixed assignee:.*Fixed Employee.*Current holder:.*Current Employee/);
  expect(html).toContain("Mobile Phone 20");
  expect(html).toContain("recorder8");
  expect(html).toContain("2026-12-14 00:10:00 ET");
  expect(html).toContain("1 hr 1 min");
  expect(html).not.toMatch(/Mobile Phone 1<|Status unavailable|<button|serial|private actor|maintenance|attendance/i);
});

it.each([undefined, false, "true"])("does not render or retain history when the grant is %s", (history_available) => {
  const data = { ...board, history_available, history: [assignment], next_before_id: "opaque-cursor" };
  const result = applyPartnerRecordingResponse(null, data, historyRequest);
  expect(result.history).toBeNull();
  expect(result.board.history_available).toBe(false);
  const html = render(<PartnerRecordingEquipmentHistory
    board={data} history={{ ...historyRequest, rows: [assignment] }}
  />);
  expect(html).toBe("");
});

it("keeps history on demand, scopes rows and invalidates loaded history when the grant or phones change", () => {
  expect(partnerRecordingParams()).toEqual({ summary_only: 1 });
  expect(partnerRecordingParams(historyRequest)).toEqual({ summary_only: 0 });
  expect(partnerRecordingParams({ filters: { ...historyRequest.filters, phone_number: "8" }, cursors: [null, "opaque"] }))
    .toEqual({ summary_only: 0, phone_number: 8, before_id: "opaque" });

  const granted = { ...board, history_available: true, history_scope: "authorization-window" };
  const summary = applyPartnerRecordingResponse(null, { ...granted, history: [assignment] }, null);
  expect(summary.history).toBeNull();
  const show = render(<PartnerRecordingEquipmentHistory {...summary} />);
  expect(show).toContain("View assignment history");
  expect(show).toContain("authorized to view each phone");
  expect(show).not.toContain("Current Employee");

  const detail = applyPartnerRecordingResponse(summary, {
    ...granted, history: [assignment, { ...assignment, phone_number: 1, employee_name: "Unshared Employee" }],
    next_before_id: "opaque-cursor", history_recording_usernames: ["recorder8"],
  }, historyRequest);
  expect(detail.history).toEqual({ ...historyRequest, rows: [assignment], usernames: ["recorder8"], next: "opaque-cursor" });
  const html = render(<PartnerRecordingEquipmentHistory {...detail} />);
  expect(html).toContain("Current Employee");
  expect(html).toContain("2026-12-14 00:10:00 ET");
  for (const label of ["From Date (ET)", "To Date (ET)", "All Usernames", "All Mobile Phones", "All statuses"]) {
    expect(html).toContain(label);
  }
  expect(html).not.toContain('name="employee"');
  expect(html).not.toMatch(/Unshared Employee|Serial number|private serial|private actor|exceptional return/i);
  expect(applyPartnerRecordingResponse(detail, granted, null).history).toBe(detail.history);
  expect(applyPartnerRecordingResponse(detail, { ...granted, history_scope: "new-window" }, null).history).toBeNull();
  expect(applyPartnerRecordingResponse(detail, { ...granted, history_scope: undefined }, null).history).toBeNull();
  expect(applyPartnerRecordingResponse(detail, { ...granted, phones: [phones[0]] }, null).history).toBeNull();
  expect(applyPartnerRecordingResponse(detail, { ...granted, history_available: false }, null).history).toBeNull();
  expect(applyPartnerRecordingResponse(detail, board, null).history).toBeNull();
});
