import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import ClipboardDialog from "./CopyScheduleDialog";
import PlannerScheduleCopyDialog from "./PlannerScheduleCopyDialog";

describe("Planner schedule copy dialog", () => {
  it("offers only the three schedule destinations and starts with a preview", () => {
    const markup = renderToStaticMarkup(
      <PlannerScheduleCopyDialog source="2026-12-14" nextWeek="2026-12-21" employees={[]} />,
    );
    expect(markup).toContain("Next week (2026-12-21)");
    expect(markup).toContain("All future");
    expect(markup).toContain("Selected weeks");
    expect(markup).toContain("Preview copy");
    expect(markup).not.toContain("Schedule text");
  });

  it("keeps the plain-text clipboard dialog separate from schedule writes", () => {
    const markup = renderToStaticMarkup(<ClipboardDialog text="Tu horario" />);
    expect(markup).toContain("Tu horario");
    expect(markup).toContain("Copy text");
    expect(markup).not.toContain("Selected weeks");
    expect(markup).not.toContain("Preview copy");
  });
});
