import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import PlannerWorkspace from "./PlannerWorkspace";
import { employeeScheduleText } from "./plannerClipboard";
import { plannerRoleOptions, plannerTimedRoleChoices } from "./plannerRoleChoices";
import { employeeWeekHtml, employeeWeekModel, employeeWeekPdf, employeeWeekSvg, teamScheduleHtml } from "./plannerScheduleDocument";

const washpro = [{ code: "wash", label: "Wash-Dry" }, { code: "fold", label: "Fold" }];
const veewash = [
  { code: "wash", name: "Wash" },
  { code: "sort", name: "Sort" },
  { code: "weigher", name: "Weigher" },
  { code: "non_rinse_folder", name: "VeeWash Folder" },
];

function shift(flexibleEnd, role) {
  return {
    id: 8,
    user_id: 7,
    day_of_week: 1,
    start_time: "08:00",
    end_time: flexibleEnd ? null : "12:00",
    flexible_end: flexibleEnd,
    role,
    role_assignments: [],
  };
}

function renderShift(roleChoices, flexibleEnd, role = "sort", mode = "day") {
  const entry = shift(flexibleEnd, role);
  return renderToStaticMarkup(
    <PlannerWorkspace
      lens="schedule"
      mode={mode}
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

  it.each([false, true])("offers a direct initial role selection without a second Add action (flexible shift: %s)", (flexibleEnd) => {
    const markup = renderShift(washpro, flexibleEnd, "");
    expect(options(markup, "Initial role")).toContain('value="wash">Wash-Dry</option>');
    expect(markup).not.toContain('aria-label="New role"');
    expect(markup).not.toContain(">Add role</button>");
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

  it.each([
    ["Washpro", "Wash-Dry Control", "QPW", "#6d3ec8"],
    ["VeeWash", "Wash Quality", "QPV", "#175cd3"],
  ])("uses the %s maintenance abbreviation and color in the week card", (_orgName, name, short_code, color) => {
    const markup = renderShift([{ code: "wash", name, short_code, color }], false, "wash", "week");
    expect(markup).toContain(`title="${name}"`);
    expect(markup).toContain(`>${short_code}</span>`);
    expect(markup).toContain(`background:${color}`);
  });

  it.each([
    ["Washpro", washpro, "Wash-Dry"],
    ["VeeWash", veewash, "Wash"],
  ])("shows %s role labels on the week card and the employee share formats", (orgName, roleChoices, label) => {
    const entries = [{
      ...shift(true, "wash"),
      role_assignments: [{ role: "wash", start_time: "08:00", end_time: null, flexible_end: true }],
    }];
    const html = renderShift(roleChoices, true, "wash", "week");
    expect(html).toContain(`title="${label}"`);
    const options = { orgName, roleChoices, entries, weekStart: "2026-12-07" };
    const model = employeeWeekModel(options);
    expect(model.days[0].shifts[0]).toMatchObject({ role: `${label} — Starts at 8:00 AM`, when: "Starts at 8:00 AM", end: "" });
    expect(employeeWeekHtml(model)).toContain(`${label} — Starts at 8:00 AM`);
    expect(employeeWeekSvg(model)).toContain("Starts at 8:00 AM");
    expect(employeeWeekSvg(model)).toContain(label);
    expect(employeeWeekPdf(model)).toContain("Starts at 8:00 AM");
    expect(employeeWeekPdf(model)).toContain(label);
    expect(teamScheduleHtml({ ...options, employees: [{ user_id: 7, display_name: "Ana Ruiz" }] })).toContain(`${label} — Starts at 8:00 AM`);
    expect(employeeScheduleText(options)).toContain(`Role: ${label} — Starts at 8:00 AM`);
    expect(employeeScheduleText({ ...options, locale: "es" })).toContain("Rol: Lavar-Secar — Empieza a las 8:00 AM");
    const historical = employeeWeekModel({ ...options, entries: [shift(false, "sort")] });
    expect(historical.days[0].shifts[0].role).toContain("Sort");
  });
});
