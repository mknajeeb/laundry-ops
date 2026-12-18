"""
Employee phone PIN hub: one PIN → assignable feature menu buttons.

Org assigns which buttons exist (pin_menu in clock_payroll_ui_json).
Stage A AND-gates Switch Role and End-of-Day Checklist with employee Mobile
PIN Access. Permissions still gate who can open checklist / inventory.
Add new features to PIN_HUB_FEATURE_DEFS later.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from backend.attendance_pin_punch import (
    ADMIN_ROLE_CODES,
    INVALID_PIN_MESSAGE,
    KIOSK_DISABLED_MESSAGE,
    PIN_LEN_KIOSK,
    _active_shift,
    fetch_organization_by_slug,
    is_rate_limited,
    record_pin_attempt,
    resolve_user_by_attendance_pin,
    shared_device_attendance_enabled,
)
from backend.category_role_tracking_settings import is_category_role_tracking_enabled
from backend.maintenance_task_list_pin import issue_pin_session_token
from backend.payroll_identity import payroll_profiles_active
from backend import recording_equipment
from backend.tenant_entitlements import resolve_tenant_modules

HUB_SESSION_SALT = "employee-pin-hub-v1"
HUB_SESSION_MAX_AGE_SECONDS = 8 * 60 * 60

INVENTORY_PERM_KEYS = (
    "inventory.view",
    "inventory.dashboard.view",
    "inventory.check.view",
    "inventory.orders.view",
    "inventory.reports.view",
    "inventory.settings.view",
    "inventory.settings.manage",
)
CHECKLIST_PERM_KEYS = (
    "maintenance.tasks.view",
    "maintenance.tasks.update",
    "maintenance.tasks.submit",
    "maintenance.tasks.manage",
)

PIN_HUB_FEATURE_DEFS = (
    {
        "id": "switch_role",
        "label": "Role",
        "path": "/attendance/role",
    },
    {
        "id": "cleaning_tasks",
        "label": "Tasks",
        "path": "/attendance/cleaning-tasks",
    },
    {
        "id": "cleaning_task_review",
        "label": "Task Review",
        "path": "/attendance/cleaning-tasks/review",
    },
    {
        "id": "revenue_cost",
        "label": "Revenue / Cash",
        "path": "/revenue-cash",
    },
    {
        "id": "checklist",
        "label": "End-of-Day Checklist",
        "path": "/attendance/maintenance",
    },
    {
        "id": "inventory",
        "label": "Inventory",
        "path": "/inventory",
    },
    {
        "id": "checkout",
        "label": "Checkout",
        "path": "/checkout?lane=NON-RUSH",
    },
    {
        "id": "rush_checkout",
        "label": "Rush Checkout",
        "path": "/checkout?lane=RUSH",
    },
    {
        "id": "team_status",
        "label": "Team Status",
        "path": "/team-status",
    },
    {
        "id": recording_equipment.MODULE,
        "label": "Recording Equipment",
        "path": "/attendance/recording-equipment",
    },
    {
        "id": "issues",
        "label": "Issues",
        "path": "/pin-issues",
    },
    {
        "id": "ops_dashboard",
        "label": "Dashboard",
        "path": "/pin-dashboard",
    },
    {
        "id": "scan_chronology",
        "label": "Scan Chronology",
        "path": "/pin-scan",
    },
    {
        "id": "payroll",
        "label": "Payroll",
        "path": "/pin-payroll",
    },
    {
        "id": "machines",
        "label": "Machines",
        "path": "/pin-machines",
    },
    {
        "id": "my_schedule",
        "label": "My Schedule",
        "path": "/pin/me/schedule",
    },
    {
        "id": "my_hours",
        "label": "My Worked Hours",
        "path": "/pin/me/hours",
    },
    {
        "id": "my_paystubs",
        "label": "My Paystubs",
        "path": "/pin/me/paystubs",
    },
)


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"],
        salt=HUB_SESSION_SALT,
    )


def _hub_user_is_system(conn, employee_id: int) -> bool:
    try:
        from backend.portal_system_users import user_is_reporting_service_account

        return bool(user_is_reporting_service_account(conn, int(employee_id)))
    except Exception:
        return False


def issue_hub_session_token(*, organization_id: int, employee_id: int) -> str:
    return _serializer().dumps(
        {
            "purpose": "employee_pin_hub",
            "organization_id": int(organization_id),
            "employee_id": int(employee_id),
        }
    )


def verify_hub_session_token(token: str) -> dict:
    try:
        data = _serializer().loads(token, max_age=HUB_SESSION_MAX_AGE_SECONDS)
    except SignatureExpired as exc:
        raise ValueError("Session expired. Enter your PIN again.") from exc
    except BadSignature as exc:
        raise ValueError("Invalid session. Enter your PIN again.") from exc
    if not isinstance(data, dict) or data.get("purpose") != "employee_pin_hub":
        raise ValueError("Invalid session. Enter your PIN again.")
    try:
        org_id = int(data["organization_id"])
        emp_id = int(data["employee_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid session. Enter your PIN again.") from exc
    return {"organization_id": org_id, "employee_id": emp_id}


def _employee_first_name(matched: dict) -> str:
    for key in ("first_name", "preferred_name", "display_name"):
        val = (matched.get(key) or "").strip()
        if val:
            return val.split()[0] if key == "display_name" else val
    return "there"


def _role_set(matched: dict) -> set[str]:
    roles = matched.get("_roles") or []
    return {str(r).upper() for r in roles}


def _tenant_modules_enabled(conn, org_id: int, module_keys: tuple[str, ...]) -> dict[str, bool]:
    """Resolve several tenant entitlements in one short path (cached schema checks)."""
    from backend.ta_helpers import table_exists

    out = resolve_tenant_modules([], module_keys)
    c = conn.cursor(dictionary=True)
    try:
        if not table_exists(c, "tenant_entitlements"):
            return out
        c.execute(
            "SELECT 1 FROM tenant_entitlements WHERE organization_id = %s LIMIT 1",
            (int(org_id),),
        )
        exists = c.fetchone()
        if not isinstance(exists, dict):
            return out
        out = {str(k): False for k in module_keys}
        placeholders = ", ".join(["%s"] * len(module_keys))
        c.execute(
            f"""
            SELECT module_key, enabled
            FROM tenant_entitlements
            WHERE organization_id = %s AND module_key IN ({placeholders})
            """,
            (int(org_id), *[str(k) for k in module_keys]),
        )
        fetched = c.fetchall()
        for row in fetched if isinstance(fetched, (list, tuple)) else []:
            key = str(row.get("module_key") or "")
            if key in out:
                out[key] = bool(row.get("enabled"))
        return out
    finally:
        c.close()


def _tenant_module_enabled(conn, org_id: int, module_key: str) -> bool:
    return bool(_tenant_modules_enabled(conn, org_id, (str(module_key),)).get(str(module_key), True))


def _planner_module_flags(conn, org_id: int) -> dict[str, bool]:
    """Resolve the separate company entitlements used by the Planner and task tiles."""
    from backend.ta_helpers import table_exists
    from backend.tenant_entitlements import effective_company_module

    cursor = conn.cursor(dictionary=True)
    try:
        rows = []
        if table_exists(cursor, "tenant_entitlements"):
            cursor.execute(
                "SELECT module_key, enabled FROM tenant_entitlements WHERE organization_id = %s",
                (int(org_id),),
            )
            rows = cursor.fetchall() or []
        return {
            key: bool(effective_company_module(rows, key))
            for key in ("operations_planner", "tasks", "task_review")
        }
    finally:
        cursor.close()


def _planner_module_on(tenant_modules, module_key: str) -> bool:
    if not isinstance(tenant_modules, dict) or module_key not in tenant_modules:
        return True
    return bool(tenant_modules.get(module_key))


def _permission_keys(conn, user_id: int, effective_keys_fn: Optional[Callable]) -> set[str]:
    # Kept for tests/callers; PIN Hub feature tiles no longer depend on Washpro
    # role permission keys (Mobile PIN Access is the employee source).
    if effective_keys_fn is None:
        return set()
    try:
        return set(effective_keys_fn(conn, int(user_id)) or set())
    except Exception:
        return set()


def _has_any_perm(keys: set[str], wanted: tuple[str, ...]) -> bool:
    return any(k in keys for k in wanted)


def _has_prefix(keys: set[str], prefix: str) -> bool:
    return any(str(k).startswith(prefix) for k in keys)


def attendance_snapshot_for_hub(
    conn,
    org_id: int,
    user_id: int,
    *,
    employee_module_access: Optional[dict] = None,
    pin_menu: Optional[dict] = None,
    organization_slug: str = "",
) -> dict[str, Any]:
    """
    Read-only punch state for PIN Menu tile labels/visibility.
    Does not change clock/break rules — presentation metadata only.
    """
    pm = pin_menu if isinstance(pin_menu, dict) else load_pin_menu_settings(conn, int(org_id))
    if "shared_device_attendance" in pm:
        shared = bool(pm.get("shared_device_attendance"))
    else:
        shared = bool(shared_device_attendance_enabled(conn, int(org_id)))
    allow_clock = bool(pm.get("allow_clock_from_hub", True))
    # Clock In/Out is org hub policy only — not employee Mobile PIN Access.
    del employee_module_access
    employee_allow_clock = True
    active = _active_shift(conn, int(user_id))
    on_break = False
    break_started_at = None
    current_display_label = None
    open_seg: dict = {}
    customer = {}
    if active:
        from backend.ta_routes import get_open_break
        from backend.shift_job_tracking import get_open_job_segment
        from backend.ta_helpers import json_safe

        open_br = get_open_break(conn, active["id"])
        on_break = bool(open_br)
        if open_br:
            # Authoritative break start for Mobile Ops Break Mode timer.
            break_started_at = json_safe(open_br.get("break_start_at"))
        open_seg = get_open_job_segment(conn, int(active["id"])) or {}
        from backend.attendance_role_customers import segment_customer
        from backend.mobile_ops_labels import employee_assignment_label_from_segment

        customer = segment_customer(conn, org_id, open_seg.get("id"))
        label = employee_assignment_label_from_segment(open_seg, organization_slug=organization_slug)
        current_display_label = " · ".join(filter(None, (
            label or (open_seg.get("display_label") or "").strip(), customer.get("customer_name"),
        ))) or None
    cleaning = {
        "on_cleaning_task": False,
        "cleaning_task_started_at": None,
        "cleaning_task_label": None,
        "cleaning_activity_id": None,
    }
    try:
        from backend.cleaning_task_activity import attendance_cleaning_snapshot

        c = conn.cursor(dictionary=True)
        try:
            cleaning = attendance_cleaning_snapshot(c, int(org_id), int(user_id))
        finally:
            try:
                c.close()
            except Exception:
                pass
    except Exception:
        pass
    return {
        "shared_device_enabled": shared,
        "allow_clock_from_hub": allow_clock,
        "employee_allow_clock": employee_allow_clock,
        "clocked_in": bool(active),
        "on_break": on_break,
        "break_started_at": break_started_at,
        "current_display_label": current_display_label,
        "current_category_id": open_seg.get("category_id"),
        "current_role_id": open_seg.get("role_id"),
        "current_customer_id": customer.get("customer_id"),
        "current_customer_name": customer.get("customer_name"),
        **cleaning,
    }


def apply_attendance_gates_to_features(
    features: dict[str, Any],
    attendance: dict[str, Any],
    *,
    allow_take_break: bool = True,
) -> dict[str, Any]:
    """
    Keep Role allowed when clocked out so the tile stays visible; mark requires_clock_in
    for the client to show the shared-tablet clock-in message on tap.
    On break: hide Change Role and other working tiles; expose Resume Work only.
    When clocked in and not on break: expose Take a Break if employee Mobile PIN Access
    grants take_break (independent of Clock / Role). Resume is never gated by take_break.
    """
    out = {k: dict(v) if isinstance(v, dict) else v for k, v in (features or {}).items()}
    role = out.get("switch_role")
    clocked_in = bool(attendance.get("clocked_in"))
    on_break = bool(attendance.get("on_break"))

    if isinstance(role, dict) and role.get("allowed"):
        role_needs_clock = role.get("clock_in_required")
        if role_needs_clock is None:
            role_needs_clock = True
        if role_needs_clock and not clocked_in:
            role = dict(role)
            role["requires_clock_in"] = True
            role["disabled"] = True
            role["hidden"] = False
            role["blocked_reason"] = "not_clocked_in"
            role["disabled_helper"] = "Clock in at the attendance kiosk first."
            out["switch_role"] = role
        elif on_break:
            # Change Role is not available on break — Resume Work handles role selection.
            role = dict(role)
            role["allowed"] = False
            role["hidden"] = True
            role["blocked_reason"] = "on_break"
            out["switch_role"] = role

    if on_break or not allow_take_break:
        out.pop("take_break", None)
    elif clocked_in:
        out["take_break"] = {
            "allowed": True,
            "label": "Take a Break",
            "path": None,
        }
    else:
        # The grant stays visible. A break cannot start until the kiosk clock-in.
        out["take_break"] = {
            "allowed": True,
            "disabled": True,
            "hidden": False,
            "label": "Take a Break",
            "path": None,
            "blocked_reason": "not_clocked_in",
            "disabled_helper": "Clock in at the attendance kiosk first.",
        }

    for fid, feat in list(out.items()):
        if fid in ("switch_role", "take_break", "resume_work", "clock"):
            continue
        if not isinstance(feat, dict) or not feat.get("allowed"):
            continue
        if fid == recording_equipment.MODULE and feat.get("has_active_assignment"):
            continue
        if not feat.get("clock_in_required"):
            continue
        if clocked_in:
            continue
        blocked = dict(feat)
        blocked["allowed"] = True
        blocked["disabled"] = True
        blocked["hidden"] = False
        blocked["blocked_reason"] = "not_clocked_in"
        blocked["disabled_helper"] = "Clock in at the attendance kiosk first."
        out[fid] = blocked

    if on_break:
        out["resume_work"] = {
            "allowed": True,
            "label": "Resume Work",
            "path": "/attendance/role",
            "resume_from_break": True,
        }
        # Persistent Break Mode: hide ordinary Mobile Ops working actions.
        for fid in (
            "revenue_cost",
            "checklist",
            "inventory",
            "team_status",
            "cleaning_tasks",
            "cleaning_task_review",
            "clock",
        ):
            feat = out.get(fid)
            if isinstance(feat, dict) and feat.get("allowed"):
                blocked = dict(feat)
                blocked["allowed"] = False
                blocked["hidden"] = True
                blocked["blocked_reason"] = "on_break"
                out[fid] = blocked
    else:
        out.pop("resume_work", None)

    on_cleaning = bool(attendance.get("on_cleaning_task"))
    if on_cleaning:
        # Active task timer: only Tasks (active screen) + Lock remain useful.
        for fid in (
            "switch_role",
            "take_break",
            "resume_work",
            "revenue_cost",
            "checklist",
            "inventory",
            "team_status",
            "cleaning_task_review",
            "clock",
        ):
            feat = out.get(fid)
            if isinstance(feat, dict) and feat.get("allowed"):
                blocked = dict(feat)
                blocked["allowed"] = False
                blocked["hidden"] = True
                blocked["blocked_reason"] = "on_cleaning_task"
                out[fid] = blocked
        cleaning = out.get("cleaning_tasks")
        if isinstance(cleaning, dict) and cleaning.get("allowed"):
            cleaning = dict(cleaning)
            cleaning["hidden"] = False
            cleaning["active_task"] = True
            out["cleaning_tasks"] = cleaning

    return out


# Missing settings must not turn these on. Washpro has no stored menu, and its
# authorized checkout and rush PIN grants stay explicit for organization 1.
SENSITIVE_PIN_FEATURES = frozenset(
    {
        "issues",
        "payroll",
        "ops_dashboard",
        "scan_chronology",
        "revenue_cost",
        "checkout",
        "rush_checkout",
    }
)
WASHPRO_PRESERVED_PIN_FEATURES = frozenset({"checkout", "rush_checkout"})


def default_pin_feature_map(org_id: int | None = None) -> dict[str, bool]:
    """A company with no saved PIN menu starts from on.

    Employee grants and company entitlements still decide who can open a module.
    A saved menu can turn a feature off. ``org_id`` is accepted for callers.
    """
    del org_id
    return {d["id"]: True for d in PIN_HUB_FEATURE_DEFS if d["id"] != recording_equipment.MODULE}


def pin_feature_map(org_id: int | None, stored_pin_menu: dict | None) -> dict[str, bool]:
    """A company with no PIN menu fails closed on sensitive tiles.

    A stored menu was saved when an omitted key meant on. Explicit false stays off.
    Company entitlements still close Issues, Finance, and Rinse after this map.
    """
    if not isinstance(stored_pin_menu, dict):
        return default_pin_feature_map(org_id)
    feats = default_pin_feature_map(org_id)
    raw_feats = stored_pin_menu.get("features") if isinstance(stored_pin_menu.get("features"), dict) else {}
    for key, value in raw_feats.items():
        if key != recording_equipment.MODULE:
            feats[str(key)] = bool(value)
    return feats


def load_pin_menu_settings(conn, org_id: int) -> dict:
    import json

    from backend.ta_helpers import as_bool
    from backend.ta_routes import _CLOCK_PAYROLL_UI_KEY, get_setting, load_clock_payroll_ui

    ui = load_clock_payroll_ui(conn, int(org_id))
    clock = ui.get("clock") if isinstance(ui, dict) else None
    shared = as_bool((clock or {}).get("shared_device_attendance"), False)
    stored_menu = None
    raw = get_setting(conn, int(org_id), _CLOCK_PAYROLL_UI_KEY, None)
    if raw:
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("pin_menu"), dict):
            stored_menu = parsed["pin_menu"]
    if isinstance(stored_menu, dict):
        enabled = bool(stored_menu.get("enabled", True))
        allow_clock = bool(stored_menu.get("allow_clock_from_hub", True))
    else:
        enabled = True
        allow_clock = True
    return {
        "enabled": enabled,
        "allow_clock_from_hub": allow_clock,
        "features": pin_feature_map(org_id, stored_menu),
        "shared_device_attendance": shared,
    }


def _org_feature_enabled(pin_menu: dict, feature_id: str) -> bool:
    if not pin_menu.get("enabled", True):
        return False
    feats = pin_menu.get("features") or {}
    if feature_id not in feats:
        return feature_id not in SENSITIVE_PIN_FEATURES
    return bool(feats.get(feature_id))


def _user_may_use_feature(
    conn,
    *,
    org_id: int,
    matched: dict,
    feature_id: str,
    keys: set[str],
    roles: set[str],
    tenant_modules: Optional[dict[str, bool]] = None,
) -> bool:
    """
    Org/module gates beyond pin_menu + employee Mobile PIN Access.

    Employee-facing Washpro role permission keys are intentionally NOT required
    here — Mobile PIN Access is the employee permission source for PIN modules.
    Manager/admin app permissions remain separate on manager routes.
    """
    held_roles = set(roles)
    employee_id = 0
    if isinstance(matched, dict):
        try:
            employee_id = int(matched.get("id") or 0)
        except (TypeError, ValueError):
            employee_id = 0
    del keys, roles, matched
    if feature_id == "issues":
        from backend.management_pin_access import holds_pin_management_role

        if isinstance(tenant_modules, dict) and tenant_modules.get("issues") is False:
            return False
        return holds_pin_management_role(held_roles)
    if feature_id in ("ops_dashboard", "scan_chronology", "payroll"):
        from backend.management_pin_access import holds_pin_management_role

        if not holds_pin_management_role(held_roles):
            return False
        if isinstance(tenant_modules, dict):
            module_key = "payroll" if feature_id == "payroll" else "scoreboard"
            if tenant_modules.get(module_key) is False:
                return False
        return True
    if feature_id == "switch_role":
        return bool(is_category_role_tracking_enabled(conn, org_id))

    if feature_id == "checklist":
        if isinstance(tenant_modules, dict):
            return bool(tenant_modules.get("maintenance"))
        return bool(_tenant_module_enabled(conn, org_id, "maintenance"))

    mods = tenant_modules if isinstance(tenant_modules, dict) else None
    if feature_id == "inventory":
        if mods is not None:
            return bool(mods.get("inventory", True))
        return bool(_tenant_module_enabled(conn, org_id, "inventory"))

    if feature_id == "revenue_cost":
        if mods is not None:
            return bool(mods.get("finance", True))
        return bool(_tenant_module_enabled(conn, org_id, "finance"))

    if feature_id in ("checkout", "rush_checkout"):
        if mods is not None:
            return bool(mods.get("checkout", True))
        return bool(_tenant_module_enabled(conn, org_id, "checkout"))

    if feature_id == "team_status":
        # Manager/supervisor roster — gated only by Mobile PIN Access grant.
        return True

    if feature_id == recording_equipment.MODULE:
        return bool((tenant_modules or {}).get(recording_equipment.MODULE))

    if feature_id == "machines":
        if isinstance(tenant_modules, dict) and tenant_modules.get("maintenance") is False:
            return False
        return False

    if feature_id == "cleaning_tasks":
        return _planner_module_on(tenant_modules, "tasks")

    if feature_id == "cleaning_task_review":
        return _planner_module_on(tenant_modules, "task_review")

    if feature_id in ("my_schedule", "my_hours", "my_paystubs"):
        from backend.operations_planner_v2_store import employee_pin_feature_allowed

        if not _planner_module_on(tenant_modules, "operations_planner"):
            return False
        if employee_id <= 0:
            return False
        try:
            return employee_pin_feature_allowed(conn, org_id, employee_id, feature_id)
        except Exception:
            return False

    return False


def resolve_hub_features(
    conn,
    *,
    org_id: int,
    matched: dict,
    effective_keys_fn: Optional[Callable] = None,
    employee_module_access: Optional[dict] = None,
    pin_menu: Optional[dict] = None,
) -> dict[str, Any]:
    """
    Return feature tiles for the mobile PIN menu.
    Org pin_menu ∧ employee Mobile PIN Access (ENFORCED modules) ∧ feature gates.
    """
    from backend.employee_mobile_pin_access import (
        ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES,
        resolve_employee_mobile_pin_access,
    )

    del effective_keys_fn  # unused: do not load Washpro role perms on hub open
    roles = _role_set(matched)
    keys: set[str] = set()
    pin_menu_settings = pin_menu if isinstance(pin_menu, dict) else load_pin_menu_settings(conn, org_id)
    emp_access = employee_module_access if isinstance(employee_module_access, dict) else None
    needs_emp = any(d["id"] in ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES for d in PIN_HUB_FEATURE_DEFS)
    if emp_access is None and needs_emp:
        cursor = conn.cursor(dictionary=True)
        try:
            emp_access = resolve_employee_mobile_pin_access(
                cursor, int(org_id), int(matched["id"])
            )
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    tenant_modules = _tenant_modules_enabled(
        conn, org_id,
        ("inventory", "finance", "checkout", "issues", "scoreboard", "payroll", "maintenance",
         recording_equipment.MODULE),
    )
    tenant_modules.update(_planner_module_flags(conn, org_id))
    # Task Review is its own grant. It does not open Dashboard, Scan Chronology,
    # Payroll, or Issues. Those stay on the management role or an explicit grant.

    out: dict[str, Any] = {}
    for defn in PIN_HUB_FEATURE_DEFS:
        fid = defn["id"]
        org_on = _org_feature_enabled(pin_menu_settings, fid)
        if fid == recording_equipment.MODULE:
            # There is no separate per-tile organization setting.
            org_on = bool(pin_menu_settings.get("enabled", True) and tenant_modules.get(fid))
        emp_on = (
            bool(emp_access.get(fid))
            if fid in ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES and emp_access is not None
            else True
        )
        explicit_issues = (
            fid == "issues"
            and isinstance(emp_access, dict)
            and "issues" in emp_access
        )
        user_ok = (
            bool(emp_access.get("issues"))
            if explicit_issues and org_on
            else (
                _user_may_use_feature(
                    conn,
                    org_id=org_id,
                    matched=matched,
                    feature_id=fid,
                    keys=keys,
                    roles=roles,
                    tenant_modules=tenant_modules,
                )
                if org_on and emp_on
                else False
            )
        )
        if fid == "scan_chronology":
            grant = bool(emp_access.get("scan_chronology")) if isinstance(emp_access, dict) else False
            from backend.management_pin_access import holds_pin_management_role

            user_ok = bool(
                org_on
                and tenant_modules.get("scoreboard") is True
                and (grant or holds_pin_management_role(roles))
            )
        if fid == "ops_dashboard":
            grant = bool(emp_access.get(fid)) if isinstance(emp_access, dict) else False
            from backend.management_pin_access import holds_pin_management_role

            user_ok = bool(
                org_on and tenant_modules.get("scoreboard") is True
                and (grant or holds_pin_management_role(roles))
            )
        if fid == "payroll":
            grant = bool(emp_access and emp_access.get(fid))
            from backend.management_pin_access import holds_pin_management_role

            user_ok = bool(
                org_on and tenant_modules.get("payroll") is True
                and (grant or holds_pin_management_role(roles))
            )
        if fid == "machines":
            grant = bool(emp_access.get("machines")) if isinstance(emp_access, dict) else False
            user_ok = bool(org_on and tenant_modules.get("maintenance") is not False and grant)
            emp_on = grant
        issues_closed = fid == "issues" and tenant_modules.get("issues") is False
        if issues_closed:
            user_ok = False
        out[fid] = {
            "id": fid,
            "label": defn["label"],
            "path": defn["path"],
            "org_enabled": org_on,
            "employee_allowed": emp_on,
            "allowed": bool(org_on and emp_on and user_ok),
        }
    return out


def perform_pin_hub_open(
    conn,
    organization_slug: str,
    pin: str,
    fetch_roles_fn,
    ip_address: str,
    *,
    effective_keys_fn: Optional[Callable] = None,
    requested_organization_id=None,
) -> tuple[dict, int]:
    """
    Validate org slug + attendance PIN and return hub session + allowed features.
    Does not create a full Washpro auth_sessions row (inventory mints that on demand).
    """
    del effective_keys_fn  # hub tiles use Mobile PIN Access, not Washpro role keys
    org_slug = (organization_slug or "").strip().lower()
    pin_clean = str(pin or "").strip()

    if not org_slug or not pin_clean:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 400
    if not pin_clean.isdigit() or len(pin_clean) != PIN_LEN_KIOSK:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 400

    if not payroll_profiles_active(conn):
        return {"ok": False, "error": KIOSK_DISABLED_MESSAGE}, 503

    org = fetch_organization_by_slug(conn, org_slug)
    if not org:
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 401

    org_id = int(org["id"])
    from backend.company_origins import cross_organization_request

    if cross_organization_request(org_id, requested_organization_id):
        return {"ok": False, "error": "This account is not authorized for this company."}, 403
    if is_rate_limited(conn, org_id, ip_address):
        return {"ok": False, "error": "Too many attempts. Please try again later."}, 429

    pin_menu = load_pin_menu_settings(conn, org_id)
    if not pin_menu.get("enabled", True):
        record_pin_attempt(conn, org_id, ip_address, False)
        return {"ok": False, "error": "Mobile PIN menu is disabled for this organization."}, 403

    matched = resolve_user_by_attendance_pin(
        conn, org_id, pin_clean, fetch_roles_fn, allow_admin=True
    )
    if not matched:
        record_pin_attempt(conn, org_id, ip_address, False)
        return {"ok": False, "error": INVALID_PIN_MESSAGE}, 401

    employee_id = int(matched["id"])
    if matched.get("organization_id") not in (None, "") and cross_organization_request(
        matched.get("organization_id"), org_id
    ):
        return {"ok": False, "error": "This account is not authorized for this company."}, 403
    from backend.employee_mobile_pin_access import resolve_employee_mobile_pin_access

    access_cursor = conn.cursor(dictionary=True)
    try:
        emp_access = resolve_employee_mobile_pin_access(access_cursor, org_id, employee_id)
    finally:
        try:
            access_cursor.close()
        except Exception:
            pass

    features = resolve_hub_features(
        conn,
        org_id=org_id,
        matched=matched,
        employee_module_access=emp_access,
        pin_menu=pin_menu,
    )
    attendance = attendance_snapshot_for_hub(
        conn,
        org_id,
        employee_id,
        employee_module_access=emp_access,
        pin_menu=pin_menu,
        organization_slug=org_slug,
    )
    from backend.mobile_pin_clock import load_clock_requirements

    clock_cursor = conn.cursor(dictionary=True)
    try:
        clock_required = load_clock_requirements(clock_cursor, org_id, employee_id)
    finally:
        try:
            clock_cursor.close()
        except Exception:
            pass
    for fid, feat in list(features.items()):
        if isinstance(feat, dict):
            feat["clock_in_required"] = bool(clock_required.get(fid, False))
    equipment_feature = features.get(recording_equipment.MODULE, {})
    if equipment_feature.get("allowed") and (
        attendance.get("on_break")
        or (equipment_feature.get("clock_in_required") and not attendance.get("clocked_in"))
    ):
        from backend.ta_helpers import table_exists

        cursor = conn.cursor(dictionary=True)
        try:
            equipment_feature["has_active_assignment"] = bool(
                table_exists(cursor, recording_equipment.TABLE)
                and recording_equipment.has_active_assignment(cursor, org_id, employee_id)
            )
        finally:
            cursor.close()
    features = apply_attendance_gates_to_features(
        features,
        attendance,
        allow_take_break=bool(emp_access.get("take_break")),
    )
    # Administrators keep the modules they were granted. Clock punch stays on the kiosk.
    if _role_set(matched) & ADMIN_ROLE_CODES:
        attendance = dict(attendance or {})
        attendance["allow_clock_from_hub"] = False
        clock = features.get("clock")
        if isinstance(clock, dict):
            clock = dict(clock)
            clock["allowed"] = False
            clock["hidden"] = True
            clock["blocked_reason"] = "admin_pin_issues"
            features["clock"] = clock

    # Weekday checklist assignment: tile stays visible when org-enabled; disable if not assigned.
    checklist = features.get("checklist")
    if isinstance(checklist, dict) and checklist.get("allowed"):
        from backend.maintenance_task_list_module import (
            employee_assigned_for_date,
            ensure_maintenance_task_list_tables,
        )

        cursor = conn.cursor(dictionary=True)
        try:
            ensure_maintenance_task_list_tables(cursor)
            assigned = employee_assigned_for_date(cursor, org_id, employee_id)
        finally:
            try:
                cursor.close()
            except Exception:
                pass
        checklist = dict(checklist)
        checklist["assigned_today"] = bool(assigned)
        if not assigned and not checklist.get("disabled"):
            checklist["disabled"] = True
            checklist["disabled_helper"] = "No maintenance checklist assigned today."
        features["checklist"] = checklist

    issues = features.get("issues")
    if isinstance(issues, dict) and issues.get("allowed"):
        try:
            from backend.issues_register import outstanding_issue_count

            count_cursor = conn.cursor(dictionary=True)
            try:
                outstanding = outstanding_issue_count(count_cursor, org_id)
            finally:
                try:
                    count_cursor.close()
                except Exception:
                    pass
            issues = dict(issues)
            issues["outstanding"] = int(outstanding)
            features["issues"] = issues
        except Exception:
            pass

    cleaning = features.get("cleaning_tasks")
    if isinstance(cleaning, dict) and cleaning.get("allowed") and not cleaning.get("disabled"):
        try:
            from backend.cleaning_task_activity import list_employee_day_tasks

            count_cursor = conn.cursor(dictionary=True)
            try:
                listed = list_employee_day_tasks(count_cursor, org_id, employee_id)
                cleaning = dict(cleaning)
                cleaning["outstanding"] = len(listed.get("actionable") or [])
                features["cleaning_tasks"] = cleaning
            finally:
                try:
                    count_cursor.close()
                except Exception:
                    pass
        except Exception:
            pass

    # Prefetch org selection tree when Role or Resume Work is usable from hub.
    selection_tree = None
    switch = features.get("switch_role") if isinstance(features.get("switch_role"), dict) else {}
    resume = features.get("resume_work") if isinstance(features.get("resume_work"), dict) else {}
    need_tree = (
        (
            switch.get("allowed")
            and attendance.get("clocked_in")
            and not attendance.get("on_break")
            and not switch.get("requires_clock_in")
            and not switch.get("disabled")
        )
        or (resume.get("allowed") and attendance.get("on_break"))
    )
    if need_tree:
        from backend.shift_job_tracking import list_active_selection_tree

        tree_c = conn.cursor(dictionary=True)
        try:
            selection_tree = list_active_selection_tree(tree_c, org_id)
            from backend.attendance_role_customers import attach_customers_to_tree

            selection_tree = attach_customers_to_tree(tree_c, org_id, selection_tree)
        finally:
            try:
                tree_c.close()
            except Exception:
                pass

    # Stable button order for the client (dynamic attendance tiles injected after Role).
    feature_order = [d["id"] for d in PIN_HUB_FEATURE_DEFS]
    if features.get("resume_work", {}).get("allowed"):
        feature_order = ["resume_work"]
        if equipment_feature.get("has_active_assignment"):
            feature_order.append(recording_equipment.MODULE)
    elif features.get("take_break", {}).get("allowed"):
        feature_order = ["switch_role", "take_break"] + [
            x for x in feature_order if x not in ("switch_role", "take_break")
        ]

    record_pin_attempt(conn, org_id, ip_address, True)
    hub_token = issue_hub_session_token(organization_id=org_id, employee_id=employee_id)

    maintenance_token = None
    if features.get("checklist", {}).get("allowed") and not features.get("checklist", {}).get(
        "disabled"
    ):
        maintenance_token = issue_pin_session_token(
            organization_id=org_id, employee_id=employee_id
        )

    issue_mods = _tenant_modules_enabled(conn, org_id, ("issues",))
    issue_reports_enabled = bool(issue_mods.get("issues", True))
    is_system = _hub_user_is_system(conn, employee_id)
    report_issue_grant = bool(emp_access.get("report_issue")) if isinstance(emp_access, dict) else False
    if isinstance(emp_access, dict) and "issues" in emp_access:
        issues_access = "allow" if emp_access.get("issues") else "deny"
    else:
        issues_access = "inherited"

    from backend.management_pin_access import holds_pin_management_role
    from backend.tenant_entitlements import organization_module_enabled

    notification_cursor = conn.cursor(dictionary=True)
    try:
        notifications_enabled = organization_module_enabled(notification_cursor, org_id, "notifications", explicit_only=True)
    finally:
        notification_cursor.close()

    first = _employee_first_name(matched)
    display = (
        (matched.get("display_name") or "").strip()
        or f"{(matched.get('first_name') or '').strip()} {(matched.get('last_name') or '').strip()}".strip()
        or first
    )

    return {
        "ok": True,
        "token": hub_token,
        "organization_id": org_id,
        "organization_slug": org_slug,
        "employee_id": employee_id,
        "employee_name": display,
        "employee_first_name": first,
        "expires_in_seconds": HUB_SESSION_MAX_AGE_SECONDS,
        "features": features,
        "feature_order": feature_order,
        "maintenance_token": maintenance_token,
        "attendance": attendance,
        "selection_tree": selection_tree,
        "is_system": is_system,
        "management_access": holds_pin_management_role(_role_set(matched)),
        "notifications_enabled": notifications_enabled,
        "issue_reports_enabled": issue_reports_enabled,
        "report_issue_grant": report_issue_grant,
        "report_issue_needs_clock": bool(
            report_issue_grant
            and issue_reports_enabled
            and clock_required.get("report_issue")
            and not attendance.get("clocked_in")
        ),
        "report_issue_allowed": bool(
            issue_reports_enabled
            and report_issue_grant
            and not (
                clock_required.get("report_issue") and not attendance.get("clocked_in")
            )
        ),
        "issues_access": issues_access,
    }, 200
