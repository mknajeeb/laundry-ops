import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import PlannerShiftSaveScope from "./PlannerShiftSaveScope";
import { patternCells, scopeDecision } from "./plannerReview";

describe("Planner shift save scope", () => {
  it("offers exactly the three scopes and identifies conflict dates and employees", () => {
    const markup = renderToStaticMarkup(<PlannerShiftSaveScope scope="selected_weeks"
      weeks={["2027-01-11", "2027-01-25"]} earliest="2027-01-04" employees={[{ user_id: 7, display_name: "Ana" }]}
      preview={{ token: "check", dates: ["2027-01-11", "2027-01-25"], conflict_count: 1,
        conflicts: [{ week: "2027-01-11", kind: "different shifts, published", user_id: 7, day_of_week: 1, can_update: true,
          existing: [{ role: "fold", start_time: "07:00", end_time: "13:00" }],
          proposed: [{ role: "wash", start_time: "05:00", flexible_end: true }] }] }} />);
    expect(markup.match(/name="scope"/g)).toHaveLength(3);
    expect(markup).toContain("This week only");
    expect(markup).toContain("This week and all future weeks");
    expect(markup).toContain("Specific selected weeks");
    expect(markup).toContain("Remove week 2027-01-25");
    expect(markup).toContain("different shifts, published · Ana · Monday");
    expect(markup).toContain("Existing: Fold · 07:00–13:00");
    expect(markup).toContain("Starts at 5:00 AM");
    expect(markup).toContain("Skip 2027-01-11");
    expect(markup).toContain("Update 2027-01-11 and require new approval");
    expect(markup).toContain("Nothing was saved");
  });

  it("includes the former day in a scoped move without changing an unrelated day", () => {
    const before = [
      { id: 8, user_id: 7, day_of_week: 1, role: "fold", start_time: "07:00", end_time: "10:00" },
      { id: 9, user_id: 7, day_of_week: 4, role: "wash", start_time: "05:00", flexible_end: true },
    ];
    const moved = { ...before[0], day_of_week: 2, start_time: "08:00", end_time: "11:00",
      break_slots: [{ start_time: "09:00", end_time: "09:15" }, { minutes: 7 }] };
    const after = [moved, before[1]];
    expect(patternCells(before, after)).toEqual([
      { user_id: 7, day_of_week: 1, shift: null, shifts: [] },
      { user_id: 7, day_of_week: 2, shift: moved, shifts: [moved] },
    ]);
    expect(scopeDecision(before, after, [{ user_id: 7, day_of_week: 1 }]).recurring).toBe(true);
  });
});
