import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { RECORDING_EQUIPMENT_PERMISSIONS, RECORDING_EQUIPMENT_ROUTES } from "../constants/recordingEquipmentAccess";
import TenantNavAccessBoundary from "./TenantNavAccessBoundary";

const auth = vi.hoisted(() => ({ loading: false, user: null, hasPerm: () => false }));
vi.mock("../context/AuthContext", () => ({ useAuth: () => auth }));

function attemptedMount(path, user, permissions = [], loading = false, bootstrapUser = user) {
  auth.hasPerm = (key) => permissions.includes(key);
  auth.loading = loading;
  auth.user = bootstrapUser;
  const fetchOnMount = vi.fn();
  function EquipmentScreen() {
    fetchOnMount();
    return <p>Equipment screen</p>;
  }
  renderToStaticMarkup(
    <MemoryRouter initialEntries={[path]}>
      <TenantNavAccessBoundary user={user}><EquipmentScreen /></TenantNavAccessBoundary>
    </MemoryRouter>,
  );
  return fetchOnMount.mock.calls.length;
}

describe.each(["washpro", "veewash"])("%s equipment direct navigation", (organization_slug) => {
  const user = { id: 1, organization_slug, roles: ["OPS"], tenant_modules: {
    recording_equipment: true, dashboard: false, maintenance: false, scoreboard: true,
  } };
  const { management, maintenance } = RECORDING_EQUIPMENT_ROUTES;
  const { view, return: returns, manage } = RECORDING_EQUIPMENT_PERMISSIONS;

  it("does not mount an equipment screen for role grants or an unrelated equipment permission", () => {
    expect(attemptedMount(management, user)).toBe(0);
    expect(attemptedMount(maintenance, user)).toBe(0);
    expect(attemptedMount(management, user, [returns, manage])).toBe(0);
    expect(attemptedMount(maintenance, user, [view, returns])).toBe(0);
  });

  it("mounts each granted route without requiring a broader module or role", () => {
    const limited = { ...user, roles: ["CHECKOUT"] };
    expect(attemptedMount(`${management}/`, limited, [view])).toBe(1);
    expect(attemptedMount(maintenance, limited, [manage])).toBe(1);
    expect(attemptedMount(management, { ...user, roles: ["RINSE"] }, [view])).toBe(0);
  });

  it("uses only the effective external grant for the direct equipment route", () => {
    const partner = { ...user, roles: ["RINSE"], partnerModules: { recording_equipment: true } };
    expect(attemptedMount(management, partner)).toBe(organization_slug === "veewash" ? 1 : 0);
    expect(attemptedMount(maintenance, partner, [manage])).toBe(0);
    expect(attemptedMount("/management", partner, [view])).toBe(0);
    expect(attemptedMount("/management/tasks", partner)).toBe(organization_slug === "veewash" ? 0 : 1);
    expect(attemptedMount(management, { ...partner, partnerAccessLoading: true })).toBe(0);
    expect(attemptedMount(management, { ...partner, partnerModules: {} }, [view])).toBe(0);
  });

  it("does not mount a gated parent, sibling, or equipment screen before bootstrap", () => {
    expect(attemptedMount("/management", user, [view])).toBe(0);
    expect(attemptedMount("/management/supplies", user, [view])).toBe(0);
    expect(attemptedMount("/maintenance", user, [manage])).toBe(0);
    expect(attemptedMount("/maintenance/machine-configuration", user, [manage])).toBe(0);
    expect(attemptedMount(management, user, [view], true)).toBe(0);
    expect(attemptedMount(maintenance, { ...user, tenant_modules: {} }, [manage])).toBe(0);
  });

  it("does not use a previous account's bootstrap grant", () => {
    expect(attemptedMount(management, user, [view], false, { ...user, id: 2 })).toBe(0);
    expect(attemptedMount(maintenance, user, [manage], false, { ...user, id: 2, washpro_user_id: user.id })).toBe(1);
  });
});
