import { readFileSync } from "node:fs";
import {
  addRecipient,
  deviceEmployeeLabel,
  personLabel,
  recipientReadiness,
  routingConfirmation,
} from "./NotificationAssignments";

describe("assignment directory labels", () => {
  it("shows the payroll name when the login name is only a surname", () => {
    expect(
      personLabel({
        id: 28,
        username: "singh",
        display_name: "Singh",
        employee_name: "Jasanpreet Singh",
      }),
    ).toBe("Jasanpreet Singh · Singh · singh");
  });

  it("keeps similar names apart with the payroll name and username", () => {
    expect(
      personLabel({
        id: 15,
        username: "veeadmin",
        display_name: "Muhammad",
        employee_name: "Muhammad Najeeb",
      }),
    ).toBe("Muhammad Najeeb · Muhammad · veeadmin");
    expect(
      personLabel({
        id: 32,
        username: "muhammad",
        display_name: "Muhammad Najeeb",
        employee_name: "Muhammad Najeeb",
      }),
    ).toBe("Muhammad Najeeb · muhammad");
  });

  it("labels an application user who has no payroll row", () => {
    expect(personLabel({ id: 58, username: "Martha", display_name: "Martha" })).toBe("Martha · Martha");
  });
});

describe("registered device labels", () => {
  it("shows the employee, platform, and eligibility without a subscription id", () => {
    const label = deviceEmployeeLabel({
      employee_name: "Sarah Kamran",
      active_devices: 1,
      platforms: ["ios"],
      last_verified_at: "2026-11-30 10:52:00 ET",
      eligible: true,
      devices: [{ id: 4, platform: "ios", status: "active" }],
    });
    expect(label).toBe("Sarah Kamran · 1 device · ios · 2026-11-30 10:52:00 ET · active · Eligible");
    expect(label).not.toMatch(/[0-9a-f]{8}-/);
    expect(
      deviceEmployeeLabel({
        employee_name: "Jasanpreet Singh",
        active_devices: 0,
        platforms: ["android"],
        last_verified_at: null,
        eligible: false,
      }),
    ).toContain("needs attention");
    expect(
      deviceEmployeeLabel({
        employee_name: "Jasanpreet Singh",
        active_devices: 0,
        platforms: ["android"],
        last_verified_at: null,
        eligible: false,
      }),
    ).not.toContain("revoked");
    expect(recipientReadiness(null)).toBe("No registered phone");
    expect(recipientReadiness({ eligible: true, verification_pending: true })).toBe(
      "Phone registered · verification pending",
    );
    expect(recipientReadiness({ eligible: false, group: "attention" })).toBe("Phone needs attention");
    expect(recipientReadiness({ eligible: false, group: "revoked" })).toBe("Phone unlinked");
  });
});

describe("persistent routing confirmation", () => {
  it("names assigned recipients who would lose pushes", () => {
    expect(routingConfirmation([])).toBe("All assigned recipients have an eligible device.");
    expect(
      routingConfirmation([{ employee_name: "Muhammad Najeeb" }, { employee_name: "Sarah Kamran" }]),
    ).toBe(
      "These assigned recipients have no eligible device and will stop receiving pushes: Muhammad Najeeb, Sarah Kamran",
    );
  });
});

describe("assignment recipient selection", () => {
  const jasanpreet = { id: 28, username: "singh", display_name: "Singh", employee_name: "Jasanpreet Singh" };
  const sarah = { id: 33, username: "Sarah_kams", display_name: "Sarah Kamran", employee_name: "Sarah Kamran" };

  it("adds a person and ignores a second click on the same id", () => {
    const once = addRecipient([], jasanpreet);
    expect(addRecipient(once, { ...jasanpreet })).toBe(once);
    expect(addRecipient(once, sarah).map((person) => person.id)).toEqual([28, 33]);
  });

  it("does not clear selected recipients when the search query changes", () => {
    const src = readFileSync(new URL("./NotificationAssignments.jsx", import.meta.url), "utf8");
    const search = src.slice(src.indexOf("getNotificationManagementUsers(query)"), src.indexOf("const selectedIds"));
    expect(search).toContain("setMatches");
    expect(search).not.toContain("setSelected");
    expect(src).toContain('maxHeight: { xs: "40vh", sm: 320 }');
    expect(src).toContain("addRecipient(rows, person)");
  });
});
