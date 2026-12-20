import { describe, expect, it } from "vitest";
import { employeeDayTimeline, timelineRoleBreakdown } from "../components/weeklySchedule/weeklyScheduleRoles";
import { staffingFigures } from "./plannerGeometry";
import {
  autoScrollDelta,
  coverageShiftLedger,
  entriesForPeriod,
  hourCoverage,
  minutesToClock,
  movedShift,
  roleAvailability,
  roleCoverage,
  roleDayCoverage,
  productiveRoleHours,
  staffingHours,
  snapMinutes,
  breakAccounting,
  breakOverlapBands,
  overlappingBreakCount,
  placePopover,
  requirementFor,
  scheduleHourReconciliation,
  shiftHours,
  taskRollup,
} from "./plannerModel";

const fold = {
  user_id: 1,
  day_of_week: 1,
  start_time: "08:00",
  end_time: "16:00",
  role: "fold",
  break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
};

describe("productive role availability", () => {
  it("keeps payroll gross and net, then removes a timed task that is not already a break", () => {
    const shift = {
      user_id: 4,
      day_of_week: 1,
      start_time: "06:00",
      end_time: "16:00",
      role: "fold",
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
    };
    const task = {
      user_id: 4,
      day_of_week: 1,
      role: "floor_cleaning",
      timing_mode: "specific_time",
      start_time: "10:00",
      end_time: "10:30",
    };
    const result = productiveRoleHours([shift], [task], "fold", 1);
    expect(result.grossHours).toBe(10);
    expect(result.netHours).toBe(9.5);
    expect(result.productiveHours).toBe(9);
    expect(result.timedTaskHours).toBe(0.5);
  });

  it("does not subtract a timed task twice where it overlaps a break, or place an anytime task on the clock", () => {
    const shift = {
      user_id: 4,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
    };
    const overlapping = {
      user_id: 4,
      day_of_week: 1,
      timing_mode: "specific_time",
      start_time: "12:15",
      end_time: "12:45",
    };
    const anytime = {
      user_id: 4,
      day_of_week: 1,
      timing_mode: "anytime",
      estimated_minutes: 20,
    };
    const result = productiveRoleHours([shift], [overlapping, anytime], "fold", 1);
    expect(result.grossHours).toBe(8);
    expect(result.netHours).toBe(7.5);
    expect(result.timedTaskHours).toBe(0.25);
    expect(result.durationOnlyMinutes).toBe(20);
    expect(result.productiveHours).toBe(6.9167);
    const hour = roleCoverage([shift], "fold", 10, null, 1, [overlapping, anytime]);
    expect(hour.lowAvailable).toBe(1);
    expect(hour.slices.every((slice) => !(slice.onTaskIds || []).length)).toBe(true);
  });

  it("reduces a single-role day by an untimed allocation and leaves an anytime task with no minutes alone", () => {
    const shift = {
      user_id: 4,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
    };
    const allocated = { user_id: 4, day_of_week: 1, role: "fold", timing_mode: "anytime", estimated_minutes: 20 };
    const open = { user_id: 4, day_of_week: 1, role: "fold", timing_mode: "anytime" };
    const withMinutes = productiveRoleHours([shift], [allocated], "fold", 1);
    expect(withMinutes.grossHours).toBe(8);
    expect(withMinutes.netHours).toBe(8);
    expect(withMinutes.productiveHours).toBe(7.6667);
    expect(withMinutes.durationOnlyMinutes).toBe(20);
    const without = productiveRoleHours([shift], [open], "fold", 1);
    expect(without.productiveHours).toBe(8);
    expect(without.durationOnlyMinutes).toBe(0);
    expect(roleCoverage([shift], "fold", 10, null, 1, [allocated]).lowAvailable).toBe(1);
  });

  it("counts overlapping timed tasks once, keeps the break, and gives each shared participant their own time", () => {
    const person = (user_id) => ({
      user_id,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
    });
    const overlap = productiveRoleHours([person(4)], [
      { user_id: 4, day_of_week: 1, timing_mode: "specific_time", start_time: "10:00", end_time: "10:30" },
      { user_id: 4, day_of_week: 1, timing_mode: "specific_time", start_time: "10:15", end_time: "10:45" },
      { user_id: 4, day_of_week: 1, timing_mode: "specific_time", start_time: "12:00", end_time: "12:30" },
    ], "fold", 1);
    expect(overlap.grossHours).toBe(8);
    expect(overlap.netHours).toBe(7.5);
    expect(overlap.timedTaskHours).toBe(0.75);
    expect(overlap.productiveHours).toBe(6.75);
    const hour = roleCoverage([person(4)], "fold", 10, null, 1, [
      { user_id: 4, day_of_week: 1, timing_mode: "specific_time", start_time: "10:00", end_time: "10:30" },
    ]);
    expect(hour.lowAvailable).toBe(0);
    expect(hour.highAvailable).toBe(1);
    expect(hour.slices.map((slice) => [slice.start, slice.end, slice.available])).toEqual([
      ["10:00", "10:30", 0],
      ["10:30", "11:00", 1],
    ]);
    const shared = productiveRoleHours([person(7), person(8)], [
      { id: 1, user_id: 7, day_of_week: 1, timing_mode: "specific_time", start_time: "10:00", end_time: "10:30", assignment_group_id: "g", execution_mode: "shared" },
      { id: 2, user_id: 8, day_of_week: 1, timing_mode: "specific_time", start_time: "10:00", end_time: "10:30", assignment_group_id: "g", execution_mode: "shared" },
    ], "fold", 1);
    expect(shared.people).toBe(2);
    expect(shared.timedTaskHours).toBe(1);
    expect(shared.productiveHours).toBe(14);
    expect(shared.netHours).toBe(15);
  });

  it("leaves a duration-only task off every role when the shift has more than one role", () => {
    const shift = {
      user_id: 4,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "wash,fold",
      role_assignments: [
        { role: "wash", start_time: "08:00", end_time: "12:00" },
        { role: "fold", start_time: "12:00", end_time: "16:00" },
      ],
    };
    const anytime = { user_id: 4, day_of_week: 1, timing_mode: "anytime", estimated_minutes: 20 };
    const fold = productiveRoleHours([shift], [anytime], "fold", 1);
    const wash = productiveRoleHours([shift], [anytime], "wash", 1);
    expect(fold.productiveHours).toBe(fold.grossHours);
    expect(wash.productiveHours).toBe(wash.grossHours);
    expect(fold.durationOnlyMinutes).toBe(0);
    expect(fold.unattributedDurationMinutes).toBe(20);
    const named = { ...anytime, role: "fold" };
    const attributed = productiveRoleHours([shift], [named], "fold", 1);
    const other = productiveRoleHours([shift], [named], "wash", 1);
    expect(attributed.productiveHours).toBe(3.6667);
    expect(attributed.durationOnlyMinutes).toBe(20);
    expect(other.productiveHours).toBe(other.grossHours);
    expect(other.durationOnlyMinutes).toBe(0);
    const unrelated = productiveRoleHours([shift], [{ ...anytime, role: "lint" }], "fold", 1);
    expect(unrelated.productiveHours).toBe(unrelated.grossHours);
    expect(unrelated.durationOnlyMinutes).toBe(0);
    expect(unrelated.unattributedDurationMinutes).toBe(20);
  });
});

describe("planner period and coverage", () => {
  it("keeps week and day filters on the same entries", () => {
    const entries = [fold, { ...fold, user_id: 2, day_of_week: 2 }];
    expect(entriesForPeriod(entries, { mode: "week" })).toHaveLength(2);
    expect(entriesForPeriod(entries, { mode: "day", day: 1 }).map((entry) => entry.user_id)).toEqual([1]);
  });

  it("does not resize a shift when it moves", () => {
    const moved = movedShift(fold, { dayOfWeek: 3, startTime: "09:00" });
    expect(moved.end_time).toBe("17:00");
    expect(moved.day_of_week).toBe(3);
    expect(shiftHours(moved).gross).toBe(shiftHours(fold).gross);
  });

  it("removes a timed break from available coverage and keeps scheduled coverage", () => {
    const noon = hourCoverage([fold, { ...fold, user_id: 2, break_slots: [] }], 12);
    expect(noon.scheduled).toHaveLength(2);
    expect(noon.available.map((entry) => entry.user_id)).toEqual([2]);
    expect(shiftHours(fold)).toMatchObject({ gross: 8, net: 7.5 });
  });

  it("keeps unscheduled break minutes out of overlap and coverage", () => {
    const stored = {
      user_id: 26,
      start_time: "03:00",
      end_time: "11:30",
      role: "wash",
      break_minutes: 30,
      break_slots: null,
      role_assignments: null,
    };
    expect(shiftHours(stored)).toMatchObject({ gross: 8.5, timedBreak: 0.5, net: 8 });
    expect(overlappingBreakCount([stored, { ...stored, user_id: 19 }])).toBe(0);
    expect(hourCoverage([stored], 9).available).toHaveLength(1);
    expect(hourCoverage([stored], 9).onBreak).toHaveLength(0);
    const open = { user_id: 1, start_time: "06:00", end_time: "06:00", flexible_end: true, break_slots: [] };
    expect(hourCoverage([open], 10).scheduled).toHaveLength(0);
    expect(movedShift(open, { startTime: "07:00" }).end_time).toBe("06:00");
    expect(movedShift(open, { startTime: "07:00" }).flexible_end).toBe(true);
    const combined = { ...stored, role: "wash,attendant" };
    const combinedHour = roleCoverage([combined], "wash", 9, 1);
    expect(combinedHour.scheduled).toHaveLength(1);
    expect(combinedHour.available).toHaveLength(1);
    expect(combinedHour.onBreak).toHaveLength(0);
    expect(combinedHour.slices.every((slice) => slice.onBreak === 0)).toBe(true);
    expect(roleCoverage([stored], "wash", 9, 1).available).toHaveLength(1);
    const breaks = breakAccounting([stored, { ...stored, user_id: 19, break_minutes: 0 }, fold]);
    expect(breaks.unscheduledCount).toBe(1);
    expect(breaks.unscheduledHours).toBe(0.5);
    expect(breaks.timedHours).toBe(0.5);
    expect(breaks.overlapKnown).toBe(false);
    expect(requirementFor([], "wash", 1, 9)).toBeNull();
    expect(requirementFor([{ role: "wash", day_of_week: 1, start_time: "05:00", end_time: "13:00", required_headcount: 0 }], "wash", 1, 9)).toBe(0);
    expect(requirementFor([{ role: "wash", day_of_week: 1, start_time: "05:00", end_time: "13:00", required_headcount: 3 }], "wash", 2, 9)).toBeNull();
    expect(requirementFor([], "fold", 1, 12, { hourly_headcount: { 12: 2 } })).toBe(2);
    expect(roleCoverage([stored], "wash", 9, null).required).toBeNull();
    expect(roleCoverage([stored], "wash", 9, null).shortage).toBe(0);
  });

  it("warns above three overlapping timed breaks", () => {
    const crowd = [1, 2, 3, 4].map((user_id) => ({ ...fold, user_id }));
    expect(overlappingBreakCount(crowd)).toBe(4);
    const bands = breakOverlapBands([
      fold,
      { ...fold, user_id: 2 },
      { ...fold, user_id: 3, break_slots: [{ start_time: "12:00", end_time: "12:15", timed: true }] },
    ]);
    expect(bands.map((band) => [minutesToClock(band.start), minutesToClock(band.end), band.count])).toEqual([
      ["12:00", "12:15", 3],
      ["12:15", "12:30", 2],
    ]);
  });

  it("counts a shared task group once", () => {
    const rollup = taskRollup([
      { id: 1, assignment_group_id: "g", user_id: 1, status: "completed" },
      { id: 2, assignment_group_id: "g", user_id: 2, status: "pending_approval" },
      { id: 3, user_id: 3, status: "approved" },
    ]);
    expect(rollup.groups).toBe(2);
    expect(rollup.counts.total).toBe(2);
    expect(rollup.people.total).toBe(3);
  });

  it("snaps timeline edits and subtracts a break from role coverage", () => {
    expect(snapMinutes(12 * 60 + 7)).toBe(12 * 60);
    expect(minutesToClock(12 * 60 + 7)).toBe("12:00");
    const noon = roleCoverage(
      [fold, { ...fold, user_id: 2, role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }], break_slots: [] }],
      "fold",
      12,
      2,
    );
    expect(noon.scheduled).toHaveLength(2);
    expect(noon.available).toHaveLength(1);
    expect(noon.onBreak).toHaveLength(1);
    expect(noon.shortage).toBe(1);
    expect(noon.slices.map((slice) => [slice.start, slice.end, slice.scheduled, slice.available])).toEqual([
      ["12:00", "12:30", 2, 1],
      ["12:30", "13:00", 2, 2],
    ]);
  });

  it("shows who is actually available during a partial break", () => {
    const person = (user_id, break_slots = []) => ({
      user_id,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_slots,
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    });
    const entries = [
      person(1, [{ start_time: "10:00", end_time: "10:30", timed: true }]),
      person(2, [{ start_time: "10:00", end_time: "10:30", timed: true }]),
      person(3),
    ];
    const hour = roleCoverage(entries, "fold", 10, 3);
    expect(hour.scheduled).toHaveLength(3);
    expect(hour.slices.map((slice) => [slice.start, slice.end, slice.scheduled, slice.available, slice.onBreak])).toEqual([
      ["10:00", "10:30", 3, 1, 2],
      ["10:30", "11:00", 3, 3, 0],
    ]);
    expect(hour.lowAvailable).toBe(1);
    expect(hour.highAvailable).toBe(3);
    const totals = roleDayCoverage(entries, "fold", 1);
    expect(totals.people).toBe(3);
    expect(totals.grossHours).toBe(24);
    expect(totals.netHours).toBe(23);
    expect(totals.untimedHours).toBe(0);
    const rows = staffingHours(entries, [], "fold", 1);
    expect(rows.find((row) => row.hour === 10)).toMatchObject({ scheduled: 3, lowAvailable: 1, highAvailable: 3 });
    expect(rows.find((row) => row.hour === 11)).toMatchObject({ scheduled: 3, lowAvailable: 3, highAvailable: 3, onBreak: 0 });
  });

  it("splits overlapping and partial breaks without removing the rest of the hour", () => {
    const person = (user_id, start, end) => ({
      user_id,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_slots: [{ start_time: start, end_time: end, timed: true }],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    });
    const partial = roleAvailability([
      person(1, "10:15", "10:45"),
      person(2),
      person(3),
    ], "fold", { day: 1, start: 10 * 60, end: 11 * 60 });
    expect(partial.map((slice) => [slice.start, slice.end, slice.available])).toEqual([
      ["10:00", "10:15", 3],
      ["10:15", "10:45", 2],
      ["10:45", "11:00", 3],
    ]);
    const overlap = roleAvailability([
      person(1, "10:00", "10:30"),
      person(2, "10:15", "10:45"),
      person(3, "11:00", "11:30"),
    ], "fold", { day: 1, start: 10 * 60, end: 11 * 60 });
    expect(overlap.map((slice) => [slice.start, slice.end, slice.scheduled, slice.available])).toEqual([
      ["10:00", "10:15", 3, 2],
      ["10:15", "10:30", 3, 1],
      ["10:30", "10:45", 3, 2],
      ["10:45", "11:00", 3, 3],
    ]);
    const doubled = roleDayCoverage([{
      user_id: 1,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_minutes: 40,
      break_slots: [
        { start_time: "10:00", end_time: "10:30", timed: true },
        { start_time: "10:15", end_time: "10:40", timed: true },
      ],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    }], "fold", 1);
    expect(doubled.timedBreakHours).toBeCloseTo(40 / 60, 4);
    expect(doubled.grossHours).toBe(8);
    expect(doubled.netHours).toBeCloseTo(8 - 40 / 60, 4);
    expect(roleAvailability([{
      user_id: 1,
      day_of_week: 1,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_slots: [
        { start_time: "10:00", end_time: "10:30", timed: true },
        { start_time: "10:15", end_time: "10:40", timed: true },
      ],
    }], "fold", { day: 1, start: 10 * 60, end: 11 * 60 }).map((slice) => [slice.start, slice.end, slice.available])).toEqual([
      ["10:00", "10:40", 0],
      ["10:40", "11:00", 1],
    ]);
  });

  it("deducts a timed break only from the role it overlaps", () => {
    const entry = {
      user_id: 4,
      day_of_week: 1,
      start_time: "05:00",
      end_time: "14:00",
      role: "wash,fold",
      break_minutes: 60,
      break_slots: [{ start_time: "07:30", end_time: "08:30", timed: true }],
      role_assignments: [
        { role: "wash", start_time: "05:00", end_time: "08:00" },
        { role: "fold", start_time: "08:00", end_time: "14:00" },
      ],
    };
    expect(roleDayCoverage([entry], "wash", 1)).toMatchObject({ people: 1, grossHours: 3, netHours: 2.5, timedBreakHours: 0.5 });
    expect(roleDayCoverage([entry], "fold", 1)).toMatchObject({ people: 1, grossHours: 6, netHours: 5.5, timedBreakHours: 0.5 });
    expect(roleAvailability([entry], "fold", { day: 1, start: 7 * 60, end: 8 * 60 })).toEqual([]);
    expect(roleAvailability([entry], "wash", { day: 1, start: 7 * 60, end: 8 * 60 }).map((slice) => [slice.start, slice.end, slice.available])).toEqual([
      ["07:00", "07:30", 1],
      ["07:30", "08:00", 0],
    ]);
    expect(roleAvailability([entry], "fold", { day: 1, start: 8 * 60, end: 9 * 60 }).map((slice) => [slice.start, slice.end, slice.available])).toEqual([
      ["08:00", "08:30", 0],
      ["08:30", "09:00", 1],
    ]);
  });

  it("keeps an untimed break off the clock and off other roles", () => {
    const single = {
      user_id: 5,
      day_of_week: 2,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_minutes: 30,
      break_slots: [{ minutes: 30 }],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    };
    const totals = roleDayCoverage([single], "fold", 2);
    expect(totals).toMatchObject({ grossHours: 8, netHours: 7.5, untimedHours: 0.5, unallocatedUntimedHours: 0 });
    expect(roleAvailability([single], "fold", { day: 2, start: 10 * 60, end: 11 * 60 })).toEqual([
      { start: "10:00", end: "11:00", scheduled: 1, available: 1, onBreak: 0, scheduledIds: [5], availableIds: [5], onBreakIds: [] },
    ]);
    const split = {
      user_id: 6,
      day_of_week: 2,
      start_time: "05:00",
      end_time: "13:00",
      role: "wash,fold",
      break_minutes: 30,
      break_slots: null,
      role_assignments: [
        { role: "wash", start_time: "05:00", end_time: "08:00" },
        { role: "fold", start_time: "08:00", end_time: "13:00" },
      ],
    };
    expect(roleDayCoverage([split], "wash", 2).netHours).toBe(3);
    expect(roleDayCoverage([split], "fold", 2)).toMatchObject({
      grossHours: 5,
      netHours: 5,
      untimedHours: 0,
      unallocatedUntimedHours: 0.5,
      severalRoleUntimedHours: 0.5,
      openTimeUntimedHours: 0,
    });
    const openTail = roleDayCoverage([
      {
        user_id: 8,
        day_of_week: 3,
        start_time: "08:00",
        end_time: "16:30",
        role: "attendant",
        break_slots: [{ minutes: 30 }, { minutes: 30 }],
        role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
      },
      {
        user_id: 8,
        day_of_week: 3,
        start_time: "08:00",
        end_time: "16:00",
        role: "attendant",
        break_slots: [{ minutes: 30 }],
        role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
      },
    ], "attendant", 3);
    expect(openTail).toMatchObject({
      people: 1,
      grossHours: 8,
      netHours: 8,
      untimedHours: 0,
      unallocatedUntimedHours: 0.5,
      openTimeUntimedHours: 0.5,
      severalRoleUntimedHours: 0,
    });
    expect(roleAvailability([
      {
        user_id: 8,
        day_of_week: 3,
        start_time: "08:00",
        end_time: "16:30",
        role: "attendant",
        break_slots: [{ minutes: 30 }],
        role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
      },
    ], "attendant", { day: 3, start: 10 * 60, end: 11 * 60 })[0]).toMatchObject({ scheduled: 1, available: 1, onBreak: 0 });
    expect(roleCoverage([split], "fold", 9, null, 2).onBreak).toHaveLength(0);
    expect(roleCoverage([split], "fold", 9, null, 2).available).toHaveLength(1);
  });

  it("keeps coverage role hours on the payroll timeline", () => {
    const samples = [
      fold,
      {
        user_id: 4,
        day_of_week: 1,
        start_time: "05:00",
        end_time: "14:00",
        role: "wash,fold",
        break_minutes: 60,
        break_slots: [{ start_time: "07:30", end_time: "08:30", timed: true }],
        role_assignments: [
          { role: "wash", start_time: "05:00", end_time: "08:00" },
          { role: "fold", start_time: "08:00", end_time: "14:00" },
        ],
      },
      {
        user_id: 9,
        day_of_week: 3,
        start_time: "08:00",
        end_time: "16:00",
        role: "wash,fold",
        break_minutes: 30,
        break_slots: [{ start_time: "10:00", end_time: "10:30", timed: true }],
      },
    ];
    for (const entry of samples) {
      const segments = (entry.role_assignments || []).filter((item) => item?.role && item.start_time && item.end_time);
      const adapted = segments.length
        ? {
          ...entry,
          assignments: segments.map((item) => ({
            role: item.role,
            start_time: item.start_time,
            end_time: item.end_time,
            full_shift: false,
          })),
        }
        : entry;
      const breakdown = timelineRoleBreakdown(employeeDayTimeline([adapted]));
      for (const [role, parts] of breakdown.roles) {
        if (!role) continue;
        const coverage = roleDayCoverage([entry], role, entry.day_of_week);
        expect(coverage.grossHours).toBeCloseTo(parts.gross, 4);
        expect(coverage.netHours).toBeCloseTo(parts.net, 4);
        expect(coverage.timedBreakHours).toBeCloseTo(parts.timedBreak, 4);
        expect(coverage.untimedHours).toBeCloseTo(parts.untimedBreak, 4);
        expect(coverage.unallocatedUntimedHours).toBeCloseTo(parts.unallocatedBreak, 4);
      }
    }
  });

  it("counts one employee once when that employee's shifts overlap", () => {
    const morning = {
      user_id: 1,
      day_of_week: 1,
      start_time: "06:00",
      end_time: "14:00",
      role: "fold",
      break_slots: [{ start_time: "10:00", end_time: "10:30", timed: true }],
      role_assignments: [{ role: "fold", start_time: "06:00", end_time: "14:00" }],
    };
    const inside = {
      ...morning,
      id: 2,
      start_time: "08:00",
      end_time: "12:00",
      break_slots: [],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "12:00" }],
    };
    const other = { ...morning, id: 3, user_id: 2, break_slots: [] };
    const slices = roleAvailability([morning, inside, other], "fold", { day: 1, start: 10 * 60, end: 11 * 60 });
    expect(slices.map((slice) => [slice.start, slice.end, slice.scheduled, slice.available, slice.scheduledIds])).toEqual([
      ["10:00", "10:30", 2, 1, [1, 2]],
      ["10:30", "11:00", 2, 2, [1, 2]],
    ]);
    expect(staffingHours([morning, inside, other], [], "fold", 1).find((row) => row.hour === 10)).toMatchObject({
      scheduled: 2,
      lowAvailable: 1,
      highAvailable: 2,
    });
    expect(roleDayCoverage([morning, inside], "fold", 1)).toMatchObject({ people: 1, grossHours: 8, netHours: 7.5 });
  });

  it("reconciles coverage with shift gross, break, and net", () => {
    const days = [
      [fold],
      [{
        user_id: 4,
        day_of_week: 1,
        start_time: "05:00",
        end_time: "14:00",
        role: "wash,fold",
        break_minutes: 60,
        break_slots: [{ start_time: "07:30", end_time: "08:30", timed: true }],
        role_assignments: [
          { role: "wash", start_time: "05:00", end_time: "08:00" },
          { role: "fold", start_time: "08:00", end_time: "14:00" },
        ],
      }],
      [{
        user_id: 9,
        day_of_week: 3,
        start_time: "08:00",
        end_time: "16:00",
        role: "wash,fold",
        break_minutes: 30,
        break_slots: [{ start_time: "10:00", end_time: "10:30", timed: true }],
      }],
      [{
        user_id: 6,
        day_of_week: 2,
        start_time: "05:00",
        end_time: "13:00",
        role: "wash,fold",
        break_minutes: 30,
        break_slots: null,
        role_assignments: [
          { role: "wash", start_time: "05:00", end_time: "08:00" },
          { role: "fold", start_time: "08:00", end_time: "13:00" },
        ],
      }],
      [
        {
          user_id: 8,
          day_of_week: 3,
          start_time: "08:00",
          end_time: "16:30",
          role: "attendant",
          break_slots: [{ minutes: 30 }, { minutes: 30 }],
          role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
        },
        {
          user_id: 8,
          day_of_week: 3,
          start_time: "08:00",
          end_time: "16:00",
          role: "attendant",
          break_slots: [{ minutes: 30 }],
          role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
        },
      ],
    ];
    for (const entries of days) {
      const day = entries[0].day_of_week;
      const figures = staffingFigures(entries);
      const ledger = coverageShiftLedger(entries, day);
      expect(ledger.shiftGross).toBeCloseTo(figures.total, 4);
      expect(ledger.roleGross).toBeCloseTo(figures.role, 4);
      expect(ledger.noRoleGross).toBeCloseTo(figures.unallocated, 4);
      expect(ledger.shiftGross - ledger.timedBreak - ledger.untimedBreak - ledger.unallocatedUntimed).toBeCloseTo(figures.net, 4);
    }
  });

  it("counts overlapping shifts once for worked hours and separately for shift totals", () => {
    const first = { user_id: 1, day_of_week: 1, start_time: "08:00", end_time: "16:00", break_minutes: 30, break_slots: null };
    const overlap = { ...first, start_time: "12:00", end_time: "16:00", break_minutes: 30 };
    const other = { ...first, user_id: 2, break_minutes: 0 };
    const hours = scheduleHourReconciliation([first, overlap, other]);
    expect(hours.shiftGross).toBe(20);
    expect(hours.workedGross).toBe(16);
    expect(hours.overlapHours).toBe(4);
    expect(hours.shiftBreak).toBe(1);
    expect(hours.workedBreak).toBe(0.5);
    expect(hours.workedNet).toBe(15.5);
  });

  it("keeps popovers inside the viewport and scrolls near the edges", () => {
    const placed = placePopover({ top: 700, bottom: 740, left: 900 }, { width: 280, height: 180 }, { width: 1000, height: 800 });
    expect(placed.top).toBeLessThan(700);
    expect(placed.left + 280).toBeLessThanOrEqual(1000);
    expect(autoScrollDelta(10, { top: 0, bottom: 800 })).toBeLessThan(0);
    expect(autoScrollDelta(400, { top: 0, bottom: 800 })).toBe(0);
  });

  it("counts flexible-only shifts in role headcount with undetermined null hours rather than zero", () => {
    const washFlexA = {
      id: 101,
      user_id: 11,
      day_of_week: 1,
      start_time: "05:00",
      end_time: null,
      flexible_end: true,
      role: "wash_dry",
      break_slots: [],
      role_assignments: [{ role: "wash_dry", start_time: "05:00", end_time: null, flexible_end: true }],
    };
    const washFlexB = {
      id: 102,
      user_id: 12,
      day_of_week: 1,
      start_time: "06:30",
      end_time: null,
      flexible_end: true,
      role: "wash_dry",
      break_slots: [{ start_time: "09:00", end_time: "09:15", timed: true }],
      role_assignments: [],
    };
    const dayCov = productiveRoleHours([washFlexA, washFlexB], [], "wash_dry", 1);
    expect(dayCov).toMatchObject({
      people: 2,
      fixedPeople: 0,
      flexiblePeople: 2,
      undeterminedPeople: 2,
      hasConfirmedHours: false,
      hasUndeterminedHours: true,
      grossHours: null,
      netHours: null,
      productiveHours: null,
      confirmedGrossHours: null,
      confirmedNetHours: null,
      confirmedProductiveHours: null,
    });
    const hours = staffingHours([washFlexA, washFlexB], [], "wash_dry", 1);
    expect(hours.map((row) => row.hour)).toEqual([5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]);
    expect(hours.find((row) => row.hour === 4)).toBeUndefined();
    expect(hours.find((row) => row.hour === 5)).toMatchObject({ hour: 5, confirmed: 0, available: 0, flexible: 1, flexibleStarting: 1, flexibleOngoing: 0 });
    expect(hours.find((row) => row.hour === 6)).toMatchObject({ hour: 6, confirmed: 0, available: 0, flexible: 2, flexibleStarting: 1, flexibleOngoing: 1 });
    expect(hours.find((row) => row.hour === 7)).toMatchObject({ hour: 7, confirmed: 0, available: 0, flexible: 2, flexibleStarting: 0, flexibleOngoing: 2, flexibleOnBreak: 0 });
    expect(hours.find((row) => row.hour === 8)).toMatchObject({ hour: 8, confirmed: 0, available: 0, flexible: 2, flexibleStarting: 0, flexibleOngoing: 2 });
    expect(hours.find((row) => row.hour === 9)).toMatchObject({ hour: 9, confirmed: 0, available: 0, flexible: 2, flexibleStarting: 0, flexibleOnBreak: 1 });
    expect(hours.find((row) => row.hour === 10)).toMatchObject({ hour: 10, confirmed: 0, available: 0, flexible: 2, flexibleOngoing: 2 });
    expect(hours.find((row) => row.hour === 23)).toMatchObject({ hour: 23, confirmed: 0, available: 0, flexible: 2, flexibleOngoing: 2 });
    expect(hours.every((row) => row.confirmed === 0 && row.available === 0 && row.lowAvailable === 0)).toBe(true);
  });

  it("supports mixed fixed and flexible shifts on the same role and day without leaking flexible task deductions", () => {
    const fixedShift = {
      id: 201,
      user_id: 21,
      day_of_week: 2,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_minutes: 30,
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    };
    const flexShift = {
      id: 202,
      user_id: 22,
      day_of_week: 2,
      start_time: "05:00",
      end_time: null,
      flexible_end: true,
      role: "fold",
      break_minutes: 15,
      break_slots: [{ minutes: 15 }],
      role_assignments: [{ role: "fold", start_time: "05:00", end_time: null, flexible_end: true }],
    };
    const tasks = [
      { id: 1, user_id: 21, day_of_week: 2, timing_mode: "specific_time", start_time: "10:00", end_time: "11:00", role: "fold" },
      { id: 2, user_id: 22, day_of_week: 2, timing_mode: "duration_only", estimated_minutes: 60, role: "fold" },
    ];
    const mixed = productiveRoleHours([fixedShift, flexShift], tasks, "fold", 2);
    expect(mixed).toMatchObject({
      people: 2,
      fixedPeople: 1,
      flexiblePeople: 1,
      undeterminedPeople: 1,
      hasConfirmedHours: true,
      hasUndeterminedHours: true,
      confirmedGrossHours: 8,
      confirmedNetHours: 7.5,
      confirmedProductiveHours: 6.5,
      timedTaskHours: 1,
      durationOnlyMinutes: 0,
      flexibleDurationOnlyMinutes: 60,
    });
    const reqs = [{ role: "fold", day_of_week: 2, start_time: "05:00", end_time: "16:00", required_headcount: 2 }];
    const nine = roleCoverage([fixedShift, flexShift], "fold", 9, 2, 2, tasks);
    expect(nine).toMatchObject({
      lowAvailable: 1,
      required: 2,
      shortage: 1,
      flexibleCount: 1,
      flexibleStartingCount: 0,
    });
    const five = roleCoverage([fixedShift, flexShift], "fold", 5, 2, 2, tasks);
    expect(five).toMatchObject({
      lowAvailable: 0,
      required: 2,
      shortage: 2,
      flexibleCount: 1,
      flexibleStartingCount: 1,
    });
    const rows = staffingHours([fixedShift, flexShift], reqs, "fold", 2, tasks);
    expect(rows.find((row) => row.hour === 5)).toMatchObject({ confirmed: 0, flexible: 1, flexibleStarting: 1, status: "short" });
    expect(rows.find((row) => row.hour === 9)).toMatchObject({ confirmed: 1, flexible: 1, flexibleStarting: 0, flexibleOngoing: 1, status: "short" });
  });

  it("handles a flexible shift with a confirmed initial role segment followed by an open-ended role segment", () => {
    const splitFlex = {
      id: 301,
      user_id: 31,
      day_of_week: 3,
      start_time: "05:00",
      end_time: null,
      flexible_end: true,
      role: "sort,fold",
      break_slots: [],
      role_assignments: [
        { role: "sort", start_time: "05:00", end_time: "07:00", flexible_end: false },
        { role: "fold", start_time: "07:00", end_time: null, flexible_end: true },
      ],
    };
    const sortCov = roleDayCoverage([splitFlex], "sort", 3);
    expect(sortCov).toMatchObject({
      people: 1,
      fixedPeople: 0,
      flexiblePeople: 1,
      undeterminedPeople: 0,
      hasConfirmedHours: true,
      hasUndeterminedHours: false,
      confirmedGrossHours: 2,
      confirmedNetHours: 2,
    });
    const foldCov = roleDayCoverage([splitFlex], "fold", 3);
    expect(foldCov).toMatchObject({
      people: 1,
      fixedPeople: 0,
      flexiblePeople: 1,
      undeterminedPeople: 1,
      hasConfirmedHours: false,
      hasUndeterminedHours: true,
      confirmedGrossHours: null,
      confirmedNetHours: null,
    });
    const foldHours = staffingHours([splitFlex], [], "fold", 3);
    expect(foldHours.map((row) => row.hour)).toEqual([7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]);
    expect(foldHours.every((row) => row.confirmed === 0 && row.available === 0 && row.flexible === 1)).toBe(true);
    const sortHours = staffingHours([splitFlex], [], "sort", 3);
    expect(sortHours.map((row) => row.hour)).toEqual([5, 6]);
    expect(sortHours.every((row) => row.confirmed === 1 && row.flexible === 0)).toBe(true);
  });
});

describe("hourly flexible coverage continuity", () => {
  const washFlex = (user_id, start_time, extras = {}) => ({
    id: user_id,
    user_id,
    day_of_week: 1,
    start_time,
    end_time: null,
    flexible_end: true,
    role: "wash",
    break_slots: extras.break_slots || [],
    break_minutes: extras.break_minutes || 0,
    role_assignments: extras.role_assignments === undefined
      ? [{ role: "wash", start_time, end_time: null, flexible_end: true }]
      : extras.role_assignments,
  });

  it("keeps a single 05:00 flexible shift on every later Coverage hour without targets", () => {
    const hours = staffingHours([washFlex(1, "05:00")], [], "wash", 1);
    expect(hours.map((row) => row.hour)).toEqual([5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]);
    expect(hours[0]).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleStarting: 1, flexibleOngoing: 0 });
    expect(hours.slice(1).every((row) => row.confirmed === 0 && row.available === 0 && row.flexible === 1 && row.flexibleOngoing === 1)).toBe(true);
  });

  it("keeps multiple flexible employees with different start times on every later hour", () => {
    const hours = staffingHours([
      washFlex(5, "05:00"),
      washFlex(6, "06:00"),
      washFlex(8, "08:00"),
    ], [], "wash", 1);
    expect(hours.map((row) => row.hour)).toEqual([5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]);
    expect(hours.find((row) => row.hour === 5)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleStarting: 1, flexibleOngoing: 0 });
    expect(hours.find((row) => row.hour === 6)).toMatchObject({ confirmed: 0, available: 0, flexible: 2, flexibleStarting: 1, flexibleOngoing: 1 });
    expect(hours.find((row) => row.hour === 7)).toMatchObject({ confirmed: 0, available: 0, flexible: 2, flexibleStarting: 0, flexibleOngoing: 2 });
    expect(hours.find((row) => row.hour === 8)).toMatchObject({ confirmed: 0, available: 0, flexible: 3, flexibleStarting: 1, flexibleOngoing: 2 });
    expect(hours.find((row) => row.hour === 23)).toMatchObject({ confirmed: 0, available: 0, flexible: 3, flexibleOngoing: 3 });
    expect(hours.every((row) => row.confirmed === 0 && row.available === 0 && row.lowAvailable === 0)).toBe(true);
  });

  it("keeps ongoing flexible hours when a stored staffing target is zero", () => {
    const zeroTarget = [{ role: "wash", day_of_week: 1, start_time: "05:00", end_time: "13:00", required_headcount: 0 }];
    const hours = staffingHours([washFlex(1, "05:00")], zeroTarget, "wash", 1);
    expect(hours.map((row) => row.hour)).toEqual([5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23]);
    expect(hours.find((row) => row.hour === 5)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, required: 0, status: "ok" });
    expect(hours.find((row) => row.hour === 8)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOngoing: 1, required: 0 });
    expect(hours.find((row) => row.hour === 13)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOngoing: 1, required: null });
    expect(hours.find((row) => row.hour === 23)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOngoing: 1 });
    expect(hours.every((row) => row.confirmed === 0 && row.available === 0 && row.flexible === 1)).toBe(true);
  });

  it("shows Washpro production start shapes at 05:00, 06:00 and 08:00 without inflating confirmed coverage", () => {
    for (const start of ["05:00", "06:00", "08:00"]) {
      const startHour = Number(start.slice(0, 2));
      const hours = staffingHours([washFlex(startHour, start)], [], "wash", 1);
      expect(hours[0].hour).toBe(startHour);
      expect(hours.at(-1).hour).toBe(23);
      expect(hours.every((row) => row.confirmed === 0 && row.lowAvailable === 0 && row.flexible === 1)).toBe(true);
      expect(roleCoverage([washFlex(startHour, start)], "wash", startHour, null, 1)).toMatchObject({
        lowAvailable: 0,
        flexibleCount: 1,
        flexibleStartingCount: 1,
      });
    }
  });

  it("keeps mixed fixed and flexible hours distinct and does not count flexible people as confirmed available", () => {
    const fixed = {
      id: 21,
      user_id: 21,
      day_of_week: 2,
      start_time: "08:00",
      end_time: "16:00",
      role: "fold",
      break_minutes: 30,
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
      role_assignments: [{ role: "fold", start_time: "08:00", end_time: "16:00" }],
    };
    const flexible = {
      id: 22,
      user_id: 22,
      day_of_week: 2,
      start_time: "05:00",
      end_time: null,
      flexible_end: true,
      role: "fold",
      break_minutes: 15,
      break_slots: [{ minutes: 15 }],
      role_assignments: [{ role: "fold", start_time: "05:00", end_time: null, flexible_end: true }],
    };
    const hours = staffingHours([fixed, flexible], [], "fold", 2);
    expect(hours.find((row) => row.hour === 5)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleStarting: 1 });
    expect(hours.find((row) => row.hour === 7)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOngoing: 1 });
    expect(hours.find((row) => row.hour === 8)).toMatchObject({ confirmed: 1, available: 1, flexible: 1, flexibleOngoing: 1 });
    expect(hours.find((row) => row.hour === 12)).toMatchObject({ confirmed: 1, available: 0, onBreak: 1, flexible: 1 });
    expect(hours.find((row) => row.hour === 15)).toMatchObject({ confirmed: 1, available: 1, flexible: 1 });
    expect(hours.find((row) => row.hour === 16)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOngoing: 1 });
    expect(hours.find((row) => row.hour === 23)).toMatchObject({ confirmed: 0, flexible: 1 });
    expect(hours.filter((row) => row.hour >= 8 && row.hour <= 15).every((row) => row.confirmed === 1)).toBe(true);
  });

  it("keeps timed flexible breaks off confirmed availability and leaves untimed breaks off the clock", () => {
    const timed = washFlex(31, "06:00", { break_slots: [{ start_time: "09:00", end_time: "09:15", timed: true }] });
    const untimed = washFlex(32, "06:00", { break_minutes: 15, break_slots: [{ minutes: 15 }] });
    const timedHours = staffingHours([timed], [], "wash", 1);
    expect(timedHours.find((row) => row.hour === 9)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOnBreak: 1 });
    expect(timedHours.find((row) => row.hour === 10)).toMatchObject({ confirmed: 0, flexible: 1, flexibleOnBreak: 0, flexibleOngoing: 1 });
    const untimedHours = staffingHours([untimed], [], "wash", 1);
    expect(untimedHours.find((row) => row.hour === 9)).toMatchObject({ confirmed: 0, available: 0, flexible: 1, flexibleOnBreak: 0 });
    expect(untimedHours.every((row) => row.confirmed === 0 && row.available === 0)).toBe(true);
  });

  it("does not invent a role hour for a roleless flexible shift", () => {
    const roleless = {
      id: 40,
      user_id: 40,
      day_of_week: 3,
      start_time: "07:00",
      end_time: null,
      flexible_end: true,
      role: "",
      break_slots: [],
      role_assignments: [],
    };
    expect(staffingHours([roleless], [], "wash", 3)).toEqual([]);
    expect(roleDayCoverage([roleless], "wash", 3).people).toBe(0);
    expect(productiveRoleHours([roleless], [], "wash", 3)).toMatchObject({
      people: 0,
      confirmedGrossHours: 0,
      confirmedProductiveHours: 0,
    });
  });

  it("leaves VeeWash fixed-only Coverage hours unchanged", () => {
    const attendant = {
      id: 51,
      user_id: 51,
      day_of_week: 4,
      start_time: "08:00",
      end_time: "16:00",
      role: "attendant",
      break_minutes: 30,
      break_slots: [{ start_time: "12:00", end_time: "12:30", timed: true }],
      role_assignments: [{ role: "attendant", start_time: "08:00", end_time: "16:00" }],
    };
    const hours = staffingHours([attendant], [], "attendant", 4);
    expect(hours.map((row) => row.hour)).toEqual([8, 9, 10, 11, 12, 13, 14, 15]);
    expect(hours.every((row) => row.flexible === 0 && row.confirmed === 1)).toBe(true);
    expect(hours.find((row) => row.hour === 12)).toMatchObject({ available: 0, onBreak: 1 });
    expect(productiveRoleHours([attendant], [], "attendant", 4)).toMatchObject({
      people: 1,
      fixedPeople: 1,
      flexiblePeople: 0,
      confirmedGrossHours: 8,
      confirmedNetHours: 7.5,
      confirmedProductiveHours: 7.5,
    });
  });
});
