import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import PlannerWorkspace from "./PlannerWorkspace";
import { plannerRoleOptions, plannerTimedRoleChoices } from "./plannerRoleChoices";

const washpro = [{ code: "wash", label: "Wash-Dry" }, { code: "fold", label: "Fold" }];
const veewash = [
  { code: "wash", name: "Wash" },
  { code: "sort", name: "Sort" },
  { code: "weigher", name: "Weigher" },
  { code: "non_rinse_folder", name: "VeeWash Folder" },
];

function renderShift(roleChoices, flexibleEnd) {
  const entry = {
    id: 8,
    user_id: 7,
    day_of_week: 1,
    start_time: "08:00",
    end_time: flexibleEnd ? null : "12:00",
    flexible_end: flexibleEnd,
    role: "sort",
    role_assignments: [],
  };
  return renderToStaticMarkup(
    <PlannerWorkspace
      lens="schedule"
      mode="day"
      day={1}
      employees={[{ user_id: 7, display_name: "Ana Ruiz" }]}
      entries={[entry]}
      tasks={[]}
      planner={{}}
      requirements={[]}
      selectedKey={String(entry.id)}
      editorOpen
      weekStart="2026-12-07"
      roleChoices={roleChoices}
    />,
  );
}

function options(html, label) {
  return html.match(new RegExp(`<select aria-label="${label}"[^>]*>(.*?)</select>`))?.[1];
}

describe("Planner schedule role pickers", () => {
  it("only falls back to the legacy catalog for a missing choices list", () => {
    const catalog = [
      { code: "sort" },
      { code: "fold", active: false },
      { code: "washer_cleaning", uses_time_slots: false },
    ];
    expect(plannerTimedRoleChoices(undefined, catalog)).toEqual([{ code: "sort" }]);
    expect(plannerTimedRoleChoices([], catalog)).toEqual([]);
    expect(plannerRoleOptions([], { selected: "sort" })).toEqual([{ code: "sort", label: "sort", savedOnly: true }]);
  });

  it.each([false, true])("hides VeeWash roles from new Washpro roles (flexible shift: %s)", (flexibleEnd) => {
    const html = renderShift(washpro, flexibleEnd);
    const add = options(html, "New role");
    const existing = options(html, "Initial role");
    expect(add).toContain('value="wash">Wash-Dry</option>');
    expect(add).toContain('value="fold">Fold</option>');
    expect(add).not.toContain('value="sort"');
    expect(add).not.toContain('value="weigher"');
    expect(add).not.toContain('value="non_rinse_folder"');
    expect(existing).toContain('value="sort" selected="">Sort (saved)</option>');
  });

  it.each([false, true])("preserves VeeWash operational codes and labels (flexible shift: %s)", (flexibleEnd) => {
    const html = renderShift(veewash, flexibleEnd);
    const add = options(html, "New role");
    const existing = options(html, "Initial role");
    expect(add).toContain('value="sort">Sort</option>');
    expect(add).toContain('value="weigher">Weigher</option>');
    expect(add).toContain('value="non_rinse_folder">VeeWash Folder</option>');
    expect(existing).toContain('value="sort" selected="">Sort</option>');
  });
});
