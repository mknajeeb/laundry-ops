import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import RecordingEmployeeAutocomplete from "./RecordingEmployeeAutocomplete";
import RecordingEquipmentDetail from "./management/RecordingEquipmentDetail";

vi.mock("@mui/material", async (importOriginal) => ({
  ...await importOriginal(),
  // Keep the dialog body in the server render instead of portaling it to the browser.
  Dialog: ({ children }) => <div role="dialog">{children}</div>,
}));
vi.mock("../i18n/I18nContext", () => ({
  useI18n: () => ({ t: (key) => key }),
}));

describe("staff recording equipment reservations", () => {
  const phone = {
    phone_number: 8, status: "available", recording_username: "recorder8", serial_number: "SN8",
    assigned_employee_id: 23, assigned_employee_name: "Ana Pérez", assigned_employee_active: false,
    fixed_assignment: true,
  };

  it("keeps an inactive employee selected and clearable before searching the directory", () => {
    const markup = renderToStaticMarkup(
      <RecordingEmployeeAutocomplete
        value={{ id: 23, name: "Ana Pérez", active: false }}
        onChange={vi.fn()}
      />,
    );
    expect(markup).toContain('role="combobox"');
    expect(markup).toContain('value="Ana Pérez"');
    expect(markup).toContain("recordingEquipment.inactiveEmployee");
    expect(markup).toContain('aria-label="recordingEquipment.clearAssignedEmployee"');
  });

  it("shows a fixed employee on an available phone without implying they hold it", () => {
    const markup = renderToStaticMarkup(<RecordingEquipmentDetail phone={phone} />);
    expect(markup).toContain("recordingEquipment.status.available");
    expect(markup).toContain("recordingEquipment.assignedEmployee");
    expect(markup).toContain("Ana Pérez");
    expect(markup).toContain("recordingEquipment.inactiveEmployee");
    expect(markup).toContain("recordingEquipment.assignmentFixed");
    expect(markup).toContain("recordingEquipment.currentHolder");
    expect(markup).toContain("recordingEquipment.noCurrentHolder");
    expect(markup).toContain("recordingEquipment.showReservationHistory");
    expect(markup).toContain("recordingEquipment.showHistory");
    expect(markup).not.toContain("recordingEquipment.exceptionalReturn");
  });

  it("shows the current holder alongside a different assigned employee without granting exceptional return", () => {
    const assignment = {
      id: 101, phone_number: 8, employee_name: "Mario Gómez", status: "in_use",
      collected_at: "2026-12-14T05:10:00Z",
    };
    const markup = renderToStaticMarkup(
      <RecordingEquipmentDetail phone={{ ...phone, status: "in_use", fixed_assignment: false }} assignment={assignment} />,
    );
    expect(markup).toMatch(/recordingEquipment\.assignedEmployee.*Ana Pérez/);
    expect(markup).toMatch(/recordingEquipment\.currentHolder.*Mario Gómez/);
    expect(markup).toContain("recordingEquipment.assignmentShared");
    expect(markup).toContain("2026-12-14 00:10:00 ET");
    expect(markup).not.toContain("recordingEquipment.exceptionalReturn");
  });

  it("keeps historical collection details separate from reservation history", () => {
    const markup = renderToStaticMarkup(<RecordingEquipmentDetail assignment={{
      id: 101, phone_number: 8, employee_name: "Mario Gómez", status: "returned",
      collected_at: "2026-12-14T05:10:00Z", returned_at: "2026-12-14T06:10:00Z",
      returned_by_name: "Staff member", return_reason: "Back at the desk",
    }} />);
    expect(markup).toMatch(/pinMgmt\.employee.*Mario Gómez/);
    expect(markup).toContain("Staff member");
    expect(markup).toContain("Back at the desk");
    expect(markup).toContain("recordingEquipment.showReservationHistory");
    expect(markup).not.toContain("recordingEquipment.currentHolder");
    expect(markup).not.toContain("recordingEquipment.previousReservation");
  });
});
