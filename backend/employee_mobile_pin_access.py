"""
Phase 5B.1 / 5B.2 — Employee Mobile PIN Access.

Controls which PIN-launcher applications an employee may open.
Independent of:
  - Organization pin_menu feature flags
  - Phase 5C Allowed Work Assignments
  - Weekday Tasks / Stock / Revenue & Cost assignments

Rollout / defaults (Phase 5B.2)
-------------------------------
Per-organization marker in ``employee_mobile_pin_access_backfill`` (no global cutover):

1. **Unmarked org:** missing access row → temporary all-allow (deploy window).
2. **Legacy migrated:** controlled operator backfill inserts all-true for eligible
   active PIN employees, verifies completeness, then writes marker
   ``init_mode=legacy_grant``. Request paths never auto-grant.
3. **New org:** platform create/bootstrap writes marker ``init_mode=new_org`` with
   zero grants. New / first-PIN employees get explicit rows with ``switch_role`` and
   ``take_break`` ON and other modules OFF (Role + Take a Break are floor defaults).
   Clock In/Out is org hub policy — not a People Mobile PIN Access checkbox.
4. **Marked org:** missing row → all-deny (never "missing = allow all").
5. **Defaults migration** ``role_take_break_defaults_v1``: normal employees → Role +
   Take a Break; wipe legacy blanket checklist/inventory/revenue; preserve deliberate
   optional grants (manager ``updated_by_user_id`` and/or ``team_status``). Skip
   SUPER_ADMIN / PLATFORM_ADMIN system users.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from backend.ta_helpers import invalidate_schema_cache, table_exists, table_has_column

# Keep in sync with COLUMN_BY_KEY, save/load SQL, People MobilePinAccessPanel,
# and PIN hub / break-start enforcement. Dropping a key from MODULE_KEYS
# silently ignores People UI saves for that module (team_status bug class).
#
# ``clock`` remains a stored column for compatibility but is NOT part of the
# configurable People Mobile PIN app-access list. Clock In/Out is gated by org
# hub settings (allow_clock_from_hub), not per-employee allow_clock.
MODULE_KEYS = (
    "clock",
    "switch_role",
    "take_break",
    "checklist",
    "inventory",
    "revenue_cost",
    "team_status",
    "cleaning_tasks",
    "cleaning_task_review",
    "checkout",
    "rush_checkout",
    "scan_chronology",
    "machines",
    "report_issue",
    "ops_dashboard",
    "payroll",
    "payroll_details",
    "payroll_payment",
    "recording_equipment",
)

# People → Mobile PIN Access checkboxes (and required PUT body fields).
PEOPLE_MOBILE_PIN_ACCESS_KEYS = (
    "switch_role",
    "take_break",
    "checklist",
    "inventory",
    "revenue_cost",
    "team_status",
    "cleaning_tasks",
    "cleaning_task_review",
    "checkout",
    "rush_checkout",
    "scan_chronology",
    "machines",
    "report_issue",
    "ops_dashboard",
    "payroll",
    "payroll_details",
    "payroll_payment",
    "recording_equipment",
)

PAYROLL_SUB_GRANTS = ("payroll_details", "payroll_payment")

# Hub / PIN enforcement AND-gates. Clock is never employee-enforced.
# take_break is enforced on pin-break/start + hub Take a Break tile (not Resume).
ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES = frozenset(
    {
        "switch_role",
        "take_break",
        "checklist",
        "inventory",
        "revenue_cost",
        "team_status",
        "cleaning_tasks",
        "cleaning_task_review",
        "checkout",
        "rush_checkout",
        "recording_equipment",
    }
)

# A verified hub session may open these modules for an administrator when the
# saved Mobile PIN grant allows them. A blank module still cannot mint a session.
ADMIN_PIN_SESSION_MODULES = frozenset(
    {
        "checklist",
        "inventory",
        "revenue_cost",
        "team_status",
        "cleaning_tasks",
        "cleaning_task_review",
        "checkout",
        "rush_checkout",
        "machines",
        "issues",
        "ops_dashboard",
        "scan_chronology",
        "payroll",
    }
)

# Stay off in the pre-marker missing-row fallback and in legacy backfill inserts.
DEFAULT_OFF_EVEN_WHEN_UNMARKED = frozenset(
    {
        "checkout",
        "rush_checkout",
        "scan_chronology",
        "machines",
        "report_issue",
        "ops_dashboard",
        "payroll",
        *PAYROLL_SUB_GRANTS,
        "recording_equipment",
    }
)

# DB column ↔ API/feature key
COLUMN_BY_KEY = {
    "clock": "allow_clock",
    "switch_role": "allow_switch_role",
    "take_break": "allow_take_break",
    "checklist": "allow_checklist",
    "inventory": "allow_inventory",
    "revenue_cost": "allow_revenue_cost",
    "team_status": "allow_team_status",
    "cleaning_tasks": "allow_cleaning_tasks",
    "cleaning_task_review": "allow_cleaning_task_review",
    "checkout": "allow_checkout",
    "rush_checkout": "allow_rush_checkout",
    "scan_chronology": "allow_scan_chronology",
    "machines": "allow_machines",
    "report_issue": "allow_report_issue",
    "ops_dashboard": "allow_ops_dashboard",
    "payroll": "allow_payroll",
    "payroll_details": "allow_payroll_details",
    "payroll_payment": "allow_payroll_payment",
    "recording_equipment": "allow_recording_equipment",
}

KEY_BY_COLUMN = {v: k for k, v in COLUMN_BY_KEY.items()}

BACKFILL_MARKER_TABLE = "employee_mobile_pin_access_backfill"
ACCESS_TABLE = "employee_mobile_pin_access"
MIGRATIONS_TABLE = "employee_mobile_pin_access_migrations"
ROLE_TAKE_BREAK_DEFAULTS_MIGRATION = "role_take_break_defaults_v1"

INIT_MODE_LEGACY_GRANT = "legacy_grant"
INIT_MODE_NEW_ORG = "new_org"

_LOCK_PREFIX = "mpa_legacy_bf_"
_LOCK_TIMEOUT_SEC = 10

DENIED_MODULE_MESSAGE = "That application is not available for this employee."
AUDIT_ENTITY = "employee_mobile_pin_access"
AUDIT_ACTION = "employee_mobile_pin_access.updated"

# Washpro platform/system roles — do not rewrite their Mobile PIN Access rows
# when applying the Role + Take a Break defaults migration.
SYSTEM_ROLE_CODES = frozenset({"SUPER_ADMIN", "PLATFORM_ADMIN"})

OPTIONAL_APP_KEYS = ("checklist", "inventory", "revenue_cost", "team_status")


class MobilePinAccessDeniedError(PermissionError):
    """Raised when an employee opens a PIN module they are not allowed to use."""

    def __init__(self, message: str = DENIED_MODULE_MESSAGE):
        super().__init__(message)
        self.status = 403


class MobilePinAccessBackfillError(RuntimeError):
    """Controlled legacy backfill failed; transaction rolled back when applicable."""


def _all_false() -> dict[str, bool]:
    return {k: False for k in MODULE_KEYS}


def _all_true() -> dict[str, bool]:
    """Pre-marker compatibility defaults — Role + Take a Break, checkout lanes off."""
    grants = _new_employee_default_grants()
    for key in DEFAULT_OFF_EVEN_WHEN_UNMARKED:
        grants[key] = False
    return grants


def _new_employee_default_grants() -> dict[str, bool]:
    """Canonical defaults for newly created / newly PIN'd normal employees."""
    grants = _all_false()
    grants["switch_role"] = True
    grants["take_break"] = True
    # clock stays False — Clock In/Out is not a Mobile PIN app-access grant.
    return grants


def ensure_employee_mobile_pin_access_tables(cursor) -> None:
    """Idempotent schema only — never grants rows or marks organizations."""
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ACCESS_TABLE} (
          organization_id INT NOT NULL,
          user_id INT NOT NULL,
          allow_clock TINYINT(1) NOT NULL DEFAULT 0,
          allow_switch_role TINYINT(1) NOT NULL DEFAULT 0,
          allow_take_break TINYINT(1) NOT NULL DEFAULT 1,
          allow_checklist TINYINT(1) NOT NULL DEFAULT 0,
          allow_inventory TINYINT(1) NOT NULL DEFAULT 0,
          allow_revenue_cost TINYINT(1) NOT NULL DEFAULT 0,
          allow_team_status TINYINT(1) NOT NULL DEFAULT 0,
          allow_cleaning_tasks TINYINT(1) NOT NULL DEFAULT 0,
          allow_cleaning_task_review TINYINT(1) NOT NULL DEFAULT 0,
          allow_issues TINYINT(1) NULL DEFAULT NULL,
          updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
          updated_by_user_id INT NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (organization_id, user_id),
          INDEX idx_empa_user (user_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {BACKFILL_MARKER_TABLE} (
          organization_id INT NOT NULL PRIMARY KEY,
          backfilled_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          employees_granted INT NOT NULL DEFAULT 0,
          init_mode VARCHAR(32) NOT NULL DEFAULT '{INIT_MODE_LEGACY_GRANT}'
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MIGRATIONS_TABLE} (
          organization_id INT NOT NULL,
          migration_key VARCHAR(64) NOT NULL,
          applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (organization_id, migration_key)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    invalidate_schema_cache()
    if table_exists(cursor, ACCESS_TABLE) and not table_has_column(
        cursor, ACCESS_TABLE, "allow_team_status"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_team_status TINYINT(1) NOT NULL DEFAULT 0
              AFTER allow_revenue_cost
            """
        )
        invalidate_schema_cache()
    if table_exists(cursor, ACCESS_TABLE) and not table_has_column(
        cursor, ACCESS_TABLE, "allow_cleaning_tasks"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_cleaning_tasks TINYINT(1) NOT NULL DEFAULT 0
              AFTER allow_team_status
            """
        )
        invalidate_schema_cache()
    if table_exists(cursor, ACCESS_TABLE) and not table_has_column(
        cursor, ACCESS_TABLE, "allow_cleaning_task_review"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_cleaning_task_review TINYINT(1) NOT NULL DEFAULT 0
              AFTER allow_cleaning_tasks
            """
        )
        invalidate_schema_cache()
    # NULL means "not configured": keep the previous role or Task Review rule.
    # 1 grants the Issues tile. 0 hides it and denies the module.
    if table_exists(cursor, ACCESS_TABLE) and not table_has_column(
        cursor, ACCESS_TABLE, "allow_issues"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_issues TINYINT(1) NULL DEFAULT NULL
              AFTER allow_cleaning_task_review
            """
        )
        invalidate_schema_cache()
    ensure_checkout_lane_permission_columns(cursor)
    ensure_scan_chronology_permission_column(cursor)
    ensure_machines_permission_column(cursor)
    ensure_report_issue_permission_column(cursor)
    ensure_dashboard_payroll_columns(cursor)
    ensure_clock_in_requirement_column(cursor)
    # Existing floor staff kept Take a Break; DEFAULT 1 avoids trapping workers.
    if table_exists(cursor, ACCESS_TABLE) and not table_has_column(
        cursor, ACCESS_TABLE, "allow_take_break"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_take_break TINYINT(1) NOT NULL DEFAULT 1
              AFTER allow_switch_role
            """
        )
        invalidate_schema_cache()
    if table_exists(cursor, BACKFILL_MARKER_TABLE) and not table_has_column(
        cursor, BACKFILL_MARKER_TABLE, "init_mode"
    ):
        cursor.execute(
            f"""
            ALTER TABLE {BACKFILL_MARKER_TABLE}
              ADD COLUMN init_mode VARCHAR(32) NOT NULL DEFAULT '{INIT_MODE_LEGACY_GRANT}'
            """
        )
        invalidate_schema_cache()


def _org_is_backfilled(cursor, organization_id: int) -> bool:
    if not table_exists(cursor, BACKFILL_MARKER_TABLE):
        return False
    cursor.execute(
        f"SELECT 1 FROM {BACKFILL_MARKER_TABLE} WHERE organization_id = %s LIMIT 1",
        (int(organization_id),),
    )
    return bool(cursor.fetchone())


def _mark_org_backfilled(
    cursor,
    organization_id: int,
    employees_granted: int,
    *,
    init_mode: str,
) -> None:
    cursor.execute(
        f"""
        INSERT INTO {BACKFILL_MARKER_TABLE}
          (organization_id, backfilled_at, employees_granted, init_mode)
        VALUES (%s, NOW(), %s, %s)
        """,
        (int(organization_id), int(employees_granted), str(init_mode)),
    )


def ensure_scan_chronology_permission_column(cursor) -> None:
    """Add the Scan Chronology grant. Existing rows stay off. This does not grant anyone."""
    if not table_exists(cursor, ACCESS_TABLE):
        return
    if table_has_column(cursor, ACCESS_TABLE, "allow_scan_chronology"):
        return
    try:
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_scan_chronology TINYINT(1) NOT NULL DEFAULT 0
            """
        )
    except Exception as exc:
        errno = getattr(exc, "errno", None)
        if errno != 1060 and "Duplicate column" not in str(exc):
            raise
    invalidate_schema_cache()


def ensure_clock_in_requirement_column(cursor) -> None:
    """Add the per-feature clock-in map. NULL keeps the production defaults."""
    if not table_exists(cursor, ACCESS_TABLE):
        return
    if table_has_column(cursor, ACCESS_TABLE, "clock_in_required_json"):
        return
    try:
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN clock_in_required_json JSON NULL
            """
        )
    except Exception as exc:
        errno = getattr(exc, "errno", None)
        if errno != 1060 and "Duplicate column" not in str(exc):
            raise
    invalidate_schema_cache()


def ensure_dashboard_payroll_columns(cursor) -> None:
    """Add Dashboard and Payroll grants. Existing rows stay off."""
    if not table_exists(cursor, ACCESS_TABLE):
        return
    for column in ("allow_ops_dashboard", "allow_payroll"):
        if table_has_column(cursor, ACCESS_TABLE, column):
            continue
        try:
            cursor.execute(
                f"""
                ALTER TABLE {ACCESS_TABLE}
                  ADD COLUMN {column} TINYINT(1) NOT NULL DEFAULT 0
                """
            )
        except Exception as exc:
            errno = getattr(exc, "errno", None)
            if errno != 1060 and "Duplicate column" not in str(exc):
                raise
        invalidate_schema_cache()


def ensure_report_issue_permission_column(cursor) -> None:
    """Add the Report Issue grant. Existing rows stay off. This does not grant anyone."""
    if not table_exists(cursor, ACCESS_TABLE):
        return
    if table_has_column(cursor, ACCESS_TABLE, "allow_report_issue"):
        return
    try:
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_report_issue TINYINT(1) NOT NULL DEFAULT 0
            """
        )
    except Exception as exc:
        errno = getattr(exc, "errno", None)
        if errno != 1060 and "Duplicate column" not in str(exc):
            raise
    invalidate_schema_cache()


def ensure_machines_permission_column(cursor) -> None:
    """Add the Machines grant. Existing rows stay off. This does not grant anyone."""
    if not table_exists(cursor, ACCESS_TABLE):
        return
    if table_has_column(cursor, ACCESS_TABLE, "allow_machines"):
        return
    try:
        cursor.execute(
            f"""
            ALTER TABLE {ACCESS_TABLE}
              ADD COLUMN allow_machines TINYINT(1) NOT NULL DEFAULT 0
            """
        )
    except Exception as exc:
        errno = getattr(exc, "errno", None)
        if errno != 1060 and "Duplicate column" not in str(exc):
            raise
    invalidate_schema_cache()


def ensure_checkout_lane_permission_columns(cursor) -> None:
    """Add Checkout and Rush Checkout grants. Existing rows receive DEFAULT 0.

    A second or overlapping ADD is ignored. This does not turn any grant on.
    """
    if not table_exists(cursor, ACCESS_TABLE):
        return
    for column in ("allow_checkout", "allow_rush_checkout"):
        if table_has_column(cursor, ACCESS_TABLE, column):
            continue
        try:
            cursor.execute(
                f"""
                ALTER TABLE {ACCESS_TABLE}
                  ADD COLUMN {column} TINYINT(1) NOT NULL DEFAULT 0
                """
            )
        except Exception as exc:
            errno = getattr(exc, "errno", None)
            if errno != 1060 and "Duplicate column" not in str(exc):
                raise
        invalidate_schema_cache()


def ensure_org_mobile_pin_access_backfill(cursor, organization_id: int) -> None:
    """
    Schema-only ensure for request paths.

    Does not grant employees or write markers. Legacy grants require
    ``run_org_mobile_pin_access_legacy_backfill``; new orgs use
    ``initialize_new_org_mobile_pin_access_marker``.

    Hot path: skip CREATE TABLE IF NOT EXISTS when both tables already exist
    (table_exists is process-cached). CREATE IF NOT EXISTS is ~300ms on Azure MySQL
    even when the table is present.
    """
    oid = int(organization_id)
    if (
        table_exists(cursor, ACCESS_TABLE)
        and table_exists(cursor, BACKFILL_MARKER_TABLE)
        and table_exists(cursor, MIGRATIONS_TABLE)
    ):
        if (
            not table_has_column(cursor, ACCESS_TABLE, "allow_team_status")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_take_break")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_issues")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_checkout")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_rush_checkout")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_scan_chronology")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_machines")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_report_issue")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_ops_dashboard")
            or not table_has_column(cursor, ACCESS_TABLE, "allow_payroll")
            or not table_has_column(cursor, ACCESS_TABLE, "clock_in_required_json")
        ):
            ensure_employee_mobile_pin_access_tables(cursor)
        ensure_role_take_break_defaults_migration(cursor, oid)
        return
    ensure_employee_mobile_pin_access_tables(cursor)
    ensure_role_take_break_defaults_migration(cursor, oid)


def initialize_new_org_mobile_pin_access_marker(cursor, organization_id: int) -> bool:
    """
    Explicit new-org policy: marker with zero grants (init_mode=new_org).
    Idempotent. Returns True when a marker row was inserted.
    """
    ensure_employee_mobile_pin_access_tables(cursor)
    oid = int(organization_id)
    if _org_is_backfilled(cursor, oid):
        return False
    cursor.execute(
        f"""
        INSERT IGNORE INTO {BACKFILL_MARKER_TABLE}
          (organization_id, backfilled_at, employees_granted, init_mode)
        VALUES (%s, NOW(), 0, %s)
        """,
        (oid, INIT_MODE_NEW_ORG),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) > 0


def _lock_name(organization_id: int) -> str:
    return f"{_LOCK_PREFIX}{int(organization_id)}"


def _fetch_int_ids(rows) -> list[int]:
    out: list[int] = []
    for row in rows or []:
        try:
            if isinstance(row, dict):
                val = row.get("user_id", row.get("id"))
            else:
                val = row[0]
            out.append(int(val))
        except (TypeError, ValueError, IndexError, AttributeError, KeyError):
            continue
    return out


def _list_eligible_pin_employee_ids(cursor, organization_id: int) -> list[int]:
    if not table_exists(cursor, "payroll_profiles") or not table_exists(cursor, "users"):
        return []
    cursor.execute(
        """
        SELECT u.id AS user_id
        FROM users u
        INNER JOIN payroll_profiles pp ON pp.user_id = u.id
        WHERE u.organization_id = %s
          AND u.active = 1
          AND pp.attendance_pin_hash IS NOT NULL
        ORDER BY u.id
        """,
        (int(organization_id),),
    )
    return _fetch_int_ids(cursor.fetchall())


def _list_access_user_ids(
    cursor, organization_id: int, user_ids: list[int]
) -> set[int]:
    if not user_ids:
        return set()
    placeholders = ", ".join(["%s"] * len(user_ids))
    cursor.execute(
        f"""
        SELECT user_id FROM {ACCESS_TABLE}
        WHERE organization_id = %s AND user_id IN ({placeholders})
        """,
        (int(organization_id), *user_ids),
    )
    return set(_fetch_int_ids(cursor.fetchall()))


def _insert_all_true_rows(
    cursor, organization_id: int, user_ids: list[int]
) -> int:
    """Insert Role + Take a Break defaults (legacy backfill path for unmarked orgs)."""
    if not user_ids:
        return 0
    defaults = _new_employee_default_grants()
    values_sql = ", ".join(
        ["(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())"] * len(user_ids)
    )
    params: list[Any] = []
    for uid in user_ids:
        params.extend(
            [
                int(organization_id),
                int(uid),
                1 if defaults["clock"] else 0,
                1 if defaults["switch_role"] else 0,
                1 if defaults["take_break"] else 0,
                1 if defaults["checklist"] else 0,
                1 if defaults["inventory"] else 0,
                1 if defaults["revenue_cost"] else 0,
                1 if defaults["team_status"] else 0,
                1 if defaults.get("cleaning_tasks") else 0,
                1 if defaults.get("cleaning_task_review") else 0,
            ]
        )
    cursor.execute(
        f"""
        INSERT INTO {ACCESS_TABLE}
          (organization_id, user_id,
           allow_clock, allow_switch_role, allow_take_break, allow_checklist,
           allow_inventory, allow_revenue_cost, allow_team_status,
           allow_cleaning_tasks, allow_cleaning_task_review, created_at)
        VALUES {values_sql}
        """,
        tuple(params),
    )
    return len(user_ids)


def _organization_exists(cursor, organization_id: int) -> bool:
    if not table_exists(cursor, "organizations"):
        return True
    cursor.execute(
        "SELECT id FROM organizations WHERE id = %s LIMIT 1",
        (int(organization_id),),
    )
    return bool(cursor.fetchone())


def _skipped_non_eligible(cursor, organization_id: int, eligible: set[int]) -> list[dict]:
    """Users in-org who are not eligible (inactive or missing PIN) — reporting only."""
    if not table_exists(cursor, "users"):
        return []
    cursor.execute(
        """
        SELECT u.id AS user_id, u.active,
               CASE WHEN pp.attendance_pin_hash IS NULL THEN 0 ELSE 1 END AS has_pin
        FROM users u
        LEFT JOIN payroll_profiles pp ON pp.user_id = u.id
        WHERE u.organization_id = %s
        ORDER BY u.id
        """,
        (int(organization_id),),
    )
    skipped: list[dict] = []
    for row in cursor.fetchall() or []:
        try:
            uid = int(row.get("user_id") if isinstance(row, dict) else row[0])
        except (TypeError, ValueError, IndexError, AttributeError):
            continue
        if uid in eligible:
            continue
        active = bool(row.get("active") if isinstance(row, dict) else True)
        has_pin = bool(row.get("has_pin") if isinstance(row, dict) else False)
        reasons = []
        if not active:
            reasons.append("inactive")
        if not has_pin:
            reasons.append("no_attendance_pin")
        skipped.append({"user_id": uid, "reasons": reasons or ["not_eligible"]})
    return skipped


def run_org_mobile_pin_access_legacy_backfill(
    conn,
    organization_id: int,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    """
    Transaction-owned, single-organization legacy all-true backfill.

    Marker is written only after every eligible employee has an access row.
    Never touches another organization.
    """
    oid = int(organization_id)
    report: dict[str, Any] = {
        "organization_id": oid,
        "dry_run": bool(dry_run),
        "eligible_employees": [],
        "eligible_count": 0,
        "rows_inserted": 0,
        "planned_inserts": [],
        "already_present": [],
        "skipped": [],
        "warnings": [],
        "completion_verified": False,
        "marker": "none",
        "init_mode": INIT_MODE_LEGACY_GRANT,
        "already_complete": False,
        "ok": False,
    }

    prior_autocommit = getattr(conn, "autocommit", True)
    lock_acquired = False
    cursor = None
    try:
        conn.autocommit = False
        cursor = conn.cursor(dictionary=True)

        # Schema outside the grant transaction semantics: DDL may implicit-commit.
        # Callers should prefer applying SQL first; this remains idempotent.
        ensure_employee_mobile_pin_access_tables(cursor)
        try:
            conn.commit()
        except Exception:
            pass

        if not _organization_exists(cursor, oid):
            report["warnings"].append("organization_not_found")
            report["ok"] = False
            return report

        if not dry_run:
            cursor.execute(
                "SELECT GET_LOCK(%s, %s) AS got",
                (_lock_name(oid), _LOCK_TIMEOUT_SEC),
            )
            lock_row = cursor.fetchone() or {}
            got = lock_row.get("got") if isinstance(lock_row, dict) else (
                lock_row[0] if lock_row else 0
            )
            if int(got or 0) != 1:
                report["warnings"].append("lock_timeout")
                report["ok"] = False
                return report
            lock_acquired = True

        if _org_is_backfilled(cursor, oid):
            report["already_complete"] = True
            report["marker"] = "already_present"
            report["completion_verified"] = True
            report["ok"] = True
            eligible = _list_eligible_pin_employee_ids(cursor, oid)
            report["eligible_employees"] = eligible
            report["eligible_count"] = len(eligible)
            present = sorted(_list_access_user_ids(cursor, oid, eligible))
            report["already_present"] = present
            report["skipped"] = _skipped_non_eligible(cursor, oid, set(eligible))
            return report

        eligible = _list_eligible_pin_employee_ids(cursor, oid)
        eligible_set = set(eligible)
        report["eligible_employees"] = eligible
        report["eligible_count"] = len(eligible)
        report["skipped"] = _skipped_non_eligible(cursor, oid, eligible_set)

        present = _list_access_user_ids(cursor, oid, eligible)
        report["already_present"] = sorted(present)
        to_insert = [uid for uid in eligible if uid not in present]
        report["planned_inserts"] = list(to_insert)

        if dry_run:
            report["rows_inserted"] = 0
            report["marker"] = "would_write"
            # Completeness after planned inserts
            report["completion_verified"] = True
            report["ok"] = True
            return report

        if to_insert:
            _insert_all_true_rows(cursor, oid, to_insert)
        report["rows_inserted"] = len(to_insert)

        verified = _list_access_user_ids(cursor, oid, eligible)
        missing = [uid for uid in eligible if uid not in verified]
        if missing:
            raise MobilePinAccessBackfillError(
                f"completeness check failed; missing access rows for user_ids={missing}"
            )
        report["completion_verified"] = True

        _mark_org_backfilled(
            cursor,
            oid,
            len(to_insert),
            init_mode=INIT_MODE_LEGACY_GRANT,
        )
        conn.commit()
        report["marker"] = "written"
        report["ok"] = True
        return report
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        report["completion_verified"] = False
        report["marker"] = "none"
        report["ok"] = False
        raise
    finally:
        if lock_acquired and cursor is not None:
            try:
                cursor.execute(
                    "SELECT RELEASE_LOCK(%s) AS released",
                    (_lock_name(oid),),
                )
                cursor.fetchone()
            except Exception:
                pass
        try:
            if cursor is not None:
                cursor.close()
        except Exception:
            pass
        try:
            conn.autocommit = prior_autocommit
        except Exception:
            pass


def _row_to_access(row: Optional[dict]) -> Optional[dict[str, bool]]:
    if not row:
        return None
    out = {}
    for key, col in COLUMN_BY_KEY.items():
        out[key] = bool(row.get(col))
    return out


def get_access_row(cursor, organization_id: int, user_id: int) -> Optional[dict]:
    """
    Hot-path read. Caller must ensure schema via ``ensure_org_mobile_pin_access_backfill``
    (skips CREATE TABLE IF NOT EXISTS when tables already exist).
    """
    if not table_exists(cursor, ACCESS_TABLE):
        return None
    issues_sql = (
        ", allow_issues"
        if table_has_column(cursor, ACCESS_TABLE, "allow_issues")
        else ""
    )
    # Columns are added by ensure_employee_mobile_pin_access_tables before this read.
    lane_sql = (
        ", allow_checkout, allow_rush_checkout, allow_scan_chronology, "
        "allow_machines, allow_report_issue, allow_ops_dashboard, allow_payroll"
    )
    # This module uses an explicitly applied migration, never hot-path DDL.
    equipment_sql = (
        ", allow_recording_equipment"
        if table_has_column(cursor, ACCESS_TABLE, "allow_recording_equipment")
        else ""
    )
    payroll_sql = "".join(
        f", {COLUMN_BY_KEY[key]}"
        for key in PAYROLL_SUB_GRANTS
        if table_has_column(cursor, ACCESS_TABLE, COLUMN_BY_KEY[key])
    )
    cursor.execute(
        f"""
        SELECT organization_id, user_id,
               allow_clock, allow_switch_role, allow_take_break, allow_checklist,
               allow_inventory, allow_revenue_cost, allow_team_status,
               allow_cleaning_tasks, allow_cleaning_task_review
               {issues_sql}
               {lane_sql}{equipment_sql}{payroll_sql},
               updated_at, updated_by_user_id, created_at
        FROM {ACCESS_TABLE}
        WHERE organization_id = %s AND user_id = %s
        LIMIT 1
        """,
        (int(organization_id), int(user_id)),
    )
    row = cursor.fetchone()
    return row if isinstance(row, dict) or row is None else None


def resolve_employee_mobile_pin_access(
    cursor, organization_id: int, user_id: int
) -> dict[str, bool]:
    """
    Effective employee module grants.

    After org marker exists: missing row → all false.
    Before org is marked (bounded deploy window): missing row → all true
    so staff are not locked out before controlled legacy backfill runs.
    """
    ensure_org_mobile_pin_access_backfill(cursor, int(organization_id))
    row = get_access_row(cursor, int(organization_id), int(user_id))
    parsed = _row_to_access(row if isinstance(row, dict) else None)
    if parsed is not None:
        if isinstance(row, dict) and row.get("allow_issues") is not None:
            parsed["issues"] = bool(row.get("allow_issues"))
        return parsed
    if _org_is_backfilled(cursor, int(organization_id)):
        return _all_false()
    # Temporary pre-marker compatibility only.
    return _all_true()


def explicit_issues_grant(cursor, organization_id: int, user_id: int) -> Optional[bool]:
    """Stored Issues choice. None means the employee has not been configured yet."""
    try:
        ready = table_exists(cursor, ACCESS_TABLE) and table_has_column(
            cursor, ACCESS_TABLE, "allow_issues"
        )
    except AttributeError:
        return None
    if not ready:
        return None
    row = get_access_row(cursor, int(organization_id), int(user_id))
    if not isinstance(row, dict) or row.get("allow_issues") is None:
        return None
    return bool(row.get("allow_issues"))


def employee_allows_module(
    cursor, organization_id: int, user_id: int, module_key: str
) -> bool:
    key = str(module_key or "").strip()
    if key not in MODULE_KEYS:
        return False
    access = resolve_employee_mobile_pin_access(cursor, organization_id, user_id)
    return bool(access.get(key))


def admin_may_open_pin_module(pin_hub_module: Any) -> bool:
    """Administrators open a named hub module. They do not get a general PIN session."""
    return str(pin_hub_module or "").strip() in ADMIN_PIN_SESSION_MODULES


def employee_module_enforced(module_key: str) -> bool:
    """True when this Phase 5B.1 step activates employee gating for the module."""
    return str(module_key or "").strip() in ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES


def assert_employee_allows_module(
    cursor, organization_id: int, user_id: int, module_key: str
) -> None:
    """
    Enforce employee Mobile PIN Access for an activated module.
    No-op when the module is not yet in ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES
    (later Phase 5B.1 steps expand that set).
    """
    key = str(module_key or "").strip()
    if not employee_module_enforced(key):
        return
    if not employee_allows_module(cursor, organization_id, user_id, key):
        raise MobilePinAccessDeniedError()


def assert_optional_pin_hub_module(
    cursor, organization_id: int, user_id: int, pin_hub_module: Any
) -> None:
    """
    Unlock-time gate for PIN Hub feature unlocks.

    When ``pin_hub_module`` is omitted/blank (kiosk / generic unlock), no-op.
    When present, runs ``assert_employee_allows_module`` — inactive modules
    (Clock) remain no-ops until activated.
    """
    key = str(pin_hub_module or "").strip()
    if not key:
        return
    assert_employee_allows_module(cursor, organization_id, user_id, key)


def ensure_new_employee_mobile_pin_access(
    cursor,
    organization_id: int,
    user_id: int,
    *,
    actor_user_id: Optional[int] = None,
) -> None:
    """
    Explicit default row for a new / newly PIN'd employee *after* the org is marked.

    Defaults: ``switch_role`` + ``take_break`` ON; clock / checklist / inventory /
    revenue_cost / team_status OFF.
    Before the org marker exists, do nothing so controlled legacy all-true backfill
    can still apply to employees present at migration.
    INSERT IGNORE so existing manager grants are never overwritten.
    """
    ensure_org_mobile_pin_access_backfill(cursor, int(organization_id))
    if not _org_is_backfilled(cursor, int(organization_id)):
        return
    defaults = _new_employee_default_grants()
    cursor.execute(
        f"""
        INSERT IGNORE INTO {ACCESS_TABLE}
          (organization_id, user_id,
           allow_clock, allow_switch_role, allow_take_break, allow_checklist,
           allow_inventory, allow_revenue_cost, allow_team_status,
           updated_by_user_id, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """,
        (
            int(organization_id),
            int(user_id),
            1 if defaults["clock"] else 0,
            1 if defaults["switch_role"] else 0,
            1 if defaults["take_break"] else 0,
            1 if defaults["checklist"] else 0,
            1 if defaults["inventory"] else 0,
            1 if defaults["revenue_cost"] else 0,
            1 if defaults["team_status"] else 0,
            int(actor_user_id) if actor_user_id is not None else None,
        ),
    )


def _list_active_user_ids(cursor, organization_id: int) -> list[int]:
    if not table_exists(cursor, "users"):
        return []
    cursor.execute(
        """
        SELECT id AS user_id
        FROM users
        WHERE organization_id = %s AND active = 1
        ORDER BY id
        """,
        (int(organization_id),),
    )
    return _fetch_int_ids(cursor.fetchall())


def enable_switch_role_for_org_active_users(
    conn,
    organization_id: int,
    *,
    dry_run: bool = True,
    actor_user_id: Optional[int] = None,
) -> dict[str, Any]:
    """
    Enable Mobile PIN Access ``switch_role`` for every active user in an org.

    Does not grant checklist / inventory / revenue_cost / clock.
    INSERT missing rows with Role-only defaults; UPDATE existing rows to set
    ``allow_switch_role=1`` without changing other module flags.
    """
    oid = int(organization_id)
    report: dict[str, Any] = {
        "organization_id": oid,
        "dry_run": bool(dry_run),
        "active_users": 0,
        "role_on_before": 0,
        "role_on_after": 0,
        "rows_inserted": 0,
        "rows_updated": 0,
        "already_on": 0,
        "excluded_inactive": 0,
        "user_ids_enabled": [],
        "excluded_users": [],
    }
    cursor = conn.cursor(dictionary=True)
    try:
        ensure_employee_mobile_pin_access_tables(cursor)
        ensure_org_mobile_pin_access_backfill(cursor, oid)
        active_ids = _list_active_user_ids(cursor, oid)
        report["active_users"] = len(active_ids)

        if table_exists(cursor, "users"):
            cursor.execute(
                """
                SELECT id AS user_id
                FROM users
                WHERE organization_id = %s AND (active = 0 OR active IS NULL)
                ORDER BY id
                """,
                (oid,),
            )
            inactive = _fetch_int_ids(cursor.fetchall())
            report["excluded_inactive"] = len(inactive)
            report["excluded_users"] = [
                {"user_id": uid, "reasons": ["inactive"]} for uid in inactive
            ]

        before_on = 0
        to_insert: list[int] = []
        to_update: list[int] = []
        already: list[int] = []
        for uid in active_ids:
            row = get_access_row(cursor, oid, uid)
            if row is None:
                to_insert.append(uid)
                continue
            if bool(row.get("allow_switch_role")):
                before_on += 1
                already.append(uid)
            else:
                to_update.append(uid)
        report["role_on_before"] = before_on
        report["already_on"] = len(already)

        if dry_run:
            report["rows_inserted"] = len(to_insert)
            report["rows_updated"] = len(to_update)
            report["role_on_after"] = before_on + len(to_insert) + len(to_update)
            report["user_ids_enabled"] = sorted(to_insert + to_update)
            return report

        actor = int(actor_user_id) if actor_user_id is not None else None
        defaults = _new_employee_default_grants()
        for uid in to_insert:
            cursor.execute(
                f"""
                INSERT INTO {ACCESS_TABLE}
                  (organization_id, user_id,
                   allow_clock, allow_switch_role, allow_take_break, allow_checklist,
                   allow_inventory, allow_revenue_cost, allow_team_status,
                   updated_by_user_id, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                """,
                (
                    oid,
                    int(uid),
                    1 if defaults["clock"] else 0,
                    1 if defaults["switch_role"] else 0,
                    1 if defaults["take_break"] else 0,
                    1 if defaults["checklist"] else 0,
                    1 if defaults["inventory"] else 0,
                    1 if defaults["revenue_cost"] else 0,
                    1 if defaults["team_status"] else 0,
                    actor,
                ),
            )
        for uid in to_update:
            cursor.execute(
                f"""
                UPDATE {ACCESS_TABLE}
                SET allow_switch_role = 1,
                    updated_by_user_id = %s
                WHERE organization_id = %s AND user_id = %s
                """,
                (actor, oid, int(uid)),
            )
        conn.commit()
        report["rows_inserted"] = len(to_insert)
        report["rows_updated"] = len(to_update)
        report["role_on_after"] = before_on + len(to_insert) + len(to_update)
        report["user_ids_enabled"] = sorted(to_insert + to_update)
        return report
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            cursor.close()
        except Exception:
            pass


def serialize_mobile_pin_access(cursor, organization_id: int, user_id: int) -> dict[str, bool]:
    """Manager API payload — always module booleans (resolved effective grants)."""
    return resolve_employee_mobile_pin_access(cursor, organization_id, user_id)


def manager_mobile_pin_access_payload(
    cursor, organization_id: int, user_id: int
) -> dict[str, Any]:
    """Load for People UI; 404 if employee not in org."""
    ensure_employee_mobile_pin_access_tables(cursor)
    oid = int(organization_id)
    ensure_role_take_break_defaults_migration(cursor, oid)
    uid = int(user_id)
    if table_exists(cursor, "users"):
        cursor.execute(
            "SELECT id FROM users WHERE id = %s AND organization_id = %s LIMIT 1",
            (uid, oid),
        )
        if not cursor.fetchone():
            raise LookupError("Employee not found")
    access = serialize_mobile_pin_access(cursor, oid, uid)
    row = get_access_row(cursor, oid, uid)
    # People UI does not edit clock; always report false so it is not mistaken
    # for a configurable Mobile PIN app.
    people = {k: bool(access.get(k)) for k in PEOPLE_MOBILE_PIN_ACCESS_KEYS}
    explicit_issues = row.get("allow_issues") if isinstance(row, dict) else None
    if not isinstance(row, dict) or explicit_issues is None:
        from backend.management_pin_access import user_holds_pin_management_role

        issues_access = "inherited"
        issues_effective = user_holds_pin_management_role(cursor, uid)
    else:
        issues_effective = bool(explicit_issues)
        issues_access = "allow" if issues_effective else "deny"
    from backend.mobile_pin_clock import load_clock_requirements

    return {
        **people,
        "issues_access": issues_access,
        "issues_effective": issues_effective,
        "clock_in_required": load_clock_requirements(cursor, oid, uid),
        "clock": False,
        "has_explicit_row": row is not None,
        "org_backfilled": _org_is_backfilled(cursor, oid),
    }


def _coerce_bool(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if value in (0, 1, "0", "1"):
        return bool(int(value))
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    raise ValueError(f"{field} must be a boolean")


def _clock_json_param(raw: Any, *, previous: Optional[dict] = None):
    if not isinstance(raw, dict):
        return None
    import json

    from backend.mobile_pin_clock import normalize_clock_requirements

    if previous is not None:
        raw = {
            **{key: previous[key] for key in ("recording_equipment", *PAYROLL_SUB_GRANTS)},
            **raw,
        }
    return json.dumps(normalize_clock_requirements(raw))


def mobile_pin_access_grants_from_body(data: Optional[dict]) -> dict[str, Any]:
    """PUT body for People → Mobile PIN Access.

    ``issues`` is included only when the client sent it. ``null`` means inherited
    (store NULL). Omitting the key leaves the stored choice unchanged, so a save
    of the other tiles cannot turn an inherited employee into an explicit deny.
    """
    body = data if isinstance(data, dict) else {}
    grants = {key: body.get(key) for key in PEOPLE_MOBILE_PIN_ACCESS_KEYS}
    if "issues" in body:
        grants["issues"] = body.get("issues")
    if "clock_in_required" in body:
        grants["clock_in_required"] = body.get("clock_in_required")
    return grants


def save_employee_mobile_pin_access(
    cursor,
    organization_id: int,
    user_id: int,
    *,
    grants: dict[str, Any],
    actor_user_id: Optional[int] = None,
    write_audit_fn: Optional[Callable] = None,
) -> dict[str, bool]:
    """
    Upsert People Mobile PIN Access app grants.

    Requires ``PEOPLE_MOBILE_PIN_ACCESS_KEYS``. ``clock`` is always stored False —
    Clock In/Out is not a configurable Mobile PIN app permission.
    """
    ensure_employee_mobile_pin_access_tables(cursor)
    oid = int(organization_id)
    ensure_role_take_break_defaults_migration(cursor, oid)
    uid = int(user_id)

    if table_exists(cursor, "users"):
        cursor.execute(
            "SELECT id FROM users WHERE id = %s AND organization_id = %s LIMIT 1",
            (uid, oid),
        )
        if not cursor.fetchone():
            raise LookupError("Employee not found")

    before = serialize_mobile_pin_access(cursor, oid, uid)
    after: dict[str, bool] = {}
    for key in PEOPLE_MOBILE_PIN_ACCESS_KEYS:
        if key in ("recording_equipment", *PAYROLL_SUB_GRANTS) and grants.get(key) is None:
            # An older People client must not reset the new permission.
            after[key] = before[key]
            continue
        if key not in grants or (
            key in DEFAULT_OFF_EVEN_WHEN_UNMARKED and grants.get(key) is None
        ):
            if key in DEFAULT_OFF_EVEN_WHEN_UNMARKED:
                after[key] = False
                continue
            raise ValueError(f"Missing required field: {key}")
        after[key] = _coerce_bool(grants[key], key)
    after["clock"] = False
    # omit: client did not mention Issues — keep the stored value.
    # inherit: client chose Inherited — store NULL.
    # set: client chose Allow or Deny.
    issues_mode = "omit"
    issues_value = None
    if "issues" in grants:
        raw_issues = grants["issues"]
        if raw_issues is None:
            issues_mode = "inherit"
        else:
            issues_value = 1 if _coerce_bool(raw_issues, "issues") else 0
            issues_mode = "set"
            after["issues"] = bool(issues_value)
    if issues_mode == "inherit":
        issues_update = "allow_issues = NULL"
    elif issues_mode == "set":
        issues_update = "allow_issues = VALUES(allow_issues)"
    else:
        issues_update = "allow_issues = COALESCE(VALUES(allow_issues), allow_issues)"

    equipment_ready = table_has_column(cursor, ACCESS_TABLE, "allow_recording_equipment")
    if not equipment_ready and after["recording_equipment"]:
        raise ValueError("Recording Equipment access requires the Recording Equipment migration.")
    equipment_column = ", allow_recording_equipment" if equipment_ready else ""
    equipment_placeholder = ", %s" if equipment_ready else ""
    equipment_update = (
        "allow_recording_equipment = VALUES(allow_recording_equipment),"
        if equipment_ready else ""
    )
    payroll_keys_ready = [
        key for key in PAYROLL_SUB_GRANTS
        if table_has_column(cursor, ACCESS_TABLE, COLUMN_BY_KEY[key])
    ]
    if any(after[key] and key not in payroll_keys_ready for key in PAYROLL_SUB_GRANTS):
        raise ValueError("Payroll Details and Payment access require the mobile payroll migration.")
    payroll_columns = "".join(f", {COLUMN_BY_KEY[key]}" for key in payroll_keys_ready)
    payroll_placeholders = ", %s" * len(payroll_keys_ready)
    payroll_updates = "".join(
        f"{COLUMN_BY_KEY[key]} = VALUES({COLUMN_BY_KEY[key]}), "
        for key in payroll_keys_ready if grants.get(key) is not None
    )
    clock_values = grants.get("clock_in_required")
    from backend.mobile_pin_clock import load_clock_requirements

    previous_clock = (
        load_clock_requirements(cursor, oid, uid)
        if isinstance(clock_values, dict)
        and any(key not in clock_values for key in ("recording_equipment", *PAYROLL_SUB_GRANTS))
        else None
    )
    cursor.execute(
        f"""
        INSERT INTO {ACCESS_TABLE}
          (organization_id, user_id,
           allow_clock, allow_switch_role, allow_take_break, allow_checklist,
           allow_inventory, allow_revenue_cost, allow_team_status,
           allow_cleaning_tasks, allow_cleaning_task_review, allow_issues,
           allow_checkout, allow_rush_checkout, allow_scan_chronology, allow_machines,
           allow_report_issue, allow_ops_dashboard, allow_payroll, clock_in_required_json{equipment_column}{payroll_columns},
           updated_by_user_id, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s{equipment_placeholder}{payroll_placeholders}, %s, NOW())
        ON DUPLICATE KEY UPDATE
          allow_clock = VALUES(allow_clock),
          allow_switch_role = VALUES(allow_switch_role),
          allow_take_break = VALUES(allow_take_break),
          allow_checklist = VALUES(allow_checklist),
          allow_inventory = VALUES(allow_inventory),
          allow_revenue_cost = VALUES(allow_revenue_cost),
          allow_team_status = VALUES(allow_team_status),
          allow_cleaning_tasks = VALUES(allow_cleaning_tasks),
          allow_cleaning_task_review = VALUES(allow_cleaning_task_review),
          {issues_update},
          allow_checkout = VALUES(allow_checkout),
          allow_rush_checkout = VALUES(allow_rush_checkout),
          allow_scan_chronology = VALUES(allow_scan_chronology),
          allow_machines = VALUES(allow_machines),
          allow_report_issue = VALUES(allow_report_issue),
          allow_ops_dashboard = VALUES(allow_ops_dashboard),
          allow_payroll = VALUES(allow_payroll),
          clock_in_required_json = COALESCE(VALUES(clock_in_required_json), clock_in_required_json),
          {equipment_update}
          {payroll_updates}
          updated_by_user_id = VALUES(updated_by_user_id),
          updated_at = NOW()
        """,
        (
            oid,
            uid,
            0,
            1 if after["switch_role"] else 0,
            1 if after["take_break"] else 0,
            1 if after["checklist"] else 0,
            1 if after["inventory"] else 0,
            1 if after["revenue_cost"] else 0,
            1 if after["team_status"] else 0,
            1 if after["cleaning_tasks"] else 0,
            1 if after["cleaning_task_review"] else 0,
            issues_value,
            1 if after["checkout"] else 0,
            1 if after["rush_checkout"] else 0,
            1 if after["scan_chronology"] else 0,
            1 if after["machines"] else 0,
            1 if after["report_issue"] else 0,
            1 if after["ops_dashboard"] else 0,
            1 if after["payroll"] else 0,
            _clock_json_param(clock_values, previous=previous_clock),
            *((int(after["recording_equipment"]),) if equipment_ready else ()),
            *(int(after[key]) for key in payroll_keys_ready),
            int(actor_user_id) if actor_user_id is not None else None,
        ),
    )

    changed = {
        k: {"prior": before[k], "new": after[k]}
        for k in MODULE_KEYS
        if before.get(k) != after.get(k)
    }
    if changed and write_audit_fn:
        write_audit_fn(
            actor_user_id,
            AUDIT_ENTITY,
            uid,
            AUDIT_ACTION,
            old={"modules": {k: v["prior"] for k, v in changed.items()}},
            new={"modules": {k: v["new"] for k, v in changed.items()}},
            organization_id=oid,
        )

    return after


def _migration_applied(cursor, organization_id: int, migration_key: str) -> bool:
    if not table_exists(cursor, MIGRATIONS_TABLE):
        return False
    cursor.execute(
        f"""
        SELECT 1 FROM {MIGRATIONS_TABLE}
        WHERE organization_id = %s AND migration_key = %s
        LIMIT 1
        """,
        (int(organization_id), str(migration_key)),
    )
    return bool(cursor.fetchone())


def _mark_migration_applied(cursor, organization_id: int, migration_key: str) -> None:
    cursor.execute(
        f"""
        INSERT IGNORE INTO {MIGRATIONS_TABLE}
          (organization_id, migration_key, applied_at)
        VALUES (%s, %s, NOW())
        """,
        (int(organization_id), str(migration_key)),
    )


def _system_user_ids(cursor, organization_id: int) -> set[int]:
    """Users with platform/system roles — excluded from defaults migration."""
    if not table_exists(cursor, "users") or not table_exists(cursor, "roles"):
        return set()
    if not table_exists(cursor, "user_roles"):
        return set()
    codes = sorted(SYSTEM_ROLE_CODES)
    placeholders = ", ".join(["%s"] * len(codes))
    cursor.execute(
        f"""
        SELECT DISTINCT u.id AS user_id
        FROM users u
        INNER JOIN user_roles ur ON ur.user_id = u.id
        INNER JOIN roles r ON r.id = ur.role_id
        WHERE u.organization_id = %s
          AND r.code IN ({placeholders})
        """,
        (int(organization_id), *codes),
    )
    return set(_fetch_int_ids(cursor.fetchall()))


def _row_is_legacy_blanket_optional_apps(row: dict) -> bool:
    """
    Untouched legacy all-apps grant: checklist+inventory+revenue all ON and no
    manager actor. team_status may still be preserved separately.
    """
    if row.get("updated_by_user_id") is not None:
        return False
    return bool(
        row.get("allow_checklist")
        and row.get("allow_inventory")
        and row.get("allow_revenue_cost")
    )


def ensure_role_take_break_defaults_migration(cursor, organization_id: int) -> dict[str, Any]:
    """
    One-time per org: normal employees → Role + Take a Break ON; clock OFF;
    optional apps OFF unless deliberately granted (manager save and/or team_status).

    System/platform users are skipped. Resume Work is unaffected (not stored here).
    """
    ensure_employee_mobile_pin_access_tables(cursor)
    oid = int(organization_id)
    report: dict[str, Any] = {
        "organization_id": oid,
        "migration_key": ROLE_TAKE_BREAK_DEFAULTS_MIGRATION,
        "applied": False,
        "skipped_already": False,
        "rows_updated": 0,
        "rows_skipped_system": 0,
        "user_ids_updated": [],
    }
    if _migration_applied(cursor, oid, ROLE_TAKE_BREAK_DEFAULTS_MIGRATION):
        report["skipped_already"] = True
        return report
    if not table_exists(cursor, ACCESS_TABLE):
        _mark_migration_applied(cursor, oid, ROLE_TAKE_BREAK_DEFAULTS_MIGRATION)
        report["applied"] = True
        return report

    system_ids = _system_user_ids(cursor, oid)
    cursor.execute(
        f"""
        SELECT organization_id, user_id,
               allow_clock, allow_switch_role, allow_take_break, allow_checklist,
               allow_inventory, allow_revenue_cost, allow_team_status,
               updated_by_user_id
        FROM {ACCESS_TABLE}
        WHERE organization_id = %s
        """,
        (oid,),
    )
    rows = cursor.fetchall() or []
    updated: list[int] = []
    skipped_system = 0
    for raw in rows:
        row = raw if isinstance(raw, dict) else None
        if not row:
            continue
        try:
            uid = int(row["user_id"])
        except (TypeError, ValueError, KeyError):
            continue
        if uid in system_ids:
            skipped_system += 1
            continue

        switch_role = True
        take_break = True
        clock = False
        if _row_is_legacy_blanket_optional_apps(row):
            checklist = False
            inventory = False
            revenue_cost = False
            # team_status was never part of legacy all-true; keep if already ON.
            team_status = bool(row.get("allow_team_status"))
        else:
            checklist = bool(row.get("allow_checklist"))
            inventory = bool(row.get("allow_inventory"))
            revenue_cost = bool(row.get("allow_revenue_cost"))
            team_status = bool(row.get("allow_team_status"))

        before = (
            bool(row.get("allow_clock")),
            bool(row.get("allow_switch_role")),
            bool(row.get("allow_take_break")),
            bool(row.get("allow_checklist")),
            bool(row.get("allow_inventory")),
            bool(row.get("allow_revenue_cost")),
            bool(row.get("allow_team_status")),
        )
        after = (
            clock,
            switch_role,
            take_break,
            checklist,
            inventory,
            revenue_cost,
            team_status,
        )
        if before == after:
            continue
        cursor.execute(
            f"""
            UPDATE {ACCESS_TABLE}
            SET allow_clock = %s,
                allow_switch_role = %s,
                allow_take_break = %s,
                allow_checklist = %s,
                allow_inventory = %s,
                allow_revenue_cost = %s,
                allow_team_status = %s
            WHERE organization_id = %s AND user_id = %s
            """,
            (
                1 if clock else 0,
                1 if switch_role else 0,
                1 if take_break else 0,
                1 if checklist else 0,
                1 if inventory else 0,
                1 if revenue_cost else 0,
                1 if team_status else 0,
                oid,
                uid,
            ),
        )
        updated.append(uid)

    _mark_migration_applied(cursor, oid, ROLE_TAKE_BREAK_DEFAULTS_MIGRATION)
    report["applied"] = True
    report["rows_updated"] = len(updated)
    report["rows_skipped_system"] = skipped_system
    report["user_ids_updated"] = updated
    return report
