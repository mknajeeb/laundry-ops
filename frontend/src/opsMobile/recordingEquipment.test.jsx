import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { HUB_DESTINATIONS, hubDestinationVisible } from "../components/management/ManagementHubNav";
import { RECORDING_EQUIPMENT_PERMISSIONS } from "../constants/recordingEquipmentAccess";
import { routeModuleGate } from "../constants/tenantNav";
import { I18nProvider } from "../i18n/I18nContext";
import { TRANSLATIONS } from "../i18n/translations";
import { displayMachineNumber } from "../utils/lostFoundLocation";
import { isTenantModuleEnabled } from "../utils/platformAccess";
import OpsNumberPad from "./OpsNumberPad";
import RecordingEquipmentPhonePad from "./RecordingEquipmentPhonePad";
import RecordingEquipmentReturnConfirmation from "./RecordingEquipmentReturnConfirmation";
import { buildPinLauncherTiles, shapeWashproPinHomeTiles } from "./buildPinLauncherTiles";
import {
  activeRecordingAssignment,
  createRecordingActionState,
  RECORDING_PHONE_NUMBERS,
  recordingPhoneAvailable,
  recordingReturnFromBreak,
} from "./recordingEquipment";

const availability = {
  assignment: null, occupied_phone_numbers: [3, 20], inactive_phone_numbers: [8],
  reserved_phone_numbers: [5], can_check_in: true,
};
const assignment = { id: 41, phone_number: 4, collected_at: "2026-12-13T14:00:00-05:00", returned_at: null };
const errorWithStatus = (status) => ({ response: { status } });

function renderLocalized(element, locale) {
  vi.stubGlobal("localStorage", { getItem: () => locale });
  try {
    return renderToStaticMarkup(<I18nProvider><MemoryRouter>{element}</MemoryRouter></I18nProvider>);
  } finally {
    vi.unstubAllGlobals();
  }
}

describe.each(["washpro", "veewash"])("Recording Equipment access for %s", (slug) => {
  const attendance = { clocked_in: false };
  const build = (features) => shapeWashproPinHomeTiles(
    buildPinLauncherTiles({ features, attendance }),
    { organizationSlug: slug, attendance },
  );
  const recordingTile = (feature) => build({ recording_equipment: feature })
    .find(({ id }) => id === "recording_equipment");

  it("uses the server's off-clock return exception and keeps equipment independent of Issues", () => {
    expect(recordingTile({ allowed: false })).toBeUndefined();
    expect(recordingTile({ allowed: true, hidden: true })).toBeUndefined();
    expect(recordingTile({ allowed: true, disabled: true, clock_in_required: true })).toMatchObject({ disabled: true });
    expect(recordingTile({ allowed: true, clock_in_required: true, has_active_assignment: true })).toMatchObject({
      label: "Recording Equipment",
      group: "work",
    });
    expect(recordingTile({ allowed: true, clock_in_required: true, has_active_assignment: true }).disabled)
      .toBeUndefined();
    expect(build({ issues: { allowed: true } }).some(({ id }) => id === "recording_equipment")).toBe(false);
    expect(recordingReturnFromBreak({ allowed: true })).toBe(false);
    expect(recordingReturnFromBreak({ allowed: true, has_active_assignment: true })).toBe(true);
    expect(recordingReturnFromBreak({ allowed: false, has_active_assignment: true })).toBe(false);
  });

  it("keeps the Management compartment off without both entitlement and explicit permission", () => {
    const destination = HUB_DESTINATIONS.find(({ id }) => id === "recording_equipment");
    const user = { roles: ["MANAGER"], organization_slug: slug };
    const enabled = { ...user, tenant_modules: { recording_equipment: true, issues: false, scoreboard: false } };
    const view = (key) => key === RECORDING_EQUIPMENT_PERMISSIONS.view;
    expect(hubDestinationVisible(destination, user, view)).toBe(false);
    expect(hubDestinationVisible(destination, { ...user, tenant_modules: { issues: true } }, view)).toBe(false);
    expect(hubDestinationVisible(destination, { ...user, tenant_modules: { recording_equipment: false } }, view)).toBe(false);
    expect(hubDestinationVisible(destination, enabled)).toBe(false);
    expect(hubDestinationVisible(destination, enabled, view)).toBe(true);
    expect(hubDestinationVisible(destination, { ...enabled, roles: ["FRONT_DESK"] }, view)).toBe(true);
    const routeGate = routeModuleGate("/management/recording-equipment");
    expect(routeGate.recordingAction).toBe("view");
    expect(routeGate.moduleKey).toBe(destination.moduleKey);
    expect(isTenantModuleEnabled(user, routeGate.moduleKey)).toBe(false);
  });
});

it("renders 1–20 with unavailable numbers disabled and preserves Report Issue formatting", () => {
  const html = renderToStaticMarkup(
    <OpsNumberPad
      label="Phone"
      options={RECORDING_PHONE_NUMBERS}
      value={4}
      onChange={() => {}}
      isDisabled={(number) => !recordingPhoneAvailable(availability, number)}
    />,
  );
  expect(html).toContain('role="group" aria-label="Phone"');
  expect(html.match(/<button\b/g)).toHaveLength(20);
  expect(html).toMatch(/<button[^>]* disabled=""[^>]*>3<\/button>/);
  expect(html).toMatch(/<button[^>]* disabled=""[^>]*>5<\/button>/);
  expect(html).toMatch(/<button[^>]* disabled=""[^>]*>8<\/button>/);
  expect(html).toMatch(/<button[^>]* disabled=""[^>]*>20<\/button>/);
  expect(html).toMatch(/<button[^>]*aria-pressed="true"[^>]*>4<\/button>/);
  const report = renderToStaticMarkup(
    <OpsNumberPad label="Folding Table" options={["F004"]} value="F004" onChange={() => {}} formatNumber={displayMachineNumber} />,
  );
  expect(report).toMatch(/<button[^>]*aria-pressed="true"[^>]*>4<\/button>/);
  expect(TRANSLATIONS.es).toMatchObject({
    "shell.hub.recording_equipment": "Equipo de grabación",
    "recordingEquipment.phone": "Teléfono",
    "recordingEquipment.collect": "Recoger equipo",
    "recordingEquipment.return": "Devolver equipo",
  });
});

it.each(["en", "es"])("renders distinct employee phone states and no assignee details in %s", (locale) => {
  const html = renderLocalized(
    <RecordingEquipmentPhonePad
      status={{ ...availability, reserved_assignments: [{ phone_number: 5, employee_name: "Hidden Name" }] }}
      value={4}
      onChange={() => {}}
    />,
    locale,
  );
  const buttons = html.match(/<button\b[\s\S]*?<\/button>/g);
  expect(buttons).toHaveLength(20);
  const states = [[4, "available", "✓"], [3, "occupied", "●"], [5, "reserved", "◆"], [8, "inactive", "–"]];
  for (const [number, state, marker] of states) {
    expect(buttons[number - 1]).toContain(TRANSLATIONS[locale][`recordingEquipment.pinPhone.${state}`]);
    expect(buttons[number - 1]).toContain(marker);
    expect(buttons[number - 1].includes('disabled=""')).toBe(state !== "available");
  }
  expect(buttons[3]).toContain('aria-pressed="true"');
  expect(html).not.toContain("Hidden Name");
  for (const [status, saving] of [[availability, true], [{ ...availability, can_check_in: false }, false]]) {
    const disabled = renderLocalized(<RecordingEquipmentPhonePad status={status} saving={saving} />, locale);
    expect(disabled.match(/<button[^>]* disabled=""/g)).toHaveLength(20);
  }
});

it.each(["en", "es"])("renders the confirmed collection and only offers a PIN exit in %s", (locale) => {
  const html = renderLocalized(
    <RecordingEquipmentReturnConfirmation
      slug="washpro"
      kind="collection"
      receipt={{ ...assignment, employee_name: "Ana Smith" }}
    />,
    locale,
  );
  const strings = TRANSLATIONS[locale];
  for (const text of [
    strings["recordingEquipment.collected"], strings["recordingEquipment.collectedAt"], "Ana Smith",
    "2:00:00", "ET", strings["recordingEquipment.pinReturn.countdown"].replace("{seconds}", "5"),
    strings["recordingEquipment.pinReturn.lock"],
  ]) expect(html).toContain(text);
  for (const key of ["returned", "returnedAt", "return", "collect", "pinReturn.duration"]) {
    expect(html).not.toContain(strings[`recordingEquipment.${key}`]);
  }
});

it.each(["en", "es"])("renders the confirmed return and only offers a PIN exit in %s", (locale) => {
  const html = renderLocalized(
    <RecordingEquipmentReturnConfirmation
      slug="washpro"
      receipt={{
        ...assignment, employee_name: "Ana Smith", returned_at: "2026-12-13T20:01:07Z", duration_seconds: 3667,
      }}
    />,
    locale,
  );
  expect(html).toContain(TRANSLATIONS[locale]["recordingEquipment.returned"]);
  expect(html).toContain("Ana Smith");
  expect(html).toContain("2:00:00");
  expect(html).toContain("3:01:07");
  expect(html).toContain("ET");
  expect(html).toContain("1 min 7 s");
  expect(html).toContain('role="timer"');
  expect(html).toContain(TRANSLATIONS[locale]["recordingEquipment.pinReturn.countdown"].replace("{seconds}", "5"));
  expect(html).toContain(TRANSLATIONS[locale]["recordingEquipment.pinReturn.lock"]);
  expect(html).not.toContain(TRANSLATIONS[locale]["recordingEquipment.collect"]);
});

describe("Recording Equipment actions", () => {
  it("blocks collection when clock-in is required but returns an active assignment by ID", async () => {
    const status = { ...availability, assignment, can_check_in: false };
    expect(recordingPhoneAvailable(status, 1)).toBe(false);
    expect(activeRecordingAssignment(status)).toBe(assignment);
    const checkOut = vi.fn().mockResolvedValue(availability);
    const result = await createRecordingActionState().run({ assignment, checkOut });
    expect(checkOut).toHaveBeenCalledWith(41);
    expect(activeRecordingAssignment(result)).toBeNull();
  });

  it("uses one UUID through duplicate taps and an uncertain result, then starts a new intent", async () => {
    let rejectInFlight;
    const first = new Promise((_, reject) => { rejectInFlight = reject; });
    const checkIn = vi.fn()
      .mockReturnValueOnce(first)
      .mockResolvedValue({ ...availability, assignment });
    const nextUuid = vi.fn().mockReturnValueOnce("first").mockReturnValueOnce("second");
    const action = createRecordingActionState(nextUuid);
    const request = action.run({ phoneNumber: 4, checkIn });
    expect(action.pending).toBe(true);
    expect(await action.run({ phoneNumber: 4, checkIn })).toBeUndefined();
    expect(checkIn).toHaveBeenCalledTimes(1);
    rejectInFlight(new Error("network disconnected"));
    await expect(request).rejects.toThrow("network disconnected");
    expect(await action.run({ phoneNumber: 4, checkIn })).toHaveProperty("assignment", assignment);
    await action.run({ phoneNumber: 4, checkIn });
    expect(checkIn.mock.calls).toEqual([[4, "first"], [4, "first"], [4, "second"]]);
  });

  it("reissues after a definite conflict or changing phones, but preserves an uncertain same-phone intent", async () => {
    const action = createRecordingActionState(vi.fn()
      .mockReturnValueOnce("a").mockReturnValueOnce("b").mockReturnValueOnce("c"));
    const checkIn = vi.fn()
      .mockRejectedValueOnce(errorWithStatus(409))
      .mockRejectedValueOnce(errorWithStatus(503))
      .mockResolvedValue(availability);
    await expect(action.run({ phoneNumber: 4, checkIn })).rejects.toEqual(errorWithStatus(409));
    await expect(action.run({ phoneNumber: 4, checkIn })).rejects.toEqual(errorWithStatus(503));
    action.selecting(7);
    action.selecting(4);
    await action.run({ phoneNumber: 4, checkIn });
    expect(checkIn.mock.calls).toEqual([[4, "a"], [4, "b"], [4, "c"]]);
  });

  it("creates an actual UUID for the backend", async () => {
    const checkIn = vi.fn().mockResolvedValue(availability);
    await createRecordingActionState().run({ phoneNumber: 4, checkIn });
    expect(checkIn).toHaveBeenCalledWith(4, expect.stringMatching(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    ));
  });
});
