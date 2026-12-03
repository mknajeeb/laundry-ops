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


# API prefixes that belong to a module. Checked before the handler runs.
MODULE_PATH_GATES: tuple[tuple[str, str], ...] = (
    ("/api/daily-operations", "production"),
    ("/finance/daily-revenue-cost", "finance"),
    ("/admin/rinse", "upload"),
    ("/rinse/", "scoreboard"),
    ("/issues", "issues"),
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
