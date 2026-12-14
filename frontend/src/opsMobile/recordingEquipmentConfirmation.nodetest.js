import assert from "node:assert/strict";
import { test } from "node:test";
import { TRANSLATIONS } from "../i18n/translations.js";
import {
  loadPinHubAppSession, loadPinHubSession, markPinHubAppSession, savePinHubSession,
} from "../utils/pinHubSession.js";
import { recordingPhoneAvailable, recordingPhoneStatus } from "./recordingEquipment.js";
import {
  clearRecordingPinCredentials, confirmedRecordingCollection, confirmedRecordingReturn, formatRecordingReturnDuration,
  formatRecordingReturnTime, startRecordingReturnCountdown,
} from "./recordingEquipmentConfirmation.js";

const assignment = { id: 41, phone_number: 4, collected_at: "2026-12-13T14:00:00-05:00" };
const receipt = {
  ...assignment,
  employee_name: "Ana Smith",
  returned_at: "2026-12-13T15:02:07-05:00",
  duration_seconds: 3727,
};

test("confirms only an active server assignment for the selected phone with a real collection time", () => {
  assert.deepEqual(confirmedRecordingCollection(4, { assignment }, "Ana Smith"), {
    employee_name: "Ana Smith", phone_number: 4, collected_at: assignment.collected_at,
  });
  for (const data of [null, {}, { assignment: null }, { assignment: { ...assignment, id: 0 } },
    { assignment: { ...assignment, phone_number: 9 } },
    { assignment: { ...assignment, returned_at: receipt.returned_at } },
    { assignment: { ...assignment, collected_at: "2026-12-13T14:00:00" } }]) {
    assert.equal(confirmedRecordingCollection(4, data, "Ana Smith"), null);
  }
});

test("requires a matching checkout receipt or the legacy explicit cleared assignment", () => {
  assert.deepEqual(
    confirmedRecordingReturn(assignment, { assignment: null, returned_assignment: receipt }, "Cached Name"),
    {
      phone_number: 4, employee_name: "Ana Smith", collected_at: assignment.collected_at,
      returned_at: receipt.returned_at, duration_seconds: 3727,
    },
  );
  assert.deepEqual(confirmedRecordingReturn(assignment, { assignment: null }, "Cached Name"), {
    phone_number: 4, employee_name: "Cached Name", collected_at: assignment.collected_at,
  });
  for (const data of [null, {}, { assignment }, { assignment: null, returned_assignment: { ...receipt, id: 42 } },
    { returned_assignment: { ...receipt, phone_number: 5 } }, { returned_assignment: { ...receipt, returned_at: null } }]) {
    assert.equal(confirmedRecordingReturn(assignment, data, "Cached Name"), null);
  }
});

test("formats the actual return instant in Eastern time and duration in EN/ES", () => {
  assert.match(formatRecordingReturnTime("2026-07-14T01:02:07Z", "en"), /Jul 13, 2026.*9:02:07 PM ET$/);
  assert.match(formatRecordingReturnTime("2026-07-14T01:02:07Z", "es"), /13.*9:02:07.* ET$/);
  assert.equal(formatRecordingReturnTime("2026-07-14T01:02:07", "en"), "—");
  const translate = (locale) => (key, vars) =>
    TRANSLATIONS[locale][key].replace(/\{(\w+)\}/g, (_, field) => vars[field]);
  assert.equal(formatRecordingReturnDuration(3727, translate("en")), "1 hr 2 min 7 s");
  assert.equal(formatRecordingReturnDuration(3727, translate("es")), "1 h 2 min 7 s");
  assert.equal(formatRecordingReturnDuration(0, translate("es")), "0 s");
  assert.equal(formatRecordingReturnDuration(undefined, translate("en")), "—");
});

test("only permits available numbers and prioritizes inactive then occupied over reserved", () => {
  const status = {
    can_check_in: true, assignment: null,
    inactive_phone_numbers: [8], occupied_phone_numbers: [3, 8], reserved_phone_numbers: [3, 4, 8],
  };
  assert.deepEqual([1, 3, 4, 8].map((number) => recordingPhoneStatus(status, number)),
    ["available", "occupied", "reserved", "inactive"]);
  assert.deepEqual([1, 3, 4, 8, 21].map((number) => recordingPhoneAvailable(status, number)),
    [true, false, false, false, false]);
  assert.equal(recordingPhoneAvailable({ ...status, can_check_in: false }, 1), false);
  assert.equal(recordingPhoneAvailable({ ...status, assignment }, 1), false);
  assert.equal(recordingPhoneAvailable({ can_check_in: true, assignment: null }, 4), true);
});

test("ticks through four to one and calls the lock exactly at five seconds", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 0 });
  const ticks = [];
  const lock = t.mock.fn();
  startRecordingReturnCountdown((seconds) => ticks.push(seconds), lock, Date.now);
  for (let second = 1; second <= 4; second += 1) t.mock.timers.tick(1000);
  assert.deepEqual(ticks, [4, 3, 2, 1]);
  t.mock.timers.tick(999);
  assert.equal(lock.mock.callCount(), 0);
  t.mock.timers.tick(1);
  t.mock.timers.tick(5000);
  assert.equal(lock.mock.callCount(), 1);
});

test("cleanup cancels both further countdown ticks and the automatic lock", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 0 });
  const ticks = [];
  const lock = t.mock.fn();
  const cancel = startRecordingReturnCountdown((seconds) => ticks.push(seconds), lock, Date.now);
  t.mock.timers.tick(1000);
  cancel();
  cancel();
  t.mock.timers.tick(12_000);
  assert.deepEqual(ticks, [4]);
  assert.equal(lock.mock.callCount(), 0);
});

test("a throttled countdown locks on the first timer callback past the deadline", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 0 });
  const tick = t.mock.fn();
  const lock = t.mock.fn();
  startRecordingReturnCountdown(tick, lock, Date.now);
  t.mock.timers.tick(7000);
  assert.equal(tick.mock.callCount(), 0);
  assert.equal(lock.mock.callCount(), 1);
});

for (const slug of ["washpro", "veewash"]) {
  test(`clears only the current ${slug} PIN credentials while leaving other session data untouched`, (t) => {
    const data = new Map([["washpro_locale", "es"], ["unrelated", "value"]]);
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
    Object.defineProperty(globalThis, "sessionStorage", {
      configurable: true,
      value: {
        getItem: (key) => data.get(key) ?? null,
        setItem: (key, value) => data.set(key, value),
        removeItem: (key) => data.delete(key),
      },
    });
    t.after(() => {
      if (descriptor) Object.defineProperty(globalThis, "sessionStorage", descriptor);
      else delete globalThis.sessionStorage;
    });
    const hub = {
      token: "current", pin: "1234", organization_slug: slug,
      attendance: { clocked_in: true, on_break: true },
    };
    savePinHubSession(hub);
    markPinHubAppSession(slug, "inventory");
    const previousSize = data.size;
    assert.equal(clearRecordingPinCredentials("stale"), false);
    assert.deepEqual(loadPinHubSession(), hub);
    assert.equal(loadPinHubAppSession().organization_slug, slug);
    assert.equal(data.size, previousSize);

    assert.equal(clearRecordingPinCredentials("current"), true);
    assert.equal(loadPinHubSession(), null);
    assert.equal(loadPinHubAppSession(), null);
    assert.equal(clearRecordingPinCredentials("current"), false);
    assert.deepEqual([...data], [["washpro_locale", "es"], ["unrelated", "value"]]);
  });
}
