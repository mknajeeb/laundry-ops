import { describe, expect, it } from "vitest";
import { buildShiftTimeline } from "./shiftTimeline";

describe("buildShiftTimeline", () => {
  it("places a break between role sessions in clock order", () => {
    const timeline = buildShiftTimeline({
      clock_in_at: "2026-11-01T05:10:10-05:00",
      clock_out_at: "2026-11-01T14:20:00-05:00",
      role_segments: [
        { id: 1, display_label: "Folding", started_at: "2026-11-01T05:10:10-05:00", ended_at: "2026-11-01T10:42:08-05:00" },
        { id: 2, display_label: "Folding", started_at: "2026-11-01T11:12:23-05:00", ended_at: "2026-11-01T14:20:00-05:00" },
      ],
      breaks: [
        {
          id: 9,
          status: "completed",
          deducted: true,
          break_start_at: "2026-11-01T10:42:08-05:00",
          break_end_at: "2026-11-01T11:12:23-05:00",
        },
      ],
    });
    expect(timeline.events.map((item) => item.kind)).toEqual(["session", "break", "session"]);
    expect(timeline.flags.unallocated).toBe(false);
    expect(timeline.flags.overlap).toBe(false);
  });

  it("flags unallocated time and an open session", () => {
    const timeline = buildShiftTimeline({
      clock_in_at: "2026-11-01T05:10:00-05:00",
      clock_out_at: null,
      role_segments: [
        { id: 1, display_label: "Sorting", started_at: "2026-11-01T05:40:00-05:00", ended_at: null },
      ],
      breaks: [],
    });
    expect(timeline.events[0].kind).toBe("gap");
    expect(timeline.events[1].open).toBe(true);
    expect(timeline.flags.openSession).toBe(true);
    expect(timeline.flags.unallocated).toBe(true);
  });

  it("places a task with a recorded start and end between sessions", () => {
    const timeline = buildShiftTimeline({
      clock_in_at: "2026-11-01T05:10:00-05:00",
      clock_out_at: "2026-11-01T12:00:00-05:00",
      role_segments: [
        { id: 1, display_label: "Folding", started_at: "2026-11-01T05:10:00-05:00", ended_at: "2026-11-01T08:00:00-05:00" },
        { id: 2, display_label: "Folding", started_at: "2026-11-01T08:20:00-05:00", ended_at: "2026-11-01T12:00:00-05:00" },
      ],
      tasks: [
        { assignment_key: "t1", task: "Lint", started_at: "2026-11-01T08:00:00-05:00", ended_at: "2026-11-01T08:20:00-05:00" },
        { assignment_key: "t2", task: "No duration", started_at: "2026-11-01T09:00:00-05:00", ended_at: null },
      ],
    });
    expect(timeline.events.map((item) => item.kind)).toEqual(["session", "task", "session"]);
  });
});
