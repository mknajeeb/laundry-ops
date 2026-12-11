"""Authoritative Inventory access.

Role tier is the access a company already had when the role held no legacy
Inventory allow-list grant. A new invoice or Rinse permission is additive: it
does not replace that tier. A legacy allow-list grant does. Any action the
allow-list does not name stays closed, including actions the tier would have
allowed.

Company entitlements are enforced separately by the tenant module gate.
Tab visibility is not the security boundary; request handlers call
``inventory_action_allowed`` before they read or change Inventory data.
"""

from __future__ import annotations

LEGACY_INVENTORY_ALLOWLIST = frozenset({
    "inventory.dashboard.view",
    "inventory.check.view",
    "inventory.check.create",
    "inventory.orders.view",
    "inventory.orders.create",
    "inventory.orders.update",
    "inventory.reports.view",
    "inventory.settings.view",
    "inventory.settings.manage",
    "inventory.view",
    "inventory.create",
    "inventory.update",
    "inventory.delete",
})

# These keys add a capability. They never switch a role off its tier baseline.
ADDITIVE_INVENTORY_PERMISSIONS = frozenset({
    "inventory.invoices.view",
    "inventory.invoices.manage",
    "inventory.rinse.view",
    "inventory.rinse.manage",
    "inventory.items.delete",
})

_ADMIN_ROLES = frozenset({"ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"})

_TIER_ACTIONS = {
    "admin": frozenset({
        "dashboard.view",
        "check.view",
        "check.submit",
        "orders.view",
        "orders.manage",
        "invoices.view",
        "invoices.manage",
        "reports.view",
        "settings.view",
        "settings.manage",
        "rinse.view",
        "rinse.manage",
        "items.delete",
        "stock.adjust",
        "purchase.cross_company",
    }),
    "supervisor": frozenset({
        "dashboard.view",
        "check.view",
        "check.submit",
        "orders.view",
        "orders.manage",
        "invoices.view",
        "reports.view",
        "stock.adjust",
    }),
    "floor": frozenset({
        "dashboard.view",
        "check.view",
        "check.submit",
    }),
    "rinse": frozenset({"rinse.view"}),
}

_ACTION_GRANTS = {
    "dashboard.view": frozenset({"inventory.dashboard.view", "inventory.view"}),
    "check.view": frozenset({"inventory.check.view", "inventory.view"}),
    "check.submit": frozenset({"inventory.check.view", "inventory.check.create", "inventory.update"}),
    "orders.view": frozenset({"inventory.orders.view"}),
    "orders.manage": frozenset({"inventory.orders.create", "inventory.orders.update", "inventory.create"}),
    "invoices.view": frozenset({"inventory.invoices.view", "inventory.orders.view"}),
    "invoices.manage": frozenset({"inventory.invoices.manage"}),
    "reports.view": frozenset({"inventory.reports.view"}),
    "settings.view": frozenset({"inventory.settings.view", "inventory.settings.manage"}),
    "settings.manage": frozenset({"inventory.settings.manage", "inventory.create", "inventory.update"}),
    "rinse.view": frozenset({"inventory.rinse.view", "inventory.rinse.manage"}),
    "rinse.manage": frozenset({"inventory.rinse.manage"}),
    "items.delete": frozenset({"inventory.items.delete", "inventory.delete"}),
    "stock.adjust": frozenset({"inventory.update", "inventory.settings.manage"}),
    "purchase.cross_company": frozenset(),
}


def inventory_role_tier(roles) -> str:
    held = {str(role or "").upper() for role in (roles or [])}
    if held & _ADMIN_ROLES:
        return "admin"
    if "OPS" in held:
        return "supervisor"
    if "RINSE" in held and "FRONT_DESK" not in held:
        return "rinse"
    return "floor"


def on_legacy_inventory_allowlist(granted) -> bool:
    return bool(set(granted or []) & LEGACY_INVENTORY_ALLOWLIST)


def inventory_action_allowed(roles, granted, action, denied=None) -> bool:
    """True when this role may perform the action.

    ``action`` may be one name or several alternatives. Any alternative being
    allowed is enough. A name in ``denied`` is closed even when the tier or an
    explicit grant would have allowed it.
    """
    if isinstance(action, (list, tuple, set, frozenset)):
        return any(inventory_action_allowed(roles, granted, one, denied) for one in action)
    name = str(action or "")
    if name in set(denied or []):
        return False
    held = set(granted or [])
    if held & _ACTION_GRANTS.get(name, frozenset()):
        return True
    if on_legacy_inventory_allowlist(held):
        return False
    return name in _TIER_ACTIONS[inventory_role_tier(roles)]


def inventory_request_action(method: str, path: str):
    """Map an Inventory URL to the action the caller must be allowed to perform."""
    verb = (method or "GET").upper()
    raw = (path or "").split("?", 1)[0]
    if len(raw) > 1 and raw.endswith("/"):
        raw = raw[:-1]
    if not raw.startswith("/inventory"):
        return None

    if raw == "/inventory/catalog/migrate":
        return "settings.manage"
    if raw == "/inventory/catalog/preview":
        return "settings.view"
    if raw == "/inventory/companies":
        return "orders.view"
    if raw == "/inventory/shopping-list":
        return "orders.manage" if verb == "PUT" else "orders.view"
    if raw == "/inventory/settings/quick-check":
        return "settings.manage"
    if raw == "/inventory/items/merge":
        return "settings.manage"
    if raw.startswith("/inventory/items/") and raw.endswith("/delete"):
        return "items.delete"
    if raw.startswith("/inventory/categories/") and verb == "DELETE":
        return "settings.manage"
    if raw == "/inventory/purchases":
        return "orders.manage"
    if raw == "/inventory/invoices" or raw.startswith("/inventory/invoices/"):
        if raw.endswith("/share") or raw.endswith("/claim"):
            return "invoices.manage"
        return "invoices.manage" if verb != "GET" else "invoices.view"
    if raw.startswith("/inventory/rinse/shared"):
        return "rinse.view"
    if raw.startswith("/inventory/rinse/"):
        return "rinse.manage"
    if raw.startswith("/inventory/orders/") and "/files" in raw:
        if verb == "GET":
            return ("invoices.view", "rinse.view")
        return "orders.manage"
    if raw.startswith("/inventory/orders/") and (raw.endswith("/receive") or raw.endswith("/duplicate")):
        return "orders.manage"
    if raw == "/inventory/orders/summary" or raw == "/inventory/reorder-suggestions":
        return "orders.view"
    if raw == "/inventory/orders":
        return "orders.manage" if verb in {"POST", "PUT"} else "orders.view"
    if raw == "/inventory/reorder":
        return "orders.manage"
    if raw == "/inventory/reports" or raw.startswith("/inventory/reports/") or raw == "/inventory/report":
        return "reports.view"
    if raw in {"/inventory/stock-check/submit", "/inventory/counts/bulk"}:
        return "check.submit"
    if raw == "/inventory/stock-check/draft":
        return "check.submit" if verb == "POST" else "check.view"
    if raw == "/inventory/adjustments":
        return "stock.adjust"
    if raw == "/inventory/settings/variance-threshold":
        return "settings.manage" if verb == "PUT" else "check.view"
    if raw == "/inventory/bag_price":
        return "settings.manage" if verb == "POST" else "dashboard.view"
    if raw == "/inventory/bag_sales":
        return "settings.manage" if verb == "POST" else "dashboard.view"
    if raw == "/inventory/vendors" or raw.startswith("/inventory/vendors/"):
        return "settings.manage" if verb in {"POST", "PUT"} else "dashboard.view"
    if raw == "/inventory/categories" or raw.startswith("/inventory/categories/"):
        return "settings.manage" if verb in {"POST", "PUT", "DELETE"} else "dashboard.view"
    if raw == "/inventory/items" or raw.startswith("/inventory/items/"):
        if verb in {"POST", "PUT"}:
            return "settings.manage"
        if verb == "DELETE":
            return "items.delete"
        return "dashboard.view"
    if raw in {"/inventory/dashboard", "/inventory/meta"}:
        return "dashboard.view"
    if raw == "/inventory/low_stock":
        return "orders.view"
    if raw == "/inventory/bootstrap":
        return ("dashboard.view", "rinse.view")
    return None


def load_inventory_grants(cursor, user_id: int) -> set[str]:
    """Inventory permission keys already stored for this user. Empty when unset."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "permissions") or not table_exists(cursor, "role_permissions"):
        return set()
    if not table_exists(cursor, "user_roles"):
        return set()
    cursor.execute(
        """
        SELECT DISTINCT p.perm_key
        FROM user_roles ur
        JOIN role_permissions rp ON rp.role_id = ur.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE ur.user_id = %s AND p.perm_key LIKE 'inventory.%%'
        """,
        (int(user_id),),
    )
    return {str(row.get("perm_key") or "") for row in (cursor.fetchall() or []) if row.get("perm_key")}
