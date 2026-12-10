"""Tenant module resolution.

Rows that exist are authoritative. A missing key is off once an organization
has any entitlement rows, so a new module cannot turn itself on. An organization
with zero rows keeps the historical all-on map so an unmigrated database does
not go dark.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

# Management portal and Mobile Ops. Plant, Rinse, and unfinished modules stay off
# until a company explicitly enables them.
NEW_COMPANY_ENABLED = frozenset(
    {
        "home",
        "dashboard",
        "orders",
        "checkout",
        "clock",
        "maintenance",
        "people",
        "payroll",
        "organization",
        "permissions",
        "notifications",
    }
)

PLANT_MODULE_KEYS = frozenset({"production", "scoreboard", "upload", "finance"})

# These stay off until an entitlement row explicitly enables them.
# A company with no rows must not inherit Rinse, finance, or issues.
FAIL_CLOSED_MODULES = frozenset({"scoreboard", "production", "finance", "issues"})


def resolve_tenant_modules(
    rows: Sequence[Mapping[str, Any]] | None,
    keys: Iterable[str],
) -> dict[str, bool]:
    key_list = list(keys)
    if not rows:
        return {k: True for k in key_list}
    out = {k: False for k in key_list}
    for row in rows:
        key = str(row.get("module_key") or "").strip()
        if key in out:
            out[key] = bool(row.get("enabled"))
    return out


def new_company_module_map(keys: Iterable[str]) -> dict[str, bool]:
    return {k: k in NEW_COMPANY_ENABLED for k in keys}


def merge_company_modules(keys: Iterable[str], selected: Mapping[str, Any] | None) -> dict[str, bool]:
    """Safe defaults, then only the workflows management explicitly selected."""
    base = new_company_module_map(keys)
    if not selected:
        return base
    for key, val in selected.items():
        name = str(key or "").strip()
        if name not in base:
            raise ValueError(name)
        base[name] = bool(val)
    return base


def automatic_ingestion_allowed(
    scoreboard_enabled: bool,
    organization_id: int,
    authorized_org_ids: set[int],
) -> bool:
    """Automatic scraping requires both the plant module and an authorized integration id."""
    return bool(scoreboard_enabled) and int(organization_id) in authorized_org_ids


# API prefixes that belong to a module. Checked before the handler runs.
# Longer prefixes come first so /api/management/rinse-wf is not treated as finance.
MODULE_PATH_GATES: tuple[tuple[str, str], ...] = (
    ("/api/public/attendance/pin-cleaning-tasks/review", "task_review"),
    ("/api/public/attendance/pin-cleaning-tasks", "tasks"),
    ("/api/management/task-dashboard", "task_review"),
    ("/api/public/attendance/pin-planner", "operations_planner"),
    ("/operations-planner", "operations_planner"),
    ("/api/management/rinse-wf", "scoreboard"),
    ("/api/management/rinse-hd", "scoreboard"),
    ("/api/management/performance/wf-folder", "scoreboard"),
    ("/api/management/performance/FOLDER", "scoreboard"),
    ("/api/management/today", "scoreboard"),
    ("/api/management/supplies", "scoreboard"),
    ("/api/management/wf-ops-maintenance", "scoreboard"),
    ("/api/rinse-dashboard", "scoreboard"),
    ("/api/rinse/", "scoreboard"),
    ("/api/management/revenue", "finance"),
    ("/api/management/issues", "issues"),
    ("/api/lost-found", "issues"),
    ("/api/public/attendance/pin-lost-found", "issues"),
    ("/api/daily-operations", "production"),
    ("/finance/daily-revenue-cost", "finance"),
    ("/admin/rinse", "scoreboard"),
    ("/rinse/", "scoreboard"),
    ("/scoreboard", "scoreboard"),
    ("/upload_orders", "upload"),
    ("/upload_orders_portal_csv", "upload"),
    ("/upload_orders_rinse_dual_csv", "upload"),
    ("/upload_batches", "upload"),
    ("/upload_conflicts", "upload"),
    ("/issues", "issues"),
    ("/inventory", "inventory"),
    ("/checkout", "checkout"),
    ("/checkout_bulk", "checkout"),
    ("/checkout_log", "checkout"),
    ("/checkout_undo", "checkout"),
    ("/checkout_history", "checkout"),
    ("/auth/notifications", "notifications"),
)


# Independent company switches. A missing row keeps the module that already
# grants the workflow, so a migration cannot turn a live company off.
# Track 1 owns adding these keys to the session catalog. Do not insert rows
# until that review approves the migration.
PLANNER_ENTITLEMENT_FALLBACK = {
    "operations_planner": "dashboard",
    "tasks": "dashboard",
    "task_review": "dashboard",
}


def explicit_entitlement(rows: Sequence[Mapping[str, Any]] | None, module_key: str) -> bool | None:
    """The stored on/off value, or None when this company has no row for the key."""
    key = str(module_key or "").strip()
    for row in rows or []:
        if str(row.get("module_key") or "").strip() == key:
            return bool(row.get("enabled"))
    return None


def with_planner_entitlements(
    rows: Sequence[Mapping[str, Any]] | None,
    modules: Mapping[str, Any],
) -> dict[str, bool]:
    """Add the three planner keys to a session map.

    A company with no entitlement rows stays off for Planner, Tasks, and Task
    Review. A company that already has rows keeps a missing key aligned with
    dashboard until an explicit row replaces it.
    """
    out = {str(key): bool(value) for key, value in (modules or {}).items()}
    present = list(rows or [])
    if not present:
        for key in PLANNER_ENTITLEMENT_FALLBACK:
            out[key] = False
        return out
    for key, legacy in PLANNER_ENTITLEMENT_FALLBACK.items():
        explicit = explicit_entitlement(present, key)
        if explicit is None:
            out[key] = bool(out.get(legacy))
        else:
            out[key] = explicit
    return out


def effective_company_module(rows: Sequence[Mapping[str, Any]] | None, module_key: str) -> bool:
    """Company configuration for Planner, Tasks, and Task Review.

    An explicit row wins for either company. A company with no entitlement rows
    keeps Planner, Tasks, and Task Review off. A missing key on a company that
    already has rows follows dashboard. Scoreboard is not required.
    """
    key = str(module_key or "").strip()
    present = list(rows or [])
    if not present and key in PLANNER_ENTITLEMENT_FALLBACK:
        return False
    explicit = explicit_entitlement(present, key)
    if explicit is not None:
        return explicit
    legacy = PLANNER_ENTITLEMENT_FALLBACK.get(key)
    if legacy:
        return entitlement_enabled(rows, legacy)
    return entitlement_enabled(rows, key)


def entitlement_enabled(rows: Sequence[Mapping[str, Any]] | None, module_key: str) -> bool:
    """Plant, finance, and issues require an explicit enabled row.

    Other modules keep the historical rule: no rows means on, and a missing
    key is off once any row exists.
    """
    key = str(module_key or "").strip()
    present = list(rows or [])
    if key in FAIL_CLOSED_MODULES:
        for row in present:
            if str(row.get("module_key") or "").strip() == key:
                return bool(row.get("enabled"))
        return False
    return bool(resolve_tenant_modules(present, [key]).get(key))


def organization_module_enabled(cursor, organization_id: int, module_key: str) -> bool:
    """Read one company's stored module flag. This does not insert or update a row."""
    from backend.ta_helpers import table_exists

    key = str(module_key or "").strip()
    if not table_exists(cursor, "tenant_entitlements"):
        return key not in FAIL_CLOSED_MODULES
    cursor.execute(
        "SELECT module_key, enabled FROM tenant_entitlements WHERE organization_id=%s",
        (int(organization_id),),
    )
    return entitlement_enabled(cursor.fetchall() or [], key)


def module_key_for_path(path: str) -> str | None:
    """Return the module that must be enabled for this API path, if any."""
    raw = str(path or "").split("?", 1)[0]
    if raw != "/" and raw.endswith("/"):
        raw = raw[:-1]
    for prefix, key in MODULE_PATH_GATES:
        base = prefix.rstrip("/")
        if raw == base or raw.startswith(base + "/"):
            return key
    return None
