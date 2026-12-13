import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nProvider } from "../i18n/I18nContext";
import OpsBreakModeScreen from "./OpsBreakModeScreen";

describe("OpsBreakModeScreen", () => {
  it("renders on-break identity, resume, and lock without other tiles", () => {
    const html = renderToStaticMarkup(
      <I18nProvider>
        <OpsBreakModeScreen
          employeeName="Maria Lopez"
          breakStartedAt="2026-08-20T13:18:00"
          localeTag="en-US"
          onResume={() => {}}
          onLock={() => {}}
          resumeLabel="Resume Work"
          lockLabel="Lock"
          title="On Break"
          startedLabel="Break started"
          elapsedPrefix="Break"
          lockHint="Lock for shared tablet"
        />
      </I18nProvider>,
    );
    expect(html).toContain("On Break");
    expect(html).toContain("Maria Lopez");
    expect(html).toContain("Resume Work");
    expect(html).toContain("Lock");
    expect(html).not.toContain("Team Status");
    expect(html).not.toContain("Revenue");
    expect(html).not.toContain("Clock Out");
    expect(html).not.toContain("Return Equipment");
  });

  it("renders the return shortcut only when supplied by the PIN hub", () => {
    const html = renderToStaticMarkup(
      <I18nProvider>
        <OpsBreakModeScreen onReturnEquipment={() => {}} returnEquipmentLabel="Devolver equipo" />
      </I18nProvider>,
    );
    expect(html).toContain("Devolver equipo");
  });
});
