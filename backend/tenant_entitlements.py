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
MODULE_PATH_GATES: tuple[tuple[str, str], ...] = (
    ("/api/daily-operations", "production"),
    ("/finance/daily-revenue-cost", "finance"),
    ("/admin/rinse", "scoreboard"),
    ("/rinse/", "scoreboard"),
    ("/upload_orders", "upload"),
    ("/upload_orders_portal_csv", "upload"),
    ("/upload_orders_rinse_dual_csv", "upload"),
    ("/upload_batches", "upload"),
    ("/upload_conflicts", "upload"),
    ("/issues", "issues"),
    ("/checkout", "checkout"),
    ("/checkout_bulk", "checkout"),
    ("/checkout_log", "checkout"),
    ("/checkout_undo", "checkout"),
    ("/checkout_history", "checkout"),
)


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
