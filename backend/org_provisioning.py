"""Idempotent organization onboarding. Does not copy another company's records."""

from __future__ import annotations

from typing import Any

from backend.tenant_entitlements import new_company_module_map

PWA_SETTING_KEY = "pwa_config_json"
NOTIFICATION_IDENTITY_KEY = "notification_identity_mode"
SHARED_ONESIGNAL_MODE = "shared_app_external_id"


def _table_exists(cursor, name: str) -> bool:
    from backend.ta_helpers import table_exists

    return table_exists(cursor, name)


def _has_column(cursor, table: str, column: str) -> bool:
    from backend.ta_helpers import table_has_column

    return table_has_column(cursor, table, column)


def write_module_map(cursor, organization_id: int, modules: dict[str, bool]) -> None:
    if not _table_exists(cursor, "tenant_entitlements"):
        return
    oid = int(organization_id)
    for key, enabled in modules.items():
        cursor.execute(
            """
            INSERT INTO tenant_entitlements (organization_id, module_key, enabled)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE enabled = VALUES(enabled)
            """,
            (oid, key, 1 if enabled else 0),
        )


def ensure_notification_identity(cursor, organization_id: int) -> None:
    """Record that this company uses lo-{org}-{user} on the existing OneSignal app."""
    if not _table_exists(cursor, "system_settings"):
        return
    oid = int(organization_id)
    cursor.execute(
        """
        INSERT INTO system_settings (organization_id, skey, svalue)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE svalue = svalue
        """,
        (oid, NOTIFICATION_IDENTITY_KEY, SHARED_ONESIGNAL_MODE),
    )


def ensure_pwa_config(cursor, organization_id: int, display_name: str, slug: str) -> None:
    if not _table_exists(cursor, "system_settings"):
        return
    import json

    payload = json.dumps(
        {
            "name": display_name,
            "short_name": display_name[:12] or slug,
            "slug": slug,
            "start_path": f"/pin/{slug}",
            "scope": "/",
        }
    )
    cursor.execute(
        """
        INSERT INTO system_settings (organization_id, skey, svalue)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE svalue = IF(svalue IS NULL OR svalue = '', VALUES(svalue), svalue)
        """,
        (int(organization_id), PWA_SETTING_KEY, payload),
    )


def seed_new_company_modules(cursor, organization_id: int, module_keys) -> None:
    if not _table_exists(cursor, "tenant_entitlements"):
        return
    cursor.execute(
        "SELECT 1 FROM tenant_entitlements WHERE organization_id=%s LIMIT 1",
        (int(organization_id),),
    )
    if cursor.fetchone():
        return
    write_module_map(cursor, organization_id, new_company_module_map(module_keys))


def provision_organization(
    cursor,
    conn,
    organization_id: int,
    slug: str,
    display_name: str,
    module_keys,
) -> dict[str, Any]:
    """Fill configuration gaps. Never overwrites entitlement rows that already exist."""
    from backend.app import bootstrap_organization_supporting_rows

    bootstrap_organization_supporting_rows(cursor, conn, int(organization_id), slug)
    seed_new_company_modules(cursor, organization_id, module_keys)
    ensure_notification_identity(cursor, organization_id)
    ensure_pwa_config(cursor, organization_id, display_name, slug)
    conn.commit()
    return isolation_report(cursor, organization_id)


def isolation_report(cursor, organization_id: int) -> dict[str, Any]:
    oid = int(organization_id)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    cursor.execute("SELECT id, slug, active FROM organizations WHERE id=%s", (oid,))
    org = cursor.fetchone()
    add("organization", bool(org), "row present" if org else "missing organization")

    if _table_exists(cursor, "tenant_entitlements"):
        cursor.execute(
            "SELECT COUNT(*) AS n FROM tenant_entitlements WHERE organization_id=%s",
            (oid,),
        )
        row = cursor.fetchone() or {}
        n = int(row.get("n") or 0) if isinstance(row, dict) else int(row[0])
        add("modules_explicit", n > 0, f"{n} entitlement rows")
    else:
        add("modules_explicit", False, "tenant_entitlements missing")

    if _table_exists(cursor, "payroll_period_settings") and _has_column(
        cursor, "payroll_period_settings", "organization_id"
    ):
        cursor.execute(
            "SELECT 1 FROM payroll_period_settings WHERE organization_id=%s LIMIT 1",
            (oid,),
        )
        add("payroll_calendar", bool(cursor.fetchone()), "period settings")
    else:
        add("payroll_calendar", False, "payroll period settings are not org-scoped")

    if _table_exists(cursor, "system_settings"):
        cursor.execute(
            "SELECT svalue FROM system_settings WHERE organization_id=%s AND skey=%s",
            (oid, NOTIFICATION_IDENTITY_KEY),
        )
        row = cursor.fetchone()
        mode = (row.get("svalue") if isinstance(row, dict) else (row[0] if row else None)) if row else None
        add(
            "notification_identity",
            mode == SHARED_ONESIGNAL_MODE,
            str(mode or "unset"),
        )
    else:
        add("notification_identity", False, "system_settings missing")

    if _table_exists(cursor, "payroll_profiles") and _has_column(cursor, "users", "organization_id"):
        cursor.execute(
            """
            SELECT COUNT(*) AS n
            FROM payroll_profiles p
            JOIN users u ON u.id = p.user_id
            WHERE u.organization_id = %s
            """,
            (oid,),
        )
        row = cursor.fetchone() or {}
        n = int(row.get("n") or 0) if isinstance(row, dict) else int(row[0])
        add("payroll_profiles_follow_user_org", True, f"{n} profiles joined through users.organization_id")
    else:
        add("payroll_profiles_follow_user_org", False, "payroll profiles cannot be joined to an organization")

    return {"organization_id": oid, "ok": all(c["ok"] for c in checks), "checks": checks}
