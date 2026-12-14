"""VeeWash's subtractive Rinse partner policy. It never grants legacy or PIN access."""

from __future__ import annotations

from contextlib import contextmanager
import json

from flask import jsonify, request
from mysql.connector import IntegrityError, ProgrammingError, errorcode

from backend.business_time import serialize_system_datetime_for_api
from backend.db import get_db
from backend.ta_helpers import table_exists
from backend.tenant_entitlements import effective_company_module, explicit_entitlement

COMPANY_ID = 3
PARTNER_KEY = "rinse"
PARTNER_ROLE = "RINSE"
EQUIPMENT_ROLE = "EXTERNAL_PARTNER_RINSE_EQUIPMENT"
_STAFF_ROLES = {
    "ADMIN", "OPS", "MANAGER", "FRONT_DESK", "OPERATIONS", "SUPERVISOR", "PAYROLL_ADMIN",
    "CHECKOUT", "ACCOUNTANT", "FINANCE", "PAYROLL_ANALYTICS", "SUPER_ADMIN", "PLATFORM_ADMIN",
}
EQUIPMENT = "recording_equipment"
EQUIPMENT_PARTNER_PERMISSION = "recording_equipment.partner.status.view"
LEGACY_MODULES = ("performance", "weekly_schedule", "task_review", "inventory")
MODULE_ENTITLEMENTS = {
    "performance": "scoreboard",
    "weekly_schedule": "scoreboard",
    "task_review": "task_review",
    "inventory": "inventory",
    EQUIPMENT: EQUIPMENT,
}

ADMIN_PATH = "/auth/organization/external-partner-access"
ME_PATH = "/auth/external-partner-access/me"
CONFIG_TABLE = "external_partner_access_configs"
AUDIT_TABLE = "external_partner_access_audit"
DASHBOARD_WINDOWS = "external_partner_equipment_dashboard_windows"
HISTORY_LIMIT = 50
MAX_JSON_INT = 2**53 - 1
_MISSING_TABLE = errorcode.ER_NO_SUCH_TABLE


class InvalidConfig(ValueError):
    """An invalid or incomplete replacement document."""


class VersionConflict(Exception):
    def __init__(self, version):
        self.version = version


def default_config():
    return {
        "account_ids": None,
        "modules": {**dict.fromkeys(LEGACY_MODULES), EQUIPMENT: False},
        "equipment": {"phone_numbers": [], "account_ids": [], "include_history": False},
    }


def _integer(value, minimum=1, maximum=MAX_JSON_INT):
    return type(value) is int and minimum <= value <= maximum


def _require_keys(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise InvalidConfig(f"{label} must contain exactly: {', '.join(keys)}.")


def _sorted_numbers(value, *, maximum, label):
    if not isinstance(value, list) or not all(_integer(n, maximum=maximum) for n in value):
        raise InvalidConfig(f"{label} must be a list of integers from 1 to {maximum}.")
    if len(set(value)) != len(value):
        raise InvalidConfig(f"{label} must not contain duplicates.")
    return sorted(value)


def normalize_config(config):
    """Validate the complete typed JSON document and canonicalize its lists."""
    _require_keys(config, ("account_ids", "modules", "equipment"), "config")
    _require_keys(config["modules"], MODULE_ENTITLEMENTS, "modules")
    equipment = config["equipment"]
    keys = set(equipment) if isinstance(equipment, dict) else set()
    legacy_equipment_shape = keys == {"customer_key", "phone_numbers"}
    legacy_roster_shape = keys == {"customer_key", "phone_numbers", "account_ids"}
    if not (legacy_equipment_shape or legacy_roster_shape or keys == {"phone_numbers", "account_ids"}):
        _require_keys(equipment, ("phone_numbers", "account_ids", "include_history"), "equipment")

    account_ids = config["account_ids"]
    if account_ids is not None:
        account_ids = _sorted_numbers(account_ids, maximum=MAX_JSON_INT, label="account_ids")

    modules = {}
    for module in LEGACY_MODULES:
        value = config["modules"][module]
        if value is not None and type(value) is not bool:
            raise InvalidConfig(f"{module} must be true, false, or null.")
        modules[module] = value
    equipment_enabled = config["modules"][EQUIPMENT]
    if type(equipment_enabled) is not bool:
        raise InvalidConfig(f"{EQUIPMENT} must be true or false.")
    modules[EQUIPMENT] = equipment_enabled

    phone_numbers = _sorted_numbers(
        equipment["phone_numbers"], maximum=20, label="phone_numbers",
    )
    # Older clients put the explicitly selected equipment viewers in the
    # shared roster. New clients specify an independent roster.
    equipment_accounts_raw = equipment.get("account_ids")
    if legacy_equipment_shape:
        equipment_accounts_raw = (account_ids or []) if equipment_enabled else []
    equipment_accounts = _sorted_numbers(
        equipment_accounts_raw, maximum=MAX_JSON_INT, label="equipment account_ids",
    )
    # Older saved configurations and clients may still carry this retired
    # field. It is not a condition of sharing, and is never persisted again.
    if equipment.get("customer_key") not in (None, PARTNER_KEY):
        raise InvalidConfig("customer_key must be rinse or null.")
    include_history = equipment.get("include_history", False)
    if type(include_history) is not bool:
        raise InvalidConfig("include_history must be true or false.")
    if equipment_enabled and (not equipment_accounts or not phone_numbers):
        raise InvalidConfig("Recording Equipment Dashboard requires named accounts and at least one shared phone.")
    return {
        "account_ids": account_ids,
        "modules": modules,
        "equipment": {"phone_numbers": phone_numbers, "account_ids": equipment_accounts,
                      "include_history": include_history},
    }


def _roles(me):
    raw = (me or {}).get("roles") or ()
    if isinstance(raw, str):
        raw = raw.split(",")
    return {str(role).strip().upper() for role in raw if role and str(role).strip()}


def partner_for_user(me) -> str | None:
    """Keep pre-existing staff identities on their path, but do not elevate enrolled partners."""
    roles = _roles(me)
    if EQUIPMENT_ROLE in roles or (PARTNER_ROLE in roles and not roles & _STAFF_ROLES):
        return PARTNER_KEY
    return None


def _pure_partner(me):
    return _roles(me) - {EQUIPMENT_ROLE} == {PARTNER_ROLE}


def _supported_identity(me):
    return (me or {}).get("organization_id") == COMPANY_ID and partner_for_user(me) == PARTNER_KEY


def _decode_config(raw):
    if not isinstance(raw, dict):
        raw = json.loads(raw)
    return normalize_config(raw)


def _config_row(cursor, organization_id, *, lock=""):
    cursor.execute(
        f"""SELECT config_json, version FROM {CONFIG_TABLE}
            WHERE organization_id=%s AND partner_key=%s {lock}""",
        (organization_id, PARTNER_KEY),
    )
    row = cursor.fetchone()
    if row is None:
        return default_config(), 0
    return _decode_config(row["config_json"]), int(row["version"])


def _runtime_config(cursor):
    try:
        return _config_row(cursor, COMPANY_ID)[0]
    except ProgrammingError as exc:
        if exc.errno != _MISSING_TABLE:
            raise
        # An application-only rollout must keep legacy endpoints working.
        return default_config()


def _legacy_overlay(config, me, module):
    roster = config["account_ids"]
    if roster is not None and (not _pure_partner(me) or me.get("user_id") not in roster):
        return False
    return config["modules"][module] is not False


def partner_module_allowed(cursor, me, module) -> bool:
    """Additional legacy endpoint condition; retain all existing auth and scope checks."""
    if module not in LEGACY_MODULES:
        return False
    if EQUIPMENT_ROLE in _roles(me) and not _pure_partner(me):
        return False
    if not _supported_identity(me):
        return True
    return _legacy_overlay(_runtime_config(cursor), me, module)


def _entitlements(cursor, organization_id):
    try:
        cursor.execute(
            "SELECT module_key, enabled FROM tenant_entitlements WHERE organization_id=%s",
            (organization_id,),
        )
        return cursor.fetchall() or []
    except ProgrammingError as exc:
        if exc.errno != _MISSING_TABLE:
            raise
        return []


def _company_modules(rows):
    return {
        module: (
            explicit_entitlement(rows, key) is True
            if module == EQUIPMENT else effective_company_module(rows, key)
        )
        for module, key in MODULE_ENTITLEMENTS.items()
    }


def _has_equipment_grant(cursor, user_id):
    # This is deliberately separate from staff equipment permissions and from
    # admin/template expansion. Only the managed tenant role's grant counts.
    try:
        cursor.execute(
            """
            SELECT 1
            FROM users u
            JOIN organizations o ON o.id=u.organization_id AND o.slug='veewash' AND o.active=1
            JOIN user_roles ur ON ur.user_id=u.id
            JOIN roles r ON r.id=ur.role_id AND r.organization_id=u.organization_id AND r.code=%s
            JOIN role_permissions rp ON rp.role_id=r.id
            JOIN permissions p ON p.id=rp.permission_id AND p.perm_key=%s
            WHERE u.organization_id=%s AND u.id=%s AND u.active=1
              AND NULLIF(TRIM(u.username), '') IS NOT NULL
            LIMIT 1
            """,
            (EQUIPMENT_ROLE, EQUIPMENT_PARTNER_PERMISSION, COMPANY_ID, user_id),
        )
        return cursor.fetchone() is not None
    except ProgrammingError as exc:
        if exc.errno not in (_MISSING_TABLE, errorcode.ER_BAD_FIELD_ERROR):
            raise
        return False


def _dashboard_config(config):
    scope = config["equipment"]
    if config["modules"][EQUIPMENT] is True and scope["account_ids"] and scope["phone_numbers"]:
        return scope
    return None


def _equipment_user_scope(cursor, me, config, entitled):
    user_id = me.get("user_id")
    scope = _dashboard_config(config)
    if (not entitled or not scope or not _pure_partner(me) or not _integer(user_id)
            or user_id not in scope["account_ids"] or not _has_equipment_grant(cursor, user_id)):
        return None
    return scope


def _config_changed_at(cursor, version):
    if version == 0:
        return None
    try:
        cursor.execute(
            f"""SELECT changed_at FROM {AUDIT_TABLE}
                WHERE organization_id=%s AND partner_key=%s AND version=%s""",
            (COMPANY_ID, PARTNER_KEY, version),
        )
    except ProgrammingError as exc:
        if exc.errno != _MISSING_TABLE:
            raise
        return None
    row = cursor.fetchone()
    return row["changed_at"] if row else None


def equipment_scope(cursor, me) -> dict | None:
    """For authenticated partner equipment reads only; never authorizes staff/PIN actions."""
    if not _supported_identity(me) or not _pure_partner(me):
        return None
    try:
        config, version = _config_row(cursor, COMPANY_ID)
    except ProgrammingError as exc:
        if exc.errno != _MISSING_TABLE:
            raise
        return None
    enabled = explicit_entitlement(_entitlements(cursor, COMPANY_ID), EQUIPMENT) is True
    scope = _equipment_user_scope(cursor, me, config, enabled)
    if not scope:
        return None

    viewer = me["user_id"]
    stored = {}
    windows_available = table_exists(cursor, DASHBOARD_WINDOWS)
    if windows_available:
        cursor.execute(
            f"""SELECT phone_number, shared_at FROM {DASHBOARD_WINDOWS}
                WHERE organization_id=%s AND partner_key=%s AND viewer_user_id=%s""",
            (COMPANY_ID, PARTNER_KEY, viewer),
        )
        stored = {row["phone_number"]: row["shared_at"] for row in cursor.fetchall()}
    # Legacy grants had no per-viewer/phone clock. The latest audited config
    # save is a conservative lower bound; an absent audit exposes no details.
    numbers = scope["phone_numbers"]
    fallback = _config_changed_at(cursor, version) if any(n not in stored for n in numbers) else None
    return {
        "phone_numbers": numbers,
        "shared_since": {n: stored.get(n, fallback) for n in numbers},
        "include_history": scope["include_history"] and windows_available,
        "viewer_user_id": viewer,
    }


def _company(cursor, *, lock=""):
    cursor.execute(
        f"""SELECT id, display_name AS name FROM organizations
            WHERE id=%s AND slug='veewash' AND active=1 {lock}""",
        (COMPANY_ID,),
    )
    return cursor.fetchone()


def _accounts(cursor, account_ids=None, *, locking=False):
    if account_ids == []:
        return []
    selected = ""
    params = [COMPANY_ID]
    if account_ids is not None:
        selected = f"AND u.id IN ({', '.join(['%s'] * len(account_ids))})"
        params.extend(account_ids)
    lock = "FOR SHARE" if locking else ""
    cursor.execute(
        f"""
        SELECT u.id, COALESCE(NULLIF(TRIM(u.display_name), ''), u.username) AS name,
               u.username, r.code, r.organization_id AS role_company_id
        FROM users u
        JOIN user_roles ur ON ur.user_id=u.id
        JOIN roles r ON r.id=ur.role_id
        WHERE u.organization_id=%s AND u.active=1 AND NULLIF(TRIM(u.username), '') IS NOT NULL
          {selected}
        ORDER BY u.id, r.id {lock}
        """,
        tuple(params),
    )
    candidates = {}
    ineligible = set()
    for row in cursor.fetchall() or []:
        user_id = row["id"]
        code = str(row["code"] or "").strip().upper()
        if code == EQUIPMENT_ROLE and row["role_company_id"] == COMPANY_ID:
            continue
        if (code != PARTNER_ROLE
                or row["role_company_id"] not in (0, None, COMPANY_ID)):
            ineligible.add(user_id)
        else:
            candidates[user_id] = {key: row[key] for key in ("id", "name", "username")}
    return sorted(
        (row for user_id, row in candidates.items() if user_id not in ineligible),
        key=lambda row: (row["name"].casefold(), row["username"].casefold(), row["id"]),
    )


def _history(cursor, before_version=None):
    condition = "AND version < %s" if before_version is not None else ""
    params = (COMPANY_ID, PARTNER_KEY) + ((before_version,) if before_version is not None else ()) + (HISTORY_LIMIT + 1,)
    cursor.execute(
        f"""SELECT version, actor_name, changed_at, previous_json, current_json FROM {AUDIT_TABLE}
            WHERE organization_id=%s AND partner_key=%s {condition} ORDER BY version DESC LIMIT %s""",
        params,
    )
    return [
        {
            "version": row["version"],
            "actor_name": row["actor_name"],
            "changed_at": serialize_system_datetime_for_api(row["changed_at"]),
            "previous": _decode_config(row["previous_json"]),
            "current": _decode_config(row["current_json"]),
        }
        for row in cursor.fetchall() or []
    ]


def _admin_payload(cursor, company, *, state=None, tolerate_missing=False):
    available = True
    if state is None:
        try:
            state = _config_row(cursor, COMPANY_ID)
        except ProgrammingError as exc:
            if not tolerate_missing or exc.errno != _MISSING_TABLE:
                raise
            state = (default_config(), 0)
            available = False
    try:
        history = _history(cursor)
    except ProgrammingError as exc:
        if not tolerate_missing or exc.errno != _MISSING_TABLE:
            raise
        history = []
        available = False
    accounts = _accounts(cursor)
    company_modules = _company_modules(_entitlements(cursor, COMPANY_ID))
    for account in accounts:
        identity = {"user_id": account["id"], "organization_id": COMPANY_ID, "roles": [PARTNER_ROLE]}
        account["effective_modules"] = _my_modules(cursor, identity, config=state[0], company_modules=company_modules)
    return {
        "companies": [company],
        "partners": [{"key": PARTNER_KEY, "label": "Rinse"}],
        "company_id": COMPANY_ID,
        "partner_key": PARTNER_KEY,
        "config": state[0],
        "version": state[1],
        "available": available,
        "accounts": accounts,
        "company_modules": company_modules,
        "effective_visibility": {
            module: any(account["effective_modules"][module] for account in accounts)
            for module in MODULE_ENTITLEMENTS
        },
        **_history_payload(history),
    }


def _history_payload(rows):
    history = rows[:HISTORY_LIMIT]
    return {
        "history": history,
        "history_next_before": history[-1]["version"] if len(rows) > HISTORY_LIMIT else None,
    }


def _sync_equipment_membership(cursor, account_ids):
    """Use the ordinary tenant roles, permissions and memberships; only this role is managed."""
    cursor.execute(
        "SELECT id, is_system FROM roles WHERE organization_id=%s AND code=%s FOR UPDATE",
        (COMPANY_ID, EQUIPMENT_ROLE),
    )
    existing = cursor.fetchone()
    if existing is None:
        if not account_ids:
            return
        cursor.execute(
            "INSERT INTO roles (organization_id, code, name, is_system) VALUES (%s,%s,%s,1)",
            (COMPANY_ID, EQUIPMENT_ROLE, "Rinse: Recording Equipment Dashboard"),
        )
        role_id = cursor.lastrowid
    elif not existing["is_system"]:
        raise InvalidConfig("A non-managed role is using the reserved external equipment role code.")
    else:
        role_id = existing["id"]

    if account_ids:
        cursor.execute("SELECT id FROM permissions WHERE perm_key=%s", (EQUIPMENT_PARTNER_PERMISSION,))
        permission = cursor.fetchone()
        if not permission:
            raise InvalidConfig("Recording Equipment sharing permission is unavailable.")
        cursor.execute("SELECT permission_id FROM role_permissions WHERE role_id=%s", (role_id,))
        keys = {row["permission_id"] for row in cursor.fetchall()}
        if keys - {permission["id"]}:
            raise InvalidConfig("The managed equipment role contains unrelated permissions.")
        if not keys:
            cursor.execute(
                "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s,%s)", (role_id, permission["id"]),
            )
    cursor.execute(
        """DELETE ur FROM user_roles ur JOIN users u ON u.id=ur.user_id
           WHERE ur.role_id=%s AND u.organization_id=%s""",
        (role_id, COMPANY_ID),
    )
    if account_ids:
        cursor.executemany(
            "INSERT INTO user_roles (user_id, role_id) VALUES (%s,%s)",
            [(user_id, role_id) for user_id in account_ids],
        )


def _dashboard_pairs(config):
    scope = _dashboard_config(config)
    if not scope:
        return set()
    return {(viewer, phone) for viewer in scope["account_ids"] for phone in scope["phone_numbers"]}


def _sync_dashboard_windows(cursor, previous, config, previous_version, authorized_at):
    old, new = _dashboard_pairs(previous), _dashboard_pairs(config)
    if not (old or new):
        return
    available = table_exists(cursor, DASHBOARD_WINDOWS)
    if not available:
        if new and (new - old or config["equipment"]["include_history"]):
            raise InvalidConfig("Recording Equipment Dashboard sharing storage is unavailable.")
        return  # Do not block revocation or unrelated legacy changes.

    scope = (COMPANY_ID, PARTNER_KEY)
    removed, retained, added = old - new, old & new, new - old
    if removed:
        cursor.executemany(
            f"""DELETE FROM {DASHBOARD_WINDOWS} WHERE organization_id=%s AND partner_key=%s
                AND viewer_user_id=%s AND phone_number=%s""",
            [(*scope, *pair) for pair in sorted(removed)],
        )
    if retained:
        fallback = _config_changed_at(cursor, previous_version)
        # Materialize conservative legacy bounds before writing a newer audit
        # row. Keep the existing opening instant for each retained grant.
        cursor.executemany(
            f"""INSERT INTO {DASHBOARD_WINDOWS}
                (organization_id, partner_key, viewer_user_id, phone_number, shared_at)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE shared_at={DASHBOARD_WINDOWS}.shared_at""",
            [(*scope, *pair, fallback or authorized_at) for pair in sorted(retained)],
        )
    if added:
        cursor.executemany(
            f"""INSERT INTO {DASHBOARD_WINDOWS}
                (organization_id, partner_key, viewer_user_id, phone_number, shared_at)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE shared_at=VALUES(shared_at)""",
            [(*scope, *pair, authorized_at) for pair in sorted(added)],
        )


def _save(cursor, me, config, version, *, legacy_equipment_shape=False, preserve_history=False):
    previous, actual_version = _config_row(cursor, COMPANY_ID, lock="FOR UPDATE")
    if version != actual_version:
        raise VersionConflict(actual_version)
    if legacy_equipment_shape and config["modules"][EQUIPMENT]:
        existing_equipment_ids = previous["equipment"]["account_ids"]
        if (existing_equipment_ids and existing_equipment_ids != previous["account_ids"]
                and existing_equipment_ids != config["equipment"]["account_ids"]):
            raise InvalidConfig("Include the named equipment roster when changing an independent roster.")
    if preserve_history:
        config["equipment"]["include_history"] = previous["equipment"]["include_history"]
    if config == previous:
        return previous, actual_version

    account_ids = sorted(set(config["account_ids"] or ()) | set(config["equipment"]["account_ids"]))
    if account_ids:
        eligible = {row["id"] for row in _accounts(cursor, account_ids, locking=True)}
        if eligible != set(account_ids):
            raise InvalidConfig("Select only active Rinse-only accounts in this company.")
    if (previous["modules"][EQUIPMENT], previous["equipment"]["account_ids"]) != (
        config["modules"][EQUIPMENT], config["equipment"]["account_ids"],
    ):
        _sync_equipment_membership(cursor, config["equipment"]["account_ids"] if config["modules"][EQUIPMENT] else [])

    next_version = actual_version + 1
    previous_json, current_json = json.dumps(previous), json.dumps(config)
    if actual_version == 0:
        cursor.execute(
            f"""INSERT INTO {CONFIG_TABLE} (organization_id, partner_key, config_json, version)
                VALUES (%s, %s, %s, %s)""",
            (COMPANY_ID, PARTNER_KEY, current_json, next_version),
        )
    else:
        cursor.execute(
            f"""UPDATE {CONFIG_TABLE} SET config_json=%s, version=%s
                WHERE organization_id=%s AND partner_key=%s AND version=%s""",
            (current_json, next_version, COMPANY_ID, PARTNER_KEY, actual_version),
        )
        if cursor.rowcount != 1:
            raise VersionConflict(actual_version)
    actor_name = (me.get("display_name") or "").strip() or (me.get("username") or "").strip()
    cursor.execute(
        f"""INSERT INTO {AUDIT_TABLE}
            (organization_id, partner_key, version, actor_user_id, actor_name,
             changed_at, previous_json, current_json)
            VALUES (%s, %s, %s, %s, %s, UTC_TIMESTAMP(6), %s, %s)""",
        (COMPANY_ID, PARTNER_KEY, next_version, me["user_id"],
         actor_name or f"User {me['user_id']}", previous_json, current_json),
    )
    if _dashboard_config(previous) or _dashboard_config(config):
        # A sharing window anchors to the same persisted UTC instant as its
        # administrator authorization, not when this transaction first began.
        _sync_dashboard_windows(cursor, previous, config, actual_version, _config_changed_at(cursor, next_version))
    return config, next_version


def _inventory_visibility(cursor, user_ids, roles):
    from backend.inventory_access import inventory_action_allowed, load_inventory_grants
    from backend.inventory_v3 import InventorySchemaNotReady, require_inventory_v3_schema

    try:
        require_inventory_v3_schema(cursor)
    except InventorySchemaNotReady:
        return False
    # Company sharing controls the invoice list, not the Inventory route or
    # access to an individually shared file under its existing permission.
    return any(
        inventory_action_allowed(roles, load_inventory_grants(cursor, user_id), "rinse.view")
        for user_id in user_ids
    )


def _my_modules(cursor, me, *, config=None, company_modules=None):
    from backend.management_pin_access import HUB_ROLES
    from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

    if config is None:
        config = _runtime_config(cursor)
    if company_modules is None:
        company_modules = _company_modules(_entitlements(cursor, COMPANY_ID))
    allowed = {
        module: company_modules[module] and _legacy_overlay(config, me, module)
        for module in LEGACY_MODULES
    }
    roles = _roles(me)
    schedule_viewer = is_rinse_schedule_viewer(list(roles))
    allowed["weekly_schedule"] = allowed["weekly_schedule"] and schedule_viewer
    allowed["task_review"] = allowed["task_review"] and (schedule_viewer or bool(roles & HUB_ROLES))
    if allowed["inventory"]:
        allowed["inventory"] = _inventory_visibility(cursor, [me["user_id"]], roles)
    allowed[EQUIPMENT] = bool(_equipment_user_scope(cursor, me, config, company_modules[EQUIPMENT]))
    return allowed


def _response(payload, status=200):
    response = jsonify(payload)
    response.cache_control.no_store = True
    return response, status


def _error(code, message, status, **extra):
    return _response({"code": code, "error": message, **extra}, status)


@contextmanager
def _connection():
    conn = get_db()
    try:
        cursor = conn.cursor(dictionary=True)
        try:
            yield conn, cursor
        finally:
            cursor.close()
    finally:
        conn.close()


def register_external_partner_access_routes(app, *, require_user, require_admin):
    @app.get(f"{ADMIN_PATH}/history")
    def organization_external_partner_history():
        with _connection() as (_conn, cursor):
            me, error, status = require_admin(cursor)
            if error is not None:
                return error, status
            if (me.get("organization_id") != COMPANY_ID or
                request.args.get("company_id") != str(COMPANY_ID) or not _company(cursor)):
                return _error("company_forbidden", "Choose your signed-in company.", 403)
            if request.args.get("partner_key") != PARTNER_KEY:
                return _error("unknown_partner", "Unknown external partner.", 400)
            before = request.args.get("before_version", type=int)
            if not _integer(before):
                return _error("invalid_history_cursor", "Invalid change history cursor.", 400)
            try:
                return _response(_history_payload(_history(cursor, before)))
            except ProgrammingError as exc:
                if exc.errno == _MISSING_TABLE:
                    return _error("config_unavailable", "External Partner Access storage is unavailable.", 503)
                raise

    @app.route(ADMIN_PATH, methods=["GET", "PUT"])
    def organization_external_partner_access():
        with _connection() as (conn, cursor):
            me, error, status = require_admin(cursor)
            if error is not None:
                return error, status
            if me.get("organization_id") != COMPANY_ID or not _integer(me.get("user_id")):
                return _error("company_forbidden", "External Partner Access is not available for this company.", 403)
            if request.method == "GET":
                if request.args.get("company_id", str(COMPANY_ID)) != str(COMPANY_ID):
                    return _error("company_forbidden", "Choose your signed-in company.", 403)
                if request.args.get("partner_key", PARTNER_KEY) != PARTNER_KEY:
                    return _error("unknown_partner", "Unknown external partner.", 400)
                company = _company(cursor)
                if not company:
                    return _error("company_forbidden", "External Partner Access is not available for this company.", 403)
                return _response(_admin_payload(cursor, company, tolerate_missing=True))

            body = request.get_json(silent=True)
            try:
                _require_keys(body, ("company_id", "partner_key", "config", "version"), "request")
                if not _integer(body["company_id"]) or body["company_id"] != COMPANY_ID:
                    return _error("company_forbidden", "Choose your signed-in company.", 403)
                if body["partner_key"] != PARTNER_KEY:
                    return _error("unknown_partner", "Unknown external partner.", 400)
                if not _integer(body["version"], minimum=0, maximum=MAX_JSON_INT - 1):
                    raise InvalidConfig("version must be a nonnegative configuration revision.")
                config = normalize_config(body["config"])
            except InvalidConfig as exc:
                return _error("invalid_config", str(exc), 400)

            try:
                # The auth lookup may already have started a read transaction.
                # Both the company anchor and the config revision use current reads.
                company = _company(cursor, lock="FOR UPDATE")
                if not company:
                    return _error("company_forbidden", "External Partner Access is not available for this company.", 403)
                state = _save(
                    cursor, me, config, body["version"],
                    legacy_equipment_shape="account_ids" not in body["config"]["equipment"],
                    preserve_history="include_history" not in body["config"]["equipment"],
                )
                payload = _admin_payload(cursor, company, state=state)
                conn.commit()
            except VersionConflict as exc:
                conn.rollback()
                return _error("version_conflict", "Configuration changed. Reload before saving.", 409, version=exc.version)
            except InvalidConfig as exc:
                conn.rollback()
                return _error("invalid_config", str(exc), 400)
            except ProgrammingError as exc:
                conn.rollback()
                if exc.errno == _MISSING_TABLE:
                    return _error("config_unavailable", "External Partner Access storage is unavailable.", 503)
                raise
            except IntegrityError as exc:
                conn.rollback()
                if exc.errno == errorcode.ER_DUP_ENTRY:
                    return _error("version_conflict", "Configuration changed. Reload before saving.", 409)
                raise
            except Exception:
                conn.rollback()
                raise
            return _response(payload)

    @app.get(ME_PATH)
    def external_partner_access_me():
        with _connection() as (_conn, cursor):
            me, error, status = require_user(cursor)
            if error is not None:
                return error, status
            if not _supported_identity(me) or not _integer(me.get("user_id")):
                return _error("partner_unavailable", "No external partner configuration for this account.", 404)
            if EQUIPMENT_ROLE in _roles(me) and not _pure_partner(me):
                return _response({"modules": dict.fromkeys(MODULE_ENTITLEMENTS, False)})
            return _response({"modules": _my_modules(cursor, me)})
