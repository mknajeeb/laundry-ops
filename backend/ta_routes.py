import base64
import json
import math
import os
import re
import threading
from io import BytesIO
from pathlib import Path
from datetime import date, datetime, timedelta
from functools import wraps
from typing import Optional

import mysql.connector
from flask import Blueprint, Response, current_app, g, jsonify, request, send_file
from werkzeug.exceptions import HTTPException
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from backend.db import get_db
from backend.payroll_identity import (
    eastern_now_naive,
    ensure_payroll_profile_for_user_id,
    ensure_payroll_profile_for_washpro,
    extend_permissions_for_platform_operator,
    extend_permissions_for_tenant_admin,
    fetch_payroll_profile_row,
    get_or_create_payroll_cycle_unified,
    get_payroll_period_settings,
    payroll_profiles_active,
    set_payroll_period_settings,
    user_has_perm_washpro,
    washpro_bearer_is_platform_operator,
)
from backend.recording_equipment_permissions import (
    PERMISSION_KEYS as RECORDING_EQUIPMENT_PERMISSION_KEYS,
    explicit_permission_keys,
    explicit_permission_keys_for_app_user,
)
from backend.onesignal_client import notify_geofence_outside_cooldown
from backend.hr_forms.delivery import build_hr_forms_inventory, infer_user_form_lanes
from backend.hr_forms.registry import get_form_def, resolve_form_asset_path
from backend.hr_pdf_acroform import (
    build_ny_it2104_field_values,
    build_irs_w4_field_values,
    build_irs_w9_field_values,
    fill_acroform_pdf_bytes,
    work_json_from_hr_row,
)
from backend.hr_compliance import (
    build_document_records_export_zip,
    build_i9_field_values,
    build_i9_field_values_es,
    clock_in_blocked_by_expired_documents,
    create_employee_document_record,
    delete_employee_document_record,
    ensure_document_compliance_tables,
    ensure_hr_extended_profiles_table,
    fetch_hr_org_settings,
    fetch_organization_document_records_by_ids,
    fill_i9_pdf_bytes,
    get_document_compliance_policy,
    get_merged_hr_profile,
    list_employee_document_records,
    list_expiring_document_records,
    list_organization_document_records,
    resolve_i9_template_path,
    update_employee_document_record,
    upsert_document_compliance_policy,
    upsert_generated_hr_form_record,
    upsert_hr_extended_profile,
)
from backend.hr_timeline import (
    create_discipline_email_timeline_entry,
    create_employment_reference_timeline_entry,
    create_hr_timeline_entry,
    create_offer_letter_timeline_entry,
    create_position_confirmation_timeline_entry,
    delete_hr_timeline_entry,
    get_hr_timeline_entry,
    hr_timeline_meta,
    list_hr_timeline_entries,
    render_discipline_email_template,
    update_hr_timeline_entry,
)
from backend.ta_helpers import (
    as_bool,
    haversine_meters,
    hash_password,
    invalidate_schema_cache,
    json_safe,
    mask_tax_id_for_api_response,
    profile_save_failure,
    redact_profile_audit,
    table_exists,
    table_has_column,
    verify_password,
)
from backend.ops_ui_flags import get_ops_ui_flags

ta_bp = Blueprint("ta_api", __name__)


def _coerce_lat_lng(lat, lng):
    """Parse lat/lng from query/json (strings allowed). Returns (None, None) if invalid."""
    if lat is None or lng is None:
        return None, None
    try:
        la = float(lat)
        lo = float(lng)
    except (TypeError, ValueError):
        return None, None
    if not math.isfinite(la) or not math.isfinite(lo):
        return None, None
    return la, lo


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="laundry-ta-auth")


def create_token(user_id: int) -> str:
    return _serializer().dumps({"uid": user_id})


def parse_token(token: str) -> dict:
    return _serializer().loads(token, max_age=60 * 60 * 24 * 7)


def get_setting(conn, organization_id: int, key: str, default=None):
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT svalue FROM system_settings WHERE organization_id=%s AND skey=%s",
        (int(organization_id), key),
    )
    r = c.fetchone()
    return r["svalue"] if r else default


def set_setting(conn, organization_id: int, key: str, value: str):
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO system_settings (organization_id, skey, svalue) VALUES (%s,%s,%s)
        ON DUPLICATE KEY UPDATE svalue=VALUES(svalue)
        """,
        (int(organization_id), key, value),
    )


_CLOCK_PAYROLL_UI_KEY = "clock_payroll_ui_json"


def _default_clock_ui_dict() -> dict:
    return {
        "outside_geofence_label_enabled": True,
        "outside_geofence_label_text": "You are outside the designated work area.",
        "clock_banner_enabled": False,
        "clock_banner_text": "",
        "show_outside_geofence_on_clock": True,
        "show_outside_geofence_on_summary": True,
        "ask_personal_laundry_bags": False,
        "est_midnight_force_clock_out": True,
        "clock_in_gate_enabled": True,
        "clock_in_gate_strict": False,
        "dim_app_until_clocked_in": False,
        "sign_out_after_clock_out": False,
        "shared_device_attendance": False,
        "kiosk_idle_lock_enabled": True,
        "kiosk_idle_lock_seconds": 30,
        "clock_out_require_inside_geofence": True,
        "geofence_reminder_enabled": True,
        "geofence_reminder_hours": 1.5,
        "geofence_reminder_cooldown_hours": 6.0,
    }


def _default_payroll_screen_dict() -> dict:
    return {
        "nav_payroll_visible": True,
        "tab_live": True,
        "tab_maintenance": True,
        "tab_period": True,
        "tab_clock_ui": True,
        "monitor_show_cycle_filter": True,
        "monitor_show_user_filter": True,
        "monitor_show_apply": True,
        "monitor_col_id": True,
        "monitor_col_user": True,
        "monitor_col_cycle": True,
        "monitor_col_clock_in": True,
        "monitor_col_clock_out": True,
        "monitor_col_net": True,
        "monitor_col_status": True,
        "monitor_col_geofence": True,
        "monitor_col_gross": True,
        "monitor_col_breaks": True,
        "monitor_col_geofence_out": True,
        "monitor_col_bags": True,
        "monitor_col_period_adj": True,
        "monitor_col_actions": True,
    }


def _default_pin_menu_dict() -> dict:
    """Mobile /pin hub: which buttons are offered (permission still required per user)."""
    return {
        "enabled": True,
        # Controls Clock tile interactivity on /pin only — not shared tablet, punches, or payroll.
        "allow_clock_from_hub": True,
        "features": {
            "switch_role": True,
            "checklist": True,
            "inventory": True,
        },
    }


def load_clock_payroll_ui(conn, organization_id: int) -> dict:
    raw = get_setting(conn, organization_id, _CLOCK_PAYROLL_UI_KEY, None)
    out = {
        "clock": _default_clock_ui_dict(),
        "payroll": _default_payroll_screen_dict(),
        "pin_menu": _default_pin_menu_dict(),
    }
    if not raw:
        return out
    try:
        parsed = json.loads(raw)
        if isinstance(parsed.get("clock"), dict):
            out["clock"] = {**_default_clock_ui_dict(), **parsed["clock"]}
        if isinstance(parsed.get("payroll"), dict):
            out["payroll"] = {**_default_payroll_screen_dict(), **parsed["payroll"]}
        if isinstance(parsed.get("pin_menu"), dict):
            base = _default_pin_menu_dict()
            pm = parsed["pin_menu"]
            feats = dict(base["features"])
            if isinstance(pm.get("features"), dict):
                for k, v in pm["features"].items():
                    feats[str(k)] = bool(v)
            out["pin_menu"] = {
                "enabled": bool(pm["enabled"]) if "enabled" in pm else base["enabled"],
                "allow_clock_from_hub": (
                    bool(pm["allow_clock_from_hub"])
                    if "allow_clock_from_hub" in pm
                    else base["allow_clock_from_hub"]
                ),
                "features": feats,
            }
    except Exception:
        pass
    return out


def _tenant_id():
    return int(g.ta_user.get("organization_id") or 1)


# Bump when WORKSPACE_PAYROLL_EXTRA / seed lists change so each org re-runs ensure once per process.
_PEOPLE_WORKSPACE_ENSURE_VERSION = 6
_people_workspace_ensured_version_by_org: dict[int, int] = {}


def _ensure_people_workspace(conn) -> None:
    """Idempotent DDL + seed for People/payroll workspace. Runs once per org per worker (cached)."""
    oid = _tenant_id()
    if _people_workspace_ensured_version_by_org.get(oid) == _PEOPLE_WORKSPACE_ENSURE_VERSION:
        return

    from backend.hr_workspace_schema import (
        ensure_people_workspace_schema,
        seed_org_hr_lookups_if_empty,
        seed_worker_categories_if_missing,
    )

    cur = conn.cursor()
    ensure_people_workspace_schema(cur)
    try:
        seed_org_hr_lookups_if_empty(cur, oid)
    except Exception:
        pass
    try:
        seed_worker_categories_if_missing(cur, oid)
    except Exception:
        pass
    conn.commit()
    invalidate_schema_cache()
    _people_workspace_ensured_version_by_org[oid] = _PEOPLE_WORKSPACE_ENSURE_VERSION


def _user_wants_push_notification(conn, u: dict) -> bool:
    """Honor user_notification_preferences.push_out (Washpro user id) when payroll mode is on."""
    if not payroll_profiles_active(conn):
        return True
    uid = int(u.get("id") or 0)
    if not uid:
        return True
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "user_notification_preferences"):
        return True
    c.execute(
        "SELECT push_out FROM user_notification_preferences WHERE user_id=%s LIMIT 1",
        (uid,),
    )
    row = c.fetchone()
    if not row:
        return True
    return bool(row.get("push_out"))


def _sanitize_role_code(raw: str) -> str:
    s = re.sub(r"[^A-Z0-9_]", "_", (raw or "").strip().upper())
    s = s.strip("_")
    return (s[:48] if s else "CUSTOM_ROLE")


def _role_visible_sql(cursor, alias="r"):
    """Platform roles (organization_id=0) plus current tenant's custom roles."""
    if table_has_column(cursor, "roles", "organization_id"):
        return (
            f"({alias}.organization_id = 0 OR {alias}.organization_id = %s)",
            (_tenant_id(),),
        )
    return "1=1", ()


def _role_mutable_by_tenant(cursor, role_id: int):
    """Tenant may delete custom role (not platform/system templates)."""
    c = cursor
    if not table_has_column(c, "roles", "organization_id"):
        return False
    c.execute(
        "SELECT organization_id, is_system FROM roles WHERE id=%s LIMIT 1",
        (int(role_id),),
    )
    row = c.fetchone()
    if not row:
        return False
    if as_bool(row.get("is_system"), default=False):
        return False
    return int(row.get("organization_id") or 0) == _tenant_id()


def _build_permission_hierarchy(flat_perms):
    """Route → section → resource → actions[]."""
    routes = {}
    for p in flat_perms:
        rk = (p.get("route_key") or "general").strip() or "general"
        rl = (p.get("route_label") or "").strip() or rk.replace("_", " ").title()
        sk = (p.get("section_key") or "").strip()
        sl = (p.get("section_label") or "").strip() or (
            sk.replace("_", " ").title() if sk else "General"
        )
        resk = (p.get("resource_key") or "").strip()
        resl = (p.get("resource_label") or "").strip()

        routes.setdefault(rk, {"route_key": rk, "route_label": rl, "_sections": {}})
        sec_bucket = routes[rk]["_sections"]
        sec_bucket.setdefault(sk, {"section_key": sk, "section_label": sl, "_resources": {}})
        r_bucket = sec_bucket[sk]["_resources"]
        r_bucket.setdefault(
            resk,
            {"resource_key": resk, "resource_label": resl, "actions": []},
        )
        r_bucket[resk]["actions"].append(
            {
                "id": p.get("id"),
                "perm_key": p.get("perm_key"),
                "action_key": (p.get("action_key") or "view"),
                "description": p.get("description"),
                "sort_order": int(p.get("sort_order") or 0),
            }
        )

    out_routes = []
    for rk in sorted(routes.keys()):
        r = routes[rk]
        sections = []
        for sk in sorted(r["_sections"].keys(), key=lambda x: (x == "", x)):
            s = r["_sections"][sk]
            resources = []
            for resk in sorted(s["_resources"].keys(), key=lambda x: (x == "", x)):
                res = s["_resources"][resk]
                res["actions"].sort(
                    key=lambda a: (a.get("sort_order") or 0, a.get("perm_key") or "")
                )
                resources.append(
                    {
                        "resource_key": res["resource_key"],
                        "resource_label": res["resource_label"],
                        "actions": res["actions"],
                    }
                )
            sections.append(
                {
                    "section_key": s["section_key"],
                    "section_label": s["section_label"],
                    "resources": resources,
                }
            )
        out_routes.append(
            {"route_key": r["route_key"], "route_label": r["route_label"], "sections": sections}
        )
    return out_routes


def _payroll_pair_in_scope(conn, user_id: int, payroll_cycle_id: int) -> bool:
    """User and cycle must belong to the same organization, and the caller may see that user."""
    c = conn.cursor(dictionary=True)
    c.execute("SELECT organization_id FROM users WHERE id=%s LIMIT 1", (int(user_id),))
    user = c.fetchone()
    c.execute(
        "SELECT organization_id FROM payroll_cycles WHERE id=%s LIMIT 1",
        (int(payroll_cycle_id),),
    )
    cycle = c.fetchone()
    if not user or not cycle:
        return False
    user_org = int(user.get("organization_id") or 0)
    cycle_org = int(cycle.get("organization_id") or 0)
    if user_org < 1 or user_org != cycle_org:
        return False
    if user_org == _tenant_id():
        return True
    return _ta_user_can_access_payroll_subject(conn, int(user_id))


def _shift_session_in_scope(conn, session_row) -> bool:
    if not session_row or session_row.get("organization_id") in (None, 0):
        return False
    if int(session_row.get("organization_id") or 0) == _tenant_id():
        return True
    try:
        return _ta_user_can_access_payroll_subject(conn, int(session_row.get("user_id") or 0))
    except (TypeError, ValueError):
        return False


def _user_belongs_to_tenant(conn, user_id: int) -> bool:
    c = conn.cursor(dictionary=True)
    c.execute("SELECT organization_id FROM users WHERE id=%s LIMIT 1", (int(user_id),))
    row = c.fetchone()
    if not row:
        return False
    return int(row.get("organization_id") or 1) == _tenant_id()


def _ta_user_can_access_payroll_subject(conn, subject_user_id: int) -> bool:
    """
    Same-tenant users can access payroll/HR data for their org.
    Platform operators (SUPER_ADMIN / PLATFORM_ADMIN) may access any Washpro user that exists,
    so HR and I-9 work when the session tenant differs from the employee's organization_id.
    """
    if _user_belongs_to_tenant(conn, subject_user_id):
        return True
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    tok = auth[7:].strip()
    if not tok:
        return False
    return washpro_bearer_is_platform_operator(conn, tok)


def user_has_perm(conn, user_id: int, perm_key: str) -> bool:
    if payroll_profiles_active(conn):
        return user_has_perm_washpro(conn, user_id, perm_key)
    c = conn.cursor()
    c.execute(
        """
        SELECT 1 FROM ta_users u
        JOIN role_permissions rp ON rp.role_id = u.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE u.id = %s AND p.perm_key = %s
        LIMIT 1
        """,
        (user_id, perm_key),
    )
    return c.fetchone() is not None


def _ta_permission_keys(
    conn,
    identity_id: int | None,
    *,
    unified: bool,
    app_user_id: int | None,
    organization_id: int | None = None,
) -> list[str]:
    """Keep normal TA permissions; replace equipment keys with scoped app grants."""
    c = conn.cursor(dictionary=True)
    try:
        perms = []
        if unified:
            c.execute(
                """
                SELECT DISTINCT p.perm_key
                FROM user_roles ur
                JOIN role_permissions rp ON rp.role_id = ur.role_id
                JOIN permissions p ON p.id = rp.permission_id
                WHERE ur.user_id = %s
                ORDER BY p.perm_key
                """,
                (identity_id,),
            )
            perms = [r["perm_key"] for r in c.fetchall()]
            extend_permissions_for_platform_operator(conn, identity_id, perms)
            extend_permissions_for_tenant_admin(conn, identity_id, perms)
        elif identity_id is not None:
            c.execute(
                """
                SELECT p.perm_key
                FROM ta_users u
                JOIN role_permissions rp ON rp.role_id = u.role_id
                JOIN permissions p ON p.id = rp.permission_id
                WHERE u.id = %s
                """,
                (identity_id,),
            )
            perms = [r["perm_key"] for r in c.fetchall()]

        perms = [key for key in perms if key not in RECORDING_EQUIPMENT_PERMISSION_KEYS]
        if app_user_id is not None:
            if organization_id is None:
                grants = explicit_permission_keys_for_app_user(c, app_user_id)
            else:
                grants = explicit_permission_keys(c, organization_id, app_user_id)
            perms.extend(sorted(grants))
        return perms
    finally:
        c.close()


def effective_washpro_permission_keys(conn, washpro_user_id: int) -> set[str]:
    """Resolve TA permission keys from the app account (`users.id`, not `ta_users.id`)."""
    uid = int(washpro_user_id)
    if payroll_profiles_active(conn):
        return set(_ta_permission_keys(conn, uid, unified=True, app_user_id=uid))

    ta_id = None
    c = conn.cursor(dictionary=True)
    try:
        c.execute(
            "SELECT id FROM ta_users WHERE washpro_user_id=%s LIMIT 1",
            (uid,),
        )
        row = c.fetchone()
        if row and row.get("id") is not None:
            ta_id = int(row["id"])
    finally:
        c.close()
    return set(_ta_permission_keys(conn, ta_id, unified=False, app_user_id=uid))


def fetch_user_row(conn, user_id: int):
    if payroll_profiles_active(conn):
        return fetch_payroll_profile_row(conn, int(user_id))
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT u.*, r.code AS role_code, r.name AS role_name
        FROM ta_users u
        JOIN roles r ON r.id = u.role_id
        WHERE u.id = %s
        """,
        (user_id,),
    )
    u = c.fetchone()
    if u is not None and "organization_id" not in u:
        u["organization_id"] = 1
    return u


def _ta_users_table_exists(conn) -> bool:
    c = conn.cursor()
    c.execute(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = DATABASE() AND table_name = 'ta_users'
        LIMIT 1
        """
    )
    return c.fetchone() is not None


def _washpro_session_row(conn, token: str):
    """Validate main-app auth_sessions token (Washpro login)."""
    c = conn.cursor(dictionary=True)
    pin_sql = (
        ", s.pin_hub_module"
        if table_has_column(c, "auth_sessions", "pin_hub_module")
        else ""
    )
    c.execute(
        f"""
        SELECT s.user_id, s.revoked, s.expires_at,
               u.username, u.display_name, u.active{pin_sql}
        FROM auth_sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = %s
        LIMIT 1
        """,
        (token,),
    )
    row = c.fetchone()
    if not row or row.get("revoked"):
        return None
    exp = row.get("expires_at")
    if isinstance(exp, datetime) and exp < datetime.utcnow():
        return None
    if not as_bool(row.get("active"), default=False):
        return None
    return row


def _pick_default_ta_role_id(conn, washpro_user_id: int):
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT r.code FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id = %s
        """,
        (washpro_user_id,),
    )
    codes = {str(x["code"]).upper() for x in c.fetchall()}
    # Must match real rows in `roles` (see maintenance_inventory_auth.sql: ADMIN, OPS, FRONT_DESK).
    target = "OPS"
    if "ADMIN" in codes:
        target = "ADMIN"
    elif "FRONT_DESK" in codes:
        target = "FRONT_DESK"
    elif "OPS" in codes:
        target = "OPS"
    c.execute("SELECT id FROM roles WHERE code=%s LIMIT 1", (target,))
    r = c.fetchone()
    if r:
        return r["id"]
    c.execute(
        """
        SELECT r.id FROM roles r
        JOIN role_permissions rp ON rp.role_id = r.id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE p.perm_key = 'ta.clock'
        ORDER BY r.id LIMIT 1
        """
    )
    r = c.fetchone()
    return r["id"] if r else None


def _ensure_ta_user_for_washpro(conn, wp: dict):
    """Link Washpro login to a ta_users row (auto-create on first TA API use)."""
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT * FROM ta_users WHERE washpro_user_id=%s LIMIT 1",
        (wp["user_id"],),
    )
    existing = c.fetchone()
    if existing:
        return existing
    role_id = _pick_default_ta_role_id(conn, wp["user_id"])
    if not role_id:
        return None
    username = (wp.get("username") or "user").strip() or "user"
    display = (wp.get("display_name") or username).strip()
    parts = display.split(None, 1)
    first = (parts[0] or username)[:128]
    last = (parts[1] if len(parts) > 1 else "")[:128] or first
    email = f"{username.lower()}.{wp['user_id']}@washpro.local"
    ph = hash_password("unused-washpro-sso-" + str(wp["user_id"]))
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO ta_users (
              washpro_user_id, employee_id, first_name, last_name, email, hire_date,
              active, role_id, password_hash
            ) VALUES (%s,%s,%s,%s,%s,CURDATE(),1,%s,%s)
            """,
            (
                wp["user_id"],
                f"WP{wp['user_id']}",
                first,
                last,
                email,
                role_id,
                ph,
            ),
        )
        uid = cur.lastrowid
        conn.commit()
        return fetch_user_row(conn, uid)
    except Exception:
        conn.rollback()
        c.execute(
            "SELECT * FROM ta_users WHERE washpro_user_id=%s LIMIT 1",
            (wp["user_id"],),
        )
        return c.fetchone()


def _ta_identity_is_external_partner(conn, washpro_user_id):
    from backend.app import fetch_user_roles
    from backend.external_partner_access import COMPANY_ID, partner_for_user

    if not washpro_user_id:
        # A standalone legacy TA user with no app identity is not enrolled
        # in centralized access; leave its original authentication intact.
        return False
    with conn.cursor(dictionary=True) as cursor:
        cursor.execute("SELECT organization_id FROM users WHERE id=%s", (int(washpro_user_id),))
        account = cursor.fetchone()
        if not account or account["organization_id"] != COMPANY_ID:
            return False
        roles = fetch_user_roles(cursor, int(washpro_user_id))
    return bool(partner_for_user({"roles": roles}))


def resolve_user_from_token():
    """
    Accepts (1) legacy TA signed JWT, or (2) Washpro session token (same Bearer as /auth/login).
    """
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None

    # 1) Legacy TA token (itsdangerous) — uid is ta_users.id before migration, Washpro users.id after
    try:
        data = parse_token(token)
        uid = data.get("uid")
        if uid:
            conn = get_db()
            try:
                unified = payroll_profiles_active(conn)
                if not unified and not _ta_users_table_exists(conn):
                    return None
                u = fetch_user_row(conn, int(uid))
                if u and as_bool(u.get("active"), default=False):
                    if _ta_identity_is_external_partner(
                        conn, int(uid) if unified else u.get("washpro_user_id"),
                    ):
                        return None
                    u.pop("password_hash", None)
                    return u
            finally:
                conn.close()
    except (BadSignature, SignatureExpired, KeyError, TypeError, ValueError):
        pass

    # 2) Washpro app session (hex token from auth_sessions)
    conn = get_db()
    try:
        if not payroll_profiles_active(conn) and not _ta_users_table_exists(conn):
            return None
        wp = _washpro_session_row(conn, token)
        if not wp:
            return None
        if _ta_identity_is_external_partner(conn, wp["user_id"]):
            return None
        if payroll_profiles_active(conn):
            u = ensure_payroll_profile_for_washpro(conn, wp)
        else:
            u = _ensure_ta_user_for_washpro(conn, wp)
        if not u or not as_bool(u.get("active"), default=False):
            return None
        u.pop("password_hash", None)
        u["pin_hub_module"] = wp.get("pin_hub_module")
        return u
    except Exception:
        return None
    finally:
        conn.close()


def write_audit(
    conn,
    actor_id,
    entity_type,
    entity_id,
    action,
    old=None,
    new=None,
    remarks=None,
    organization_id=None,
):
    if organization_id is not None:
        org_id = int(organization_id or 1)
    else:
        org_id = 1
        try:
            org_id = int(g.ta_user.get("organization_id") or 1)
        except Exception:
            pass
    c = conn.cursor()
    c.execute(
        """
        INSERT INTO audit_log (organization_id, actor_user_id, entity_type, entity_id, action, old_value, new_value, remarks)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            org_id,
            actor_id,
            entity_type,
            str(entity_id) if entity_id is not None else None,
            action,
            _audit_json_for_db(old),
            _audit_json_for_db(new),
            remarks,
        ),
    )


def _audit_json_for_db(obj):
    """Serialize audit payload; never raise (NaN / odd types break MySQL JSON insert)."""
    if obj is None:
        return None
    try:
        return json.dumps(obj, default=str, ensure_ascii=False, allow_nan=False)
    except Exception:
        try:
            return json.dumps({"_audit_unserializable": str(type(obj).__name__)}, ensure_ascii=False)
        except Exception:
            return '"<audit omitted>"'


def get_or_create_payroll_cycle(conn, at: datetime, organization_id: int) -> int:
    return get_or_create_payroll_cycle_unified(conn, at, organization_id)


def list_user_clock_geofences(conn, user_id: int):
    """
    Active geofences assigned to this user (tenant-scoped).
    Rows with is_primary=1 sort first; otherwise any assignment counts for clock-in/out.
    """
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT g.*, ug.is_primary
        FROM user_geofences ug
        JOIN geofences g ON g.id = ug.geofence_id
        JOIN users u ON u.id = ug.user_id
        WHERE ug.user_id=%s AND g.active=1 AND g.organization_id = u.organization_id
        ORDER BY ug.is_primary DESC, ug.geofence_id ASC
        """,
        (user_id,),
    )
    return c.fetchall() or []


def effective_clock_geofences(conn, user_id: int, tenant_id: int):
    """
    Geofences used for clock-in/out and inside/outside checks.

    Prefer explicit user_geofences assignments. If none, use the tenant's first active
    geofence (same rule as _tenant_fallback_geofence_id) so orgs like VeeWash work once
    a work area exists in `geofences`, without requiring HR to assign every employee first.
    """
    gfs = list_user_clock_geofences(conn, user_id)
    if gfs:
        return gfs
    fid = _tenant_fallback_geofence_id(conn, int(tenant_id))
    if not fid:
        return []
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT g.*, 1 AS is_primary
        FROM geofences g
        WHERE g.id=%s AND g.organization_id=%s AND g.active=1
        LIMIT 1
        """,
        (int(fid), int(tenant_id)),
    )
    row = c.fetchone()
    return [row] if row else []


def _tenant_fallback_geofence_id(conn, tenant_id: int) -> Optional[int]:
    """First active geofence in org (for shift_sessions.geofence_id when user has no assignment)."""
    c = conn.cursor()
    c.execute(
        """
        SELECT id FROM geofences
        WHERE organization_id=%s AND active=1
        ORDER BY id ASC
        LIMIT 1
        """,
        (int(tenant_id),),
    )
    row = c.fetchone()
    return int(row[0]) if row else None


def user_clock_geofence_exempt(conn, washpro_user_id: int) -> bool:
    """Remote / overseas workers: skip clock-in and clock-out location checks (unified payroll only)."""
    if not payroll_profiles_active(conn):
        return False
    chk = conn.cursor()
    if not table_has_column(chk, "payroll_profiles", "clock_geofence_exempt"):
        return False
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT clock_geofence_exempt FROM payroll_profiles WHERE user_id=%s LIMIT 1",
        (int(washpro_user_id),),
    )
    row = c.fetchone()
    return bool(row and as_bool(row.get("clock_geofence_exempt"), False))


def user_clock_in_gate_exempt(conn, washpro_user_id: int) -> bool:
    """Skip mandatory clock-in gate (dim_app / redirect to /clock) for this user when tenant gate is on."""
    if not payroll_profiles_active(conn):
        return False
    chk = conn.cursor()
    if not table_has_column(chk, "payroll_profiles", "clock_in_gate_exempt"):
        return False
    c = conn.cursor(dictionary=True)
    c.execute(
        "SELECT clock_in_gate_exempt FROM payroll_profiles WHERE user_id=%s LIMIT 1",
        (int(washpro_user_id),),
    )
    row = c.fetchone()
    return bool(row and as_bool(row.get("clock_in_gate_exempt"), False))


def user_inside_assigned_geofences(
    conn, user_id: int, lat: float, lng: float
) -> tuple[bool, Optional[float], Optional[dict]]:
    """
    True if (lat,lng) lies inside at least one assigned geofence.
    Returns (inside, distance_to_nearest_center, nearest_geofence_row).
    """
    cu = conn.cursor(dictionary=True)
    cu.execute("SELECT organization_id FROM users WHERE id=%s LIMIT 1", (int(user_id),))
    ur = cu.fetchone()
    tid = int(ur["organization_id"]) if ur and ur.get("organization_id") is not None else 1
    gfs = effective_clock_geofences(conn, user_id, tid)
    if not gfs:
        return False, None, None
    nearest_d = None
    nearest_row = None
    for gf in gfs:
        dist = haversine_meters(
            float(lat), float(lng), float(gf["latitude"]), float(gf["longitude"])
        )
        if nearest_d is None or dist < nearest_d:
            nearest_d = dist
            nearest_row = gf
        if dist <= float(gf["radius_meters"]):
            return True, dist, gf
    return False, nearest_d, nearest_row


def sum_break_seconds(conn, shift_id: int) -> int:
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT break_start_at, break_end_at FROM shift_breaks WHERE shift_session_id=%s
        """,
        (shift_id,),
    )
    total = 0
    for row in c.fetchall():
        start = row["break_start_at"]
        end = row["break_end_at"]
        if start and end:
            from backend.payroll_et_elapsed import et_wall_elapsed_seconds

            total += et_wall_elapsed_seconds(start, end)
    return total


def get_open_break(conn, shift_id: int):
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT * FROM shift_breaks
        WHERE shift_session_id=%s AND break_end_at IS NULL
        ORDER BY id DESC LIMIT 1
        """,
        (shift_id,),
    )
    return c.fetchone()


def _parse_mysql_dt(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=None) if getattr(val, "tzinfo", None) else val
    s = str(val).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t.replace(tzinfo=None) if t.tzinfo else t
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:26], fmt)
        except Exception:
            continue
    return None


def _session_gross_seconds(row: dict) -> Optional[int]:
    """Total span clock-in → clock-out (or now if active). Same as shift length before pay adjustments."""
    ci = _parse_mysql_dt(row.get("clock_in_at"))
    co = _parse_mysql_dt(row.get("clock_out_at"))
    if not ci:
        return None
    end = co or eastern_now_naive()
    return int((end - ci).total_seconds())


def _break_duration_seconds(br: dict) -> Optional[int]:
    start = _parse_mysql_dt(br.get("break_start_at"))
    end = _parse_mysql_dt(br.get("break_end_at"))
    if not start or not end:
        return None
    return int((end - start).total_seconds())


def _fetch_breaks_for_sessions(conn, session_ids: list) -> dict:
    if not session_ids:
        return {}
    c = conn.cursor(dictionary=True)
    ph = ",".join(["%s"] * len(session_ids))
    c.execute(
        f"SELECT * FROM shift_breaks WHERE shift_session_id IN ({ph}) ORDER BY break_start_at ASC, id ASC",
        session_ids,
    )
    out = {}
    for r in c.fetchall():
        sid = r["shift_session_id"]
        out.setdefault(sid, []).append(r)
    return out


def _geofence_exception_bounds(conn, sid: int) -> dict:
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT MIN(created_at) AS first_at, MAX(created_at) AS last_at
        FROM shift_exceptions
        WHERE shift_session_id=%s AND exception_type='outside_geofence'
        """,
        (sid,),
    )
    row = c.fetchone() or {}
    return {"first_exception_at": row.get("first_at"), "last_exception_at": row.get("last_at")}


def _effective_bag_rate_cents(conn, on_dt) -> int:
    from datetime import date as date_type

    if on_dt is None:
        d = date_type.today()
    elif isinstance(on_dt, datetime):
        d = on_dt.date()
    elif hasattr(on_dt, "date"):
        d = on_dt.date()
    else:
        d = date_type.today()
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT rate_per_bag_cents FROM bag_rate_maintenance
        WHERE effective_from <= %s AND (effective_to IS NULL OR effective_to >= %s) AND active = 1
        ORDER BY effective_from DESC LIMIT 1
        """,
        (d, d),
    )
    row = c.fetchone()
    if row:
        return int(row.get("rate_per_bag_cents") or 0)
    c.execute(
        "SELECT rate_per_bag_cents FROM bag_rate_maintenance WHERE active = 1 ORDER BY effective_from DESC LIMIT 1"
    )
    row2 = c.fetchone()
    return int(row2.get("rate_per_bag_cents") or 0) if row2 else 0


def _enrich_monitor_rows(conn, rows: list, tenant_id: int) -> list:
    if not rows:
        return []
    chk = conn.cursor()
    has_out_excl = table_has_column(chk, "shift_sessions", "geofence_outside_deduction_excluded")
    has_bag_excl = table_has_column(chk, "shift_sessions", "laundry_bag_deduction_excluded")
    has_remarks = table_has_column(chk, "shift_sessions", "period_adjustment_remarks")
    has_payable = table_has_column(chk, "shift_sessions", "geofence_outside_payable")

    sids = [r["id"] for r in rows]
    breaks_by_sid = _fetch_breaks_for_sessions(conn, sids)
    out = []
    for row in rows:
        sid = row["id"]
        gross = _session_gross_seconds(row)
        row["gross_seconds"] = gross
        brs = breaks_by_sid.get(sid, [])
        enriched_breaks = []
        tb = 0
        for b in brs:
            bd = dict(b)
            dur = _break_duration_seconds(bd)
            bd["duration_seconds"] = dur
            if dur is not None:
                tb += dur
            enriched_breaks.append(json_safe(bd))
        row["breaks"] = enriched_breaks
        row["total_break_seconds_computed"] = tb

        outside_sec = int(row.get("outside_geofence_seconds") or 0)
        if has_out_excl:
            out_excl = bool(int(row.get("geofence_outside_deduction_excluded") or 0))
        elif has_payable:
            out_excl = bool(int(row.get("geofence_outside_payable") or 0))
        else:
            out_excl = False
        outside_deducted_sec = 0 if out_excl else outside_sec

        gross_val = int(gross) if gross is not None else 0
        row["paid_net_seconds"] = int(gross_val - tb - outside_deducted_sec)
        row["outside_seconds_deducted_from_pay"] = outside_deducted_sec

        bags = row.get("personal_laundry_bags")
        try:
            bags = int(bags) if bags is not None else 0
        except (TypeError, ValueError):
            bags = 0
        ci = _parse_mysql_dt(row.get("clock_in_at"))
        rate = _effective_bag_rate_cents(conn, ci or eastern_now_naive())
        row["bag_rate_cents"] = rate
        bag_excl = bool(int(row.get("laundry_bag_deduction_excluded") or 0)) if has_bag_excl else False
        row["laundry_bag_deduction_cents"] = 0 if bag_excl else max(0, bags) * rate

        bounds = _geofence_exception_bounds(conn, sid)
        row["geofence_outside"] = json_safe(
            {
                "total_seconds": outside_sec,
                "deduction_excluded": out_excl,
                "deducted_seconds": outside_deducted_sec,
                "first_exception_at": bounds.get("first_exception_at"),
                "last_exception_at": bounds.get("last_exception_at"),
            }
        )
        row["period_bonus_cents"] = int(row.get("period_bonus_cents") or 0)
        row["period_deduction_cents"] = int(row.get("period_deduction_cents") or 0)
        if has_remarks:
            row["period_adjustment_remarks"] = row.get("period_adjustment_remarks") or ""
        out.append(json_safe(row))
    return out


def maybe_auto_close_shift(conn, sess: dict, user_id: int, organization_id: int):
    max_h = float(get_setting(conn, organization_id, "max_shift_hours", "14"))
    clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
    if not clock_in:
        return None
    now = eastern_now_naive()
    from backend.payroll_et_elapsed import et_wall_elapsed_seconds

    elapsed = et_wall_elapsed_seconds(clock_in, now)
    if elapsed <= max_h * 3600:
        return None

    br = sum_break_seconds(conn, sess["id"])
    net = elapsed - br
    c = conn.cursor()
    c.execute(
        """
        UPDATE shift_sessions
        SET clock_out_at=%s, status='auto_closed', total_break_seconds=%s, net_work_seconds=%s
        WHERE id=%s
        """,
        (now, br, net, sess["id"]),
    )
    c.execute(
        """
        INSERT INTO shift_exceptions (shift_session_id, user_id, exception_type, message, severity)
        VALUES (%s,%s,'max_shift_exceeded',%s,'error')
        """,
        (sess["id"], user_id, f"Shift exceeded {max_h} hours; auto clock-out."),
    )
    return fetch_session(conn, sess["id"])


def _today_est_midnight_bounds():
    """Start [start, end) in naive Eastern wall time for the current Eastern calendar day."""
    now = eastern_now_naive()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start, end


def count_shift_sessions_starting_today_est(conn, user_id: int) -> int:
    """Clock-ins whose clock_in_at falls on today's Eastern date (any completed status)."""
    start, end = _today_est_midnight_bounds()
    c = conn.cursor()
    c.execute(
        """
        SELECT COUNT(*) FROM shift_sessions
        WHERE user_id=%s AND clock_in_at >= %s AND clock_in_at < %s
        """,
        (user_id, start, end),
    )
    row = c.fetchone()
    return int(row[0]) if row else 0


def maybe_force_clock_out_est_midnight(conn, sess: dict, user_id: int, organization_id: int):
    """
    If an active session's clock-in date (EST) is before today's EST date, force clock-out.
    Suppressed when maintenance disables est_midnight_force_clock_out for the org.
    """
    ui = load_clock_payroll_ui(conn, organization_id)
    clock_cfg = ui.get("clock") or {}
    if not as_bool(clock_cfg.get("est_midnight_force_clock_out"), True):
        return None
    clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
    if not clock_in:
        return None
    now = eastern_now_naive()
    if clock_in.date() == now.date():
        return None

    br = sum_break_seconds(conn, sess["id"])
    elapsed = int((now - clock_in).total_seconds())
    net = max(0, elapsed - br)
    c = conn.cursor()
    c.execute(
        """
        UPDATE shift_sessions
        SET clock_out_at=%s, clock_out_lat=NULL, clock_out_lng=NULL,
            status='auto_closed', total_break_seconds=%s, net_work_seconds=%s
        WHERE id=%s
        """,
        (now, br, net, sess["id"]),
    )
    c.execute(
        """
        INSERT INTO shift_exceptions (shift_session_id, user_id, exception_type, message, severity)
        VALUES (%s,%s,'est_midnight_auto_clock_out',%s,'warning')
        """,
        (
            sess["id"],
            user_id,
            "Still clocked in after Eastern midnight — session closed automatically.",
        ),
    )
    return fetch_session(conn, sess["id"])


def fetch_session(conn, sid: int):
    c = conn.cursor(dictionary=True)
    c.execute("SELECT * FROM shift_sessions WHERE id=%s", (sid,))
    return c.fetchone()


def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        u = resolve_user_from_token()
        if not u:
            return jsonify({"error": "Unauthorized"}), 401
        if u.get("pin_hub_module") and (
            request.path.startswith("/api/ta/payroll/")
            or request.endpoint in {
                "ta_api.employee_mobile_pin_access_get",
                "ta_api.employee_mobile_pin_access_put",
            }
        ):
            return jsonify({"error": "Forbidden"}), 403
        g.ta_user = u
        return f(*args, **kwargs)

    return wrapper


def require_perm(perm_key: str):
    def deco(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            conn = get_db()
            try:
                if not user_has_perm(conn, g.ta_user["id"], perm_key):
                    return jsonify(
                        {
                            "error": "Forbidden",
                            "missing_permission": perm_key,
                            "detail": (
                                f'Missing permission "{perm_key}". '
                                "An admin can grant it under People - Permissions for your Washpro role, "
                                "or assign a role that includes time clock access."
                            ),
                        }
                    ), 403
            finally:
                conn.close()
            return f(*args, **kwargs)

        return wrapper

    return deco


def require_any_perm(*perm_keys: str):
    """Allow the request if the TA user has any of the listed permissions."""

    def deco(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            conn = get_db()
            try:
                if "ta.correct_sessions" in perm_keys:
                    ensure_correct_sessions_permission(conn)
                ok = any(
                    user_has_perm(conn, g.ta_user["id"], k) for k in perm_keys
                )
                if not ok:
                    return jsonify(
                        {
                            "error": "Forbidden",
                            "detail": "You do not have any of the permissions required for this action.",
                        }
                    ), 403
            finally:
                conn.close()
            return f(*args, **kwargs)

        return wrapper

    return deco


# --- Auth ---


@ta_bp.route("/auth/login", methods=["POST"])
def login():
    data = request.json or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not email or not password:
        return jsonify({"error": "Email and password required"}), 400

    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if payroll_profiles_active(conn):
            c.execute(
                """
                SELECT pp.*, u.id AS washpro_user_id
                FROM payroll_profiles pp
                JOIN users u ON u.id = pp.user_id
                WHERE LOWER(pp.email)=%s
                LIMIT 1
                """,
                (email,),
            )
            row = c.fetchone()
            if not row or not as_bool(row.get("active"), default=False):
                return jsonify({"error": "Invalid credentials"}), 401
            if not verify_password(row["password_hash"], password):
                return jsonify({"error": "Invalid credentials"}), 401
            uid = int(row["washpro_user_id"])
            if _ta_identity_is_external_partner(conn, uid):
                return jsonify({"error": "Invalid credentials"}), 401
            u = fetch_payroll_profile_row(conn, uid)
            u.pop("password_hash", None)
            token = create_token(uid)
            conn.commit()
            return jsonify({"token": token, "user": json_safe(u)})
        c.execute(
            """
            SELECT u.*, r.code AS role_code, r.name AS role_name
            FROM ta_users u JOIN roles r ON r.id = u.role_id
            WHERE LOWER(u.email)=%s
            """,
            (email,),
        )
        u = c.fetchone()
        if not u or not u.get("active"):
            return jsonify({"error": "Invalid credentials"}), 401
        if not verify_password(u["password_hash"], password):
            return jsonify({"error": "Invalid credentials"}), 401
        if _ta_identity_is_external_partner(conn, u.get("washpro_user_id")):
            return jsonify({"error": "Invalid credentials"}), 401

        u.pop("password_hash", None)
        token = create_token(u["id"])
        conn.commit()
        return jsonify({"token": token, "user": json_safe(u)})
    finally:
        conn.close()


@ta_bp.route("/auth/me", methods=["GET"])
@require_auth
def me():
    conn = get_db()
    try:
        uid = int(g.ta_user["id"])
        unified = payroll_profiles_active(conn)
        perms = _ta_permission_keys(
            conn,
            uid,
            unified=unified,
            app_user_id=uid if unified else g.ta_user.get("washpro_user_id"),
            organization_id=_tenant_id(),
        )
        u = fetch_user_row(conn, uid)
        u.pop("password_hash", None)
        if unified:
            u["clock_in_gate_exempt"] = user_clock_in_gate_exempt(conn, uid)
        else:
            u["clock_in_gate_exempt"] = False
        return jsonify({"user": json_safe(u), "permissions": perms})
    finally:
        conn.close()


@ta_bp.route("/bootstrap", methods=["GET"])
@require_auth
def ta_bootstrap():
    """
    One round-trip for app shell: identity + permissions + clock/payroll UI + optional session state.
    Cuts 3–4 sequential HTTP calls (each paying Azure RTT) down to 1 for clock/home.
    """
    lat = request.args.get("latitude")
    lng = request.args.get("longitude")
    conn = get_db()
    try:
        uid = int(g.ta_user["id"])
        tid = _tenant_id()
        c = conn.cursor(dictionary=True)
        unified = payroll_profiles_active(conn)
        perms = _ta_permission_keys(
            conn,
            uid,
            unified=unified,
            app_user_id=uid if unified else g.ta_user.get("washpro_user_id"),
            organization_id=tid,
        )
        u = fetch_user_row(conn, uid)
        u.pop("password_hash", None)
        from backend.app import load_tenant_modules_map

        u["tenant_modules"] = load_tenant_modules_map(c, tid)
        if unified:
            u["clock_in_gate_exempt"] = user_clock_in_gate_exempt(conn, uid)
        else:
            u["clock_in_gate_exempt"] = False
        ui = load_clock_payroll_ui(conn, tid)
        session_state = None
        if user_has_perm(conn, uid, "ta.clock"):
            session_state = _build_sessions_current_payload(conn, g.ta_user, tid, lat, lng)
        else:
            conn.commit()
        ops_ui = get_ops_ui_flags(c, tid)
        return jsonify(
            {
                "user": json_safe(u),
                "permissions": perms,
                "clock_payroll_ui": ui,
                "session_state": session_state,
                "ops_ui": ops_ui,
            }
        )
    finally:
        conn.close()


# --- Geofence / me ---


@ta_bp.route("/me/geofence", methods=["GET"])
@require_auth
def my_geofence():
    conn = get_db()
    try:
        exempt = user_clock_geofence_exempt(conn, g.ta_user["id"])
        gfs = effective_clock_geofences(conn, g.ta_user["id"], _tenant_id())
        if exempt:
            if gfs:
                body = dict(gfs[0])
                body["clock_geofence_exempt"] = True
                return jsonify(json_safe(body))
            fid = _tenant_fallback_geofence_id(conn, _tenant_id())
            if not fid:
                return jsonify(
                    {"clock_geofence_exempt": True, "note": "no_geofence_configured"}
                )
            c = conn.cursor(dictionary=True)
            c.execute(
                "SELECT * FROM geofences WHERE id=%s AND organization_id=%s LIMIT 1",
                (fid, _tenant_id()),
            )
            row = c.fetchone()
            if not row:
                return jsonify({"clock_geofence_exempt": True, "note": "no_geofence_configured"})
            row["clock_geofence_exempt"] = True
            return jsonify(json_safe(row))
        if not gfs:
            return jsonify({"error": "No geofence assigned"}), 400
        return jsonify(json_safe(gfs[0]))
    finally:
        conn.close()


# --- Clock ---


def maybe_clock_in_geofence_reminder(
    conn,
    ta_user: dict,
    organization_id: int,
    inside: Optional[bool],
) -> None:
    """
    If user has no active session but stays inside geofence longer than configured hours,
    send a throttled push to open the clock screen.
    """
    c = conn.cursor(dictionary=True)
    if not table_exists(c, "user_clock_geofence_presence"):
        return
    uid = int(ta_user.get("id") or 0)
    if not uid:
        return
    if user_clock_geofence_exempt(conn, uid):
        return

    clock_cfg = load_clock_payroll_ui(conn, organization_id).get("clock") or {}
    if not as_bool(clock_cfg.get("geofence_reminder_enabled")):
        return
    try:
        hours_need = float(clock_cfg.get("geofence_reminder_hours") or 1.5)
    except (TypeError, ValueError):
        hours_need = 1.5
    try:
        cooldown_h = float(clock_cfg.get("geofence_reminder_cooldown_hours") or 6.0)
    except (TypeError, ValueError):
        cooldown_h = 6.0

    now = datetime.now()
    uc = conn.cursor()

    if inside is None:
        return
    if inside is False:
        uc.execute(
            "UPDATE user_clock_geofence_presence SET inside_since=NULL WHERE user_id=%s",
            (uid,),
        )
        return

    uc.execute(
        "SELECT inside_since, last_reminder_at FROM user_clock_geofence_presence WHERE user_id=%s LIMIT 1",
        (uid,),
    )
    row = uc.fetchone()
    if not row:
        uc.execute(
            """
            INSERT INTO user_clock_geofence_presence (user_id, organization_id, inside_since, last_reminder_at)
            VALUES (%s,%s,%s,NULL)
            """,
            (uid, int(organization_id), now),
        )
        return

    inside_since = row.get("inside_since")
    last_rem = row.get("last_reminder_at")

    if inside_since is None:
        uc.execute(
            """
            UPDATE user_clock_geofence_presence
            SET inside_since=%s, organization_id=%s
            WHERE user_id=%s
            """,
            (now, int(organization_id), uid),
        )
        return

    if isinstance(inside_since, str):
        inside_since = datetime.fromisoformat(str(inside_since).replace("Z", "+00:00"))
    if inside_since and getattr(inside_since, "tzinfo", None):
        inside_since = inside_since.replace(tzinfo=None)

    elapsed_sec = (now - inside_since).total_seconds()
    if elapsed_sec < hours_need * 3600:
        return

    if last_rem:
        if isinstance(last_rem, str):
            last_rem = datetime.fromisoformat(str(last_rem).replace("Z", "+00:00"))
        if last_rem and getattr(last_rem, "tzinfo", None):
            last_rem = last_rem.replace(tzinfo=None)
        if last_rem and (now - last_rem).total_seconds() < cooldown_h * 3600:
            return

    if not _user_wants_push_notification(conn, ta_user):
        return

    from backend.company_origins import company_absolute_url

    click_url = company_absolute_url("/clock", organization_id=int(organization_id))

    eid = external_user_id(int(organization_id), uid)
    ok, err, _note_id = send_push_to_external_user_ids(
        [eid],
        "Laundry Ops",
        "You're at work — tap to clock in.",
        data={"type": "clock_in_reminder", "open_path": "/clock"},
        url=click_url,
        organization_id=int(organization_id),
    )
    if not ok:
        current_app.logger.debug("clock_in reminder push: %s", err)
        return

    uc.execute(
        "UPDATE user_clock_geofence_presence SET last_reminder_at=%s WHERE user_id=%s",
        (now, uid),
    )


def _build_sessions_current_payload(conn, ta_user: dict, tenant_id: int, lat, lng):
    """Shared logic for GET /sessions/current and GET /bootstrap. Commits conn."""
    lat, lng = _coerce_lat_lng(lat, lng)
    c = conn.cursor(dictionary=True)
    c.execute(
        """
        SELECT * FROM shift_sessions
        WHERE user_id=%s AND status='active'
        ORDER BY id DESC LIMIT 1
        """,
        (ta_user["id"],),
    )
    sess = c.fetchone()
    inside = None
    ob = None
    gfs = []
    if sess:
        closed = maybe_auto_close_shift(conn, sess, ta_user["id"], tenant_id)
        if closed:
            conn.commit()
            sess = None
        else:
            # Category/role tracking does not enforce attendance force-checkout.
            closed_md = maybe_force_clock_out_est_midnight(conn, sess, ta_user["id"], tenant_id)
            if closed_md:
                conn.commit()
                sess = None

        if sess:
            sess = fetch_session(conn, sess["id"])
            ob = get_open_break(conn, sess["id"])
            sess["open_break"] = json_safe(ob) if ob else None
            clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
            now_ts = eastern_now_naive()
            br_done = sum_break_seconds(conn, sess["id"])
            break_live = br_done
            if ob:
                bs = _parse_mysql_dt(ob.get("break_start_at"))
                if bs:
                    break_live += int((now_ts - bs).total_seconds())
            elapsed = int((now_ts - clock_in).total_seconds()) if clock_in else 0
            sess["elapsed_shift_seconds"] = elapsed
            sess["elapsed_break_seconds"] = int(break_live)
            sess["elapsed_work_seconds"] = max(0, elapsed - break_live)
            exempt = user_clock_geofence_exempt(conn, ta_user["id"])
            sess["clock_geofence_exempt"] = exempt
            gfs = effective_clock_geofences(conn, ta_user["id"], tenant_id)
            gfn = gfs[0] if gfs else None
            inside = None
            if exempt:
                inside = True
            elif lat is not None and lng is not None and gfs:
                inside, dist, _hit = user_inside_assigned_geofences(
                    conn, ta_user["id"], float(lat), float(lng)
                )
                if inside is False and dist is not None:
                    c.execute(
                        """
                        INSERT INTO shift_exceptions (shift_session_id, user_id, exception_type, message)
                        VALUES (%s,%s,'outside_geofence',%s)
                        """,
                        (
                            sess["id"],
                            ta_user["id"],
                            f"Location ping outside all assigned geofences (~{int(dist)}m to nearest center).",
                        ),
                    )
                    if _user_wants_push_notification(conn, ta_user):
                        notify_geofence_outside_cooldown(
                            ta_user["id"], tenant_id, int(dist)
                        )
            sess["geofence_inside"] = inside
            sess["primary_geofence"] = json_safe(gfn) if gfn else None
            sess["assigned_geofences"] = [json_safe(x) for x in gfs]

            from backend.category_role_tracking_settings import is_category_role_tracking_enabled
            from backend.shift_job_tracking import enrich_session_job_tracking

            tracking_on = is_category_role_tracking_enabled(conn, tenant_id)
            sess["category_role_tracking_enabled"] = tracking_on
            if tracking_on:
                sess["job_tracking"] = enrich_session_job_tracking(
                    conn, sess, ta_user["id"], organization_id=tenant_id
                )
                sess["task_tracking"] = sess["job_tracking"]
            else:
                sess["job_tracking"] = None
                sess["task_tracking"] = None

            if (
                sess
                and not exempt
                and lat is not None
                and lng is not None
                and gfs
                and inside is not None
                and table_has_column(c, "shift_sessions", "outside_geofence_seconds")
            ):
                poll_now = eastern_now_naive()
                poll_ts = sess.get("last_geofence_poll_at")
                if isinstance(poll_ts, str):
                    poll_ts = datetime.fromisoformat(str(poll_ts).replace("Z", "+00:00"))
                if poll_ts and getattr(poll_ts, "tzinfo", None):
                    poll_ts = poll_ts.replace(tzinfo=None)
                baseline = poll_ts
                if baseline is None and clock_in:
                    baseline = clock_in
                outside_col = int(sess.get("outside_geofence_seconds") or 0)
                if baseline is not None:
                    dt = (poll_now - baseline).total_seconds()
                    dt = min(max(dt, 0.0), 180.0)
                    if inside is False:
                        outside_col += int(dt)
                uc = conn.cursor()
                uc.execute(
                    """
                    UPDATE shift_sessions
                    SET outside_geofence_seconds=%s, last_geofence_poll_at=%s, last_geofence_inside=%s
                    WHERE id=%s
                    """,
                    (outside_col, poll_now, 1 if inside else 0, sess["id"]),
                )
                sess["outside_geofence_seconds"] = outside_col
                sess["last_geofence_poll_at"] = poll_now
                sess["last_geofence_inside"] = 1 if inside else 0

    elif lat is not None and lng is not None:
        _gfs_rem = effective_clock_geofences(conn, ta_user["id"], tenant_id)
        inside = None
        if user_clock_geofence_exempt(conn, ta_user["id"]):
            inside = None
        elif _gfs_rem:
            inside, _, _ = user_inside_assigned_geofences(
                conn, ta_user["id"], float(lat), float(lng)
            )
        maybe_clock_in_geofence_reminder(conn, ta_user, tenant_id, inside)

    n_today = count_shift_sessions_starting_today_est(conn, ta_user["id"])
    ui_ck = load_clock_payroll_ui(conn, tenant_id)
    cc_k = ui_ck.get("clock") or {}
    clock_hints = {
        "first_clock_in_est_today": n_today == 0,
        "ask_personal_laundry_bags": as_bool(cc_k.get("ask_personal_laundry_bags"), False),
        "est_midnight_force_clock_out": as_bool(cc_k.get("est_midnight_force_clock_out"), True),
    }
    if not sess:
        from backend.shift_job_tracking import get_last_check_in_assignment

        last_asg = get_last_check_in_assignment(conn, ta_user["id"])
        if last_asg:
            clock_hints["last_check_in_category_id"] = last_asg.get("category_id")
            clock_hints["last_check_in_role_id"] = last_asg.get("role_id")
            clock_hints["last_check_in_display_label"] = last_asg.get("display_label")
            # Legacy hint for older clients
            if last_asg.get("category_role_id"):
                clock_hints["last_check_in_task_id"] = last_asg.get("category_role_id")

    op = get_operational_state(
        conn,
        ta_user["id"],
        sess,
        geofence_inside=inside,
        open_break_cached=ob,
        assigned_geofences_cached=gfs if sess else _MISSING_OP_STATE,
    )
    from backend.category_role_tracking_settings import is_category_role_tracking_enabled

    tracking_enabled = is_category_role_tracking_enabled(conn, tenant_id)
    conn.commit()
    return {
        "session": json_safe(sess),
        "operational": op,
        "clock_hints": clock_hints,
        "category_role_tracking_enabled": tracking_enabled,
    }


@ta_bp.route("/sessions/current", methods=["GET"])
@require_auth
@require_perm("ta.clock")
def sessions_current():
    lat = request.args.get("latitude")
    lng = request.args.get("longitude")
    conn = get_db()
    try:
        payload = _build_sessions_current_payload(conn, g.ta_user, _tenant_id(), lat, lng)
        return jsonify(payload)
    finally:
        conn.close()


_MISSING_OP_STATE = object()


def get_operational_state(
    conn,
    user_id: int,
    sess,
    geofence_inside=None,
    *,
    open_break_cached=_MISSING_OP_STATE,
    assigned_geofences_cached=_MISSING_OP_STATE,
):
    """When caller already loaded open break / geofence list, pass them to skip duplicate queries."""
    clock_gate_exempt = user_clock_in_gate_exempt(conn, user_id)
    geofence_exempt = user_clock_geofence_exempt(conn, user_id)
    # Global TA gate bypass: either exemption should unblock operational gate checks
    # (checkout/clock-driven gating) across the app.
    if clock_gate_exempt or geofence_exempt:
        return {"allowed": True, "reasons": []}

    if not sess:
        return {"allowed": False, "reasons": ["not_clocked_in"]}
    ob = (
        get_open_break(conn, sess["id"])
        if open_break_cached is _MISSING_OP_STATE
        else open_break_cached
    )
    if ob:
        return {"allowed": False, "reasons": ["on_break"]}
    if assigned_geofences_cached is not _MISSING_OP_STATE:
        gfs = assigned_geofences_cached
    else:
        cu = conn.cursor(dictionary=True)
        cu.execute("SELECT organization_id FROM users WHERE id=%s LIMIT 1", (int(user_id),))
        ur = cu.fetchone()
        tid_g = int(ur["organization_id"]) if ur and ur.get("organization_id") is not None else 1
        gfs = effective_clock_geofences(conn, user_id, tid_g)
    if not gfs and not geofence_exempt:
        return {"allowed": False, "reasons": ["no_geofence"]}
    if geofence_inside is False and not geofence_exempt:
        return {"allowed": False, "reasons": ["outside_geofence"]}
    return {"allowed": True, "reasons": []}


@ta_bp.route("/sessions/clock-in", methods=["POST"])
@require_auth
@require_perm("ta.clock")
def clock_in():
    data = request.json or {}
    lat_raw = data.get("latitude")
    lng_raw = data.get("longitude")
    employment_category_id = data.get("employment_category_id")

    lat_f = None
    lng_f = None
    if lat_raw is not None and lng_raw is not None:
        try:
            lat_f = float(lat_raw)
            lng_f = float(lng_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid coordinates"}), 400

    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        u = fetch_user_row(conn, g.ta_user["id"])
        if not u["active"]:
            return jsonify({"error": "User inactive"}), 400
        if u.get("termination_date"):
            return jsonify({"error": "Employment terminated"}), 400

        c.execute(
            "SELECT id FROM shift_sessions WHERE user_id=%s AND status='active'",
            (g.ta_user["id"],),
        )
        if c.fetchone():
            return jsonify({"error": "Already clocked in"}), 400

        exempt = user_clock_geofence_exempt(conn, g.ta_user["id"])
        ui_ci = load_clock_payroll_ui(conn, _tenant_id())
        kiosk = as_bool((ui_ci.get("clock") or {}).get("shared_device_attendance"), False)

        if lat_f is None and not exempt and not kiosk:
            return jsonify({"error": "latitude and longitude required"}), 400

        gfs = effective_clock_geofences(conn, g.ta_user["id"], _tenant_id())
        geofence_id_for_session = None
        if exempt or (kiosk and lat_f is None):
            if gfs:
                geofence_id_for_session = int(gfs[0]["id"])
            else:
                fid = _tenant_fallback_geofence_id(conn, _tenant_id())
                if not fid:
                    return jsonify(
                        {
                            "error": "No active geofence for this organization",
                            "detail": "Add at least one active geofence for this tenant (Payroll / attendance geofence setup — latitude, longitude, radius). "
                            "Until then, clock-in cannot create a shift. If this employee is marked geofence-exempt, a tenant geofence record is still required for reporting.",
                        }
                    ), 400
                geofence_id_for_session = fid
        else:
            if lat_f is None or lng_f is None:
                return jsonify({"error": "latitude and longitude required"}), 400
            if not gfs:
                return jsonify({"error": "Assign at least one geofence before clock-in"}), 400
            inside, dist, matched_gf = user_inside_assigned_geofences(
                conn, g.ta_user["id"], lat_f, lng_f
            )
            if not inside:
                ref = gfs[0]
                return jsonify(
                    {
                        "error": "Outside assigned work geofences",
                        "distance_meters": round(float(dist), 1) if dist is not None else None,
                        "radius_meters": float(ref["radius_meters"]),
                    }
                ), 400
            geofence_id_for_session = int(matched_gf["id"]) if matched_gf else int(gfs[0]["id"])

        if clock_in_blocked_by_expired_documents(conn, g.ta_user["id"], _tenant_id()):
            return jsonify(
                {
                    "error": "Document compliance required",
                    "detail": "An HR document is past due. Update it before clock-in (see HR / compliance).",
                }
            ), 403

        if employment_category_id:
            c.execute(
                """
                SELECT 1 FROM employment_categories
                WHERE id=%s AND organization_id=%s
                """,
                (employment_category_id, _tenant_id()),
            )
            if not c.fetchone():
                return jsonify({"error": "Invalid employment category"}), 400
            c.execute(
                """
                SELECT 1 FROM user_employment_categories
                WHERE user_id=%s AND employment_category_id=%s
                  AND effective_from <= CURDATE()
                  AND (effective_to IS NULL OR effective_to >= CURDATE())
                """,
                (g.ta_user["id"], employment_category_id),
            )
            if not c.fetchone():
                return jsonify({"error": "Invalid employment category for user"}), 400
        else:
            c.execute(
                """
                SELECT employment_category_id FROM user_employment_categories
                WHERE user_id=%s AND effective_from <= CURDATE()
                  AND (effective_to IS NULL OR effective_to >= CURDATE())
                ORDER BY effective_from DESC LIMIT 1
                """,
                (g.ta_user["id"],),
            )
            row = c.fetchone()
            employment_category_id = row["employment_category_id"] if row else None

        now = eastern_now_naive()
        pc_id = get_or_create_payroll_cycle(conn, now, _tenant_id())

        chk_ci = conn.cursor()
        has_plb_ci = table_has_column(chk_ci, "shift_sessions", "personal_laundry_bags")
        started_today_ct = count_shift_sessions_starting_today_est(conn, g.ta_user["id"])
        ask_bags_ci = as_bool(ui_ci.get("clock", {}).get("ask_personal_laundry_bags"), False)
        plb_val = None
        if has_plb_ci:
            if started_today_ct == 0 and ask_bags_ci:
                raw_plb = data.get("personal_laundry_bags")
                try:
                    if raw_plb is None or raw_plb == "":
                        plb_val = 0
                    else:
                        plb_val = max(0, int(raw_plb))
                except (TypeError, ValueError):
                    plb_val = 0
            else:
                plb_val = 0

        c2 = conn.cursor()
        if has_plb_ci:
            c2.execute(
                """
                INSERT INTO shift_sessions (
                  user_id, organization_id, payroll_cycle_id, geofence_id, employment_category_id,
                  clock_in_at, clock_in_lat, clock_in_lng, status, personal_laundry_bags
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'active',%s)
                """,
                (
                    g.ta_user["id"],
                    _tenant_id(),
                    pc_id,
                    geofence_id_for_session,
                    employment_category_id,
                    now,
                    lat_f,
                    lng_f,
                    plb_val,
                ),
            )
        else:
            c2.execute(
                """
                INSERT INTO shift_sessions (
                  user_id, organization_id, payroll_cycle_id, geofence_id, employment_category_id,
                  clock_in_at, clock_in_lat, clock_in_lng, status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'active')
                """,
                (
                    g.ta_user["id"],
                    _tenant_id(),
                    pc_id,
                    geofence_id_for_session,
                    employment_category_id,
                    now,
                    lat_f,
                    lng_f,
                ),
            )
        sid = c2.lastrowid
        from backend.category_role_tracking_settings import is_category_role_tracking_enabled
        from backend.shift_job_tracking import init_session_job_tracking

        tracking_enabled = is_category_role_tracking_enabled(conn, _tenant_id())
        category_id = data.get("category_id")
        role_id = data.get("role_id")
        try:
            category_id = int(category_id) if category_id is not None else None
            role_id = int(role_id) if role_id is not None else None
        except (TypeError, ValueError):
            return jsonify({"error": "category_id and role_id must be integers"}), 400
        if tracking_enabled:
            if not category_id or not role_id:
                conn.rollback()
                return jsonify({"error": "category_id and role_id are required to check in"}), 400
            try:
                init_session_job_tracking(
                    conn,
                    sid,
                    _tenant_id(),
                    g.ta_user["id"],
                    now,
                    category_id=category_id,
                    role_id=role_id,
                )
            except ValueError as e:
                conn.rollback()
                return jsonify({"error": str(e)}), 400
            if data.get("customer_id") not in (None, ""):
                try:
                    from backend.attendance_role_customers import record_customer_choice
                    from backend.shift_job_tracking import get_open_job_segment

                    segment = get_open_job_segment(conn, int(sid)) or {}
                    choice_cursor = conn.cursor(dictionary=True)
                    record_customer_choice(
                        choice_cursor,
                        _tenant_id(),
                        segment.get("id"),
                        int(data.get("customer_id")),
                        int(role_id or 0),
                        category_id=int(category_id) if category_id else None,
                    )
                except (TypeError, ValueError):
                    pass
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            sid,
            "clock_in",
            new={"clock_in_at": now.isoformat(), "geofence_id": geofence_id_for_session},
        )
        conn.commit()
        sess = fetch_session(conn, sid)
        return jsonify(json_safe(sess)), 201
    finally:
        conn.close()


@ta_bp.route("/sessions/clock-out", methods=["POST"])
@require_auth
@require_perm("ta.clock")
def clock_out():
    data = request.json or {}
    lat = data.get("latitude")
    lng = data.get("longitude")
    plb_raw = data.get("personal_laundry_bags")

    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            """
            SELECT * FROM shift_sessions
            WHERE user_id=%s AND status='active' ORDER BY id DESC LIMIT 1
            """,
            (g.ta_user["id"],),
        )
        sess = c.fetchone()
        if not sess:
            return jsonify({"error": "No active session"}), 400

        ui = load_clock_payroll_ui(conn, _tenant_id())
        clock_cfg = ui.get("clock") or {}
        require_inside_co = as_bool(
            clock_cfg.get("clock_out_require_inside_geofence"), True
        )
        kiosk_co = as_bool(clock_cfg.get("shared_device_attendance"), False)
        if require_inside_co and not user_clock_geofence_exempt(conn, g.ta_user["id"]) and not kiosk_co:
            if lat is None or lng is None:
                return jsonify(
                    {
                        "error": "latitude and longitude required",
                        "detail": "Location is required to clock out so we can verify you are at work.",
                    }
                ), 400
            gfs_co = effective_clock_geofences(conn, g.ta_user["id"], _tenant_id())
            if not gfs_co:
                return jsonify({"error": "No geofence assigned"}), 400
            try:
                lat_f = float(lat)
                lng_f = float(lng)
            except (TypeError, ValueError):
                return jsonify({"error": "Invalid coordinates"}), 400
            inside_co, dist_co, _h = user_inside_assigned_geofences(
                conn, g.ta_user["id"], lat_f, lng_f
            )
            if not inside_co:
                ref = gfs_co[0]
                return jsonify(
                    {
                        "error": "Outside assigned work geofences",
                        "distance_meters": round(float(dist_co), 1)
                        if dist_co is not None
                        else None,
                        "radius_meters": float(ref["radius_meters"]),
                        "detail": "Move inside an assigned work area to clock out, or ask an admin to adjust your geofences.",
                    }
                ), 400

        now = eastern_now_naive()
        if get_open_break(conn, sess["id"]):
            from backend.shift_break_ops import close_open_break_at

            # Safe clock-out: close open break at out time (no new role), then finish shift.
            close_open_break_at(conn, int(sess["id"]), now=now)

        br = sum_break_seconds(conn, sess["id"])
        clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
        if not clock_in:
            return jsonify({"error": "Invalid session clock_in"}), 400
        from backend.payroll_et_elapsed import et_wall_elapsed_seconds

        elapsed = et_wall_elapsed_seconds(clock_in, now)
        net = elapsed - br

        plb = None
        if plb_raw is not None and table_has_column(c, "shift_sessions", "personal_laundry_bags"):
            try:
                plb = int(plb_raw)
            except (TypeError, ValueError):
                plb = None

        c2 = conn.cursor()
        if plb is not None and table_has_column(c, "shift_sessions", "personal_laundry_bags"):
            c2.execute(
                """
                UPDATE shift_sessions
                SET clock_out_at=%s, clock_out_lat=%s, clock_out_lng=%s,
                    status='completed', total_break_seconds=%s, net_work_seconds=%s,
                    personal_laundry_bags=%s
                WHERE id=%s
                """,
                (
                    now,
                    float(lat) if lat is not None else None,
                    float(lng) if lng is not None else None,
                    br,
                    net,
                    plb,
                    sess["id"],
                ),
            )
        else:
            c2.execute(
                """
                UPDATE shift_sessions
                SET clock_out_at=%s, clock_out_lat=%s, clock_out_lng=%s,
                    status='completed', total_break_seconds=%s, net_work_seconds=%s
                WHERE id=%s
                """,
                (
                    now,
                    float(lat) if lat is not None else None,
                    float(lng) if lng is not None else None,
                    br,
                    net,
                    sess["id"],
                ),
            )
        from backend.category_role_tracking_settings import is_category_role_tracking_enabled
        from backend.shift_job_tracking import get_open_job_segment, on_manual_clock_out

        had_open_segment = get_open_job_segment(conn, sess["id"]) is not None
        on_manual_clock_out(conn, sess["id"])
        if is_category_role_tracking_enabled(conn, _tenant_id()) and not had_open_segment:
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                sess["id"],
                "checkout_without_task_segment",
                old={"session_id": sess["id"]},
                new={"warning": "No active task segment at checkout"},
                remarks="Category & Role Tracking enabled but no open task segment at checkout",
            )
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            sess["id"],
            "clock_out",
            old={"session_id": sess["id"]},
            new={"clock_out_at": now.isoformat(), "net_work_seconds": net},
        )
        conn.commit()
        out = fetch_session(conn, sess["id"])
        outside_sec = int(out.get("outside_geofence_seconds") or 0) if out else 0
        return jsonify(
            {
                "session": json_safe(out),
                "summary": {
                    "clock_in_at": json_safe(out["clock_in_at"]),
                    "clock_out_at": json_safe(out["clock_out_at"]),
                    "total_break_seconds": br,
                    "net_work_seconds": net,
                    "outside_geofence_seconds": outside_sec,
                    "personal_laundry_bags": out.get("personal_laundry_bags"),
                },
            }
        )
    finally:
        conn.close()


@ta_bp.route("/sessions/break/start", methods=["POST"])
@require_auth
@require_perm("ta.clock")
def break_start():
    conn = get_db()
    try:
        from backend.shift_break_ops import BreakOpError, start_break_on_session

        c = conn.cursor(dictionary=True)
        c.execute(
            """
            SELECT * FROM shift_sessions
            WHERE user_id=%s AND status='active' ORDER BY id DESC LIMIT 1
            """,
            (g.ta_user["id"],),
        )
        sess = c.fetchone()
        if not sess:
            return jsonify({"error": "No active session"}), 400
        try:
            b = start_break_on_session(conn, int(sess["id"]))
            conn.commit()
            return jsonify(json_safe(b)), 201
        except BreakOpError as e:
            conn.rollback()
            return jsonify({"error": e.message, **(e.payload or {})}), e.status
    finally:
        conn.close()


@ta_bp.route("/sessions/break/end", methods=["POST"])
@require_auth
@require_perm("ta.clock")
def break_end():
    """
    End the open break. When Category & Role Tracking is enabled, require a
    category/role selection so resume creates a clear role segment entry.
    """
    data = request.json or {}
    category_id = data.get("category_id")
    role_id = data.get("role_id")
    conn = get_db()
    try:
        from backend.shift_break_ops import BreakOpError, end_break_on_session

        c = conn.cursor(dictionary=True)
        c.execute(
            """
            SELECT * FROM shift_sessions
            WHERE user_id=%s AND status='active' ORDER BY id DESC LIMIT 1
            """,
            (g.ta_user["id"],),
        )
        sess = c.fetchone()
        if not sess:
            return jsonify({"error": "No active session"}), 400

        oid = _tenant_id()
        try:
            row, segment = end_break_on_session(
                conn,
                int(sess["id"]),
                oid,
                int(g.ta_user["id"]),
                category_id=category_id,
                role_id=role_id,
                customer_id=data.get("customer_id"),
                require_role_when_tracking=True,
            )
            conn.commit()
        except BreakOpError as e:
            conn.rollback()
            body = {"error": e.message, **(e.payload or {})}
            return jsonify(body), e.status

        body = json_safe(row) or {}
        if segment:
            body["segment"] = segment
            body["task_tracking"] = {
                "current_display_label": segment.get("employee_display_label")
                or segment.get("display_label")
            }
        return jsonify(body)
    finally:
        conn.close()


# --- Users ---


@ta_bp.route("/users", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings")
def users_list():
    conn = get_db()
    try:
        if payroll_profiles_active(conn):
            _ensure_people_workspace(conn)
        c = conn.cursor(dictionary=True)
        if payroll_profiles_active(conn):
            c.execute(
                """
                SELECT pp.user_id FROM payroll_profiles pp
                JOIN users u ON u.id = pp.user_id
                WHERE u.organization_id = %s
                ORDER BY pp.last_name, pp.first_name
                """,
                (_tenant_id(),),
            )
            out = []
            for row in c.fetchall():
                uid = int(row["user_id"])
                r = fetch_payroll_profile_row(conn, uid)
                if not r:
                    continue
                c2 = conn.cursor(dictionary=True)
                c2.execute(
                    """
                    SELECT GROUP_CONCAT(DISTINCT r.code ORDER BY r.code SEPARATOR ',') AS role_codes
                    FROM user_roles ur JOIN roles r ON r.id = ur.role_id
                    WHERE ur.user_id = %s
                    """,
                    (uid,),
                )
                rc = c2.fetchone() or {}
                r["role_codes"] = rc.get("role_codes")
                try:
                    c2.execute(
                        """
                        SELECT uec.employment_category_id, uec.effective_from, uec.effective_to,
                               ec.code AS category_code, ec.name AS category_name
                        FROM user_employment_categories uec
                        JOIN employment_categories ec ON ec.id = uec.employment_category_id
                        WHERE uec.user_id = %s
                        ORDER BY uec.effective_from DESC, uec.employment_category_id DESC
                        """,
                        (uid,),
                    )
                    r["employment_assignments"] = c2.fetchall() or []
                except mysql.connector.Error:
                    r["employment_assignments"] = []
                try:
                    r["hr_form_lanes"] = infer_user_form_lanes(conn, uid)
                except Exception:
                    r["hr_form_lanes"] = ["employee_w2"]
                r.pop("password_hash", None)
                mask_tax_id_for_api_response(r)
                out.append(r)
            return jsonify([json_safe(r) for r in out])
        c.execute(
            """
            SELECT u.*, r.code AS role_code, r.name AS role_name
            FROM ta_users u JOIN roles r ON r.id = u.role_id
            ORDER BY u.last_name, u.first_name
            """
        )
        rows = c.fetchall()
        for r in rows:
            r.pop("password_hash", None)
        return jsonify([json_safe(r) for r in rows])
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def users_get(user_id):
    conn = get_db()
    try:
        if payroll_profiles_active(conn):
            _ensure_people_workspace(conn)
        c = conn.cursor(dictionary=True)
        if payroll_profiles_active(conn):
            u = fetch_payroll_profile_row(conn, user_id)
            if not u and _ta_user_can_access_payroll_subject(conn, user_id):
                u = ensure_payroll_profile_for_user_id(conn, user_id)
            if not u:
                return jsonify({"error": "Not found"}), 404
            if int(u.get("organization_id") or 1) != _tenant_id():
                return jsonify({"error": "Not found"}), 404
            u.pop("password_hash", None)
            u.pop("attendance_pin_hash", None)
            mask_tax_id_for_api_response(u)
            pid = u.get("rehire_parent_user_id")
            if pid:
                c.execute(
                    """
                    SELECT user_id AS id, employee_id, first_name, last_name, email, active, termination_date
                    FROM payroll_profiles WHERE user_id=%s
                    """,
                    (pid,),
                )
                u["rehire_parent"] = c.fetchone()
                u["rehire_parent_id"] = pid
            else:
                u["rehire_parent"] = None
                u["rehire_parent_id"] = None
            try:
                c.execute(
                    """
                    SELECT user_id AS id, employee_id, first_name, last_name, email, active, hire_date
                    FROM payroll_profiles WHERE rehire_parent_user_id=%s ORDER BY user_id
                    """,
                    (user_id,),
                )
                u["rehire_successors"] = c.fetchall()
            except mysql.connector.Error:
                u["rehire_successors"] = []
        else:
            c.execute(
                """
                SELECT u.*, r.code AS role_code, r.name AS role_name
                FROM ta_users u JOIN roles r ON r.id = u.role_id
                WHERE u.id=%s
                """,
                (user_id,),
            )
            u = c.fetchone()
            if not u:
                return jsonify({"error": "Not found"}), 404
            u.pop("password_hash", None)
            if u.get("rehire_parent_id"):
                c.execute(
                    """
                    SELECT id, employee_id, first_name, last_name, email, active, termination_date
                    FROM ta_users WHERE id=%s
                    """,
                    (u["rehire_parent_id"],),
                )
                u["rehire_parent"] = c.fetchone()
            else:
                u["rehire_parent"] = None
            try:
                c.execute(
                    """
                    SELECT id, employee_id, first_name, last_name, email, active, hire_date
                    FROM ta_users WHERE rehire_parent_id=%s ORDER BY id
                    """,
                    (user_id,),
                )
                u["rehire_successors"] = c.fetchall()
            except mysql.connector.Error:
                u["rehire_successors"] = []
        c.execute(
            "SELECT geofence_id, is_primary FROM user_geofences WHERE user_id=%s",
            (user_id,),
        )
        gfs = c.fetchall()
        u["geofence_ids"] = [g["geofence_id"] for g in gfs]
        primary = next((g["geofence_id"] for g in gfs if g["is_primary"]), None)
        u["primary_geofence_id"] = primary
        from backend.employment_category_history import load_user_employment_assignments

        u["employment_assignments"] = load_user_employment_assignments(conn, user_id)
        if table_exists(c, "user_entity_tags"):
            c.execute(
                """
                SELECT entity_type, entity_key, label
                FROM user_entity_tags
                WHERE user_id=%s
                ORDER BY entity_type, entity_key
                """,
                (user_id,),
            )
            u["entity_tags"] = c.fetchall()
        else:
            u["entity_tags"] = []
        try:
            u["hr_form_lanes"] = infer_user_form_lanes(conn, user_id)
        except Exception:
            u["hr_form_lanes"] = ["employee_w2"]
        return jsonify(json_safe(u))
    finally:
        conn.close()


@ta_bp.route("/users", methods=["POST"])
@require_auth
@require_perm("users.add")
def users_create():
    data = request.json or {}
    conn = get_db()
    try:
        if payroll_profiles_active(conn):
            required = ["washpro_user_id", "first_name", "last_name", "email", "password"]
            for k in required:
                if not data.get(k):
                    return jsonify({"error": f"Missing {k}"}), 400
            wid = int(data["washpro_user_id"])
            ph = hash_password(data["password"])
            c = conn.cursor(dictionary=True)
            c.execute("SELECT id, organization_id FROM users WHERE id=%s", (wid,))
            uw = c.fetchone()
            if not uw:
                return jsonify({"error": "Washpro user not found"}), 404
            if int(uw.get("organization_id") or 1) != _tenant_id():
                return jsonify({"error": "Washpro user is not in your organization"}), 400
            c.execute("SELECT 1 FROM payroll_profiles WHERE user_id=%s", (wid,))
            if c.fetchone():
                return jsonify({"error": "Payroll profile already exists for this user"}), 400
            rp = data.get("rehireParentUserId") or data.get("rehire_parent_user_id")
            if rp in (None, ""):
                rp = None
            else:
                rp = int(rp)
                c.execute(
                    """
                    SELECT pp.user_id FROM payroll_profiles pp
                    JOIN users u ON u.id = pp.user_id
                    WHERE pp.user_id=%s AND u.organization_id=%s
                    """,
                    (rp, _tenant_id()),
                )
                if not c.fetchone():
                    return jsonify({"error": "rehire_parent not found"}), 400
            c2 = conn.cursor()
            c2.execute(
                """
                INSERT INTO payroll_profiles (
                  user_id, employee_id, first_name, last_name, address, email, mobile, itin_ssn,
                  hire_date, termination_date, rehired, active, rehire_parent_user_id, prior_employee_id, password_hash
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    wid,
                    data.get("employee_id"),
                    data["first_name"],
                    data["last_name"],
                    data.get("address"),
                    data["email"].strip().lower(),
                    data.get("mobile"),
                    data.get("itin_ssn"),
                    data.get("hire_date"),
                    data.get("termination_date"),
                    1 if data.get("rehired") else 0,
                    1 if data.get("active", True) else 0,
                    rp,
                    data.get("prior_employee_id"),
                    ph,
                ),
            )
            from backend.hr_workspace_schema import WORKSPACE_PAYROLL_EXTRA_KEYS

            chk = conn.cursor()
            extra_fields = []
            extra_vals = []
            for key in WORKSPACE_PAYROLL_EXTRA_KEYS:
                if key not in data:
                    continue
                if not table_has_column(chk, "payroll_profiles", key):
                    continue
                v = data[key]
                if key == "laundry_experience":
                    if v is None:
                        continue
                    v = 1 if v else 0
                elif key in ("clock_geofence_exempt", "clock_in_gate_exempt"):
                    v = 1 if as_bool(v) else 0
                extra_fields.append(f"{key}=%s")
                extra_vals.append(v)
            if extra_fields:
                c2.execute(
                    f"UPDATE payroll_profiles SET {', '.join(extra_fields)} WHERE user_id=%s",
                    (*extra_vals, wid),
                )
            if data.get("role_id"):
                c2.execute("DELETE FROM user_roles WHERE user_id=%s", (wid,))
                c2.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s,%s)",
                    (wid, int(data["role_id"])),
                )
            write_audit(conn, g.ta_user["id"], "user", wid, "create", new={"email": data["email"]})
            try:
                from backend.employee_mobile_pin_access import (
                    ensure_new_employee_mobile_pin_access,
                )

                c_access = conn.cursor(dictionary=True)
                try:
                    ensure_new_employee_mobile_pin_access(
                        c_access,
                        int(uw.get("organization_id") or _tenant_id()),
                        wid,
                        actor_user_id=int(g.ta_user["id"]),
                    )
                finally:
                    c_access.close()
            except Exception:
                pass
            conn.commit()
            return jsonify({"id": wid}), 201

        required = ["first_name", "last_name", "email", "role_id", "password"]
        for k in required:
            if not data.get(k):
                return jsonify({"error": f"Missing {k}"}), 400

        ph = hash_password(data["password"])
        c = conn.cursor(dictionary=True)
        rp = data.get("rehire_parent_id")
        if rp is not None and str(rp).strip() != "":
            rp = int(rp)
        else:
            rp = None
        if rp is not None:
            c.execute("SELECT id FROM ta_users WHERE id=%s", (rp,))
            if not c.fetchone():
                return jsonify({"error": "rehire_parent_id not found"}), 400
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO ta_users (
              employee_id, first_name, last_name, address, email, mobile, itin_ssn,
              hire_date, termination_date, rehired, active, role_id,
              rehire_parent_id, prior_employee_id, password_hash
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                data.get("employee_id"),
                data["first_name"],
                data["last_name"],
                data.get("address"),
                data["email"].strip().lower(),
                data.get("mobile"),
                data.get("itin_ssn"),
                data.get("hire_date"),
                data.get("termination_date"),
                1 if data.get("rehired") else 0,
                1 if data.get("active", True) else 0,
                int(data["role_id"]),
                rp,
                data.get("prior_employee_id"),
                ph,
            ),
        )
        uid = c.lastrowid
        write_audit(conn, g.ta_user["id"], "user", uid, "create", new={"email": data["email"]})
        conn.commit()
        return jsonify({"id": uid}), 201
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>", methods=["PUT"])
@require_auth
@require_perm("users.edit")
def users_update(user_id):
    data = request.json or {}
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if payroll_profiles_active(conn):
            c.execute("SELECT * FROM payroll_profiles WHERE user_id=%s", (user_id,))
            old = c.fetchone()
            if not old:
                if not _user_belongs_to_tenant(conn, user_id):
                    return jsonify({"error": "Not found"}), 404
                if not ensure_payroll_profile_for_user_id(conn, user_id):
                    return jsonify({"error": "Not found"}), 404
                c.execute("SELECT * FROM payroll_profiles WHERE user_id=%s", (user_id,))
                old = c.fetchone()
            if not old:
                return jsonify({"error": "Not found"}), 404
            if not _user_belongs_to_tenant(conn, user_id):
                return jsonify({"error": "Not found"}), 404

            fields = []
            vals = []
            mapping = [
                ("employee_id", "employee_id"),
                ("first_name", "first_name"),
                ("last_name", "last_name"),
                ("address", "address"),
                ("email", "email"),
                ("mobile", "mobile"),
                ("itin_ssn", "itin_ssn"),
                ("hire_date", "hire_date"),
                ("termination_date", "termination_date"),
                ("rehired", "rehired"),
                ("active", "active"),
                ("prior_employee_id", "prior_employee_id"),
            ]
            chk = conn.cursor()
            from backend.hr_workspace_schema import WORKSPACE_PAYROLL_EXTRA_KEYS

            for key in WORKSPACE_PAYROLL_EXTRA_KEYS:
                if key not in data:
                    continue
                if not table_has_column(chk, "payroll_profiles", key):
                    continue
                v = data[key]
                if key == "laundry_experience":
                    if v is None:
                        continue
                    v = 1 if v else 0
                elif key in ("clock_geofence_exempt", "clock_in_gate_exempt"):
                    v = 1 if as_bool(v) else 0
                fields.append(f"{key}=%s")
                vals.append(v)
            for json_k, col in mapping:
                if json_k in data:
                    if col == "itin_ssn":
                        v = data.get(json_k)
                        if v in (None, ""):
                            continue
                        v = re.sub(r"\D", "", str(v))[:9]
                        if len(v) != 9:
                            return jsonify({"error": "SSN/ITIN must be 9 digits"}), 400
                    else:
                        v = data[json_k]
                    if col in ("rehired", "active"):
                        v = 1 if v else 0
                    fields.append(f"{col}=%s")
                    vals.append(v)
            if "rehire_parent_id" in data:
                v = data["rehire_parent_id"]
                if v in (None, ""):
                    v = None
                else:
                    v = int(v)
                if v is not None and v == user_id:
                    return jsonify({"error": "rehire parent cannot be the same user"}), 400
                if v is not None:
                    c.execute(
                        """
                        SELECT pp.user_id FROM payroll_profiles pp
                        JOIN users u ON u.id = pp.user_id
                        WHERE pp.user_id=%s AND u.organization_id=%s
                        """,
                        (v, _tenant_id()),
                    )
                    if not c.fetchone():
                        return jsonify({"error": "rehire_parent not found"}), 400
                fields.append("rehire_parent_user_id=%s")
                vals.append(v)
            if data.get("password"):
                fields.append("password_hash=%s")
                vals.append(hash_password(data["password"]))

            if "attendance_pin" in data and table_has_column(chk, "payroll_profiles", "attendance_pin_hash"):
                ap_raw = data.get("attendance_pin")
                has_pin_last4 = table_has_column(chk, "payroll_profiles", "attendance_pin_last4")
                if ap_raw in (None, ""):
                    fields.append("attendance_pin_hash=%s")
                    vals.append(None)
                    if has_pin_last4:
                        fields.append("attendance_pin_last4=%s")
                        vals.append(None)
                else:
                    ps = str(ap_raw).strip()
                    if not ps.isdigit() or len(ps) < 4 or len(ps) > 10:
                        return jsonify({"error": "Attendance PIN must be 4–10 digits"}), 400
                    pin_last4 = ps[-4:] if len(ps) >= 4 else ps
                    c_chk = conn.cursor(dictionary=True)
                    if has_pin_last4 and len(pin_last4) == 4:
                        c_chk.execute(
                            """
                            SELECT pp.user_id, pp.attendance_pin_hash
                            FROM payroll_profiles pp
                            JOIN users u ON u.id = pp.user_id
                            WHERE u.organization_id = %s AND pp.user_id != %s
                              AND pp.attendance_pin_hash IS NOT NULL
                              AND pp.attendance_pin_last4 = %s
                            """,
                            (_tenant_id(), user_id, pin_last4),
                        )
                    else:
                        c_chk.execute(
                            """
                            SELECT pp.user_id, pp.attendance_pin_hash
                            FROM payroll_profiles pp
                            JOIN users u ON u.id = pp.user_id
                            WHERE u.organization_id = %s AND pp.user_id != %s AND pp.attendance_pin_hash IS NOT NULL
                            """,
                            (_tenant_id(), user_id),
                        )
                    for ow in c_chk.fetchall() or []:
                        h = ow.get("attendance_pin_hash")
                        if h and verify_password(str(h), ps):
                            return jsonify(
                                {"error": "That PIN is already assigned to another employee in this organization"}
                            ), 400
                    fields.append("attendance_pin_hash=%s")
                    vals.append(hash_password(ps))
                    if has_pin_last4:
                        fields.append("attendance_pin_last4=%s")
                        vals.append(pin_last4)
                    # New / first PIN after cutover: explicit all-false Mobile
                    # PIN Access row, without overwriting existing grants.
                    try:
                        from backend.employee_mobile_pin_access import (
                            ensure_new_employee_mobile_pin_access,
                        )

                        c_access = conn.cursor(dictionary=True)
                        try:
                            ensure_new_employee_mobile_pin_access(
                                c_access,
                                _tenant_id(),
                                int(user_id),
                                actor_user_id=int(g.ta_user["id"]),
                            )
                        finally:
                            c_access.close()
                    except Exception:
                        pass

            if fields:
                vals.append(user_id)
                c2 = conn.cursor()
                c2.execute(f"UPDATE payroll_profiles SET {', '.join(fields)} WHERE user_id=%s", vals)
            future_schedule = None
            if "termination_date" in data or "active" in data:
                try:
                    from backend.payroll_schedule import apply_employment_end_to_schedule

                    employment_end = apply_employment_end_to_schedule(
                        conn,
                        _tenant_id(),
                        int(user_id),
                        active=data.get("active"),
                        termination_date=data.get("termination_date"),
                        active_provided="active" in data,
                        termination_provided="termination_date" in data,
                        release_future_assignments=False,
                    )
                    future_schedule = employment_end.get("future_schedule")
                except Exception:
                    current_app.logger.exception("employment end preview failed")
                    conn.rollback()
                    raise
            if "role_id" in data and data["role_id"] is not None:
                c.execute("DELETE FROM user_roles WHERE user_id=%s", (user_id,))
                c.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s,%s)",
                    (user_id, int(data["role_id"])),
                )
            write_audit(
                conn,
                g.ta_user["id"],
                "user",
                user_id,
                "update",
                old={"id": old["user_id"]},
                new=redact_profile_audit(data),
            )
            try:
                from backend.push_devices import sync_account_change

                sync_account_change(c, organization_id=_tenant_id(), user_id=user_id, changed=data)
            except Exception as exc:
                current_app.logger.error(
                    "push device sync skipped error_type=%s",
                    type(exc).__name__,
                )
            conn.commit()
            return jsonify({"ok": True, "future_schedule": future_schedule})

        c.execute("SELECT * FROM ta_users WHERE id=%s", (user_id,))
        old = c.fetchone()
        if not old:
            return jsonify({"error": "Not found"}), 404

        fields = []
        vals = []
        mapping = [
            ("employee_id", "employee_id"),
            ("first_name", "first_name"),
            ("last_name", "last_name"),
            ("address", "address"),
            ("email", "email"),
            ("mobile", "mobile"),
            ("itin_ssn", "itin_ssn"),
            ("hire_date", "hire_date"),
            ("termination_date", "termination_date"),
            ("rehired", "rehired"),
            ("active", "active"),
            ("role_id", "role_id"),
            ("prior_employee_id", "prior_employee_id"),
        ]
        for json_k, col in mapping:
            if json_k in data:
                v = data[json_k]
                if col in ("rehired", "active"):
                    v = 1 if v else 0
                fields.append(f"{col}=%s")
                vals.append(v)
        if "rehire_parent_id" in data:
            v = data["rehire_parent_id"]
            if v in (None, ""):
                v = None
            else:
                v = int(v)
            if v is not None and v == user_id:
                return jsonify({"error": "rehire_parent_id cannot be the same user"}), 400
            if v is not None:
                c.execute("SELECT id FROM ta_users WHERE id=%s", (v,))
                if not c.fetchone():
                    return jsonify({"error": "rehire_parent_id not found"}), 400
            fields.append("rehire_parent_id=%s")
            vals.append(v)
        if data.get("password"):
            fields.append("password_hash=%s")
            vals.append(hash_password(data["password"]))

        if fields:
            vals.append(user_id)
            c2 = conn.cursor()
            c2.execute(f"UPDATE ta_users SET {', '.join(fields)} WHERE id=%s", vals)
        write_audit(
            conn,
            g.ta_user["id"],
            "user",
            user_id,
            "update",
            old={"id": old["id"]},
            new=redact_profile_audit(data),
        )
        try:
            from backend.push_devices import sync_account_change

            sync_account_change(c, organization_id=_tenant_id(), user_id=user_id, changed=data)
        except Exception as exc:
            current_app.logger.error(
                "push device sync skipped error_type=%s",
                type(exc).__name__,
            )
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return profile_save_failure("payroll", exc)
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/release-future-schedule", methods=["POST"])
@require_auth
@require_perm("users.edit")
def users_release_future_schedule(user_id):
    """Remove one employee's future shifts and tasks after an explicit confirmation."""
    conn = get_db()
    c = conn.cursor(dictionary=True)
    try:
        body = request.get_json(silent=True) or {}
        if body.get("confirm") is not True:
            return jsonify({"error": "Confirm the effective date before removing future assignments."}), 400
        try:
            as_of = date.fromisoformat(str(body.get("effective_date") or "")[:10])
        except ValueError:
            return jsonify({"error": "Confirm the effective date before removing future assignments."}), 400
        c.execute(
            "SELECT id FROM users WHERE id=%s AND organization_id=%s",
            (int(user_id), _tenant_id()),
        )
        if not c.fetchone():
            return jsonify({"error": "Not found"}), 404
        from backend.payroll_schedule import release_future_assignments_for_user

        result = release_future_assignments_for_user(conn, _tenant_id(), int(user_id), as_of=as_of)
        write_audit(
            conn,
            g.ta_user["id"],
            "user",
            user_id,
            "release_future_schedule",
            new={"effective_date": as_of.isoformat(), "confirm": True},
        )
        conn.commit()
        return jsonify({"ok": True, **result})
    except Exception:
        conn.rollback()
        current_app.logger.exception("future schedule release failed")
        raise
    finally:
        c.close()
        conn.close()


@ta_bp.route("/users/<int:user_id>", methods=["DELETE"])
@require_auth
@require_perm("users.edit")
def users_delete_payroll_profile(user_id):
    """Unified payroll: delete payroll_profiles row for this Washpro user id (login remains). Legacy: delete ta_users row."""
    conn = get_db()
    try:
        if payroll_profiles_active(conn):
            if not _user_belongs_to_tenant(conn, user_id):
                return jsonify({"error": "Not found"}), 404
            c = conn.cursor(dictionary=True)
            c.execute("SELECT user_id FROM payroll_profiles WHERE user_id=%s", (user_id,))
            if not c.fetchone():
                return jsonify({"error": "No payroll profile for this user"}), 404
            c2 = conn.cursor()
            c2.execute("DELETE FROM payroll_profiles WHERE user_id=%s", (user_id,))
            write_audit(
                conn,
                g.ta_user["id"],
                "user",
                user_id,
                "payroll_profile_delete",
                old={"user_id": user_id},
            )
            conn.commit()
            return jsonify({"ok": True})

        c = conn.cursor(dictionary=True)
        c.execute("SELECT id FROM ta_users WHERE id=%s", (user_id,))
        if not c.fetchone():
            return jsonify({"error": "Not found"}), 404
        c2 = conn.cursor()
        c2.execute("DELETE FROM ta_users WHERE id=%s", (user_id,))
        write_audit(conn, g.ta_user["id"], "user", user_id, "delete", old={"id": user_id})
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/geofences", methods=["PUT"])
@require_auth
@require_perm("users.edit")
def user_geofences(user_id):
    data = request.json or {}
    ids = data.get("geofence_ids") or []
    primary_id = data.get("primary_geofence_id")

    conn = get_db()
    try:
        if payroll_profiles_active(conn) and not _user_belongs_to_tenant(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        c = conn.cursor()
        for gid in ids:
            c.execute(
                "SELECT 1 FROM geofences WHERE id=%s AND organization_id=%s",
                (int(gid), _tenant_id()),
            )
            if not c.fetchone():
                return jsonify({"error": "Invalid geofence"}), 400
        c.execute("DELETE FROM user_geofences WHERE user_id=%s", (user_id,))
        for gid in ids:
            gid_int = int(gid)
            is_p = (
                1
                if primary_id is not None and gid_int == int(primary_id)
                else 0
            )
            c.execute(
                "INSERT INTO user_geofences (user_id, geofence_id, is_primary) VALUES (%s,%s,%s)",
                (user_id, gid_int, is_p),
            )
        write_audit(
            conn,
            g.ta_user["id"],
            "user_geofences",
            user_id,
            "replace",
            new={"geofence_ids": ids, "primary": primary_id},
        )
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return profile_save_failure("geofences", exc)
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/employment-categories", methods=["PUT"])
@require_auth
@require_perm("users.edit")
def user_employment_cats(user_id):
    data = request.json or {}
    rows = data.get("assignments") or []
    conn = get_db()
    try:
        if payroll_profiles_active(conn) and not _user_belongs_to_tenant(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        from backend.employment_category_history import (
            load_user_employment_assignments,
            validate_employment_assignments,
        )

        existing = load_user_employment_assignments(conn, user_id)
        try:
            validate_employment_assignments(conn, rows, existing_rows=existing)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        c = conn.cursor()
        for r in rows:
            cid = int(r["employment_category_id"])
            c.execute(
                "SELECT 1 FROM employment_categories WHERE id=%s AND organization_id=%s",
                (cid, _tenant_id()),
            )
            if not c.fetchone():
                return jsonify({"error": "Invalid employment category"}), 400
        c.execute("DELETE FROM user_employment_categories WHERE user_id=%s", (user_id,))
        for r in rows:
            start = r.get("effective_from")
            if not start:
                return jsonify({"error": "Each employment category period needs a start date."}), 400
            c.execute(
                """
                INSERT INTO user_employment_categories (user_id, employment_category_id, effective_from, effective_to)
                VALUES (%s,%s,%s,%s)
                """,
                (
                    user_id,
                    int(r["employment_category_id"]),
                    start,
                    r.get("effective_to") or None,
                ),
            )
        saved = json_safe(load_user_employment_assignments(conn, user_id))
        conn.commit()
        return jsonify({"ok": True, "assignments": saved})
    except HTTPException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return profile_save_failure("employment", exc)
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/convert-tryout", methods=["POST"])
@require_auth
@require_perm("users.edit")
def user_convert_tryout(user_id):
    data = request.json or {}
    conn = get_db()
    try:
        if payroll_profiles_active(conn) and not _user_belongs_to_tenant(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        from backend.employment_category_history import convert_tryout

        try:
            assignments = convert_tryout(
                conn,
                user_id,
                _tenant_id(),
                new_category_id=int(data.get("employment_category_id") or 0),
                start_date=str(data.get("start_date") or ""),
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return jsonify({"ok": True, "assignments": assignments})
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/entity-tags", methods=["GET", "PUT"])
@require_auth
def user_entity_tags_api(user_id):
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if not table_exists(c, "user_entity_tags"):
            if request.method == "GET":
                return jsonify({"tags": []})
            return jsonify({"ok": True})
        if not table_has_column(c, "users", "organization_id") or not _user_belongs_to_tenant(
            conn, user_id
        ):
            return jsonify({"error": "Not found"}), 404
        if request.method == "GET":
            if not user_has_perm(conn, g.ta_user["id"], "users.view"):
                return jsonify({"error": "Forbidden"}), 403
            c.execute(
                """
                SELECT entity_type, entity_key, label
                FROM user_entity_tags
                WHERE user_id=%s
                ORDER BY entity_type, entity_key
                """,
                (user_id,),
            )
            return jsonify({"tags": c.fetchall() or []})
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        data = request.json or {}
        tags = data.get("tags")
        if not isinstance(tags, list):
            return jsonify({"error": "tags array required"}), 400
        c2 = conn.cursor(dictionary=True)
        c2.execute(
            "SELECT organization_id FROM users WHERE id=%s LIMIT 1",
            (int(user_id),),
        )
        urow = c2.fetchone()
        if not urow:
            return jsonify({"error": "Not found"}), 404
        oid = int(urow.get("organization_id") or 1)
        c.execute("DELETE FROM user_entity_tags WHERE user_id=%s", (user_id,))
        for t in tags:
            if not isinstance(t, dict):
                continue
            et = str(t.get("entity_type") or "").strip()[:64]
            ek = str(t.get("entity_key") or "").strip()[:128]
            if not et or not ek:
                return jsonify({"error": "Each tag needs entity_type and entity_key"}), 400
            lab = str(t.get("label") or "").strip()[:255] or None
            c.execute(
                """
                INSERT INTO user_entity_tags (organization_id, user_id, entity_type, entity_key, label)
                VALUES (%s,%s,%s,%s,%s)
                """,
                (oid, int(user_id), et, ek, lab),
            )
        write_audit(conn, g.ta_user["id"], "user_entity_tags", user_id, "replace", new={"tags": tags})
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# --- HR compliance (extended profile + I-9 prefill) ---


@ta_bp.route("/org/hr-employer-settings", methods=["GET", "PUT"])
@require_auth
def org_hr_employer_settings():
    conn = get_db()
    try:
        oid = _tenant_id()
        if request.method == "GET":
            if not user_has_perm(conn, g.ta_user["id"], "users.view"):
                return jsonify({"error": "Forbidden"}), 403
            return jsonify(fetch_hr_org_settings(conn, oid))
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        data = request.json or {}
        for src, sk in (
            ("employer_name", "hr_employer_legal_name"),
            ("employer_address", "hr_employer_address"),
            ("employer_ein", "hr_employer_ein"),
        ):
            if src in data:
                set_setting(conn, oid, sk, (data.get(src) or "").strip())
        write_audit(
            conn,
            g.ta_user["id"],
            "system_settings",
            oid,
            "hr_employer",
            new={k: data.get(k) for k in ("employer_name", "employer_address", "employer_ein") if k in data},
        )
        conn.commit()
        return jsonify(fetch_hr_org_settings(conn, oid))
    finally:
        conn.close()


@ta_bp.route("/org/tax-form-year-settings", methods=["GET", "PUT"])
@require_auth
def org_tax_form_year_settings():
    """W-4 Step 3 credit amounts by tax year (maintainable per tenant)."""
    from decimal import Decimal

    from backend.tax_form_year_settings import (
        ensure_tax_form_year_settings_table,
        fetch_w4_year_settings,
        upsert_w4_year_settings,
    )

    conn = get_db()
    try:
        oid = _tenant_id()
        cur = conn.cursor()
        ensure_tax_form_year_settings_table(cur)
        if request.method == "GET":
            if not (
                user_has_perm(conn, g.ta_user["id"], "users.view")
                or user_has_perm(conn, g.ta_user["id"], "users.edit")
            ):
                return jsonify({"error": "Forbidden"}), 403
            try:
                tax_year = int(request.args.get("tax_year") or date.today().year)
            except (TypeError, ValueError):
                tax_year = date.today().year
            row = fetch_w4_year_settings(conn, oid, tax_year)
            safe = {}
            for k, v in row.items():
                if isinstance(v, Decimal):
                    safe[k] = float(v)
                elif hasattr(v, "isoformat"):
                    safe[k] = v.isoformat()
                else:
                    safe[k] = v
            return jsonify({"settings": safe, "tax_year": tax_year})
        if not user_has_perm(conn, g.ta_user["id"], "ta.settings"):
            return jsonify({"error": "Forbidden"}), 403
        data = request.get_json(silent=True) or {}
        row = upsert_w4_year_settings(conn, oid, data)
        conn.commit()
        safe = {}
        for k, v in row.items():
            if isinstance(v, Decimal):
                safe[k] = float(v)
            elif hasattr(v, "isoformat"):
                safe[k] = v.isoformat()
            else:
                safe[k] = v
        return jsonify({"settings": safe})
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/hr-profile", methods=["GET", "PUT"])
@require_auth
def user_hr_profile(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify(
                {"error": "HR profile requires unified payroll (payroll_profiles). Run payroll_unify_to_users_v1.sql"}
            ), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u and _ta_user_can_access_payroll_subject(conn, user_id):
            u = ensure_payroll_profile_for_user_id(conn, user_id)
        if not u:
            return jsonify(
                {
                    "error": "No payroll profile for this user. Add or migrate the employee in People first.",
                }
            ), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        cur = conn.cursor()
        ensure_hr_extended_profiles_table(cur)
        if request.method == "GET":
            # Editors need HR JSON (work_json.w4, i9, etc.) even when they lack users.view.
            if not (
                user_has_perm(conn, g.ta_user["id"], "users.view")
                or user_has_perm(conn, g.ta_user["id"], "users.edit")
            ):
                return jsonify({"error": "Forbidden"}), 403
            return jsonify(get_merged_hr_profile(conn, user_id, u))
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        try:
            body = request.get_json(force=True)
            if body is None:
                body = {}
        except Exception:
            return jsonify({"error": "Invalid JSON body"}), 400
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body must be an object"}), 400
        if "date_of_birth" in body and body.get("date_of_birth") not in (None, ""):
            dob_s = str(body.get("date_of_birth")).strip()[:10]
            if len(dob_s) == 10 and dob_s >= date.today().isoformat():
                return jsonify({"error": "date_of_birth must be before today"}), 400
        oid = int(u.get("organization_id") or _tenant_id())
        from backend.w4_step3_compute import patch_work_json_w4_compliance

        if isinstance(body.get("work_json"), dict):
            body = dict(body)
            body["work_json"] = patch_work_json_w4_compliance(
                conn, oid, body["work_json"], int(g.ta_user["id"])
            )
        hr_out = upsert_hr_extended_profile(conn, user_id, oid, body)
        try:
            write_audit(
                conn,
                g.ta_user["id"],
                "hr_extended_profiles",
                user_id,
                "update",
                new=redact_profile_audit(body),
            )
        except Exception as exc:
            current_app.logger.error(
                "hr profile audit skipped error_type=%s",
                type(exc).__name__,
            )
        conn.commit()
        u2 = fetch_payroll_profile_row(conn, user_id)
        merged = get_merged_hr_profile(conn, user_id, u2 or u)
        merged["hr"] = hr_out
        return jsonify(merged)
    except HTTPException:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return profile_save_failure("hr", exc)
    finally:
        conn.close()


def _hr_form_safe_id(raw: str) -> Optional[str]:
    s = (raw or "").strip().lower()
    if re.match(r"^[a-z][a-z0-9_]{0,63}$", s):
        return s
    return None


@ta_bp.route("/users/<int:user_id>/hr-forms/inventory", methods=["GET"])
@require_auth
def user_hr_forms_inventory(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR forms require unified payroll"}), 503
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        return jsonify(build_hr_forms_inventory(conn, user_id))
    finally:
        conn.close()


@ta_bp.route("/hr-forms/org-summary", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def hr_forms_org_summary():
    """One row per payroll profile: lanes + form count (Documents & Evidence center)."""
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify([])
        _ensure_people_workspace(conn)
        c = conn.cursor()
        c.execute(
            """
            SELECT pp.user_id FROM payroll_profiles pp
            JOIN users u ON u.id = pp.user_id
            WHERE u.organization_id=%s
            ORDER BY pp.last_name, pp.first_name
            """,
            (_tenant_id(),),
        )
        out = []
        for row in c.fetchall():
            uid = int(row[0])
            if not _ta_user_can_access_payroll_subject(conn, uid):
                continue
            inv = build_hr_forms_inventory(conn, uid)
            prow = fetch_payroll_profile_row(conn, uid)
            nm = f"{(prow or {}).get('first_name') or ''} {(prow or {}).get('last_name') or ''}".strip()
            out.append(
                {
                    "user_id": uid,
                    "employee_id": (prow or {}).get("employee_id"),
                    "name": nm,
                    "email": (prow or {}).get("email"),
                    "lanes_detected": inv.get("lanes_detected") or [],
                    "forms_count": len(inv.get("forms") or []),
                }
            )
        return jsonify(out)
    finally:
        conn.close()


@ta_bp.route("/documents/org-records", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def documents_org_records():
    """
    Flat list of employee_document_records for the tenant (Documents & Evidence center).
    """
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"items": [], "reminder_days_before": 14})
        ensure_document_compliance_tables(conn.cursor())
        oid = _tenant_id()
        pol = get_document_compliance_policy(conn, oid)
        raw = list_organization_document_records(conn, oid)
        out = []
        for r in raw:
            uid = int(r.get("user_id") or 0)
            if uid and not _ta_user_can_access_payroll_subject(conn, uid):
                continue
            out.append(r)
        return jsonify(
            {
                "items": json_safe(out),
                "reminder_days_before": int(pol.get("reminder_days_before") or 14),
            }
        )
    finally:
        conn.close()


@ta_bp.route("/documents/org-records/export-zip", methods=["POST"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def documents_org_records_export_zip():
    """Download a ZIP of http(s) files linked from selected document records (file_uri + evidence_uri)."""
    body = request.get_json(silent=True) or {}
    ids = body.get("record_ids")
    if not isinstance(ids, list) or not ids:
        return jsonify({"error": "record_ids (non-empty list) is required"}), 400
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR documents require unified payroll"}), 503
        ensure_document_compliance_tables(conn.cursor())
        oid = _tenant_id()
        rows = fetch_organization_document_records_by_ids(conn, oid, ids)
        allowed: list[dict] = []
        for r in rows:
            uid = int(r.get("user_id") or 0)
            if uid and _ta_user_can_access_payroll_subject(conn, uid):
                allowed.append(r)
        if not allowed:
            return jsonify({"error": "No matching records for export"}), 404
        blob = build_document_records_export_zip(allowed)
        stamp = datetime.utcnow().strftime("%Y%m%d-%H%M")
        return send_file(
            BytesIO(blob),
            mimetype="application/zip",
            as_attachment=True,
            download_name=f"document-evidence-{oid}-{stamp}.zip",
        )
    finally:
        conn.close()


def _hr_form_wants_json_payload() -> bool:
    """Browser downloads send Accept: application/json (no format= query — avoids WAF false positives)."""
    if (request.args.get("format") or "").strip().lower() == "json":
        return True
    if (request.headers.get("X-Hr-Form-Format") or "").strip().lower() == "json":
        return True
    accept = (request.headers.get("Accept") or "").lower()
    return "application/json" in accept and "application/pdf" not in accept


def _hr_form_file_response(data: bytes, filename: str, mimetype: str = "application/pdf"):
    """JSON base64 avoids cross-origin blob/CORS issues in the browser; default is raw PDF."""
    if _hr_form_wants_json_payload():
        return jsonify(
            {
                "filename": filename,
                "content_type": mimetype,
                "data_base64": base64.b64encode(data).decode("ascii"),
            }
        )
    return Response(
        data,
        mimetype=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@ta_bp.route("/users/<int:user_id>/hr-forms/<form_id>", methods=["GET", "POST"])
@require_auth
def user_hr_form_deliver(user_id, form_id):
    """Download one form: AcroForm prefill for I-9, W-4, W-9 (en/es); else serve official/internal file as-is."""
    fid = _hr_form_safe_id(form_id)
    if not fid:
        return jsonify({"error": "Invalid form"}), 400
    body = request.get_json(silent=True) if request.method == "POST" else {}
    if not isinstance(body, dict):
        body = {}
    locale = str(body.get("locale") or request.args.get("locale") or "en").lower()
    if locale not in ("en", "es", "bilingual"):
        return jsonify({"error": "Invalid locale"}), 400

    conn = get_db()
    try:
        return _user_hr_form_deliver_impl(conn, user_id, fid, locale)
    except Exception:
        current_app.logger.exception("hr form deliver failed user_id=%s form=%s", user_id, fid)
        return jsonify({"error": "Form download failed on the server. Try again or contact support."}), 500
    finally:
        conn.close()


def _user_hr_form_deliver_impl(conn, user_id: int, fid: str, locale: str):
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR forms require unified payroll"}), 503
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify(
                {"error": "No payroll profile for this user. Add or migrate the employee in People first."}
            ), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404

        fdef = get_form_def(fid)
        if not fdef:
            return jsonify({"error": "Unknown form"}), 404
        allowed_lanes = infer_user_form_lanes(conn, user_id)
        lane = fdef.get("lane")
        if lane and lane not in allowed_lanes:
            return jsonify({"error": "This form is not part of this worker's assigned packet."}), 404

        oid_hub = int(u.get("organization_id") or _tenant_id())

        def _record_hub_download(download_name: str) -> None:
            try:
                upsert_generated_hr_form_record(
                    conn,
                    oid_hub,
                    int(user_id),
                    int(g.ta_user["id"]),
                    document_code=fid,
                    document_name=str(fdef.get("title") or fid),
                    form_locale=locale,
                    download_filename=download_name,
                )
            except Exception:
                current_app.logger.exception("upsert generated document record failed")

        if fdef.get("fill_strategy") in ("docx_template", "reference_pdf"):
            from backend.hr_internal_reference_pdf import internal_form_reference_pdf_bytes

            org_hub = fetch_hr_org_settings(conn, oid_hub)
            pdf = internal_form_reference_pdf_bytes(
                str(fdef.get("title") or fid),
                form_id=fid,
                locale=locale,
                worker=u,
                org_name=str(org_hub.get("employer_name") or ""),
                org_address=str(org_hub.get("employer_address") or ""),
            )
            fn = f"{fid}_{locale}_reference.pdf"
            _record_hub_download(fn)
            return _hr_form_file_response(pdf, fn)

        path = resolve_form_asset_path(fid, locale)
        if not path:
            return jsonify({"error": f"Template not found for {fid} ({locale}). See backend/hr_forms/catalog.json."}), 503

        ext = os.path.splitext(path)[1].lower() or ".pdf"
        dl = f"{fid}_{locale}{ext}"

        if fid == "uscis_i9" and locale in ("en", "es"):
            cur = conn.cursor()
            ensure_hr_extended_profiles_table(cur)
            c = conn.cursor(dictionary=True)
            c.execute("SELECT * FROM hr_extended_profiles WHERE user_id=%s LIMIT 1", (user_id,))
            hr = c.fetchone()
            oid = int(u.get("organization_id") or _tenant_id())
            org = fetch_hr_org_settings(conn, oid)
            if locale == "en":
                vals = build_i9_field_values(
                    u,
                    hr,
                    org.get("employer_name") or "",
                    org.get("employer_address") or "",
                )
            else:
                vals = build_i9_field_values_es(
                    u,
                    hr,
                    org.get("employer_name") or "",
                    org.get("employer_address") or "",
                )
            try:
                pdf = fill_i9_pdf_bytes(path, vals)
            except RuntimeError as e:
                return jsonify({"error": str(e)}), 503
            ln = (u.get("last_name") or "user").replace("/", "-")[:40]
            fn = f"i9-prefill-{locale}-{ln}-{user_id}.pdf"
            _record_hub_download(fn)
            return _hr_form_file_response(pdf, fn)

        if fid in ("irs_w4", "irs_w9", "ny_it2104") and locale in ("en", "es"):
            cur = conn.cursor()
            ensure_hr_extended_profiles_table(cur)
            c = conn.cursor(dictionary=True)
            c.execute("SELECT * FROM hr_extended_profiles WHERE user_id=%s LIMIT 1", (user_id,))
            hr = c.fetchone()
            work = work_json_from_hr_row(hr)
            try:
                if fid == "irs_w4":
                    oid_w4 = int(u.get("organization_id") or _tenant_id())
                    org_w4 = fetch_hr_org_settings(conn, oid_w4)
                    vals = build_irs_w4_field_values(
                        u, hr, work, locale, template_path=path, org=org_w4
                    )
                elif fid == "irs_w9":
                    vals = build_irs_w9_field_values(u, work, locale, hr_row=hr)
                else:
                    vals = build_ny_it2104_field_values(u, work, hr_row=hr)
                pdf = fill_acroform_pdf_bytes(path, vals)
            except Exception as e:
                return jsonify({"error": f"PDF fill failed: {e}"}), 503
            fn = f"{fid}-prefill-{locale}-{user_id}.pdf"
            _record_hub_download(fn)
            return _hr_form_file_response(pdf, fn)

        mime = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if ext == ".docx"
            else "application/pdf"
        )
        _record_hub_download(dl)
        if _hr_form_wants_json_payload():
            return _hr_form_file_response(Path(path).read_bytes(), dl, mimetype=mime)
        return send_file(path, mimetype=mime, as_attachment=True, download_name=dl)
    except Exception:
        current_app.logger.exception("hr form deliver impl failed user_id=%s form=%s", user_id, fid)
        return jsonify({"error": "Form download failed on the server. Try again or contact support."}), 500


@ta_bp.route("/users/<int:user_id>/hr-forms/i9", methods=["GET", "POST"])
@require_auth
def user_hr_form_i9(user_id):
    """Backward-compatible I-9 download: English and Spanish AcroForm prefill (see build_i9_field_values / _es)."""
    body = request.get_json(silent=True) if request.method == "POST" else {}
    if not isinstance(body, dict):
        body = {}
    locale = str(body.get("locale") or request.args.get("locale") or "en").lower()
    if locale not in ("en", "es"):
        locale = "en"
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR forms require unified payroll"}), 503
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify(
                {
                    "error": "No payroll profile for this user. Add or migrate the employee in People first.",
                }
            ), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        allowed_lanes = infer_user_form_lanes(conn, user_id)
        if "employee_w2" not in allowed_lanes:
            return jsonify({"error": "I-9 applies to this worker's W-2 packet only."}), 404
        cur = conn.cursor()
        ensure_hr_extended_profiles_table(cur)
        c = conn.cursor(dictionary=True)
        c.execute("SELECT * FROM hr_extended_profiles WHERE user_id=%s LIMIT 1", (user_id,))
        hr = c.fetchone()
        oid = int(u.get("organization_id") or _tenant_id())
        org = fetch_hr_org_settings(conn, oid)
        path = resolve_form_asset_path("uscis_i9", locale) or (
            resolve_i9_template_path() if locale == "en" else None
        )
        if not path:
            return jsonify(
                {
                    "error": "I-9 template PDF not found. Add uscis_i9_en.pdf under hr_form_assets/forms/ or set HR_I9_TEMPLATE_PATH.",
                }
            ), 503
        if locale == "en":
            vals = build_i9_field_values(
                u,
                hr,
                org.get("employer_name") or "",
                org.get("employer_address") or "",
            )
        else:
            vals = build_i9_field_values_es(
                u,
                hr,
                org.get("employer_name") or "",
                org.get("employer_address") or "",
            )
        try:
            pdf = fill_i9_pdf_bytes(path, vals)
        except RuntimeError as e:
            return jsonify({"error": str(e)}), 503
        ln = (u.get("last_name") or "user").replace("/", "-")[:40]
        fn = f"i9-prefill-{locale}-{ln}-{user_id}.pdf"
        try:
            i9def = get_form_def("uscis_i9") or {}
            upsert_generated_hr_form_record(
                conn,
                int(u.get("organization_id") or _tenant_id()),
                int(user_id),
                int(g.ta_user["id"]),
                document_code="uscis_i9",
                document_name=str(i9def.get("title") or "uscis_i9"),
                form_locale=locale,
                download_filename=fn,
            )
        except Exception:
            current_app.logger.exception("upsert generated document record failed")
        return _hr_form_file_response(pdf, fn)
    finally:
        conn.close()


@ta_bp.route("/hr-timeline/meta", methods=["GET"])
@require_auth
def hr_timeline_meta_route():
    conn = get_db()
    try:
        if not user_has_perm(conn, g.ta_user["id"], "users.view"):
            return jsonify({"error": "Forbidden"}), 403
        from backend.payroll_payout_details import accountant_w2_only_scope

        if accountant_w2_only_scope(conn, int(g.ta_user["id"])):
            return jsonify({"error": "Forbidden"}), 403
        return jsonify(hr_timeline_meta())
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/hr-timeline", methods=["GET", "POST"])
@require_auth
def user_hr_timeline(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR timeline requires unified payroll"}), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        oid = int(u.get("organization_id") or _tenant_id())
        if request.method == "GET":
            if not user_has_perm(conn, g.ta_user["id"], "users.view"):
                return jsonify({"error": "Forbidden"}), 403
            from backend.payroll_payout_details import accountant_w2_only_scope

            if accountant_w2_only_scope(conn, int(g.ta_user["id"])):
                return jsonify({"error": "Forbidden"}), 403
            return jsonify({"items": list_hr_timeline_entries(conn, oid, user_id)})
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(force=True, silent=True) or {}
        try:
            if body.get("template_id"):
                result = create_discipline_email_timeline_entry(
                    conn, oid, user_id, body, actor_id=int(g.ta_user["id"])
                )
                write_audit(
                    conn,
                    g.ta_user["id"],
                    "hr_timeline_entries",
                    result.get("entry", {}).get("id"),
                    "create_discipline_email",
                    new={"template_id": body.get("template_id")},
                )
                conn.commit()
                return jsonify(result), 201
            if str(body.get("entry_type") or "").strip().lower() == "offer_letter":
                row = create_offer_letter_timeline_entry(
                    conn, oid, user_id, body, actor_id=int(g.ta_user["id"])
                )
                write_audit(
                    conn,
                    g.ta_user["id"],
                    "hr_timeline_entries",
                    row.get("id"),
                    "create_offer_letter",
                    new=body,
                )
                conn.commit()
                return jsonify(row), 201
            if str(body.get("entry_type") or "").strip().lower() == "position_confirmation_letter":
                row = create_position_confirmation_timeline_entry(
                    conn, oid, user_id, body, actor_id=int(g.ta_user["id"])
                )
                write_audit(
                    conn,
                    g.ta_user["id"],
                    "hr_timeline_entries",
                    row.get("id"),
                    "create_position_confirmation_letter",
                    new=body,
                )
                conn.commit()
                return jsonify(row), 201
            if str(body.get("entry_type") or "").strip().lower() == "employment_reference_letter":
                row = create_employment_reference_timeline_entry(
                    conn, oid, user_id, body, actor_id=int(g.ta_user["id"])
                )
                write_audit(
                    conn,
                    g.ta_user["id"],
                    "hr_timeline_entries",
                    row.get("id"),
                    "create_employment_reference_letter",
                    new=body,
                )
                conn.commit()
                return jsonify(row), 201
            row = create_hr_timeline_entry(
                conn, oid, user_id, body, actor_id=int(g.ta_user["id"])
            )
            write_audit(conn, g.ta_user["id"], "hr_timeline_entries", row.get("id"), "create", new=body)
            conn.commit()
            return jsonify(row), 201
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/hr-timeline/<int:entry_id>", methods=["PUT", "DELETE"])
@require_auth
def user_hr_timeline_item(user_id, entry_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR timeline requires unified payroll"}), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        oid = int(u.get("organization_id") or _tenant_id())
        if request.method == "DELETE":
            ok = delete_hr_timeline_entry(conn, oid, user_id, entry_id)
            if not ok:
                return jsonify({"error": "Not found"}), 404
            write_audit(conn, g.ta_user["id"], "hr_timeline_entries", entry_id, "delete")
            conn.commit()
            return jsonify({"ok": True})
        body = request.get_json(force=True, silent=True) or {}
        try:
            row = update_hr_timeline_entry(
                conn, oid, user_id, entry_id, body, actor_id=int(g.ta_user["id"])
            )
            write_audit(conn, g.ta_user["id"], "hr_timeline_entries", entry_id, "update", new=body)
            conn.commit()
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/hr-timeline/preview-email", methods=["POST"])
@require_auth
def user_hr_timeline_preview_email(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "HR timeline requires unified payroll"}), 503
        if not user_has_perm(conn, g.ta_user["id"], "users.view"):
            return jsonify({"error": "Forbidden"}), 403
        u = fetch_payroll_profile_row(conn, user_id)
        if not u or not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        body = request.get_json(force=True, silent=True) or {}
        try:
            rendered = render_discipline_email_template(
                str(body.get("template_id") or ""),
                worker_lane=str(body.get("worker_lane") or "employee_w2"),
                fields=body.get("fields") if isinstance(body.get("fields"), dict) else {},
            )
            return jsonify(rendered)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/documents", methods=["GET", "POST"])
@require_auth
def user_document_records(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Documents require unified payroll"}), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        oid = int(u.get("organization_id") or _tenant_id())
        cur = conn.cursor()
        ensure_document_compliance_tables(cur)
        if request.method == "GET":
            if not user_has_perm(conn, g.ta_user["id"], "users.view"):
                return jsonify({"error": "Forbidden"}), 403
            return jsonify({"items": list_employee_document_records(conn, oid, user_id)})
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        body = request.json or {}
        try:
            row = create_employee_document_record(conn, oid, user_id, int(g.ta_user["id"]), body)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        write_audit(conn, g.ta_user["id"], "employee_document_records", row.get("id"), "create", new=body)
        conn.commit()
        return jsonify(row), 201
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/documents/<int:record_id>", methods=["PUT", "DELETE"])
@require_auth
def user_document_record_item(user_id, record_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Documents require unified payroll"}), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        oid = int(u.get("organization_id") or _tenant_id())
        cur = conn.cursor()
        ensure_document_compliance_tables(cur)
        if request.method == "DELETE":
            ok = delete_employee_document_record(conn, oid, user_id, record_id)
            if not ok:
                return jsonify({"error": "Not found"}), 404
            write_audit(conn, g.ta_user["id"], "employee_document_records", record_id, "delete")
            conn.commit()
            return jsonify({"ok": True})
        body = request.json or {}
        row = update_employee_document_record(conn, oid, user_id, record_id, body)
        if not row:
            return jsonify({"error": "Not found"}), 404
        write_audit(conn, g.ta_user["id"], "employee_document_records", record_id, "update", new=body)
        conn.commit()
        return jsonify(row)
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/documents/upload", methods=["POST"])
@require_auth
def user_document_file_upload(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Documents require unified payroll"}), 503
        if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
            return jsonify({"error": "Forbidden"}), 403
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        if "file" not in request.files:
            return jsonify({"error": "file field required"}), 400
        f = request.files["file"]
        if not f or not f.filename:
            return jsonify({"error": "Empty file"}), 400
        raw = f.read()
        from backend.hr_document_upload import save_employee_document_file

        try:
            file_uri, stored_name = save_employee_document_file(
                int(u.get("organization_id") or _tenant_id()),
                int(user_id),
                raw,
                f.filename,
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            current_app.logger.exception("user_document_file_upload failed")
            return jsonify({"error": f"Upload failed: {e}"}), 503
        return jsonify({"file_uri": file_uri, "filename": stored_name})
    finally:
        conn.close()


@ta_bp.route("/users/<int:user_id>/documents/<int:record_id>/file", methods=["GET"])
@require_auth
def user_document_record_file(user_id, record_id):
    """Stream an uploaded HR document for authenticated users (private blob proxy)."""
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Documents require unified payroll"}), 503
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404

        want_download = str(request.args.get("download") or "").lower() in ("1", "true", "yes")
        if want_download:
            if not user_has_perm(conn, g.ta_user["id"], "users.edit"):
                return jsonify({"error": "Forbidden"}), 403
        elif not user_has_perm(conn, g.ta_user["id"], "users.view"):
            return jsonify({"error": "Forbidden"}), 403

        oid = int(u.get("organization_id") or _tenant_id())
        cur = conn.cursor(dictionary=True)
        ensure_document_compliance_tables(cur)
        cur.execute(
            """
            SELECT id, file_uri, document_name
            FROM employee_document_records
            WHERE id=%s AND organization_id=%s AND user_id=%s
            LIMIT 1
            """,
            (int(record_id), oid, int(user_id)),
        )
        row = cur.fetchone()
        if not row or not (row.get("file_uri") or "").strip():
            return jsonify({"error": "Not found"}), 404

        from backend.hr_document_upload import parse_hr_document_file_uri, read_employee_document_bytes

        try:
            data, content_type = read_employee_document_bytes(row["file_uri"])
        except ValueError as e:
            return jsonify({"error": str(e)}), 404

        ref = parse_hr_document_file_uri(row["file_uri"]) or {}
        filename = ref.get("filename") or "document"
        label = str(row.get("document_name") or filename).strip()
        disposition = "attachment" if want_download else "inline"
        safe_name = re.sub(r"[^\w.\- ]+", "_", label).strip() or filename
        return Response(
            data,
            mimetype=content_type,
            headers={
                "Content-Disposition": f'{disposition}; filename="{safe_name}"',
                "Cache-Control": "private, no-store",
            },
        )
    finally:
        conn.close()


@ta_bp.route("/admin/document-compliance-policy", methods=["GET", "PUT"])
@require_auth
def admin_document_compliance_policy():
    conn = get_db()
    try:
        if not user_has_perm(conn, g.ta_user["id"], "ta.settings"):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        cur = conn.cursor()
        ensure_document_compliance_tables(cur)
        if request.method == "GET":
            return jsonify(get_document_compliance_policy(conn, oid))
        body = request.json or {}
        out = upsert_document_compliance_policy(conn, oid, int(g.ta_user["id"]), body)
        write_audit(conn, g.ta_user["id"], "org_document_compliance_policy", oid, "update", new=body)
        conn.commit()
        return jsonify(out)
    finally:
        conn.close()


@ta_bp.route("/admin/document-compliance/expiring", methods=["GET"])
@require_auth
def admin_document_compliance_expiring():
    conn = get_db()
    try:
        if not (user_has_perm(conn, g.ta_user["id"], "users.view") or user_has_perm(conn, g.ta_user["id"], "ta.monitor")):
            return jsonify({"error": "Forbidden"}), 403
        cur = conn.cursor()
        ensure_document_compliance_tables(cur)
        days = int(request.args.get("days") or 14)
        code = (request.args.get("document_code") or "").strip() or None
        items = list_expiring_document_records(conn, _tenant_id(), days=days, code=code)
        return jsonify({"items": items, "days": days, "document_code": code})
    finally:
        conn.close()


# --- Geofences CRUD ---


@ta_bp.route("/geofences", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def geofences_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM geofences WHERE organization_id=%s ORDER BY name",
            (_tenant_id(),),
        )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/geofences", methods=["POST"])
@require_auth
@require_perm("ta.settings")
def geofences_create():
    data = request.json or {}
    for k in ("name", "latitude", "longitude", "radius_meters"):
        if data.get(k) is None:
            return jsonify({"error": f"Missing {k}"}), 400
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO geofences (organization_id, name, location_description, latitude, longitude, radius_meters, active)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                _tenant_id(),
                data["name"],
                data.get("location_description"),
                float(data["latitude"]),
                float(data["longitude"]),
                int(data["radius_meters"]),
                1 if data.get("active", True) else 0,
            ),
        )
        gid = c.lastrowid
        write_audit(conn, g.ta_user["id"], "geofence", gid, "create", new=data)
        conn.commit()
        return jsonify({"id": gid}), 201
    finally:
        conn.close()


@ta_bp.route("/geofences/<int:gid>", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def geofences_update(gid):
    data = request.json or {}
    conn = get_db()
    try:
        fields = []
        vals = []
        for col in (
            "name",
            "location_description",
            "latitude",
            "longitude",
            "radius_meters",
            "active",
        ):
            if col in data:
                v = data[col]
                if col == "active":
                    v = 1 if v else 0
                fields.append(f"{col}=%s")
                vals.append(v)
        if not fields:
            return jsonify({"error": "No fields"}), 400
        vals.extend([gid, _tenant_id()])
        c = conn.cursor()
        c.execute(
            f"UPDATE geofences SET {', '.join(fields)} WHERE id=%s AND organization_id=%s",
            vals,
        )
        write_audit(conn, g.ta_user["id"], "geofence", gid, "update", new=data)
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/geofences/<int:gid>", methods=["DELETE"])
@require_auth
@require_perm("ta.settings")
def geofences_delete(gid):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE geofences SET active=0 WHERE id=%s AND organization_id=%s",
            (gid, _tenant_id()),
        )
        if c.rowcount == 0:
            return jsonify({"error": "Not found"}), 404
        write_audit(
            conn,
            g.ta_user["id"],
            "geofence",
            gid,
            "deactivate",
            new={"active": False},
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# --- Employment categories & rates ---


@ta_bp.route("/org-hr-lookups", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def org_hr_lookups_list():
    conn = get_db()
    try:
        _ensure_people_workspace(conn)
        cat = (request.args.get("category") or "").strip()
        c = conn.cursor(dictionary=True)
        if cat:
            c.execute(
                """
                SELECT * FROM org_hr_lookup
                WHERE organization_id=%s AND category=%s AND active=1
                ORDER BY sort_order, label
                """,
                (_tenant_id(), cat),
            )
        else:
            c.execute(
                """
                SELECT * FROM org_hr_lookup
                WHERE organization_id=%s AND active=1
                ORDER BY category, sort_order, label
                """,
                (_tenant_id(),),
            )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/org-hr-lookups", methods=["POST"])
@require_auth
@require_perm("users.edit")
def org_hr_lookups_create():
    data = request.json or {}
    cat = (data.get("category") or "").strip()
    code = (data.get("code") or "").strip()
    label = (data.get("label") or "").strip()
    if not cat or not code or not label:
        return jsonify({"error": "category, code, and label required"}), 400
    sort_order = int(data.get("sort_order") or 0)
    conn = get_db()
    try:
        _ensure_people_workspace(conn)
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO org_hr_lookup (organization_id, category, code, label, sort_order, active)
            VALUES (%s,%s,%s,%s,%s,1)
            """,
            (_tenant_id(), cat, code, label, sort_order),
        )
        lid = c.lastrowid
        conn.commit()
        return jsonify({"id": lid}), 201
    except mysql.connector.Error as e:
        if getattr(e, "errno", None) == 1062:
            return jsonify({"error": "Duplicate code for this category"}), 400
        raise
    finally:
        conn.close()


@ta_bp.route("/org-hr-lookups/<int:lid>", methods=["PUT"])
@require_auth
@require_perm("users.edit")
def org_hr_lookups_update(lid):
    data = request.json or {}
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT id FROM org_hr_lookup WHERE id=%s AND organization_id=%s",
            (lid, _tenant_id()),
        )
        if not c.fetchone():
            return jsonify({"error": "Not found"}), 404
        fields = []
        vals = []
        for col in ("label", "sort_order", "active"):
            if col in data:
                v = data[col]
                if col == "active":
                    v = 1 if v else 0
                fields.append(f"{col}=%s")
                vals.append(v)
        if not fields:
            return jsonify({"error": "No fields"}), 400
        vals.extend([lid, _tenant_id()])
        c2 = conn.cursor()
        c2.execute(
            f"UPDATE org_hr_lookup SET {', '.join(fields)} WHERE id=%s AND organization_id=%s",
            vals,
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/employment-categories", methods=["GET"])
@require_auth
def employment_categories_list():
    conn = get_db()
    try:
        _ensure_people_workspace(conn)
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM employment_categories WHERE organization_id=%s ORDER BY name",
            (_tenant_id(),),
        )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/employment-categories", methods=["POST"])
@require_auth
@require_perm("ta.settings")
def employment_categories_create():
    data = request.json or {}
    if not data.get("name") or not data.get("code"):
        return jsonify({"error": "name and code required"}), 400
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO employment_categories (organization_id, code, name, active)
            VALUES (%s,%s,%s,%s)
            """,
            (
                _tenant_id(),
                data["code"],
                data["name"],
                1 if data.get("active", True) else 0,
            ),
        )
        cid = c.lastrowid
        conn.commit()
        return jsonify({"id": cid}), 201
    finally:
        conn.close()


@ta_bp.route("/employment-categories/<int:cid>", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def employment_categories_update(cid):
    data = request.json or {}
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            "SELECT 1 FROM employment_categories WHERE id=%s AND organization_id=%s",
            (cid, _tenant_id()),
        )
        if not c.fetchone():
            return jsonify({"error": "Not found"}), 404
        fields = []
        vals = []
        for col in ("code", "name", "active"):
            if col in data:
                v = data[col]
                if col == "active":
                    v = 1 if v else 0
                fields.append(f"{col}=%s")
                vals.append(v)
        if not fields:
            return jsonify({"error": "No fields"}), 400
        vals.extend([cid, _tenant_id()])
        c.execute(
            f"UPDATE employment_categories SET {', '.join(fields)} WHERE id=%s AND organization_id=%s",
            vals,
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "employment_category",
            cid,
            "update",
            new=data,
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/employment-categories/<int:cid>", methods=["DELETE"])
@require_auth
@require_perm("ta.settings")
def employment_categories_delete(cid):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE employment_categories SET active=0 WHERE id=%s AND organization_id=%s",
            (cid, _tenant_id()),
        )
        if c.rowcount == 0:
            return jsonify({"error": "Not found"}), 404
        write_audit(
            conn,
            g.ta_user["id"],
            "employment_category",
            cid,
            "deactivate",
            new={"active": False},
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/user-rates", methods=["GET"])
@require_auth
@require_any_perm("users.view", "ta.settings", "users.edit")
def user_rates_list():
    uid = request.args.get("user_id")
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if uid:
            c.execute(
                """
                SELECT ur.*, ec.name AS category_name, ec.code AS category_code
                FROM user_rates ur
                JOIN employment_categories ec ON ec.id = ur.employment_category_id
                JOIN users u ON u.id = ur.user_id
                WHERE ur.user_id=%s AND u.organization_id=%s
                ORDER BY ur.effective_date DESC
                """,
                (int(uid), _tenant_id()),
            )
        else:
            if payroll_profiles_active(conn):
                c.execute(
                    """
                    SELECT ur.*, ec.name AS category_name, pp.email AS user_email
                    FROM user_rates ur
                    JOIN employment_categories ec ON ec.id = ur.employment_category_id
                    JOIN payroll_profiles pp ON pp.user_id = ur.user_id
                    JOIN users u ON u.id = ur.user_id
                    WHERE u.organization_id=%s
                    ORDER BY ur.effective_date DESC
                    LIMIT 500
                    """,
                    (_tenant_id(),),
                )
            else:
                c.execute(
                    """
                    SELECT ur.*, ec.name AS category_name, u.email AS user_email
                    FROM user_rates ur
                    JOIN employment_categories ec ON ec.id = ur.employment_category_id
                    JOIN ta_users u ON u.id = ur.user_id
                    ORDER BY ur.effective_date DESC
                    LIMIT 500
                    """
                )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/user-rates", methods=["POST"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def user_rates_create():
    data = request.json or {}
    for k in ("user_id", "employment_category_id", "hourly_rate", "effective_date"):
        if data.get(k) is None:
            return jsonify({"error": f"Missing {k}"}), 400
    conn = get_db()
    try:
        c = conn.cursor()
        if payroll_profiles_active(conn):
            if not _user_belongs_to_tenant(conn, int(data["user_id"])):
                return jsonify({"error": "Invalid user"}), 400
        c.execute(
            """
            SELECT 1 FROM employment_categories WHERE id=%s AND organization_id=%s
            """,
            (int(data["employment_category_id"]), _tenant_id()),
        )
        if not c.fetchone():
            return jsonify({"error": "Invalid employment category"}), 400
        c.execute(
            """
            INSERT INTO user_rates (user_id, employment_category_id, hourly_rate, effective_date, end_date, role_job_function)
            VALUES (%s,%s,%s,%s,%s,%s)
            """,
            (
                int(data["user_id"]),
                int(data["employment_category_id"]),
                float(data["hourly_rate"]),
                data["effective_date"],
                data.get("end_date"),
                data.get("role_job_function"),
            ),
        )
        rid = c.lastrowid
        write_audit(conn, g.ta_user["id"], "user_rate", rid, "create", new=data)
        conn.commit()
        return jsonify({"id": rid}), 201
    finally:
        conn.close()


def _user_rate_belongs_to_tenant(conn, rid: int) -> bool:
    c = conn.cursor()
    if payroll_profiles_active(conn):
        c.execute(
            """
            SELECT 1 FROM user_rates ur
            JOIN users u ON u.id = ur.user_id
            WHERE ur.id=%s AND u.organization_id=%s
            """,
            (rid, _tenant_id()),
        )
    else:
        c.execute(
            """
            SELECT 1 FROM user_rates ur
            JOIN ta_users u ON u.id = ur.user_id
            WHERE ur.id=%s
            """,
            (rid,),
        )
    return bool(c.fetchone())


@ta_bp.route("/user-rates/<int:rid>", methods=["PUT"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def user_rates_update(rid):
    data = request.json or {}
    conn = get_db()
    try:
        if not _user_rate_belongs_to_tenant(conn, rid):
            return jsonify({"error": "Not found"}), 404
        fields = []
        vals = []
        for col in ("hourly_rate", "effective_date", "end_date", "role_job_function"):
            if col in data:
                v = data[col]
                if col == "end_date" and v in ("", None):
                    v = None
                fields.append(f"{col}=%s")
                vals.append(v)
        if not fields:
            return jsonify({"error": "No fields"}), 400
        vals.append(rid)
        c = conn.cursor()
        c.execute(
            f"UPDATE user_rates SET {', '.join(fields)} WHERE id=%s",
            vals,
        )
        write_audit(conn, g.ta_user["id"], "user_rate", rid, "update", new=data)
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/user-rates/<int:rid>", methods=["DELETE"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def user_rates_delete(rid):
    conn = get_db()
    try:
        if not _user_rate_belongs_to_tenant(conn, rid):
            return jsonify({"error": "Not found"}), 404
        c = conn.cursor()
        c.execute("DELETE FROM user_rates WHERE id=%s", (rid,))
        write_audit(conn, g.ta_user["id"], "user_rate", rid, "delete", new={"id": rid})
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# --- Monitor ---


@ta_bp.route("/monitor/sessions", methods=["GET"])
@require_auth
@require_perm("ta.monitor")
def monitor_sessions():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        has_pc_review = table_has_column(c, "payroll_cycles", "review_state")
        can_see_pending = user_has_perm(conn, g.ta_user["id"], "ta.settings")
        review_select = ", pc.review_state AS payroll_cycle_review_state" if has_pc_review else ""
        review_filter = ""
        if has_pc_review and not can_see_pending:
            review_filter = (
                " AND (pc.review_state IS NULL OR pc.review_state NOT IN ('pending_approval'))"
            )
        if payroll_profiles_active(conn):
            q = f"""
            SELECT s.*, pp.email, pp.first_name, pp.last_name, g.name AS geofence_name,
                   pc.cycle_ref, ec.name AS category_name
                   {review_select}
            FROM shift_sessions s
            JOIN payroll_profiles pp ON pp.user_id = s.user_id
            JOIN geofences g ON g.id = s.geofence_id
            JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
            LEFT JOIN employment_categories ec ON ec.id = s.employment_category_id
            WHERE s.organization_id=%s
            {review_filter}
            """
        else:
            q = f"""
            SELECT s.*, u.email, u.first_name, u.last_name, g.name AS geofence_name,
                   pc.cycle_ref, ec.name AS category_name
                   {review_select}
            FROM shift_sessions s
            JOIN ta_users u ON u.id = s.user_id
            JOIN geofences g ON g.id = s.geofence_id
            JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
            LEFT JOIN employment_categories ec ON ec.id = s.employment_category_id
            WHERE s.organization_id=%s
            {review_filter}
            """
        params = [_tenant_id()]
        if request.args.get("payroll_cycle_id"):
            q += " AND s.payroll_cycle_id=%s"
            params.append(int(request.args["payroll_cycle_id"]))
        if request.args.get("user_id"):
            q += " AND s.user_id=%s"
            params.append(int(request.args["user_id"]))
        if request.args.get("from_date"):
            q += " AND DATE(s.clock_in_at) >= %s"
            params.append(request.args["from_date"])
        if request.args.get("to_date"):
            q += " AND DATE(s.clock_in_at) <= %s"
            params.append(request.args["to_date"])
        if request.args.get("geofence_id"):
            q += " AND s.geofence_id=%s"
            params.append(int(request.args["geofence_id"]))
        q += " ORDER BY s.clock_in_at DESC, s.id DESC LIMIT 500"
        c.execute(q, params)
        rows = c.fetchall()
        enriched = _enrich_monitor_rows(conn, rows, _tenant_id())
        return jsonify(enriched)
    finally:
        conn.close()


@ta_bp.route("/sessions/<int:sid>/force-clock-out", methods=["POST"])
@require_auth
@require_perm("ta.override")
def force_clock_out(sid):
    data = request.json or {}
    remarks = (data.get("remarks") or "").strip()
    if not remarks:
        return jsonify({"error": "remarks required"}), 400

    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute("SELECT * FROM shift_sessions WHERE id=%s", (sid,))
        sess = c.fetchone()
        if not sess or sess["status"] != "active" or not _shift_session_in_scope(conn, sess):
            return jsonify({"error": "No active session"}), 400

        if get_open_break(conn, sid):
            return jsonify({"error": "User is on break; end break first"}), 400

        br = sum_break_seconds(conn, sid)
        now = eastern_now_naive()
        clock_in = _parse_mysql_dt(sess.get("clock_in_at"))
        if not clock_in:
            return jsonify({"error": "Invalid session"}), 400
        from backend.payroll_et_elapsed import et_wall_elapsed_seconds

        elapsed = et_wall_elapsed_seconds(clock_in, now)
        net = elapsed - br

        c2 = conn.cursor()
        c2.execute(
            """
            UPDATE shift_sessions
            SET clock_out_at=%s, status='completed', total_break_seconds=%s,
                net_work_seconds=%s, manual_override=1
            WHERE id=%s
            """,
            (now, br, net, sid),
        )
        c2.execute(
            """
            INSERT INTO shift_exceptions (shift_session_id, user_id, exception_type, message)
            VALUES (%s,%s,'manual_force_clock_out',%s)
            """,
            (sid, sess["user_id"], remarks),
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            sid,
            "force_clock_out",
            remarks=remarks,
        )
        conn.commit()
        return jsonify(json_safe(fetch_session(conn, sid)))
    finally:
        conn.close()


@ta_bp.route("/sessions/<int:sid>/adjust-times", methods=["POST"])
@require_auth
@require_perm("ta.override")
def adjust_times(sid):
    data = request.json or {}
    remarks = (data.get("remarks") or "").strip()
    if not remarks:
        return jsonify({"error": "remarks required"}), 400

    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute("SELECT * FROM shift_sessions WHERE id=%s", (sid,))
        sess = c.fetchone()
        if not sess or not _shift_session_in_scope(conn, sess):
            return jsonify({"error": "Not found"}), 400

        cin = data.get("clock_in_at")
        cout = data.get("clock_out_at")
        if cin:
            c.execute("UPDATE shift_sessions SET clock_in_at=%s, manual_override=1 WHERE id=%s", (cin, sid))
        if cout:
            c.execute("UPDATE shift_sessions SET clock_out_at=%s, manual_override=1 WHERE id=%s", (cout, sid))

        c.execute("SELECT * FROM shift_sessions WHERE id=%s", (sid,))
        s2 = c.fetchone()
        br = sum_break_seconds(conn, sid)
        if s2["clock_in_at"] and s2["clock_out_at"]:
            ci, co = s2["clock_in_at"], s2["clock_out_at"]
            if isinstance(ci, str):
                ci = datetime.fromisoformat(str(ci).replace("Z", "+00:00"))
            if isinstance(co, str):
                co = datetime.fromisoformat(str(co).replace("Z", "+00:00"))
            from backend.payroll_et_elapsed import et_wall_elapsed_seconds

            net = et_wall_elapsed_seconds(ci, co) - br
            c.execute(
                "UPDATE shift_sessions SET total_break_seconds=%s, net_work_seconds=%s WHERE id=%s",
                (br, net, sid),
            )

        write_audit(conn, g.ta_user["id"], "shift_session", sid, "adjust_times", new=data, remarks=remarks)
        conn.commit()
        return jsonify(json_safe(fetch_session(conn, sid)))
    finally:
        conn.close()


@ta_bp.route("/adjustments", methods=["POST"])
@require_auth
@require_perm("ta.override")
def create_adjustment():
    data = request.json or {}
    remarks = (data.get("remarks") or "").strip()
    if not remarks:
        return jsonify({"error": "remarks required"}), 400
    uid = data.get("user_id")
    if not uid:
        return jsonify({"error": "user_id required"}), 400

    conn = get_db()
    try:
        if not _ta_user_can_access_payroll_subject(conn, int(uid)):
            return jsonify({"error": "Not found"}), 404
        cycle_id = data.get("payroll_cycle_id")
        if cycle_id not in (None, "") and not _payroll_pair_in_scope(conn, int(uid), int(cycle_id)):
            return jsonify({"error": "Not found"}), 404
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO payroll_adjustments (
              shift_session_id, payroll_cycle_id, user_id, adjustment_type,
              amount_cents, slack_minutes, remarks, created_by
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                data.get("shift_session_id"),
                data.get("payroll_cycle_id"),
                int(uid),
                data.get("adjustment_type", "manual"),
                int(data.get("amount_cents") or 0),
                int(data.get("slack_minutes") or 0),
                remarks,
                g.ta_user["id"],
            ),
        )
        aid = c.lastrowid
        write_audit(conn, g.ta_user["id"], "payroll_adjustment", aid, "create", new=data, remarks=remarks)
        conn.commit()
        return jsonify({"id": aid}), 201
    finally:
        conn.close()


@ta_bp.route("/exceptions", methods=["GET"])
@require_auth
@require_perm("ta.monitor")
def list_exceptions():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            """
            SELECT e.*
            FROM shift_exceptions e
            JOIN users u ON u.id = e.user_id
            WHERE u.organization_id = %s
            ORDER BY e.created_at DESC
            LIMIT 200
            """,
            (_tenant_id(),),
        )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/payroll-cycles", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_cycles_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM payroll_cycles WHERE organization_id=%s ORDER BY week_start_date DESC LIMIT 52",
            (_tenant_id(),),
        )
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/payroll-cycles/<int:pc_id>/submit-for-approval", methods=["POST"])
@require_auth
@require_perm("ta.settings")
def payroll_cycle_submit_for_approval(pc_id):
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if not table_has_column(c, "payroll_cycles", "review_state"):
            return jsonify({"error": "Database migration required: payroll_workflow_and_session_payroll_v1.sql"}), 400
        c.execute(
            "SELECT * FROM payroll_cycles WHERE id=%s AND organization_id=%s",
            (pc_id, _tenant_id()),
        )
        pc = c.fetchone()
        if not pc:
            return jsonify({"error": "Not found"}), 404
        st = str(pc.get("review_state") or "open").strip()
        if st != "open":
            return jsonify({"error": "Only cycles in open review state can be submitted"}), 400
        c2 = conn.cursor()
        c2.execute(
            """
            UPDATE payroll_cycles
            SET review_state='pending_approval', submitted_at=NOW()
            WHERE id=%s AND organization_id=%s
            """,
            (pc_id, _tenant_id()),
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "payroll_cycle",
            pc_id,
            "submit_for_approval",
            new={"review_state": "pending_approval"},
        )
        conn.commit()
        c.execute("SELECT * FROM payroll_cycles WHERE id=%s", (pc_id,))
        return jsonify(json_safe(c.fetchone()))
    finally:
        conn.close()


@ta_bp.route("/payroll-cycles/<int:pc_id>/approve", methods=["POST"])
@require_auth
@require_perm("ta.settings")
def payroll_cycle_approve(pc_id):
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if not table_has_column(c, "payroll_cycles", "review_state"):
            return jsonify({"error": "Database migration required: payroll_workflow_and_session_payroll_v1.sql"}), 400
        c.execute(
            "SELECT * FROM payroll_cycles WHERE id=%s AND organization_id=%s",
            (pc_id, _tenant_id()),
        )
        pc = c.fetchone()
        if not pc:
            return jsonify({"error": "Not found"}), 404
        st = str(pc.get("review_state") or "").strip()
        if st != "pending_approval":
            return jsonify({"error": "Only cycles pending approval can be approved"}), 400
        c2 = conn.cursor()
        c2.execute(
            """
            UPDATE payroll_cycles
            SET review_state='approved', approved_at=NOW()
            WHERE id=%s AND organization_id=%s
            """,
            (pc_id, _tenant_id()),
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "payroll_cycle",
            pc_id,
            "approve",
            new={"review_state": "approved"},
        )
        conn.commit()
        c.execute("SELECT * FROM payroll_cycles WHERE id=%s", (pc_id,))
        return jsonify(json_safe(c.fetchone()))
    finally:
        conn.close()


@ta_bp.route("/sessions/<int:sid>/payroll-line", methods=["PATCH"])
@require_auth
@require_perm("ta.settings")
def session_payroll_line_patch(sid):
    data = request.json or {}
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        has_rev = table_has_column(c, "payroll_cycles", "review_state")
        has_ss_org = table_has_column(c, "shift_sessions", "organization_id")
        rev_sel = ", pc.review_state AS payroll_cycle_review_state" if has_rev else ""
        if has_ss_org:
            c.execute(
                f"""
                SELECT s.*{rev_sel}
                FROM shift_sessions s
                JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
                WHERE s.id=%s AND s.organization_id=%s
                """,
                (sid, _tenant_id()),
            )
        else:
            c.execute(
                f"""
                SELECT s.*{rev_sel}
                FROM shift_sessions s
                JOIN payroll_cycles pc ON pc.id = s.payroll_cycle_id
                JOIN users u ON u.id = s.user_id
                WHERE s.id=%s AND u.organization_id=%s
                """,
                (sid, _tenant_id()),
            )
        sess = c.fetchone()
        if not sess:
            return jsonify({"error": "Not found"}), 404
        rev = str(sess.get("payroll_cycle_review_state") or "open").strip()
        if has_rev and rev not in ("open", "pending_approval"):
            return jsonify({"error": "Payroll line is locked for this cycle"}), 403
        fields = []
        vals = []
        if "geofence_outside_payable" in data and table_has_column(
            c, "shift_sessions", "geofence_outside_payable"
        ):
            fields.append("geofence_outside_payable=%s")
            vals.append(1 if as_bool(data.get("geofence_outside_payable")) else 0)
        if "geofence_outside_deduction_excluded" in data and table_has_column(
            c, "shift_sessions", "geofence_outside_deduction_excluded"
        ):
            fields.append("geofence_outside_deduction_excluded=%s")
            vals.append(1 if as_bool(data.get("geofence_outside_deduction_excluded")) else 0)
        if "laundry_bag_deduction_excluded" in data and table_has_column(
            c, "shift_sessions", "laundry_bag_deduction_excluded"
        ):
            fields.append("laundry_bag_deduction_excluded=%s")
            vals.append(1 if as_bool(data.get("laundry_bag_deduction_excluded")) else 0)
        if "period_adjustment_remarks" in data and table_has_column(
            c, "shift_sessions", "period_adjustment_remarks"
        ):
            fields.append("period_adjustment_remarks=%s")
            vals.append((data.get("period_adjustment_remarks") or "")[:2000])
        if "period_bonus_cents" in data and table_has_column(c, "shift_sessions", "period_bonus_cents"):
            fields.append("period_bonus_cents=%s")
            vals.append(int(data.get("period_bonus_cents") or 0))
        if "period_deduction_cents" in data and table_has_column(
            c, "shift_sessions", "period_deduction_cents"
        ):
            fields.append("period_deduction_cents=%s")
            vals.append(int(data.get("period_deduction_cents") or 0))
        if not fields:
            return jsonify({"error": "No updatable fields"}), 400
        vals.append(sid)
        c2 = conn.cursor()
        if has_ss_org:
            c2.execute(
                f"UPDATE shift_sessions SET {', '.join(fields)} WHERE id=%s AND organization_id=%s",
                vals + [_tenant_id()],
            )
        else:
            c2.execute(
                f"""
                UPDATE shift_sessions s
                JOIN users u ON u.id = s.user_id
                SET {', '.join(fields)}
                WHERE s.id=%s AND u.organization_id=%s
                """,
                vals + [_tenant_id()],
            )
        write_audit(conn, g.ta_user["id"], "shift_session", sid, "payroll_line_patch", new=data)
        conn.commit()
        return jsonify(json_safe(fetch_session(conn, sid)))
    finally:
        conn.close()


@ta_bp.route("/settings", methods=["GET"])
@require_auth
@require_perm("ta.settings")
def settings_get():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT skey, svalue FROM system_settings WHERE organization_id=%s",
            (_tenant_id(),),
        )
        return jsonify({r["skey"]: r["svalue"] for r in c.fetchall()})
    finally:
        conn.close()


@ta_bp.route("/settings", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def settings_put():
    data = request.json or {}
    conn = get_db()
    try:
        for k, v in data.items():
            set_setting(conn, _tenant_id(), k, str(v))
        write_audit(conn, g.ta_user["id"], "system_settings", 0, "update", new=data)
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/audit-log", methods=["GET"])
@require_auth
@require_perm("ta.settings")
def audit_log_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if payroll_profiles_active(conn):
            c.execute(
                """
                SELECT a.*, pp.email AS actor_email
                FROM audit_log a
                LEFT JOIN payroll_profiles pp ON pp.user_id = a.actor_user_id
                WHERE a.organization_id = %s
                ORDER BY a.id DESC LIMIT 200
                """,
                (_tenant_id(),),
            )
        else:
            c.execute(
                """
                SELECT a.*, u.email AS actor_email
                FROM audit_log a
                LEFT JOIN ta_users u ON u.id = a.actor_user_id
                WHERE a.organization_id = %s
                ORDER BY a.id DESC LIMIT 200
                """,
                (_tenant_id(),),
            )
        rows = c.fetchall()
        return jsonify([json_safe(r) for r in rows])
    finally:
        conn.close()


@ta_bp.route("/roles", methods=["GET"])
@require_auth
def roles_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        vis_sql, vis_params = _role_visible_sql(c, "r")
        if table_has_column(c, "roles", "organization_id"):
            c.execute(
                f"""
                SELECT id, code, name, organization_id, is_system
                FROM roles r
                WHERE {vis_sql}
                ORDER BY r.organization_id, r.name
                """,
                vis_params,
            )
        else:
            c.execute("SELECT id, code, name FROM roles ORDER BY name")
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/payment-methods", methods=["GET"])
@require_auth
@require_perm("finance.payments")
def payment_methods_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute("SELECT * FROM payment_methods WHERE active=1 ORDER BY name")
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


@ta_bp.route("/payments", methods=["POST"])
@require_auth
@require_perm("finance.payments")
def payments_upsert():
    data = request.json or {}
    for k in ("payroll_cycle_id", "user_id", "payment_status"):
        if data.get(k) is None:
            return jsonify({"error": f"Missing {k}"}), 400
    conn = get_db()
    try:
        if not _payroll_pair_in_scope(conn, int(data["user_id"]), int(data["payroll_cycle_id"])):
            return jsonify({"error": "Not found"}), 404
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO payroll_payments (payroll_cycle_id, user_id, payment_status, paid_date, payment_method_id, remarks, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
              payment_status=VALUES(payment_status),
              paid_date=VALUES(paid_date),
              payment_method_id=VALUES(payment_method_id),
              remarks=VALUES(remarks),
              created_by=VALUES(created_by)
            """,
            (
                int(data["payroll_cycle_id"]),
                int(data["user_id"]),
                data["payment_status"],
                data.get("paid_date"),
                data.get("payment_method_id"),
                data.get("remarks"),
                g.ta_user["id"],
            ),
        )
        write_audit(conn, g.ta_user["id"], "payroll_payment", data["user_id"], "upsert", new=data)
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/bag-count", methods=["POST"])
@require_auth
@require_perm("ta.override")
def bag_count_increment():
    data = request.json or {}
    uid = data.get("user_id")
    pc_id = data.get("payroll_cycle_id")
    delta = int(data.get("delta", 1))
    if not uid or not pc_id:
        return jsonify({"error": "user_id and payroll_cycle_id required"}), 400
    conn = get_db()
    try:
        if not _payroll_pair_in_scope(conn, int(uid), int(pc_id)):
            return jsonify({"error": "Not found"}), 404
        c = conn.cursor(dictionary=True)
        c.execute(
            "SELECT * FROM bag_count_summary WHERE user_id=%s AND payroll_cycle_id=%s",
            (int(uid), int(pc_id)),
        )
        row = c.fetchone()
        if row:
            new_c = row["bag_count"] + delta
            c2 = conn.cursor()
            c2.execute(
                "UPDATE bag_count_summary SET bag_count=%s WHERE id=%s",
                (new_c, row["id"]),
            )
        else:
            c2 = conn.cursor()
            c2.execute(
                "INSERT INTO bag_count_summary (user_id, payroll_cycle_id, bag_count) VALUES (%s,%s,%s)",
                (int(uid), int(pc_id), max(0, delta)),
            )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/bag-rates", methods=["GET"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def bag_rates_list():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute("SELECT * FROM bag_rate_maintenance ORDER BY effective_from DESC")
        return jsonify([json_safe(r) for r in c.fetchall()])
    finally:
        conn.close()


# --- Clock / payroll UI (tenant) ---


@ta_bp.route("/clock-payroll-ui", methods=["GET"])
@require_auth
def clock_payroll_ui_get():
    """Clock + payroll screen visibility for this tenant (any authenticated TA / Washpro user)."""
    conn = get_db()
    try:
        return jsonify(load_clock_payroll_ui(conn, _tenant_id()))
    finally:
        conn.close()


@ta_bp.route("/admin/clock-payroll-ui", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def clock_payroll_ui_put():
    data = request.json or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid body"}), 400
    clock = data.get("clock")
    payroll = data.get("payroll")
    pin_menu = data.get("pin_menu")
    if clock is not None and not isinstance(clock, dict):
        return jsonify({"error": "clock must be an object"}), 400
    if payroll is not None and not isinstance(payroll, dict):
        return jsonify({"error": "payroll must be an object"}), 400
    if pin_menu is not None and not isinstance(pin_menu, dict):
        return jsonify({"error": "pin_menu must be an object"}), 400
    conn = get_db()
    try:
        cur = load_clock_payroll_ui(conn, _tenant_id())
        if isinstance(clock, dict):
            cur["clock"] = {**_default_clock_ui_dict(), **clock}
        if isinstance(payroll, dict):
            cur["payroll"] = {**_default_payroll_screen_dict(), **payroll}
        if isinstance(pin_menu, dict):
            base = _default_pin_menu_dict()
            feats = dict(base["features"])
            if isinstance(pin_menu.get("features"), dict):
                for k, v in pin_menu["features"].items():
                    feats[str(k)] = bool(v)
            cur["pin_menu"] = {
                "enabled": bool(pin_menu["enabled"]) if "enabled" in pin_menu else base["enabled"],
                "allow_clock_from_hub": (
                    bool(pin_menu["allow_clock_from_hub"])
                    if "allow_clock_from_hub" in pin_menu
                    else base["allow_clock_from_hub"]
                ),
                "features": feats,
            }
        c = conn.cursor()
        c.execute(
            """
            INSERT INTO system_settings (organization_id, skey, svalue) VALUES (%s,%s,%s)
            ON DUPLICATE KEY UPDATE svalue=VALUES(svalue)
            """,
            (int(_tenant_id()), _CLOCK_PAYROLL_UI_KEY, json.dumps(cur)),
        )
        conn.commit()
        return jsonify({"ok": True, **cur})
    finally:
        conn.close()


# --- Admin: payroll period (week anchor + cycle ref prefix) ---


@ta_bp.route("/admin/payroll-period", methods=["GET"])
@require_auth
@require_perm("ta.settings")
def admin_payroll_period_get():
    conn = get_db()
    try:
        row = get_payroll_period_settings(conn, _tenant_id())
        if not row:
            return jsonify(
                {
                    "week_starts_on": 0,
                    "ref_prefix": "PC",
                    "note": "Run organizations_multitenancy_v1.sql (payroll_period_settings per org).",
                }
            )
        return jsonify(json_safe(row))
    finally:
        conn.close()


@ta_bp.route("/admin/payroll-period", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def admin_payroll_period_put():
    data = request.json or {}
    ws = data.get("week_starts_on", 0)
    try:
        ws = int(ws)
    except (TypeError, ValueError):
        return jsonify({"error": "week_starts_on must be 0-6"}), 400
    if ws < 0 or ws > 6:
        return jsonify({"error": "week_starts_on must be 0-6 (Mon-Sun)"}), 400
    prefix = (data.get("ref_prefix") or "PC").strip()[:16] or "PC"
    conn = get_db()
    try:
        set_payroll_period_settings(conn, _tenant_id(), ws, prefix)
        conn.commit()
        return jsonify({"ok": True, "week_starts_on": ws, "ref_prefix": prefix})
    finally:
        conn.close()


# --- Admin: role ↔ permission matrix (Washpro TA permissions catalog) ---


@ta_bp.route("/admin/permission-matrix", methods=["GET"])
@require_auth
@require_perm("ta.settings")
def admin_permission_matrix():
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if table_has_column(c, "permissions", "route_key"):
            c.execute(
                """
                SELECT id, perm_key, description, route_key, route_label,
                       section_key, section_label, resource_key, resource_label,
                       action_key, sort_order
                FROM permissions
                ORDER BY route_key, section_key, resource_key, sort_order, perm_key
                """
            )
        else:
            c.execute("SELECT id, perm_key, description FROM permissions ORDER BY perm_key")
        perms = [json_safe(x) for x in c.fetchall()]
        for p in perms:
            if not p.get("route_key"):
                pk = p.get("perm_key") or ""
                bits = pk.split(".")
                p["route_key"] = bits[0] if bits else "general"
                p["route_label"] = p["route_key"].replace("_", " ").title()
                p["section_key"] = bits[1] if len(bits) > 1 else ""
                p["section_label"] = (
                    p["section_key"].replace("_", " ").title() if p["section_key"] else "General"
                )
                p["resource_key"] = ""
                p["resource_label"] = ""
                p["action_key"] = bits[-1] if len(bits) > 1 else "view"
                p["sort_order"] = 0
        hierarchy = _build_permission_hierarchy(perms)

        vis_sql, vis_params = _role_visible_sql(c, "r")
        if table_has_column(c, "roles", "organization_id"):
            c.execute(
                f"""
                SELECT id, code, name, organization_id, is_system
                FROM roles r
                WHERE {vis_sql}
                ORDER BY r.organization_id, r.code
                """,
                vis_params,
            )
        else:
            c.execute("SELECT id, code, name FROM roles ORDER BY code")
        roles = c.fetchall()
        c.execute(
            """
            SELECT rp.role_id, p.perm_key
            FROM role_permissions rp
            JOIN permissions p ON p.id = rp.permission_id
            """
        )
        role_map = {}
        for row in c.fetchall():
            role_map.setdefault(row["role_id"], []).append(row["perm_key"])
        return jsonify(
            {
                "permissions": perms,
                "hierarchy": hierarchy,
                "roles": [json_safe(x) for x in roles],
                "role_permissions": {str(k): v for k, v in role_map.items()},
            }
        )
    finally:
        conn.close()


@ta_bp.route("/admin/roles", methods=["POST"])
@require_auth
@require_perm("ta.settings")
def admin_roles_create():
    data = request.json or {}
    code = _sanitize_role_code(data.get("code") or "")
    name = (data.get("name") or "").strip() or code.replace("_", " ").title()
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        tid = _tenant_id()
        if table_has_column(c, "roles", "organization_id"):
            c.execute(
                "SELECT id FROM roles WHERE organization_id=%s AND code=%s LIMIT 1",
                (tid, code),
            )
            if c.fetchone():
                return jsonify({"error": "Role code already exists for this organization"}), 409
            c.execute(
                """
                INSERT INTO roles (organization_id, code, name, is_system)
                VALUES (%s, %s, %s, 0)
                """,
                (tid, code, name),
            )
        else:
            c.execute("SELECT id FROM roles WHERE code=%s LIMIT 1", (code,))
            if c.fetchone():
                return jsonify({"error": "Role code already exists"}), 409
            c.execute("INSERT INTO roles (code, name) VALUES (%s, %s)", (code, name))
        rid = c.lastrowid
        write_audit(
            conn,
            g.ta_user["id"],
            "roles",
            rid,
            "create",
            new={"code": code, "name": name, "organization_id": tid},
        )
        conn.commit()
        return jsonify({"ok": True, "id": rid, "code": code, "name": name})
    finally:
        conn.close()


@ta_bp.route("/admin/roles/<int:role_id>", methods=["DELETE"])
@require_auth
@require_perm("ta.settings")
def admin_roles_delete(role_id):
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        if table_has_column(c, "roles", "organization_id"):
            c.execute(
                "SELECT id, code, organization_id, is_system FROM roles WHERE id=%s",
                (int(role_id),),
            )
        else:
            c.execute("SELECT id, code FROM roles WHERE id=%s", (int(role_id),))
        meta = c.fetchone()
        if not meta:
            return jsonify({"error": "Role not found"}), 404
        if table_has_column(c, "roles", "organization_id"):
            oid = int(meta.get("organization_id") or 0)
            if oid == 0:
                auth = request.headers.get("Authorization", "")
                tok = auth[7:].strip() if auth.startswith("Bearer ") else ""
                if not washpro_bearer_is_platform_operator(conn, tok):
                    return jsonify({"error": "Platform roles are managed in the platform console"}), 403
                if as_bool(meta.get("is_system"), default=False):
                    return jsonify({"error": "Cannot delete system roles"}), 403
            elif not _role_mutable_by_tenant(c, role_id):
                return jsonify({"error": "Cannot delete system or foreign roles"}), 403
        elif not _role_mutable_by_tenant(c, role_id):
            return jsonify({"error": "Cannot delete system or foreign roles"}), 403
        if table_has_column(c, "ta_users", "role_id"):
            c.execute("SELECT COUNT(*) AS n FROM ta_users WHERE role_id=%s", (role_id,))
            n = (c.fetchone() or {}).get("n", 0) or 0
            if n:
                return jsonify({"error": f"Role is assigned to {n} TA user(s); reassign first"}), 409
        if table_exists(c, "user_roles"):
            c.execute("SELECT COUNT(*) AS n FROM user_roles WHERE role_id=%s", (role_id,))
            n = (c.fetchone() or {}).get("n", 0) or 0
            if n:
                return jsonify({"error": f"Role is assigned to {n} login(s); reassign first"}), 409
        c.execute("DELETE FROM roles WHERE id=%s", (role_id,))
        write_audit(
            conn,
            g.ta_user["id"],
            "roles",
            role_id,
            "delete",
            old={"code": meta.get("code")},
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@ta_bp.route("/admin/roles/<int:role_id>/permissions", methods=["PUT"])
@require_auth
@require_perm("ta.settings")
def admin_role_permissions_put(role_id):
    data = request.json or {}
    keys = data.get("permission_keys")
    if not isinstance(keys, list):
        return jsonify({"error": "permission_keys array required"}), 400
    conn = get_db()
    try:
        c = conn.cursor(dictionary=True)
        c.execute("SELECT id FROM roles WHERE id=%s", (role_id,))
        if not c.fetchone():
            return jsonify({"error": "Role not found"}), 404
        if table_has_column(c, "roles", "organization_id"):
            c.execute(
                "SELECT organization_id, code FROM roles WHERE id=%s",
                (role_id,),
            )
            rrow = c.fetchone()
            from backend.external_partner_access import EQUIPMENT_ROLE

            if str(rrow.get("code") or "").upper() == EQUIPMENT_ROLE:
                return jsonify({"error": "This role is managed under Organization → External Partner Access."}), 403
            oid = int(rrow.get("organization_id") or 0)
            if oid == 0:
                auth = request.headers.get("Authorization", "")
                tok = auth[7:].strip() if auth.startswith("Bearer ") else ""
                if not washpro_bearer_is_platform_operator(conn, tok):
                    return jsonify(
                        {
                            "error": "Platform role packages are edited under /platform (Role packages)."
                        }
                    ), 403
            elif oid != _tenant_id():
                return jsonify({"error": "Role not in your organization"}), 403
        c2 = conn.cursor()
        c2.execute("DELETE FROM role_permissions WHERE role_id=%s", (role_id,))
        for key in keys:
            c.execute("SELECT id FROM permissions WHERE perm_key=%s", (key,))
            prow = c.fetchone()
            if prow:
                c2.execute(
                    "INSERT IGNORE INTO role_permissions (role_id, permission_id) VALUES (%s,%s)",
                    (role_id, prow["id"]),
                )
        write_audit(
            conn,
            g.ta_user["id"],
            "role_permissions",
            role_id,
            "replace",
            new={"permission_keys": keys},
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# --- Contractor management (1099 forms; uses payroll_profiles, not a duplicate master) ---


@ta_bp.route("/contractors/forms/catalog", methods=["GET"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_forms_catalog():
    from backend.contractor_management import CONTRACTOR_FORM_CATALOG

    return jsonify({"forms": CONTRACTOR_FORM_CATALOG})


@ta_bp.route("/contractors", methods=["GET"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_list():
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        from backend.contractor_management import list_tenant_contractors

        return jsonify({"contractors": list_tenant_contractors(conn, _tenant_id())})
    finally:
        conn.close()


@ta_bp.route("/contractors/<int:user_id>/prefill", methods=["GET"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_prefill(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        from backend.contractor_management import build_contractor_prefill

        oid = _tenant_id()
        return jsonify(build_contractor_prefill(conn, user_id, oid))
    except ValueError as e:
        return jsonify({"error": str(e)}), 404
    finally:
        conn.close()


@ta_bp.route("/contractors/<int:user_id>/payment-summaries", methods=["GET", "POST"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_payment_summaries(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        oid = int(u.get("organization_id") or _tenant_id())
        from backend.contractor_management import (
            compute_payment_summary_amounts,
            create_payment_summary,
            list_payment_summaries,
        )

        if request.method == "GET":
            return jsonify({"items": list_payment_summaries(conn, oid, user_id)})
        if not (
            user_has_perm(conn, g.ta_user["id"], "users.view")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body must be an object"}), 400
        row = create_payment_summary(
            conn, oid, user_id, body, created_by=int(g.ta_user["id"])
        )
        try:
            cur = conn.cursor()
            ensure_document_compliance_tables(cur)
            period = ""
            if row.get("pay_period_start") and row.get("pay_period_end"):
                period = f"{row['pay_period_start']} – {row['pay_period_end']}"
            create_employee_document_record(
                conn,
                oid,
                user_id,
                int(g.ta_user["id"]),
                {
                    "document_code": "contractor_payment_summary",
                    "document_name": f"Contractor Payment Summary {period}".strip(),
                    "status": "generated",
                    "notes": f"Payment summary record #{row.get('id')}",
                },
            )
        except Exception:
            current_app.logger.exception(
                "contractor payment summary document link failed user_id=%s", user_id
            )
        conn.commit()
        return jsonify(row), 201
    finally:
        conn.close()


@ta_bp.route("/contractors/<int:user_id>/payment-ytd", methods=["GET"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_payment_ytd(user_id):
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        if not _ta_user_can_access_payroll_subject(conn, user_id):
            return jsonify({"error": "Not found"}), 404
        u = fetch_payroll_profile_row(conn, user_id)
        if not u:
            return jsonify({"error": "No payroll profile for this user"}), 404
        oid = int(u.get("organization_id") or _tenant_id())
        from backend.contractor_management import sum_payments_ytd

        year = request.args.get("year", type=int)
        return jsonify(sum_payments_ytd(conn, oid, user_id, year=year))
    finally:
        conn.close()


@ta_bp.route("/contractors/payment-records", methods=["GET", "POST"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def contractors_payment_records():
    """List manual payment records (GET) or save invoice/receipt without profile (POST)."""
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        oid = _tenant_id()
        if request.method == "GET":
            from backend.contractor_management import list_manual_payment_summaries

            return jsonify({"items": list_manual_payment_summaries(conn, oid)})
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body must be an object"}), 400
        uid = body.get("user_id")
        if uid is not None and int(uid) > 0:
            uid = int(uid)
            if not _ta_user_can_access_payroll_subject(conn, uid):
                return jsonify({"error": "Not found"}), 404
        else:
            uid = None
            if not (body.get("worker_name") or body.get("worker_name_snapshot")):
                return jsonify({"error": "worker_name required when no profile selected"}), 400
        from backend.contractor_management import create_payment_summary

        row = create_payment_summary(
            conn, oid, uid, body, created_by=int(g.ta_user["id"])
        )
        conn.commit()
        return jsonify(row), 201
    finally:
        conn.close()


@ta_bp.route("/contractors/payment-records/<int:record_id>", methods=["PATCH", "DELETE"])
@require_auth
@require_any_perm("users.edit", "ta.settings")
def contractors_payment_record_mutate(record_id: int):
    """Update or remove a saved contractor invoice/payment receipt."""
    conn = get_db()
    try:
        if not payroll_profiles_active(conn):
            return jsonify({"error": "Contractor management requires unified payroll"}), 503
        oid = _tenant_id()
        if request.method == "DELETE":
            from backend.contractor_management import delete_payment_summary

            if not delete_payment_summary(conn, oid, int(record_id)):
                return jsonify({"error": "Payment record not found"}), 404
            conn.commit()
            return jsonify({"ok": True, "id": int(record_id)})
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body must be an object"}), 400
        from backend.contractor_management import update_payment_summary

        row = update_payment_summary(
            conn, oid, int(record_id), body, updated_by=int(g.ta_user["id"])
        )
        if not row:
            return jsonify({"error": "Payment record not found"}), 404
        conn.commit()
        return jsonify(row)
    finally:
        conn.close()


@ta_bp.route("/contractors/compute-payment", methods=["POST"])
@require_auth
@require_any_perm("users.view", "users.edit", "ta.settings")
def contractors_compute_payment():
    body = request.get_json(silent=True) or {}
    from backend.contractor_management import compute_payment_summary_amounts

    return jsonify(
        compute_payment_summary_amounts(
            body.get("approved_service_hours"),
            body.get("service_rate"),
            body.get("health_safety_credit_hours"),
            body.get("adjustments"),
        )
    )


# --- Payroll operations (time records, payout batches, accountant reports) ---


@ta_bp.route("/payroll/time-records", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view")
def payroll_time_records():
    conn = get_db()
    try:
        from backend.payroll_operations import create_manual_time_record, list_time_records

        oid = _tenant_id()
        if request.method == "POST":
            if not (
                user_has_perm(conn, g.ta_user["id"], "ta.settings")
                or user_has_perm(conn, g.ta_user["id"], "ta.override")
                or user_has_perm(conn, g.ta_user["id"], "users.edit")
            ):
                return jsonify({"error": "Forbidden"}), 403
            body = request.json or {}
            uid = body.get("user_id")
            if not uid:
                return jsonify({"error": "user_id required"}), 400
            try:
                rec = create_manual_time_record(
                    conn,
                    oid,
                    user_id=int(uid),
                    clock_in_at=body.get("clock_in_at"),
                    clock_out_at=body.get("clock_out_at"),
                    remarks=(body.get("remarks") or body.get("notes") or "").strip(),
                    category_id=body.get("category_id"),
                    role_id=body.get("role_id"),
                    worker_category=body.get("worker_category") if "worker_category" in body else None,
                )
                return jsonify(rec), 201
            except ValueError as e:
                return jsonify({"error": str(e)}), 400

        items = list_time_records(
            conn,
            oid,
            from_date=request.args.get("from_date"),
            to_date=request.args.get("to_date"),
            user_id=request.args.get("user_id", type=int),
            worker_category=request.args.get("worker_category"),
            status_filter=request.args.get("status"),
        )
        return jsonify({"items": items})
    except Exception as e:
        current_app.logger.exception("payroll_time_records failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/hourly-cost-analysis", methods=["POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view")
def payroll_hourly_cost_analysis():
    """Read-only employer hourly cost for one employee and payroll period."""
    conn = get_db()
    try:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "JSON body must be an object"}), 400
        uid = body.get("user_id")
        start = str(body.get("from_date") or body.get("pay_period_start") or "")[:10]
        end = str(body.get("to_date") or body.get("pay_period_end") or "")[:10]
        oid = _tenant_id()
        subjects = body.get("subjects")
        if isinstance(subjects, list):
            if not start or not end:
                return jsonify({"error": "from_date and to_date are required"}), 400
            if len(subjects) > 40:
                return jsonify({"error": "Too many employees"}), 400
            user_ids = []
            for subject in subjects:
                if not isinstance(subject, dict):
                    return jsonify({"error": "subjects must be objects"}), 400
                try:
                    user_ids.append(int(subject.get("user_id")))
                except (TypeError, ValueError):
                    return jsonify({"error": "user_id required"}), 400
                records = subject.get("records") or []
                if not isinstance(records, list) or len(records) > 500:
                    return jsonify({"error": "Too many time records"}), 400
            if user_ids:
                placeholders = ", ".join(["%s"] * len(user_ids))
                owned = conn.cursor(dictionary=True)
                owned.execute(
                    f"SELECT id FROM users WHERE organization_id=%s AND id IN ({placeholders})",
                    (oid, *user_ids),
                )
                found = {int(row["id"]) for row in owned.fetchall() or []}
                if found != set(user_ids):
                    return jsonify({"error": "Invalid user"}), 400
            from backend.payroll_hourly_cost import build_hourly_costs_for_time_records

            analyses = build_hourly_costs_for_time_records(
                conn,
                oid,
                subjects,
                period_start=start,
                period_end=end,
            )
            return jsonify({"analyses": analyses})
        if not uid or not start or not end:
            return jsonify({"error": "user_id, from_date, and to_date are required"}), 400
        if not _user_belongs_to_tenant(conn, int(uid)):
            return jsonify({"error": "Invalid user"}), 400
        records = body.get("records") or []
        if not isinstance(records, list):
            return jsonify({"error": "records must be a list"}), 400
        if len(records) > 500:
            return jsonify({"error": "Too many time records"}), 400
        from backend.payroll_hourly_cost import build_hourly_cost_for_time_records

        analysis = build_hourly_cost_for_time_records(
            conn,
            oid,
            int(uid),
            period_start=start,
            period_end=end,
            records=records,
            ot_threshold=body.get("ot_threshold"),
            ot_multiplier=body.get("ot_multiplier"),
        )
        return jsonify(analysis)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_hourly_cost_analysis failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


def _payroll_time_record_update(conn, oid: int, rid: int, body: dict):
    from backend.payroll_operations import update_time_record

    patch_kwargs = {
        "clock_in_at": body.get("clock_in_at"),
        "clock_out_at": body.get("clock_out_at"),
    }
    if "remarks" in body:
        patch_kwargs["remarks"] = (body.get("remarks") or "").strip()
    elif "notes" in body:
        patch_kwargs["remarks"] = (body.get("notes") or "").strip()
    if "category_id" in body:
        patch_kwargs["category_id"] = body.get("category_id")
    if "role_id" in body:
        patch_kwargs["role_id"] = body.get("role_id")
    if "worker_category" in body:
        patch_kwargs["worker_category"] = body.get("worker_category")
    rec = update_time_record(conn, oid, rid, **patch_kwargs)
    write_audit(
        conn,
        g.ta_user["id"],
        "shift_session",
        rid,
        "payroll_time_update",
        new=body,
    )
    if rec.get("approval_cleared"):
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            rid,
            "payroll_hours_approval_cleared",
            remarks="payable hours changed after time-record edit",
        )
    conn.commit()
    return rec


@ta_bp.route("/payroll/time-records/bulk-approve", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_records_bulk_approve():
    conn = get_db()
    try:
        from backend.payroll_operations import bulk_approve_time_records

        body = request.get_json(silent=True) or {}
        ids = body.get("ids")
        if ids is not None and not isinstance(ids, list):
            return jsonify({"error": "ids must be an array"}), 400
        result = bulk_approve_time_records(
            conn,
            _tenant_id(),
            session_ids=[int(x) for x in ids] if ids else None,
            from_date=body.get("from_date"),
            to_date=body.get("to_date"),
            user_id=body.get("user_id"),
            worker_category=body.get("worker_category"),
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            0,
            "payroll_hours_bulk_approved",
            new=result,
        )
        conn.commit()
        return jsonify(result)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_records_bulk_approve failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>/approve", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_record_approve(rid):
    conn = get_db()
    try:
        from backend.payroll_operations import approve_time_record
        from backend.payroll_time_record_breaks import OpenBreakApprovalError

        try:
            rec = approve_time_record(conn, _tenant_id(), rid)
        except OpenBreakApprovalError as e:
            body = {"error": str(e)}
            body.update(e.payload or {})
            return jsonify(body), 409
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            rid,
            "payroll_hours_approved",
        )
        conn.commit()
        return jsonify(rec)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_approve failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>/classification-override", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_record_classification_override(rid):
    """Set or clear a session payroll classification. Does not edit hours."""
    conn = get_db()
    try:
        from backend.payroll_classification import (
            set_session_payroll_classification_override,
        )

        body = request.json or {}
        if "payroll_classification_override" in body:
            value = body.get("payroll_classification_override")
        else:
            value = body.get("worker_category")
        rec = set_session_payroll_classification_override(
            conn,
            _tenant_id(),
            rid,
            value=value,
            actor_id=g.ta_user["id"],
            reason=body.get("reason"),
        )
        return jsonify(rec)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_classification_override failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>/rate-override", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_record_rate_override(rid):
    """Set or clear a session hourly rate override. Independent of classification."""
    conn = get_db()
    try:
        from backend.payroll_session_rate import set_session_payroll_rate_override

        body = request.json or {}
        if "payroll_rate_override" in body:
            value = body.get("payroll_rate_override")
        else:
            value = body.get("rate_override")
        rec = set_session_payroll_rate_override(
            conn,
            _tenant_id(),
            rid,
            value=value,
            actor_id=g.ta_user["id"],
            reason=body.get("reason"),
        )
        return jsonify(rec)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_rate_override failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/employee-week-ot-override", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_employee_week_ot_override():
    """Set employee-week OT mode (default | disable_ot). One setting per payroll week."""
    conn = get_db()
    try:
        from backend.payroll_week_ot import set_employee_week_ot_override

        body = request.json or {}
        user_id = body.get("user_id")
        week_start = body.get("payroll_week_start") or body.get("week_start")
        if user_id is None or not week_start:
            return jsonify({"error": "user_id and payroll_week_start are required"}), 400
        rec = set_employee_week_ot_override(
            conn,
            _tenant_id(),
            int(user_id),
            week_start,
            ot_mode=body.get("ot_mode") or body.get("overtime") or "default",
            actor_id=g.ta_user["id"],
            reason=body.get("reason"),
        )
        return jsonify(rec)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_employee_week_ot_override failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>/save", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_record_save(rid):
    """POST alias for update (works when CORS blocks PATCH on older API deploys)."""
    conn = get_db()
    try:
        body = request.json or {}
        try:
            rec = _payroll_time_record_update(conn, _tenant_id(), rid, body)
            return jsonify(rec)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_save failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>", methods=["PATCH", "DELETE"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_time_record_mutate(rid):
    conn = get_db()
    try:
        from backend.payroll_operations import delete_time_record

        oid = _tenant_id()
        if request.method == "DELETE":
            if not user_has_perm(conn, g.ta_user["id"], "ta.settings") and not user_has_perm(
                conn, g.ta_user["id"], "ta.override"
            ):
                return jsonify({"error": "Forbidden"}), 403
            ok = delete_time_record(conn, oid, rid)
            if not ok:
                return jsonify({"error": "Not found"}), 404
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                rid,
                "payroll_time_delete",
                remarks="deleted from payroll time records",
            )
            conn.commit()
            return jsonify({"ok": True})

        body = request.json or {}
        try:
            rec = _payroll_time_record_update(conn, oid, rid, body)
            return jsonify(rec)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_mutate failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


def _payroll_time_record_segment_update(conn, oid: int, rid: int, seg_id: int, body: dict):
    from backend.payroll_operations import update_time_record_segment

    ended_at_provided = "ended_at" in body or "clock_out_at" in body
    ended_raw = body.get("ended_at") if "ended_at" in body else body.get("clock_out_at")
    started_raw = body.get("started_at") if "started_at" in body else body.get("clock_in_at")
    kwargs = {
        "started_at": started_raw,
        "ended_at": ended_raw,
        "ended_at_provided": ended_at_provided,
        "break_conflict_resolution": body.get("break_conflict_resolution"),
        "resolve_break_id": body.get("resolve_break_id"),
        "extend_shift": bool(body.get("extend_shift")),
    }
    if "category_id" in body:
        kwargs["category_id"] = body.get("category_id")
    if "role_id" in body:
        kwargs["role_id"] = body.get("role_id")
    rec = update_time_record_segment(conn, oid, rid, seg_id, **kwargs)
    write_audit(
        conn,
        g.ta_user["id"],
        "shift_job_segment",
        seg_id,
        "payroll_role_segment_update",
        new=body,
    )
    if (rec.get("session") or {}).get("approval_cleared"):
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_session",
            rid,
            "payroll_hours_approval_cleared",
            remarks=f"payable hours changed after role segment {seg_id} edit",
        )
    conn.commit()
    return rec


def _json_break_conflict(exc):
    body = {"error": str(exc)}
    if getattr(exc, "payload", None):
        body.update(exc.payload)
    return jsonify(body), 409


@ta_bp.route("/payroll/time-records/<int:rid>/segments", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_segment_create(rid):
    """Add one role session to an existing attendance record."""
    conn = get_db()
    try:
        from backend.payroll_operations import create_time_record_segment
        from backend.payroll_time_record_breaks import BreakConflictError

        body = request.json or {}
        ended_at_provided = "ended_at" in body or "clock_out_at" in body
        ended_raw = body.get("ended_at") if "ended_at" in body else body.get("clock_out_at")
        try:
            rec = create_time_record_segment(
                conn,
                _tenant_id(),
                rid,
                category_id=body.get("category_id"),
                role_id=body.get("role_id"),
                started_at=body.get("started_at") or body.get("clock_in_at"),
                ended_at=ended_raw,
                ended_at_provided=ended_at_provided,
                break_conflict_resolution=body.get("break_conflict_resolution"),
                resolve_break_id=body.get("resolve_break_id"),
                extend_shift=bool(body.get("extend_shift")),
            )
        except BreakConflictError as e:
            conn.rollback()
            return _json_break_conflict(e)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_job_segment",
            rec.get("id"),
            "payroll_role_segment_create",
            new=body,
            remarks=f"added role session to time record {rid}",
        )
        if (rec.get("session") or {}).get("approval_cleared"):
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                rid,
                "payroll_hours_approval_cleared",
                remarks=f"payable hours changed after role session {rec.get('id')} create",
            )
        conn.commit()
        return jsonify(rec), 201
    except Exception as e:
        current_app.logger.exception("payroll_time_record_segment_create failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/time-records/<int:rid>/segments/<int:seg_id>/save",
    methods=["POST"],
)
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_segment_save(rid, seg_id):
    """POST alias for role-segment update (CORS-safe, mirrors time-record /save)."""
    conn = get_db()
    try:
        from backend.payroll_time_record_breaks import BreakConflictError

        body = request.json or {}
        try:
            rec = _payroll_time_record_segment_update(conn, _tenant_id(), rid, seg_id, body)
            return jsonify(rec)
        except BreakConflictError as e:
            conn.rollback()
            return _json_break_conflict(e)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_segment_save failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/time-records/<int:rid>/segments/<int:seg_id>",
    methods=["PATCH", "DELETE"],
)
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_segment_mutate(rid, seg_id):
    conn = get_db()
    try:
        oid = _tenant_id()
        if request.method == "DELETE":
            from backend.payroll_operations import delete_time_record_segment

            if (
                not user_has_perm(conn, g.ta_user["id"], "ta.settings")
                and not user_has_perm(conn, g.ta_user["id"], "ta.override")
                and not user_has_perm(conn, g.ta_user["id"], "ta.correct_sessions")
            ):
                return jsonify({"error": "Forbidden"}), 403
            try:
                result = delete_time_record_segment(conn, oid, rid, seg_id)
            except ValueError as e:
                conn.rollback()
                msg = str(e)
                code = 404 if "not found" in msg.lower() else 400
                return jsonify({"error": msg}), code
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_job_segment",
                seg_id,
                "payroll_role_segment_delete",
                remarks=f"deleted role segment from time record {rid}",
            )
            conn.commit()
            return jsonify(result)

        body = request.json or {}
        try:
            from backend.payroll_time_record_breaks import BreakConflictError

            rec = _payroll_time_record_segment_update(conn, oid, rid, seg_id, body)
            return jsonify(rec)
        except BreakConflictError as e:
            conn.rollback()
            return _json_break_conflict(e)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_segment_mutate failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/time-records/<int:rid>/breaks", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_break_create(rid):
    conn = get_db()
    try:
        from backend.payroll_time_record_breaks import create_session_break

        body = request.json or {}
        out = create_session_break(
            conn,
            _tenant_id(),
            rid,
            break_start_at=body.get("break_start_at"),
            break_end_at=body.get("break_end_at"),
        )
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_break",
            out.get("break", {}).get("id"),
            "payroll_break_create",
            new=body,
            remarks=f"time record {rid}",
        )
        if (out.get("session") or {}).get("approval_cleared"):
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                rid,
                "payroll_hours_approval_cleared",
                remarks="payable hours changed after break create",
            )
        conn.commit()
        return jsonify(out), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_break_create failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/time-records/<int:rid>/breaks/<int:break_id>/save",
    methods=["POST"],
)
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_break_save(rid, break_id):
    conn = get_db()
    try:
        from backend.payroll_time_record_breaks import (
            close_open_session_break,
            update_session_break,
        )

        body = request.json or {}
        action = str(body.get("action") or "update").strip().lower()
        if action == "close":
            out = close_open_session_break(
                conn,
                _tenant_id(),
                rid,
                break_id,
                break_end_at=body.get("break_end_at"),
            )
            audit_action = "payroll_break_close"
        else:
            out = update_session_break(
                conn,
                _tenant_id(),
                rid,
                break_id,
                break_start_at=body.get("break_start_at"),
                break_end_at=body.get("break_end_at"),
                end_provided="break_end_at" in body,
            )
            audit_action = "payroll_break_update"
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_break",
            break_id,
            audit_action,
            new=body,
            remarks=f"time record {rid}",
        )
        if (out.get("session") or {}).get("approval_cleared"):
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                rid,
                "payroll_hours_approval_cleared",
                remarks=f"payable hours changed after break {audit_action}",
            )
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_time_record_break_save failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/time-records/<int:rid>/breaks/<int:break_id>",
    methods=["DELETE"],
)
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit", "ta.correct_sessions")
def payroll_time_record_break_delete(rid, break_id):
    conn = get_db()
    try:
        from backend.payroll_time_record_breaks import delete_session_break

        if (
            not user_has_perm(conn, g.ta_user["id"], "ta.settings")
            and not user_has_perm(conn, g.ta_user["id"], "ta.override")
            and not user_has_perm(conn, g.ta_user["id"], "ta.correct_sessions")
        ):
            return jsonify({"error": "Forbidden"}), 403
        out = delete_session_break(conn, _tenant_id(), rid, break_id)
        write_audit(
            conn,
            g.ta_user["id"],
            "shift_break",
            break_id,
            "payroll_break_delete",
            remarks=f"time record {rid}",
        )
        if (out.get("session") or {}).get("approval_cleared"):
            write_audit(
                conn,
                g.ta_user["id"],
                "shift_session",
                rid,
                "payroll_hours_approval_cleared",
                remarks="payable hours changed after break delete",
            )
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 400
        return jsonify({"error": msg}), code
    except Exception as e:
        current_app.logger.exception("payroll_time_record_break_delete failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/tax-settings", methods=["GET", "PUT"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_tax_settings_route():
    conn = get_db()
    try:
        from backend.payroll_tax_settings import fetch_payroll_tax_settings, save_payroll_tax_settings

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(fetch_payroll_tax_settings(conn, oid))
        body = request.get_json(silent=True) or {}
        row = save_payroll_tax_settings(conn, oid, body)
        conn.commit()
        return jsonify(row)
    except Exception as e:
        current_app.logger.exception("payroll_tax_settings failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/pay-due", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.edit", "users.view")
def payroll_pay_due():
    conn = get_db()
    try:
        from backend.payroll_workflow import payroll_due_summary

        oid = _tenant_id()
        return jsonify(
            payroll_due_summary(
                conn,
                oid,
                from_date=request.args.get("from_date"),
                to_date=request.args.get("to_date"),
            )
        )
    except Exception as e:
        current_app.logger.exception("payroll_pay_due failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/worker-payments", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_worker_payments():
    conn = get_db()
    try:
        from backend.payroll_workflow import worker_payment_overview

        oid = _tenant_id()
        return jsonify(
            {
                "items": worker_payment_overview(
                    conn, oid, year=request.args.get("year", type=int)
                )
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_worker_payments failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches", methods=["GET", "POST"])
@require_auth
def payroll_payout_batches():
    conn = get_db()
    try:
        from backend.payroll_operations import create_payout_batch, list_payout_batches

        oid = _tenant_id()
        if request.method == "GET":
            from backend.management_pin_access import payroll_reader_allowed

            role_cursor = conn.cursor(dictionary=True)
            try:
                management_reader = payroll_reader_allowed(role_cursor, int(g.ta_user["id"]))
            finally:
                role_cursor.close()
            if not (
                management_reader
                or user_has_perm(conn, g.ta_user["id"], "ta.settings")
                or user_has_perm(conn, g.ta_user["id"], "users.edit")
                or user_has_perm(conn, g.ta_user["id"], "users.view")
            ):
                return jsonify({"error": "Forbidden"}), 403
            from backend.payroll_payout_details import is_accountant_batch_list_view

            uid = int(g.ta_user["id"])
            accountant_visible_only = is_accountant_batch_list_view(conn, uid)
            worker_category = request.args.get("worker_category")
            # Accountant list is filtered by persisted send_to_accountant, not category.
            if accountant_visible_only:
                worker_category = None
            from backend.payroll_payout_details import can_record_payroll_payment

            return jsonify(
                {
                    "items": list_payout_batches(
                        conn,
                        oid,
                        worker_category=worker_category,
                        accountant_visible_only=accountant_visible_only,
                    ),
                    "payment_actions_allowed": can_record_payroll_payment(conn, uid),
                }
            )
        if not (
            user_has_perm(conn, g.ta_user["id"], "ta.settings")
            or user_has_perm(conn, g.ta_user["id"], "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        if body.get("status", "draft") != "draft":
            return jsonify({"error": "A new payroll batch must start in Draft."}), 400
        row = create_payout_batch(conn, oid, body, created_by=int(g.ta_user["id"]))
        conn.commit()
        return jsonify(row), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_batches failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


def _can_reverse_payroll_payment(conn, uid):
    from backend.payroll_payout_details import (
        accountant_w2_only_scope,
        can_edit_payout_details,
        can_record_payroll_payment,
    )

    return (
        can_record_payroll_payment(conn, uid)
        and can_edit_payout_details(conn, uid)
        and not accountant_w2_only_scope(conn, uid)
    )


def _attach_desktop_payment_audit(conn, uid, batch):
    """Keep ledger references and audit metadata out of the PIN projection."""
    from backend.payroll_payment_facts import active_payment_events, payment_facts

    batch["payment_reversal_allowed"] = _can_reverse_payroll_payment(conn, uid)
    if not batch["payment_reversal_allowed"]:
        return batch
    for line in batch.get("lines") or []:
        fact = payment_facts(line, batch)
        reversible = {event["event_id"] for event in active_payment_events(fact["events"])}
        metadata = {event["event_id"]: event for event in fact["events"]}
        line["payment_audit"] = [
            {
                **event,
                "can_reverse": event["event_id"] in reversible,
                **{
                    key: metadata[event["event_id"]][key]
                    for key in ("reference", "check_number", "reason", "actor_user_id", "recorded_at_utc")
                    if key in metadata.get(event["event_id"], {})
                },
            }
            for event in line.get("payments") or []
        ]
    return batch


@ta_bp.route("/payroll/payout-batches/<int:batch_id>", methods=["GET", "PATCH", "DELETE"])
@require_auth
def payroll_payout_batch_detail(batch_id):
    conn = get_db()
    try:
        from backend.payroll_operations import (
            _fetch_payout_batch_core,
            add_payout_batch_line,
            build_batch_from_time_records,
            delete_payout_batch,
            delete_payout_batch_line,
            get_payout_batch,
            update_payout_batch,
            update_payout_batch_line,
            update_payout_batch_status,
        )

        uid = int(g.ta_user["id"])
        has_payroll_perm = any(
            user_has_perm(conn, uid, key) for key in ("ta.settings", "users.edit", "users.view")
        )
        if request.method == "GET":
            from backend.management_pin_access import payroll_reader_allowed

            role_cursor = conn.cursor(dictionary=True)
            try:
                management_reader = payroll_reader_allowed(role_cursor, uid)
            finally:
                role_cursor.close()
            if not (has_payroll_perm or management_reader):
                return jsonify({"error": "Forbidden"}), 403
        elif not has_payroll_perm:
            return jsonify({"error": "Forbidden"}), 403

        oid = _tenant_id()
        if request.method == "GET":
            row = get_payout_batch(conn, oid, batch_id)
            if not row:
                return jsonify({"error": "Not found"}), 404
            from backend.payroll_payout_details import accountant_may_access_batch

            if not accountant_may_access_batch(conn, int(g.ta_user["id"]), row):
                return jsonify({"error": "Not found"}), 404
            sync = str(request.args.get("sync") or "").lower()
            from backend.payroll_correction_settlement import batch_can_sync_from_time_records

            if sync in ("1", "true", "yes") and batch_can_sync_from_time_records(row):
                row = build_batch_from_time_records(
                    conn,
                    oid,
                    batch_id,
                    from_date=str(row.get("pay_period_start") or ""),
                    to_date=str(row.get("pay_period_end") or ""),
                    allow_empty=True,
                    actor_id=uid,
                )
            return jsonify(_attach_desktop_payment_audit(conn, uid, row))
        if request.method == "DELETE":
            if not user_has_perm(conn, g.ta_user["id"], "ta.settings") and not user_has_perm(
                conn, g.ta_user["id"], "users.edit"
            ):
                return jsonify({"error": "Forbidden"}), 403
            try:
                delete_payout_batch(conn, oid, batch_id)
                return jsonify({"ok": True})
            except ValueError as e:
                return jsonify({"error": str(e)}), getattr(e, "status", 400)
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify({"error": "Provide a payroll action."}), 400
        if body.get("action") in ("mark_paid", "mark_line_paid"):
            from backend.payroll_payment_recording import record_batch_payments
            from backend.payroll_payment_requests import parse_payment_confirmation
            from backend.payroll_payout_details import accountant_w2_only_scope, can_record_payroll_payment

            if not can_record_payroll_payment(conn, uid) or accountant_w2_only_scope(conn, uid):
                return jsonify({"error": "Forbidden"}), 403
            payments, request_id, bulk = parse_payment_confirmation(body, bulk=body["action"] == "mark_paid")
            if not bulk and payments[0].get("line_id") != body.get("line_id"):
                return jsonify({"error": "Confirm one payment for the selected worker."}), 400
            record_batch_payments(conn, batch_id, oid, actor_user_id=uid, payments=payments,
                                  request_id=request_id, bulk=bulk)
            row = get_payout_batch(conn, oid, batch_id) or {}
            return jsonify(_attach_desktop_payment_audit(conn, uid, row))
        if body.get("action") != "process_batch" and not any(
            user_has_perm(conn, uid, key) for key in ("ta.settings", "users.edit")
        ):
            return jsonify({"error": "Forbidden"}), 403
        if body.get("action") in {
            "add_line", "delete_line", "update_line", "update_batch", "build_from_time_records",
            "approve_hours", "hours_reviewed", "send_to_accountant", "refresh_rates", "recalculate_taxes",
        }:
            from backend.payroll_payment_facts import payment_facts

            target = _fetch_payout_batch_core(conn, oid, batch_id)
            if not target:
                return jsonify({"error": "Not found"}), 404
            if target.get("payout_details_finalized_at") or (
                not target.get("correction_reopened_at")
                and any(payment_facts(line, target)["paid"] for line in target.get("lines") or [])
            ):
                return jsonify({"error": "Finalized or paid payroll requires the audited correction workflow."}), 409
            if body.get("action") in {"delete_line", "update_line"}:
                if str(body.get("line_id")) not in {str(line["id"]) for line in target["lines"]}:
                    return jsonify({"error": "Worker line not found."}), 404
        if body.get("action") == "add_line":
            if body.get("payment_status") not in (None, "pending"):
                return jsonify({"error": "Use Mark Paid to record externally completed payments."}), 400
            line = add_payout_batch_line(conn, oid, batch_id, body, actor_id=uid)
            conn.commit()
            return jsonify(line), 201
        if body.get("action") == "build_from_time_records":
            try:
                row = build_batch_from_time_records(
                    conn,
                    oid,
                    batch_id,
                    from_date=body.get("from_date") or body.get("pay_period_start"),
                    to_date=body.get("to_date") or body.get("pay_period_end"),
                    allow_empty=bool(body.get("allow_empty")),
                    actor_id=uid,
                )
                return jsonify(row)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
        if body.get("action") in (
            "approve_hours",
            "hours_reviewed",
            "send_to_accountant",
            "revert_to_draft",
            "process_batch",
            "mark_line_unpaid",
            "refresh_rates",
            "recalculate_taxes",
        ):
            from backend.payroll_payout_details import can_record_payroll_payment
            from backend.payroll_workflow import apply_batch_workflow_action

            if body.get("action") == "mark_line_unpaid":
                if not can_record_payroll_payment(conn, int(g.ta_user["id"])):
                    return jsonify({"error": "Forbidden"}), 403
            try:
                row = apply_batch_workflow_action(
                    conn,
                    oid,
                    batch_id,
                    body["action"],
                    actor_id=int(g.ta_user["id"]),
                    line_id=body.get("line_id"),
                    payments=body.get("payments"),
                )
                return jsonify(row)
            except ValueError as e:
                return jsonify({"error": str(e)}), getattr(e, "status", 400)
        if body.get("action") == "update_batch":
            row = update_payout_batch(conn, oid, batch_id, body, actor_id=uid)
            conn.commit()
            return jsonify(row)
        if body.get("action") == "delete_line":
            lid = body.get("line_id")
            if not lid:
                return jsonify({"error": "line_id required"}), 400
            delete_payout_batch_line(conn, oid, int(lid), batch_id=batch_id, actor_id=uid)
            row = get_payout_batch(conn, oid, batch_id)
            return jsonify(row)
        if body.get("action") == "update_line":
            lid = body.get("line_id")
            if not lid:
                return jsonify({"error": "line_id required"}), 400
            line = update_payout_batch_line(conn, oid, batch_id, int(lid), body, actor_id=uid)
            return jsonify(line)
        if body.get("status"):
            return jsonify(
                {"error": "Manual status changes are disabled. Use workflow actions."}
            ), 400
        return jsonify({"error": "Unsupported patch"}), 400
    except ValueError as e:
        return jsonify({"error": str(e)}), getattr(e, "status", 400)
    finally:
        conn.close()


@ta_bp.post("/payroll/payout-batches/<int:batch_id>/payment-reversals")
@require_auth
def payroll_payout_batch_reverse_payment(batch_id):
    """Append an audited correction of a recorded payment; no money moves."""
    from backend.payroll_payment_recording import reverse_batch_payment

    conn = get_db()
    try:
        uid = int(g.ta_user["id"])
        if not _can_reverse_payroll_payment(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True)
        fields = {"line_id", "event_id", "reason", "request_id", "effective_date"}
        if not isinstance(body, dict) or body.keys() != fields:
            return jsonify({"error": "Provide the recorded payment, correction date, and reason."}), 400
        result = reverse_batch_payment(conn, batch_id, _tenant_id(), actor_user_id=uid, **body)
        return jsonify(result)
    except ValueError as e:
        return jsonify({"error": str(e)}), getattr(e, "status", 400)
    finally:
        conn.close()


@ta_bp.route("/payroll/analysis-week-availability", methods=["GET", "POST", "DELETE"])
@require_auth
@require_any_perm("ta.settings", "ta.override", "users.edit")
def payroll_analysis_week_availability():
    """Manual week visibility for Payroll Analysis. Does not mutate batches."""
    conn = get_db()
    try:
        from backend.payroll_analysis_week_availability import (
            get_week_analysis_availability,
            set_week_analysis_availability,
        )

        oid = _tenant_id()
        if request.method == "GET":
            ps = request.args.get("pay_period_start") or request.args.get("start")
            pe = request.args.get("pay_period_end") or request.args.get("end")
            if not ps or not pe:
                return jsonify({"error": "pay_period_start and pay_period_end are required"}), 400
            return jsonify(get_week_analysis_availability(conn, oid, ps, pe))

        body = request.get_json(silent=True) or {}
        ps = body.get("pay_period_start") or body.get("start") or request.args.get("pay_period_start")
        pe = body.get("pay_period_end") or body.get("end") or request.args.get("pay_period_end")
        if not ps or not pe:
            return jsonify({"error": "pay_period_start and pay_period_end are required"}), 400
        available = request.method == "POST"
        if request.method == "DELETE":
            available = False
        elif "analysis_available" in body:
            available = bool(body.get("analysis_available"))
        elif body.get("action") == "remove":
            available = False
        rec = set_week_analysis_availability(
            conn,
            oid,
            ps,
            pe,
            available=available,
            actor_id=g.ta_user["id"],
        )
        return jsonify(rec)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_analysis_week_availability failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/accountant-queue", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_accountant_queue():
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_accountant_queue,
            list_accountant_payment_queue,
        )

        uid = int(g.ta_user["id"])
        if not can_view_accountant_queue(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        return jsonify(
            {
                "items": list_accountant_payment_queue(
                    conn,
                    oid,
                    worker_category=request.args.get("worker_category"),
                )
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_payout_accountant_queue failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/details", methods=["GET", "PUT"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_batch_details(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            accountant_may_access_batch,
            can_edit_payout_details,
            get_payout_batch_details,
            update_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        if request.method == "GET":
            row = get_payout_batch_details(conn, oid, batch_id)
            if not row:
                return jsonify({"error": "Not found"}), 404
            if not accountant_may_access_batch(conn, uid, row):
                return jsonify({"error": "Not found"}), 404
            return jsonify(_attach_desktop_payment_audit(conn, uid, row))
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        try:
            row = update_payout_batch_details(
                conn, oid, batch_id, body, actor_id=uid
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_batch_details failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/employee/<int:user_id>/history", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_employee_history(user_id: int):
    """Scoped payroll document history for one worker (Employee Detail tab)."""
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            accountant_w2_only_scope,
            list_employee_payroll_history,
        )

        oid = _tenant_id()
        actor_id = int(g.ta_user["id"])
        worker_category = request.args.get("worker_category")
        if accountant_w2_only_scope(conn, actor_id):
            worker_category = "w2"
        items = list_employee_payroll_history(
            conn,
            oid,
            int(user_id),
            range_key=request.args.get("range") or "this_year",
            worker_category=worker_category,
            batch_id=(
                int(request.args["batch_id"])
                if request.args.get("batch_id")
                else None
            ),
        )
        return jsonify({"items": items, "user_id": int(user_id)})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_employee_history failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/refresh-prior-balances", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_refresh_prior_balances(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            refresh_carryover_prior_tax_balances,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        line_ids = body.get("line_ids")
        try:
            row = refresh_carryover_prior_tax_balances(
                conn,
                oid,
                batch_id,
                actor_id=uid,
                line_ids=line_ids if isinstance(line_ids, list) else None,
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_refresh_prior_balances failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/confirm-payment", methods=["POST"])
@require_auth
@require_any_perm("users.view")
def payroll_payout_confirm_payment(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_confirm_accountant_payment,
            confirm_accountant_payment,
        )

        uid = int(g.ta_user["id"])
        if not can_confirm_accountant_payment(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        try:
            row = confirm_accountant_payment(conn, oid, batch_id, actor_id=uid)
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_confirm_payment failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/estimate-taxes", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_estimate_taxes(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            estimate_payout_batch_taxes,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        line_ids = body.get("line_ids")
        if line_ids is not None and not isinstance(line_ids, list):
            return jsonify({"error": "line_ids must be an array when provided"}), 400
        try:
            row = estimate_payout_batch_taxes(
                conn,
                oid,
                batch_id,
                actor_id=uid,
                line_ids=line_ids,
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_estimate_taxes failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/finalize-details", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_finalize_details(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            finalize_payout_details,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        confirm = body.get("confirm_pay_date")
        if confirm is None:
            confirm = body.get("confirm_official_pay_date")
        try:
            row = finalize_payout_details(
                conn,
                oid,
                batch_id,
                actor_id=uid,
                official_pay_date=body.get("official_pay_date") or body.get("pay_date"),
                confirm_pay_date=confirm is True,
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_finalize_details failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/official-pay-date", methods=["POST"]
)
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_set_official_pay_date(batch_id: int):
    """Set/correct batch official_pay_date (report membership only; audit required)."""
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            set_official_pay_date,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        try:
            row = set_official_pay_date(
                conn,
                oid,
                batch_id,
                actor_id=uid,
                official_pay_date=body.get("official_pay_date") or body.get("pay_date") or "",
                reason=body.get("reason") or "",
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_set_official_pay_date failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/reopen-paid-for-correction", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_reopen_paid_for_correction(batch_id: int):
    """Reopen payroll details for correction without changing recorded payments."""
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            reopen_paid_status_for_correction,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        try:
            row = reopen_paid_status_for_correction(
                conn,
                oid,
                batch_id,
                actor_id=uid,
                reason=body.get("reason") or "",
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_reopen_paid_for_correction failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/unfinalize-details", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_unfinalize_details(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            unfinalize_payout_details,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        try:
            row = unfinalize_payout_details(conn, oid, batch_id, actor_id=uid)
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_unfinalize_details failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/unfinalize-and-delete", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_unfinalize_and_delete(batch_id: int):
    """Unfinalize (if needed) and permanently delete a payout batch."""
    conn = get_db()
    try:
        from backend.payroll_operations import delete_payout_batch
        from backend.payroll_payout_details import can_edit_payout_details

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        if not body.get("confirm"):
            return jsonify({"error": "confirm=true is required to delete this batch"}), 400
        oid = _tenant_id()
        try:
            ok = delete_payout_batch(conn, oid, batch_id, unlock_finalized=True)
            if not ok:
                return jsonify({"error": "Batch not found"}), 404
            return jsonify({"ok": True, "deleted_batch_id": int(batch_id)})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_unfinalize_and_delete failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/payout-batches/<int:batch_id>/document-mode", methods=["PUT"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_payout_document_mode(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_edit_payout_details,
            set_batch_document_mode,
        )

        uid = int(g.ta_user["id"])
        if not can_edit_payout_details(conn, uid):
            return jsonify({"error": "Forbidden"}), 403
        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        mode = body.get("document_mode")
        if not mode:
            return jsonify({"error": "document_mode required"}), 400
        try:
            row = set_batch_document_mode(
                conn, oid, batch_id, mode, actor_id=uid
            )
            return jsonify(row)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_payout_document_mode failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/payment-receipt/<int:line_id>",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_payment_receipt(batch_id: int, line_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_finalized_paystub,
            generate_payment_receipt_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        if not can_view_finalized_paystub(conn, uid, batch):
            return jsonify({"error": "Payment receipt not available"}), 403
        fmt = str(request.args.get("format") or "html").lower()
        try:
            html = generate_payment_receipt_html(conn, oid, batch_id, line_id)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if fmt == "json":
            line = next(
                (ln for ln in batch.get("lines") or [] if int(ln["id"]) == int(line_id)),
                None,
            )
            return jsonify({"html": html, "line": line, "batch": batch})
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_payment_receipt failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/vendor-receipt/<int:line_id>",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_vendor_receipt(batch_id: int, line_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_vendor_receipt_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Vendor receipt not available"}), 403
        fmt = str(request.args.get("format") or "html").lower()
        try:
            html = generate_vendor_receipt_html(
                conn, oid, batch_id, line_id, preview=preview
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if fmt == "json":
            line = next(
                (ln for ln in batch.get("lines") or [] if int(ln["id"]) == int(line_id)),
                None,
            )
            return jsonify({"html": html, "line": line, "batch": batch})
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_vendor_receipt failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/vendor-receipts",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_vendor_receipts_batch(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_batch_vendor_receipts_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Vendor receipts not available"}), 403
        try:
            html = generate_batch_vendor_receipts_html(
                conn, oid, batch_id, preview=preview
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_vendor_receipts_batch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/vendors", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_vendors_list():
    conn = get_db()
    try:
        from backend.payroll_vendors import ensure_default_vendor, list_payment_vendors, list_vendors

        oid = _tenant_id()
        include_inactive = str(
            request.args.get("include_inactive") or "1"
        ).lower() in ("1", "true", "yes")
        ensure_default_vendor(conn, oid)
        payment_only = str(request.args.get("payment_only") or "").lower() in (
            "1",
            "true",
            "yes",
        )
        if payment_only:
            return jsonify({"vendors": list_payment_vendors(conn, oid)})
        return jsonify({"vendors": list_vendors(conn, oid, include_inactive=include_inactive)})
    except Exception as e:
        current_app.logger.exception("payroll_vendors_list failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/vendors", methods=["POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_vendors_create():
    conn = get_db()
    try:
        from backend.payroll_vendors import create_vendor

        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        try:
            vendor = create_vendor(
                conn,
                oid,
                name=body.get("name") or "",
                address=body.get("address"),
                logo_url=body.get("logo_url"),
                representative_name=body.get("representative_name"),
                representative_title=body.get("representative_title"),
            )
            return jsonify({"vendor": vendor})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_vendors_create failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/vendors/<int:vendor_id>", methods=["PUT"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_vendors_update(vendor_id: int):
    conn = get_db()
    try:
        from backend.payroll_vendors import update_vendor

        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        try:
            vendor = update_vendor(
                conn,
                oid,
                vendor_id,
                name=body.get("name"),
                address=body.get("address"),
                logo_url=body.get("logo_url"),
                representative_name=body.get("representative_name"),
                representative_title=body.get("representative_title"),
                active=body.get("active"),
            )
            return jsonify({"vendor": vendor})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_vendors_update failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers/<int:user_id>/default-vendor", methods=["PUT"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_worker_default_vendor(user_id: int):
    conn = get_db()
    try:
        from backend.payroll_vendors import set_worker_default_vendor

        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        raw = body.get("vendor_id")
        vendor_id = int(raw) if raw not in (None, "", "null") else None
        try:
            resolved = set_worker_default_vendor(conn, oid, user_id, vendor_id)
            return jsonify({"user_id": user_id, "default_vendor_id": resolved})
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_worker_default_vendor failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/paystub/<int:line_id>",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_paystub(batch_id: int, line_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_paystub_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        copy_mode = str(request.args.get("copy") or "employee")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Paystub not available"}), 403
        fmt = str(request.args.get("format") or "html").lower()
        try:
            html = generate_paystub_html(
                conn, oid, batch_id, line_id, preview=preview, copy_mode=copy_mode
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if fmt == "json":
            line = next(
                (ln for ln in batch.get("lines") or [] if int(ln["id"]) == int(line_id)),
                None,
            )
            return jsonify({"html": html, "line": line, "batch": batch})
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_paystub failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/paystub-preview/<int:line_id>",
    methods=["POST"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_paystub_preview(batch_id: int, line_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            get_payout_batch_details,
            preview_paystub_html,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        if not can_view_paystub(conn, uid, batch, preview=True):
            return jsonify({"error": "Paystub preview not available"}), 403
        body = request.get_json(silent=True) or {}
        copy_mode = str(body.get("copy") or request.args.get("copy") or "employee")
        try:
            html = preview_paystub_html(
                conn,
                oid,
                batch_id,
                line_id,
                body.get("payout_details") or {},
                batch_note=body.get("batch_note"),
                copy_mode=copy_mode,
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_paystub_preview failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/paystubs",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_paystubs_batch(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_batch_paystubs_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        copy_mode = str(request.args.get("copy") or "employee")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Paystubs not available"}), 403
        try:
            html = generate_batch_paystubs_html(
                conn, oid, batch_id, preview=preview, copy_mode=copy_mode
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_paystubs_batch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/employer-packet",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_employer_packet(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_employer_payroll_packet_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Employer packet not available"}), 403
        try:
            html = generate_employer_payroll_packet_html(
                conn, oid, batch_id, preview=preview
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_employer_packet failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route(
    "/payroll/payout-batches/<int:batch_id>/pay-register",
    methods=["GET"],
)
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_payout_pay_register(batch_id: int):
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            can_view_paystub,
            generate_pay_register_html,
            get_payout_batch_details,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        batch = get_payout_batch_details(conn, oid, batch_id)
        if not batch:
            return jsonify({"error": "Not found"}), 404
        preview = str(request.args.get("preview") or "").lower() in ("1", "true", "yes")
        if not can_view_paystub(conn, uid, batch, preview=preview):
            return jsonify({"error": "Pay register not available"}), 403
        try:
            html = generate_pay_register_html(conn, oid, batch_id, preview=preview)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_payout_pay_register failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()



def _payroll_report_query_kwargs():
    """Shared query args for payroll report JSON / Excel / PDF / CSV."""
    period_starts = request.args.getlist("period_start") or []
    period_ends = request.args.getlist("period_end") or []
    if len(period_starts) == 1 and "," in str(period_starts[0]):
        period_starts = [s.strip() for s in str(period_starts[0]).split(",") if s.strip()]
    if len(period_ends) == 1 and "," in str(period_ends[0]):
        period_ends = [s.strip() for s in str(period_ends[0]).split(",") if s.strip()]
    user_id = request.args.get("user_id")
    all_history = str(request.args.get("all_history") or "").lower() in ("1", "true", "yes")
    month = request.args.get("month")
    year = request.args.get("year")
    report_type = request.args.get("report_type")
    return dict(
        period_starts=period_starts or None,
        period_ends=period_ends or None,
        date_from=request.args.get("date_from") or request.args.get("from_date"),
        date_to=request.args.get("date_to") or request.args.get("to_date"),
        all_history=all_history,
        user_id=int(user_id) if user_id else None,
        worker_category=request.args.get("worker_category")
        or request.args.get("employee_category"),
        payroll_status=request.args.get("payroll_status"),
        payment_status=request.args.get("payment_status"),
        report_type=report_type,
        date_basis=request.args.get("date_basis") or "pay_date",
        month=int(month) if month not in (None, "") else None,
        year=int(year) if year not in (None, "") else None,
        comparison_range=int(request.args["comparison_range"])
        if request.args.get("comparison_range") not in (None, "")
        else (
            int(request.args["trend_range"])
            if request.args.get("trend_range") not in (None, "")
            else None
        ),
        trend_range=int(request.args["trend_range"])
        if request.args.get("trend_range") not in (None, "")
        else None,
        compare_with=request.args.get("compare_with") or None,
    )


def _can_view_employee_payroll_detail(conn, user_id: int) -> bool:
    """Full employee payroll rows / drill-down — not analytics-summary alone."""
    return any(
        user_has_perm(conn, int(user_id), k)
        for k in ("users.view", "users.edit", "ta.settings", "payroll.update")
    )


_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN = {
    "error": "Forbidden",
    "detail": "You do not have permission to view employee payroll details.",
}


@ta_bp.route("/payroll/labor-cost-analysis", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view", "ta.monitor")
def payroll_labor_cost_analysis():
    """Read-only Labor Cost Analysis. Does not change payroll amounts."""
    conn = get_db()
    try:
        from backend.labor_cost_analysis import load_labor_cost_analysis
        from backend.ta_helpers import json_safe

        oid = _tenant_id()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        user_ids = []
        for part in str(request.args.get("user_ids") or "").split(","):
            text = part.strip()
            if text:
                user_ids.append(int(text))
        if user_ids and not can_detail:
            return jsonify(_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN), 403
        report = load_labor_cost_analysis(
            conn,
            oid,
            preset=request.args.get("preset") or "current_week",
            start=request.args.get("start") or request.args.get("date_from"),
            end=request.args.get("end") or request.args.get("date_to"),
            frequency=request.args.get("frequency") or "weekly",
            compare=request.args.get("compare") or "none",
            compare_start=request.args.get("compare_start"),
            compare_end=request.args.get("compare_end"),
            classification=request.args.get("classification") or "all",
            user_ids=user_ids,
            status=request.args.get("status") or "finalized",
            include_employee_detail=can_detail,
        )
        return jsonify(json_safe(report))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_labor_cost_analysis failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/report", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view")
def payroll_report():
    """Comprehensive payroll report across periods and employee categories."""
    conn = get_db()
    try:
        from backend.payroll_report import query_payroll_report

        oid = _tenant_id()
        kwargs = _payroll_report_query_kwargs()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        if kwargs.get("user_id") and not can_detail:
            return jsonify(_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN), 403
        kwargs["include_employee_detail"] = can_detail
        report = query_payroll_report(conn, oid, **kwargs)
        return jsonify(report)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_report failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/report/meta", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view")
def payroll_report_meta():
    conn = get_db()
    try:
        from backend.payroll_report import list_report_employees, list_report_periods

        oid = _tenant_id()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        return jsonify(
            {
                "employees": list_report_employees(conn, oid) if can_detail else [],
                "periods": list_report_periods(conn, oid),
                "can_view_employee_detail": can_detail,
                "date_match_rule": (
                    "Monthly Payroll Paid uses the official batch Pay Date. "
                    "To see payments by their individual Eastern Time dates, use Custom Date Range → Actual Paid Date."
                ),
                "report_types": [
                    {"value": "payroll_period", "label": "Payroll Period Report"},
                    {
                        "value": "monthly_paid",
                        "label": "Monthly Payroll Paid — Based on Pay Date",
                    },
                    {
                        "value": "custom_range",
                        "label": "Custom Date Range",
                    },
                    {"value": "all_history", "label": "All payroll history"},
                ],
                "date_basis_options": [
                    {"value": "pay_date", "label": "Official Pay Date"},
                    {"value": "period_overlap", "label": "Payroll Period Overlap"},
                    {"value": "actual_paid_date", "label": "Actual Paid Date (ET)"},
                ],
                "ytd_note": (
                    "Report date filters do not change paystub YTD calculations. "
                    "Period end is not shown as a confirmed Pay Date in monthly reports."
                ),
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_report_meta failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/report/export.xlsx", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view")
def payroll_report_export_xlsx():
    conn = get_db()
    try:
        from backend.payroll_report import build_payroll_report_xlsx, query_payroll_report

        oid = _tenant_id()
        kwargs = _payroll_report_query_kwargs()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        if kwargs.get("user_id") and not can_detail:
            return jsonify(_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN), 403
        kwargs["include_employee_detail"] = can_detail
        report = query_payroll_report(conn, oid, **kwargs)
        if not can_detail:
            report = {
                **report,
                "rows": [],
                "groups": [],
                "analytics_only_export": True,
            }
            if report.get("analytics"):
                report["analytics"] = {
                    **report["analytics"],
                    "groups": [],
                    "employee_summaries_by_category": {},
                }
        data = build_payroll_report_xlsx(report)
        return (
            data,
            200,
            {
                "Content-Type": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
                "Content-Disposition": 'attachment; filename="payroll-dashboard.xlsx"',
            },
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_report_export_xlsx failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/report/export.csv", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view")
def payroll_report_export_csv():
    conn = get_db()
    try:
        from backend.payroll_report import build_payroll_report_csv, query_payroll_report

        oid = _tenant_id()
        kwargs = _payroll_report_query_kwargs()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        if kwargs.get("user_id") and not can_detail:
            return jsonify(_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN), 403
        kwargs["include_employee_detail"] = can_detail
        report = query_payroll_report(conn, oid, **kwargs)
        if not can_detail:
            report = {
                **report,
                "rows": [],
                "groups": [],
                "analytics_only_export": True,
            }
        data = build_payroll_report_csv(report)
        return (
            data,
            200,
            {
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": 'attachment; filename="payroll-dashboard.csv"',
            },
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_report_export_csv failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/report/export.pdf", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit", "payroll.analytics.view")
def payroll_report_export_pdf():
    """Returns HTML for client-side PDF rendering (same pattern as paystubs)."""
    conn = get_db()
    try:
        from backend.payroll_report import build_payroll_report_html, query_payroll_report

        oid = _tenant_id()
        kwargs = _payroll_report_query_kwargs()
        can_detail = _can_view_employee_payroll_detail(conn, g.ta_user["id"])
        if kwargs.get("user_id") and not can_detail:
            return jsonify(_EMPLOYEE_PAYROLL_DETAIL_FORBIDDEN), 403
        kwargs["include_employee_detail"] = can_detail
        report = query_payroll_report(conn, oid, **kwargs)
        if not can_detail:
            report = {
                **report,
                "rows": [],
                "groups": [],
                "dashboard_only": True,
            }
            if report.get("analytics"):
                report["analytics"] = {
                    **report["analytics"],
                    "groups": [],
                    "employee_summaries_by_category": {},
                }
        html = build_payroll_report_html(report)
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_report_export_pdf failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/paystub-archive/meta", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_paystub_archive_meta():
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            _parse_archive_batch_ids,
            fetch_finalized_archive_batches,
            list_paystub_archive_employees,
        )

        oid = _tenant_id()
        worker_category = str(request.args.get("worker_category") or "all").strip()
        pay_period_start = (request.args.get("pay_period_start") or "").strip() or None
        pay_period_end = (request.args.get("pay_period_end") or "").strip() or None
        batch_ids = _parse_archive_batch_ids(request.args.get("batch_ids"))
        batches = fetch_finalized_archive_batches(
            conn,
            oid,
            worker_category=worker_category,
            pay_period_start=pay_period_start,
            pay_period_end=pay_period_end,
            batch_ids=batch_ids,
        )
        employees = list_paystub_archive_employees(
            conn,
            oid,
            worker_category=worker_category,
            pay_period_start=pay_period_start,
            pay_period_end=pay_period_end,
            batch_ids=batch_ids,
        )
        return jsonify(
            {
                "batches": batches,
                "employees": employees,
                "batch_count": len(batches),
                "employee_count": len(employees),
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_paystub_archive_meta failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/paystub-archive", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_paystub_archive_html():
    conn = get_db()
    try:
        from backend.payroll_payout_details import (
            _parse_archive_batch_ids,
            generate_employee_paystub_archive_html,
        )

        oid = _tenant_id()
        uid = int(g.ta_user["id"])
        worker_category = str(request.args.get("worker_category") or "all").strip()
        pay_period_start = (request.args.get("pay_period_start") or "").strip() or None
        pay_period_end = (request.args.get("pay_period_end") or "").strip() or None
        batch_ids = _parse_archive_batch_ids(request.args.get("batch_ids"))
        user_id_raw = (request.args.get("user_id") or "").strip()
        user_id = int(user_id_raw) if user_id_raw.isdigit() else None
        copy_mode = str(request.args.get("copy") or "employee")
        try:
            html = generate_employee_paystub_archive_html(
                conn,
                oid,
                uid,
                worker_category=worker_category,
                pay_period_start=pay_period_start,
                pay_period_end=pay_period_end,
                user_id=user_id,
                batch_ids=batch_ids,
                copy_mode=copy_mode,
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        return html, 200, {"Content-Type": "text/html; charset=utf-8"}
    except Exception as e:
        current_app.logger.exception("payroll_paystub_archive_html failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/accountant/ytd", methods=["GET"])
@require_auth
@require_any_perm("ta.settings", "users.view", "users.edit")
def payroll_accountant_ytd():
    conn = get_db()
    try:
        from backend.payroll_operations import accountant_ytd_summary

        oid = _tenant_id()
        return jsonify(
            {
                "items": accountant_ytd_summary(
                    conn,
                    oid,
                    year=request.args.get("year", type=int),
                    worker_category=request.args.get("worker_category"),
                )
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_accountant_ytd failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/pto/<int:user_id>", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.settings", "users.edit")
def payroll_employee_pto(user_id: int):
    conn = get_db()
    try:
        from backend.payroll_accrual import get_sick_leave_balance, manual_sick_adjustment

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_sick_leave_balance(conn, oid, int(user_id)))
        body = request.get_json(silent=True) or {}
        hours_delta = float(body.get("hours_delta") or 0)
        note = str(body.get("admin_note") or "").strip()
        out = manual_sick_adjustment(
            conn,
            oid,
            int(user_id),
            hours_delta=hours_delta,
            admin_note=note,
            created_by=int(g.ta_user["id"]),
        )
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_employee_pto failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


# --- Payroll scheduling (Phase 1) ---


@ta_bp.route("/payroll/schedule/settings", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_settings():
    conn = get_db()
    try:
        from backend.payroll_schedule import get_org_schedule_settings, update_org_schedule_settings

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_org_schedule_settings(conn, oid))
        if not user_has_perm(conn, g.ta_user["id"], "ta.settings"):
            return jsonify({"error": "Admin settings permission required"}), 403
        body = request.get_json(silent=True) or {}
        out = update_org_schedule_settings(conn, oid, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_settings failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_list_create():
    conn = get_db()
    try:
        from backend.payroll_schedule import create_schedule_entry, list_schedule_entries

        oid = _tenant_id()
        if request.method == "GET":
            start = request.args.get("start_date") or date.today().isoformat()
            end = request.args.get("end_date") or start
            return jsonify({"items": list_schedule_entries(conn, oid, start_date=start, end_date=end)})
        body = request.get_json(silent=True) or {}
        out = create_schedule_entry(conn, oid, body, created_by=int(g.ta_user["id"]))
        conn.commit()
        return jsonify(out), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_list_create failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/<int:entry_id>", methods=["PATCH", "DELETE"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_entry(entry_id: int):
    conn = get_db()
    try:
        from backend.payroll_schedule import delete_schedule_entry, update_schedule_entry

        oid = _tenant_id()
        if request.method == "DELETE":
            delete_schedule_entry(conn, oid, entry_id)
            conn.commit()
            return jsonify({"ok": True})
        body = request.get_json(silent=True) or {}
        out = update_schedule_entry(conn, oid, entry_id, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_entry failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view")
def payroll_schedule_workers():
    conn = get_db()
    try:
        from backend.payroll_schedule import list_workers, list_workers_enriched

        active_only = request.args.get("active_only", "0") == "1"
        enriched = request.args.get("enriched", "1") != "0"
        loader = list_workers_enriched if enriched else list_workers
        return jsonify({"items": loader(conn, _tenant_id(), active_only=active_only)})
    except Exception as e:
        current_app.logger.exception("payroll_schedule_workers failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers/employer-affiliations", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view")
def payroll_worker_employer_affiliations():
    conn = get_db()
    try:
        from backend.payroll_employer_affiliation import list_employer_affiliation_rows

        return jsonify({"items": list_employer_affiliation_rows(conn, _tenant_id())})
    except Exception as e:
        current_app.logger.exception("payroll_worker_employer_affiliations failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers/by-user/<int:user_id>/employer-affiliation", methods=["PUT"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view", "users.edit")
def payroll_worker_employer_affiliation(user_id: int):
    conn = get_db()
    try:
        from backend.payroll_employer_affiliation import save_employer_affiliation

        if not user_has_perm(conn, g.ta_user["id"], "users.edit") and not user_has_perm(
            conn, g.ta_user["id"], "ta.settings"
        ):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        out = save_employer_affiliation(
            conn,
            _tenant_id(),
            user_id,
            str(body.get("employer_affiliation") or ""),
        )
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_worker_employer_affiliation failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers/by-user/<int:user_id>/scheduling", methods=["GET", "PUT"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings", "users.view", "users.edit")
def payroll_worker_scheduling_profile(user_id: int):
    conn = get_db()
    try:
        from backend.payroll_schedule import get_scheduling_profile_bundle, save_scheduling_profile

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_scheduling_profile_bundle(conn, oid, user_id))
        if not user_has_perm(conn, g.ta_user["id"], "users.edit") and not user_has_perm(
            conn, g.ta_user["id"], "ta.settings"
        ):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        out = save_scheduling_profile(conn, oid, user_id, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_worker_scheduling_profile failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/workers/<int:worker_profile_id>/availability", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_worker_availability(worker_profile_id: int):
    conn = get_db()
    try:
        from backend.payroll_schedule import get_worker_availability, save_worker_availability

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_worker_availability(conn, oid, worker_profile_id))
        body = request.get_json(silent=True) or {}
        out = save_worker_availability(conn, oid, worker_profile_id, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_worker_availability failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/weekly-summary", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_weekly_summary():
    conn = get_db()
    try:
        from backend.payroll_schedule import weekly_summary
        from backend.payroll_identity import payroll_week_bounds

        oid = _tenant_id()
        week_start = request.args.get("week_start")
        if not week_start:
            ws, _ = payroll_week_bounds(conn, date.today(), oid)
            week_start = ws.isoformat()
        return jsonify(weekly_summary(conn, oid, week_start))
    except Exception as e:
        current_app.logger.exception("payroll_schedule_weekly_summary failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/overtime-risk", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_overtime_risk():
    conn = get_db()
    try:
        from backend.payroll_schedule import overtime_risk_report
        from backend.payroll_identity import payroll_week_bounds

        oid = _tenant_id()
        week_start = request.args.get("week_start")
        if not week_start:
            ws, _ = payroll_week_bounds(conn, date.today(), oid)
            week_start = ws.isoformat()
        return jsonify(overtime_risk_report(conn, oid, week_start))
    except Exception as e:
        current_app.logger.exception("payroll_schedule_overtime_risk failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/replacement-suggestions", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_replacement_suggestions():
    conn = get_db()
    try:
        from backend.payroll_schedule import replacement_suggestions

        entry_id = request.args.get("schedule_entry_id", type=int)
        if not entry_id:
            return jsonify({"error": "schedule_entry_id required"}), 400
        return jsonify(replacement_suggestions(conn, _tenant_id(), entry_id))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_replacement_suggestions failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/plan", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_plan():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import load_plan_bundle

        oid = _tenant_id()
        start = request.args.get("start_date") or date.today().isoformat()
        end = request.args.get("end_date") or start
        return jsonify(load_plan_bundle(conn, oid, start_date=start, end_date=end))
    except Exception as e:
        current_app.logger.exception("payroll_schedule_plan failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/plan/save-draft", methods=["POST"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_save_draft():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import save_draft_entries

        body = request.get_json(silent=True) or {}
        out = save_draft_entries(
            conn, _tenant_id(), body.get("entries") or [], created_by=int(g.ta_user["id"])
        )
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_save_draft failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/plan/publish", methods=["POST"])
@require_auth
@require_any_perm("ta.settings")
def payroll_schedule_publish():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import publish_schedule

        body = request.get_json(silent=True) or {}
        start = body.get("start_date")
        end = body.get("end_date")
        if not start or not end:
            return jsonify({"error": "start_date and end_date required"}), 400
        out = publish_schedule(
            conn,
            _tenant_id(),
            start_date=start,
            end_date=end,
            changed_by=int(g.ta_user["id"]),
            note=body.get("note"),
        )
        conn.commit()
        return jsonify(out)
    except Exception as e:
        current_app.logger.exception("payroll_schedule_publish failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/suggestions", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_schedule_suggestions():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import suggest_workers_for_shift

        shift_id = request.args.get("shift_id", type=int)
        if not shift_id:
            return jsonify({"error": "shift_id required"}), 400
        return jsonify(
            suggest_workers_for_shift(
                conn,
                _tenant_id(),
                work_date=request.args.get("work_date") or date.today().isoformat(),
                shift_id=request.args.get("shift_id", type=int),
                work_stream_id=request.args.get("work_stream_id", type=int),
                role_id=request.args.get("role_id", type=int),
                start_time=request.args.get("start_time"),
                end_time=request.args.get("end_time"),
                break_minutes=request.args.get("break_minutes", 0, type=int),
                exclude_entry_id=request.args.get("exclude_entry_id", type=int),
            )
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_suggestions failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/generate-roster", methods=["POST"])
@require_auth
@require_any_perm("ta.settings")
def payroll_schedule_generate_roster():
    conn = get_db()
    try:
        from backend.payroll_roster_generator import generate_roster_draft

        oid = _tenant_id()
        body = request.get_json(silent=True) or {}
        out = generate_roster_draft(conn, oid, body)
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_schedule_generate_roster failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/coverage-targets", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.settings")
def payroll_schedule_coverage_targets():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import list_coverage_targets, save_coverage_targets

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify({"items": list_coverage_targets(conn, oid)})
        body = request.get_json(silent=True) or {}
        items = save_coverage_targets(conn, oid, body.get("items") or [])
        conn.commit()
        return jsonify({"items": items})
    except Exception as e:
        current_app.logger.exception("payroll_schedule_coverage_targets failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/change-log", methods=["GET"])
@require_auth
@require_any_perm("ta.settings")
def payroll_schedule_change_log():
    conn = get_db()
    try:
        from backend.payroll_schedule_planner import list_change_log

        return jsonify(
            {
                "items": list_change_log(
                    conn,
                    _tenant_id(),
                    start_date=request.args.get("start_date"),
                    limit=request.args.get("limit", 50, type=int),
                )
            }
        )
    except Exception as e:
        current_app.logger.exception("payroll_schedule_change_log failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/funding-forecast", methods=["GET"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_funding_forecast():
    conn = get_db()
    try:
        from backend.payroll_funding_forecast import build_funding_forecast

        oid = _tenant_id()
        as_of = request.args.get("date")
        location_id = request.args.get("location_id", type=int)
        worker_category = request.args.get("worker_category")
        include_draft = request.args.get("include_draft")
        include_published = request.args.get("include_published")
        return jsonify(
            build_funding_forecast(
                conn,
                oid,
                as_of_date=as_of,
                location_id=location_id,
                worker_category=worker_category,
                include_draft=None if include_draft is None else include_draft.lower() in ("1", "true", "yes"),
                include_published=None
                if include_published is None
                else include_published.lower() in ("1", "true", "yes"),
            )
        )
    except Exception as e:
        current_app.logger.exception("payroll_funding_forecast failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/planning-maintenance", methods=["GET", "PUT"])
@require_auth
@require_any_perm("ta.settings")
def payroll_planning_maintenance():
    """Scheduling extras, forecast assumptions, machine capacity placeholders (admin)."""
    conn = get_db()
    try:
        from backend.payroll_planning_settings import (
            get_planning_maintenance_extras,
            save_planning_maintenance_extras,
        )

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_planning_maintenance_extras(conn, oid))
        body = request.get_json(silent=True) or {}
        out = save_planning_maintenance_extras(conn, oid, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_planning_maintenance failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/calendar-settings", methods=["GET", "PUT"])
@require_auth
@require_any_perm("ta.monitor", "ta.settings")
def payroll_calendar_settings():
    conn = get_db()
    try:
        from backend.payroll_funding_forecast import get_calendar_settings, save_calendar_settings

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify(get_calendar_settings(conn, oid))
        if not user_has_perm(conn, g.ta_user["id"], "ta.settings"):
            return jsonify({"error": "Forbidden"}), 403
        body = request.get_json(silent=True) or {}
        out = save_calendar_settings(conn, oid, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_calendar_settings failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


# --- Partner roster share links ---


@ta_bp.route("/payroll/schedule/roster-share-links", methods=["GET", "POST"])
@require_auth
@require_any_perm("ta.settings", "ta.monitor")
def payroll_roster_share_links():
    conn = get_db()
    try:
        from backend.payroll_roster_share import create_share_link, list_share_links

        oid = _tenant_id()
        if request.method == "GET":
            return jsonify({"items": list_share_links(conn, oid)})
        body = request.get_json(silent=True) or {}
        out = create_share_link(conn, oid, body, created_by=int(g.ta_user["id"]))
        conn.commit()
        return jsonify(out), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_roster_share_links failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


@ta_bp.route("/payroll/schedule/roster-share-links/<int:link_id>", methods=["PATCH", "DELETE"])
@require_auth
@require_perm("ta.settings")
def payroll_roster_share_link(link_id: int):
    conn = get_db()
    try:
        from backend.payroll_roster_share import revoke_share_link, update_share_link

        oid = _tenant_id()
        if request.method == "DELETE":
            revoke_share_link(conn, oid, link_id)
            conn.commit()
            return jsonify({"ok": True})
        body = request.get_json(silent=True) or {}
        out = update_share_link(conn, oid, link_id, body)
        conn.commit()
        return jsonify(out)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        current_app.logger.exception("payroll_roster_share_link failed")
        return jsonify({"error": str(e)}), 500
    finally:
        conn.close()


_CORRECT_SESSIONS_PERMISSION_READY = False


def ensure_correct_sessions_permission(conn) -> None:
    global _CORRECT_SESSIONS_PERMISSION_READY
    if _CORRECT_SESSIONS_PERMISSION_READY:
        return
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM permissions WHERE perm_key=%s LIMIT 1", ("ta.correct_sessions",))
    existing = cursor.fetchone()
    if existing:
        perm_id = existing[0]
        cursor.execute(
            """
            SELECT 1
            FROM role_permissions rp
            JOIN roles r ON r.id = rp.role_id
            WHERE rp.permission_id=%s AND UPPER(r.code)='OPS'
            LIMIT 1
            """,
            (perm_id,),
        )
        if cursor.fetchone():
            _CORRECT_SESSIONS_PERMISSION_READY = True
            return
    cursor.execute(
        """
        INSERT IGNORE INTO permissions (
          perm_key, description, route_key, route_label, section_key, section_label, action_key, sort_order
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            "ta.correct_sessions",
            "Correct role sessions and breaks without payroll administration",
            "ta",
            "Time and attendance",
            "sessions",
            "Session correction",
            "update",
            45,
        ),
    )
    cursor.execute("SELECT id FROM permissions WHERE perm_key=%s LIMIT 1", ("ta.correct_sessions",))
    row = cursor.fetchone()
    perm_id = row[0] if row else None
    if perm_id:
        cursor.execute(
            """
            INSERT IGNORE INTO role_permissions (role_id, permission_id)
            SELECT r.id, %s
            FROM roles r
            WHERE UPPER(r.code) IN ('OPS', 'MANAGER')
            """,
            (perm_id,),
        )
    conn.commit()
    _CORRECT_SESSIONS_PERMISSION_READY = True


def register_ta_routes(app):
    import backend.mobile_pin_payroll_routes  # noqa: F401 — registers PIN payroll routes
    import backend.shift_job_tracking_routes  # noqa: F401 — registers job-tracking routes on ta_bp

    app.register_blueprint(ta_bp, url_prefix="/api/ta")
