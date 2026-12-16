"""Phase 5B.1 / 5B.2 — Employee Mobile PIN Access."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from backend.employee_mobile_pin_access import (
    AUDIT_ACTION,
    COLUMN_BY_KEY,
    DENIED_MODULE_MESSAGE,
    INIT_MODE_LEGACY_GRANT,
    INIT_MODE_NEW_ORG,
    MODULE_KEYS,
    MobilePinAccessBackfillError,
    MobilePinAccessDeniedError,
    assert_employee_allows_module,
    employee_allows_module,
    enable_switch_role_for_org_active_users,
    ensure_new_employee_mobile_pin_access,
    ensure_org_mobile_pin_access_backfill,
    initialize_new_org_mobile_pin_access_marker,
    manager_mobile_pin_access_payload,
    resolve_employee_mobile_pin_access,
    run_org_mobile_pin_access_legacy_backfill,
    save_employee_mobile_pin_access,
    serialize_mobile_pin_access,
)


class FakeCursor:
    def __init__(self):
        self.access = {}  # (org, user) -> dict of five bools
        self.users = {(3, 10), (3, 11), (3, 12), (3, 42), (99, 50)}
        self.inactive_users = set()  # (org_id, user_id)
        self.backfill_orgs = {}  # org -> employees_granted
        self.backfill_modes = {}  # org -> init_mode
        self.pin_users = []  # (org, user)
        self.org_ids = [3]
        self.all_org_users = []  # optional richer skip list: (org, uid, active, has_pin)
        self._result = None
        self._results = []
        self.rowcount = 0
        self._has_init_mode = True
        self._has_team_status = True
        self._has_take_break = True
        self.fail_insert_user_ids = set()
        self.migrations = {}
        self.user_roles = {}  # user_id -> set of role codes
        # Unit tests seed access rows directly; skip one-time defaults migration
        # unless a test opts in via skip_defaults_migration=False.
        self.skip_defaults_migration = True

    def execute(self, sql, params=None):
        sql_n = " ".join(str(sql).split())
        params = params or ()

        if "CREATE TABLE IF NOT EXISTS employee_mobile_pin_access" in sql_n:
            return
        if "CREATE TABLE IF NOT EXISTS employee_mobile_pin_access_migrations" in sql_n:
            return
        if "FROM employee_mobile_pin_access_migrations" in sql_n:
            if getattr(self, "skip_defaults_migration", True):
                self._result = {"ok": 1}
                return
            oid = int(params[0])
            key = str(params[1])
            self._result = {"ok": 1} if (oid, key) in getattr(self, "migrations", {}) else None
            return
        if "INSERT IGNORE INTO employee_mobile_pin_access_migrations" in sql_n or (
            "INSERT INTO employee_mobile_pin_access_migrations" in sql_n
        ):
            oid = int(params[0])
            key = str(params[1])
            if not hasattr(self, "migrations"):
                self.migrations = {}
            if (oid, key) in self.migrations:
                self.rowcount = 0
            else:
                self.migrations[(oid, key)] = True
                self.rowcount = 1
            return
        if "UPDATE employee_mobile_pin_access" in sql_n and "allow_take_break" in sql_n and "allow_clock" in sql_n:
            # defaults migration UPDATE
            oid, uid = int(params[7]), int(params[8])
            prior = self.access.get((oid, uid), {})
            self.access[(oid, uid)] = {
                "clock": bool(params[0]),
                "switch_role": bool(params[1]),
                "take_break": bool(params[2]),
                "checklist": bool(params[3]),
                "inventory": bool(params[4]),
                "revenue_cost": bool(params[5]),
                "team_status": bool(params[6]),
                "updated_by_user_id": prior.get("updated_by_user_id"),
            }
            self.rowcount = 1
            return
        if "FROM users u" in sql_n and "user_roles" in sql_n and "roles r" in sql_n:
            # system user ids
            oid = int(params[0])
            codes = set(str(p) for p in params[1:])
            out = []
            for uid, uroles in getattr(self, "user_roles", {}).items():
                if any(c in codes for c in uroles):
                    # users list may be (org, uid)
                    for porg, u in self.users:
                        if porg == oid and u == uid:
                            out.append({"user_id": uid})
            self._results = out
            return
        if "SELECT organization_id, user_id" in sql_n and "FROM employee_mobile_pin_access" in sql_n and "WHERE organization_id" in sql_n and "LIMIT 1" not in sql_n and "user_id IN" not in sql_n:
            oid = int(params[0])
            self._results = []
            for (porg, uid), a in self.access.items():
                if porg != oid:
                    continue
                self._results.append({
                    "organization_id": porg,
                    "user_id": uid,
                    "allow_clock": 1 if a.get("clock") else 0,
                    "allow_switch_role": 1 if a.get("switch_role") else 0,
                    "allow_take_break": 1 if a.get("take_break", True) else 0,
                    "allow_checklist": 1 if a.get("checklist") else 0,
                    "allow_inventory": 1 if a.get("inventory") else 0,
                    "allow_revenue_cost": 1 if a.get("revenue_cost") else 0,
                    "allow_team_status": 1 if a.get("team_status") else 0,
                    "allow_cleaning_tasks": 1 if a.get("cleaning_tasks") else 0,
                    "allow_cleaning_task_review": 1 if a.get("cleaning_task_review") else 0,
                    "updated_by_user_id": a.get("updated_by_user_id"),
                })
            return
        if "ALTER TABLE employee_mobile_pin_access_backfill" in sql_n:
            self._has_init_mode = True
            return
        if "ALTER TABLE employee_mobile_pin_access" in sql_n and "allow_team_status" in sql_n:
            self._has_team_status = True
            return
        if "ALTER TABLE employee_mobile_pin_access" in sql_n and "allow_take_break" in sql_n:
            self._has_take_break = True
            return
        if "ALTER TABLE employee_mobile_pin_access" in sql_n and "allow_cleaning_tasks" in sql_n:
            self._has_cleaning_tasks = True
            return
        if "ALTER TABLE employee_mobile_pin_access" in sql_n and "allow_cleaning_task_review" in sql_n:
            self._has_cleaning_task_review = True
            return
        if "INFORMATION_SCHEMA.COLUMNS" in sql_n:
            # table_has_column(cursor, table, col)
            if self._has_payroll_schema() and "SELECT COLUMN_NAME" in sql_n and params == ("employee_mobile_pin_access",):
                self._results = [{"COLUMN_NAME": column} for column in (
                    "allow_payroll_details", "allow_payroll_payment", "clock_in_required_json",
                )]
                return
            col = params[1] if len(params) > 1 else ""
            if col == "init_mode" and self._has_init_mode:
                self._result = {"ok": 1}
            elif col == "allow_team_status" and getattr(self, "_has_team_status", True):
                self._result = {"ok": 1}
            elif col == "allow_take_break" and getattr(self, "_has_take_break", True):
                self._result = {"ok": 1}
            elif col == "allow_cleaning_tasks" and getattr(self, "_has_cleaning_tasks", True):
                self._result = {"ok": 1}
            elif col == "allow_cleaning_task_review" and getattr(self, "_has_cleaning_task_review", True):
                self._result = {"ok": 1}
            elif col == "allow_issues" and getattr(self, "_has_issues", True):
                self._result = {"ok": 1}
            elif col == "allow_checkout" and getattr(self, "_has_checkout", True):
                self._result = {"ok": 1}
            elif col == "allow_rush_checkout" and getattr(self, "_has_rush_checkout", True):
                self._result = {"ok": 1}
            elif col == "allow_scan_chronology" and getattr(self, "_has_scan_chronology", True):
                self._result = {"ok": 1}
            elif col == "allow_machines" and getattr(self, "_has_machines", True):
                self._result = {"ok": 1}
            elif col == "allow_report_issue" and getattr(self, "_has_report_issue", True):
                self._result = {"ok": 1}
            else:
                self._result = None
            return
        if "INFORMATION_SCHEMA.TABLES" in sql_n:
            name = params[0] if params else ""
            self._result = {"ok": 1} if name else None
            return
        if "SELECT GET_LOCK" in sql_n:
            self._result = {"got": 1}
            return
        if "SELECT RELEASE_LOCK" in sql_n:
            self._result = {"released": 1}
            return
        if "FROM employee_mobile_pin_access_backfill WHERE organization_id" in sql_n:
            oid = int(params[0])
            self._result = {"ok": 1} if oid in self.backfill_orgs else None
            return
        if "INSERT INTO employee_mobile_pin_access_backfill" in sql_n or (
            "INSERT IGNORE INTO employee_mobile_pin_access_backfill" in sql_n
        ):
            oid = int(params[0])
            # new_org hook: VALUES (%s, NOW(), 0, %s) → (oid, mode)
            # legacy mark: VALUES (%s, NOW(), %s, %s) → (oid, granted, mode)
            if len(params) == 2:
                granted = 0
                mode = str(params[1])
            else:
                granted = int(params[1])
                mode = str(params[2]) if len(params) > 2 else INIT_MODE_LEGACY_GRANT
            if "INSERT IGNORE" in sql_n and oid in self.backfill_orgs:
                self.rowcount = 0
                return
            if oid not in self.backfill_orgs:
                self.backfill_orgs[oid] = granted
                self.backfill_modes[oid] = mode
                self.rowcount = 1
            else:
                self.rowcount = 0
            return
        if "SELECT id FROM organizations WHERE id" in sql_n:
            oid = int(params[0])
            self._result = {"id": oid} if oid in self.org_ids else None
            return
        if (
            "SELECT u.id AS user_id" in sql_n
            and "FROM users u" in sql_n
            and "attendance_pin_hash IS NOT NULL" in sql_n
        ):
            oid = int(params[0])
            self._results = [
                {"user_id": uid} for porg, uid in self.pin_users if porg == oid
            ]
            return
        if (
            "SELECT user_id FROM employee_mobile_pin_access" in sql_n
            and "user_id IN" in sql_n
        ):
            oid = int(params[0])
            uids = [int(p) for p in params[1:]]
            self._results = [
                {"user_id": uid}
                for uid in uids
                if (oid, uid) in self.access
            ]
            return
        if (
            "INSERT INTO employee_mobile_pin_access" in sql_n
            and "VALUES" in sql_n
            and "ON DUPLICATE KEY" not in sql_n
            and "INSERT IGNORE" not in sql_n
            and "allow_clock, allow_switch_role" in sql_n
        ):
            # Multi-row Role+Take Break defaults (11 params/user with cleaning modules)
            stride = 11 if (len(params) >= 22 and len(params) % 11 == 0) else 9
            if len(params) >= stride * 2 and len(params) % stride == 0 and int(params[2]) in (0, 1):
                for i in range(0, len(params), stride):
                    org, uid = int(params[i]), int(params[i + 1])
                    if uid in self.fail_insert_user_ids:
                        raise MobilePinAccessBackfillError("simulated insert failure")
                    if (org, uid) in self.access:
                        raise Exception("duplicate key")
                    self.access[(org, uid)] = {
                        "clock": bool(params[i + 2]),
                        "switch_role": bool(params[i + 3]),
                        "take_break": bool(params[i + 4]),
                        "checklist": bool(params[i + 5]),
                        "inventory": bool(params[i + 6]),
                        "revenue_cost": bool(params[i + 7]),
                        "team_status": bool(params[i + 8]),
                        "cleaning_tasks": bool(params[i + 9]) if stride >= 11 else False,
                        "cleaning_task_review": bool(params[i + 10]) if stride >= 11 else False,
                    }
                self.rowcount = len(params) // stride
                return
            # Single-row insert with explicit module flags
            if (
                len(params) >= 8
                and int(params[2]) in (0, 1)
                and int(params[3]) in (0, 1)
            ):
                org, uid = int(params[0]), int(params[1])
                # org, uid, clock, switch_role, take_break, checklist, inventory, revenue, team
                self.access[(org, uid)] = {
                    "clock": bool(params[2]),
                    "switch_role": bool(params[3]),
                    "take_break": bool(params[4]),
                    "checklist": bool(params[5]),
                    "inventory": bool(params[6]),
                    "revenue_cost": bool(params[7]),
                    "team_status": bool(params[8]) if len(params) >= 9 else False,
                    "cleaning_tasks": bool(params[9]) if len(params) >= 11 else False,
                    "cleaning_task_review": bool(params[10]) if len(params) >= 12 else False,
                }
                self.rowcount = 1
                return
            # Fallback (org, uid) pairs
            for i in range(0, len(params), 2):
                org, uid = int(params[i]), int(params[i + 1])
                if uid in self.fail_insert_user_ids:
                    raise MobilePinAccessBackfillError("simulated insert failure")
                if (org, uid) in self.access:
                    raise Exception("duplicate key")
                self.access[(org, uid)] = {
                    "clock": False,
                    "switch_role": True,
                    "take_break": True,
                    "checklist": False,
                    "inventory": False,
                    "revenue_cost": False,
                    "team_status": False,
                    "cleaning_tasks": False,
                    "cleaning_task_review": False,
                }
            self.rowcount = len(params) // 2
            return
        if (
            "FROM users u" in sql_n
            and "LEFT JOIN payroll_profiles" in sql_n
            and "has_pin" in sql_n
        ):
            oid = int(params[0])
            if self.all_org_users:
                self._results = [
                    {
                        "user_id": uid,
                        "active": 1 if active else 0,
                        "has_pin": 1 if has_pin else 0,
                    }
                    for porg, uid, active, has_pin in self.all_org_users
                    if porg == oid
                ]
            else:
                # Derive from users + pin_users
                pin_set = {uid for porg, uid in self.pin_users if porg == oid}
                rows = []
                for porg, uid in self.users:
                    if porg != oid:
                        continue
                    rows.append(
                        {
                            "user_id": uid,
                            "active": 0 if (porg, uid) in self.inactive_users else 1,
                            "has_pin": 1 if uid in pin_set else 0,
                        }
                    )
                self._results = rows
            return
        if "SELECT clock_in_required_json FROM employee_mobile_pin_access" in sql_n:
            row = self.access.get(tuple(params), {})
            self._result = {"clock_in_required_json": row.get("clock_in_required_json")}
            return
        if (
            "FROM employee_mobile_pin_access" in sql_n
            and "SELECT organization_id, user_id" in sql_n
            and "LIMIT 1" in sql_n
        ):
            org, uid = int(params[0]), int(params[1])
            a = self.access.get((org, uid))
            if a:
                self._result = {
                    "organization_id": org,
                    "user_id": uid,
                    "allow_clock": 1 if a["clock"] else 0,
                    "allow_switch_role": 1 if a["switch_role"] else 0,
                    "allow_take_break": 1 if a.get("take_break", True) else 0,
                    "allow_checklist": 1 if a["checklist"] else 0,
                    "allow_inventory": 1 if a["inventory"] else 0,
                    "allow_revenue_cost": 1 if a["revenue_cost"] else 0,
                    "allow_team_status": 1 if a.get("team_status") else 0,
                    "allow_cleaning_tasks": 1 if a.get("cleaning_tasks") else 0,
                    "allow_cleaning_task_review": 1 if a.get("cleaning_task_review") else 0,
                    "allow_checkout": 1 if a.get("checkout") else 0,
                    "allow_rush_checkout": 1 if a.get("rush_checkout") else 0,
                    "allow_scan_chronology": 1 if a.get("scan_chronology") else 0,
                    "allow_machines": 1 if a.get("machines") else 0,
                    "allow_report_issue": 1 if a.get("report_issue") else 0,
                    "allow_payroll": int(bool(a.get("payroll"))),
                    "allow_payroll_details": int(bool(a.get("payroll_details"))) if self._has_payroll_schema() else None,
                    "allow_payroll_payment": int(bool(a.get("payroll_payment"))) if self._has_payroll_schema() else None,
                    "allow_issues": None if "issues" not in a else (1 if a.get("issues") else 0),
                    "updated_at": None,
                    "updated_by_user_id": None,
                    "created_at": None,
                }
            else:
                self._result = None
            return
        if "SELECT id FROM users WHERE id" in sql_n and "organization_id" in sql_n:
            uid, oid = int(params[0]), int(params[1])
            if (oid, uid) in self.inactive_users:
                self._result = None
            elif (oid, uid) in self.users:
                self._result = {"id": uid}
            else:
                self._result = None
            return
        if (
            "INSERT IGNORE INTO employee_mobile_pin_access" in sql_n
            and "VALUES" in sql_n
            and "SELECT" not in sql_n
        ):
            org, uid = int(params[0]), int(params[1])
            if (org, uid) not in self.access:
                if len(params) >= 11:
                    self.access[(org, uid)] = {
                        "clock": bool(params[2]),
                        "switch_role": bool(params[3]),
                        "take_break": bool(params[4]),
                        "checklist": bool(params[5]),
                        "inventory": bool(params[6]),
                        "revenue_cost": bool(params[7]),
                        "team_status": bool(params[8]),
                        "cleaning_tasks": bool(params[9]),
                        "cleaning_task_review": bool(params[10]),
                    }
                elif len(params) >= 9:
                    self.access[(org, uid)] = {
                        "clock": bool(params[2]),
                        "switch_role": bool(params[3]),
                        "take_break": bool(params[4]),
                        "checklist": bool(params[5]),
                        "inventory": bool(params[6]),
                        "revenue_cost": bool(params[7]),
                        "team_status": bool(params[8]),
                        "cleaning_tasks": False,
                        "cleaning_task_review": False,
                    }
                else:
                    self.access[(org, uid)] = {
                        "clock": False,
                        "switch_role": True,
                        "take_break": True,
                        "checklist": False,
                        "inventory": False,
                        "revenue_cost": False,
                        "team_status": False,
                        "cleaning_tasks": False,
                        "cleaning_task_review": False,
                    }
            return
        if (
            "UPDATE employee_mobile_pin_access" in sql_n
            and "allow_switch_role = 1" in sql_n
        ):
            oid, uid = int(params[1]), int(params[2])
            a = self.access.get((oid, uid))
            if a is not None:
                a["switch_role"] = True
            self.rowcount = 1 if a is not None else 0
            return
        if (
            "SELECT id AS user_id FROM users" in sql_n
            and "active = 1" in sql_n
            and "organization_id" in sql_n
        ):
            oid = int(params[0])
            self._results = [
                {"user_id": uid}
                for porg, uid in self.users
                if porg == oid and (porg, uid) not in self.inactive_users
            ]
            return
        if (
            "SELECT id AS user_id FROM users" in sql_n
            and "active = 0 OR active IS NULL" in sql_n
        ):
            oid = int(params[0])
            self._results = [
                {"user_id": uid}
                for porg, uid in self.inactive_users
                if porg == oid
            ]
            return
        if "FROM user_roles ur" in sql_n and "JOIN roles r" in sql_n:
            uid = int(params[0]) if params else 0
            codes = list(getattr(self, "user_roles", {}).get(uid, []))
            self._results = [{"code": code, "name": code} for code in codes]
            return
        if "INSERT INTO employee_mobile_pin_access" in sql_n and "ON DUPLICATE KEY" in sql_n:
            org, uid = int(params[0]), int(params[1])
            prior_issues = self.access.get((org, uid), {})
            self.access[(org, uid)] = {
                "clock": bool(params[2]),
                "switch_role": bool(params[3]),
                "take_break": bool(params[4]),
                "checklist": bool(params[5]),
                "inventory": bool(params[6]),
                "revenue_cost": bool(params[7]),
                "team_status": bool(params[8]) if len(params) >= 9 else False,
                "cleaning_tasks": bool(params[9]) if len(params) >= 11 else False,
                "cleaning_task_review": bool(params[10]) if len(params) >= 12 else False,
                "checkout": bool(params[12]) if len(params) >= 15 else False,
                "rush_checkout": bool(params[13]) if len(params) >= 15 else False,
                "scan_chronology": bool(params[14]) if len(params) >= 16 else False,
                "machines": bool(params[15]) if len(params) >= 17 else False,
                "report_issue": bool(params[16]) if len(params) >= 18 else False,
                "ops_dashboard": bool(params[17]) if len(params) >= 21 else False,
                "payroll": bool(params[18]) if len(params) >= 21 else False,
            }
            if self._has_payroll_schema():
                row = self.access[(org, uid)]
                row["clock_in_required_json"] = params[19] or prior_issues.get("clock_in_required_json")
                for idx, key in enumerate(("payroll_details", "payroll_payment"), start=20):
                    if not prior_issues or f"allow_{key} = VALUES(allow_{key})" in sql_n:
                        row[key] = bool(params[idx])
                    else:
                        row[key] = prior_issues.get(key, False)
            if "allow_issues = NULL" in sql_n:
                self.access[(org, uid)].pop("issues", None)
            elif len(params) >= 13 and params[11] is not None:
                self.access[(org, uid)]["issues"] = bool(params[11])
            elif "issues" in prior_issues:
                self.access[(org, uid)]["issues"] = prior_issues["issues"]
            return
        if "FROM tenant_entitlements" in sql_n:
            enabled = 0 if int(params[0]) == 1 else 1
            self._results = [{"module_key": "issues", "enabled": enabled}]
            return
        self._result = None

    def _has_payroll_schema(self):
        return bool(getattr(self, "_has_payroll_w8", False))

    def fetchone(self):
        r = self._result
        self._result = None
        return r

    def fetchall(self):
        r = self._results
        self._results = []
        return r

    def close(self):
        return None


class FakeConn:
    def __init__(self, cursor: FakeCursor):
        self._cursor = cursor
        self.autocommit = True
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, dictionary=True):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _legacy_backfill(cur: FakeCursor, org_id: int = 3, *, dry_run: bool = False):
    return run_org_mobile_pin_access_legacy_backfill(
        FakeConn(cur), org_id, dry_run=dry_run
    )


def test_ensure_org_does_not_auto_grant():
    cur = FakeCursor()
    cur.pin_users = [(3, 10), (3, 11)]
    ensure_org_mobile_pin_access_backfill(cur, 3)
    assert cur.access == {}
    assert cur.backfill_orgs == {}


@pytest.mark.parametrize("oid,other_oid", [(1, 3), (3, 1)])
def test_payroll_allow_and_clock_round_trip_without_cross_org_changes(oid, other_oid):
    cur = FakeCursor()
    cur._has_payroll_w8 = True
    cur.users.update({(oid, 80), (other_oid, 81)})
    before = manager_mobile_pin_access_payload(cur, oid, 80)
    assert not any(before[key] for key in ("payroll", "payroll_details", "payroll_payment"))
    grants = {
        **before, "payroll": True, "payroll_details": False, "payroll_payment": True,
        "clock_in_required": {"payroll": False, "payroll_details": True, "payroll_payment": True},
    }
    save_employee_mobile_pin_access(cur, oid, 80, grants=grants)
    after = manager_mobile_pin_access_payload(cur, oid, 80)
    keys = ("payroll", "payroll_details", "payroll_payment")
    assert [after[key] for key in keys] == [True, False, True]
    assert [after["clock_in_required"][key] for key in keys] == [False, True, True]
    assert not manager_mobile_pin_access_payload(cur, other_oid, 81)["payroll_payment"]

    legacy = {key: value for key, value in grants.items() if key not in ("payroll_details", "payroll_payment")}
    legacy["clock_in_required"] = {"payroll": True}
    save_employee_mobile_pin_access(cur, oid, 80, grants=legacy)
    reloaded = manager_mobile_pin_access_payload(cur, oid, 80)
    assert [reloaded[key] for key in keys] == [True, False, True]
    assert [reloaded["clock_in_required"][key] for key in keys] == [True, True, True]


def test_migration_pin_employee_gets_all_true():
    cur = FakeCursor()
    cur.pin_users = [(3, 10), (3, 11)]
    report = _legacy_backfill(cur, 3)
    assert report["ok"] is True
    assert report["marker"] == "written"
    assert report["rows_inserted"] == 2
    assert resolve_employee_mobile_pin_access(cur, 3, 10) == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
        "machines": False,
        "report_issue": False,
        "ops_dashboard": False,
        "payroll": False,
        "payroll_details": False,
        "payroll_payment": False,
        "recording_equipment": False,
    }
    # Idempotent
    report2 = _legacy_backfill(cur, 3)
    assert report2["already_complete"] is True
    assert report2["rows_inserted"] == 0
    assert cur.access[(3, 10)]["clock"] is False
    assert cur.access[(3, 10)]["switch_role"] is True
    assert cur.access[(3, 10)]["take_break"] is True
    assert cur.backfill_modes[3] == INIT_MODE_LEGACY_GRANT


def test_legacy_backfill_dry_run_writes_nothing():
    cur = FakeCursor()
    cur.pin_users = [(3, 10), (3, 11)]
    report = _legacy_backfill(cur, 3, dry_run=True)
    assert report["ok"] is True
    assert report["dry_run"] is True
    assert report["marker"] == "would_write"
    assert report["planned_inserts"] == [10, 11]
    assert cur.access == {}
    assert cur.backfill_orgs == {}


def test_legacy_backfill_single_org_isolation():
    cur = FakeCursor()
    cur.org_ids = [3, 99]
    cur.pin_users = [(3, 10), (99, 50)]
    cur.users.add((99, 50))
    report = _legacy_backfill(cur, 3)
    assert report["ok"] is True
    assert (3, 10) in cur.access
    assert (99, 50) not in cur.access
    assert 99 not in cur.backfill_orgs


def test_legacy_backfill_rolls_back_without_marker_on_failure():
    cur = FakeCursor()
    cur.pin_users = [(3, 10), (3, 11)]
    cur.fail_insert_user_ids = {11}
    conn = FakeConn(cur)
    with pytest.raises(MobilePinAccessBackfillError):
        run_org_mobile_pin_access_legacy_backfill(conn, 3, dry_run=False)
    assert conn.rollbacks >= 1
    assert 3 not in cur.backfill_orgs


def test_new_org_marker_then_new_employee_role_default_on():
    cur = FakeCursor()
    assert initialize_new_org_mobile_pin_access_marker(cur, 3) is True
    assert cur.backfill_modes[3] == INIT_MODE_NEW_ORG
    assert cur.backfill_orgs[3] == 0
    assert initialize_new_org_mobile_pin_access_marker(cur, 3) is False
    ensure_new_employee_mobile_pin_access(cur, 3, 12, actor_user_id=1)
    assert resolve_employee_mobile_pin_access(cur, 3, 12) == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
        "machines": False,
        "report_issue": False,
        "ops_dashboard": False,
        "payroll": False,
        "payroll_details": False,
        "payroll_payment": False,
        "recording_equipment": False,
    }


def test_new_employee_after_backfill_gets_role_default_on():
    cur = FakeCursor()
    cur.pin_users = [(3, 10)]
    _legacy_backfill(cur, 3)
    ensure_new_employee_mobile_pin_access(cur, 3, 12, actor_user_id=1)
    assert resolve_employee_mobile_pin_access(cur, 3, 12) == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
        "machines": False,
        "report_issue": False,
        "ops_dashboard": False,
        "payroll": False,
        "payroll_details": False,
        "payroll_payment": False,
        "recording_equipment": False,
    }


def test_enable_switch_role_for_org_active_users_preserves_other_modules():
    cur = FakeCursor()
    cur.users = {(3, 10), (3, 11), (3, 12)}
    cur.inactive_users = {(3, 99)}
    cur.users.add((3, 99))
    cur.backfill_orgs[3] = 0
    cur.backfill_modes[3] = INIT_MODE_LEGACY_GRANT
    cur.access[(3, 10)] = {
        "clock": False,
        "switch_role": False,
        "take_break": True,
        "checklist": True,
        "inventory": False,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    cur.access[(3, 11)] = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": True,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    # user 12 has no row yet
    conn = FakeConn(cur)
    report = enable_switch_role_for_org_active_users(conn, 3, dry_run=False, actor_user_id=1)
    assert report["active_users"] == 3
    assert report["role_on_before"] == 1
    assert report["role_on_after"] == 3
    assert report["rows_updated"] == 1
    assert report["rows_inserted"] == 1
    assert report["excluded_inactive"] == 1
    assert resolve_employee_mobile_pin_access(cur, 3, 10) == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": True,
        "inventory": False,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
        "machines": False,
        "report_issue": False,
        "ops_dashboard": False,
        "payroll": False,
        "payroll_details": False,
        "payroll_payment": False,
        "recording_equipment": False,
    }
    assert resolve_employee_mobile_pin_access(cur, 3, 11)["inventory"] is True
    assert resolve_employee_mobile_pin_access(cur, 3, 12) == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
        "scan_chronology": False,
        "machines": False,
        "report_issue": False,
        "ops_dashboard": False,
        "payroll": False,
        "payroll_details": False,
        "payroll_payment": False,
        "recording_equipment": False,
    }


def test_missing_row_after_backfill_denies_access():
    cur = FakeCursor()
    cur.pin_users = [(3, 10)]
    _legacy_backfill(cur, 3)
    # User 12 never got a row
    assert resolve_employee_mobile_pin_access(cur, 3, 12)["clock"] is False
    assert employee_allows_module(cur, 3, 12, "inventory") is False
    assert employee_allows_module(cur, 3, 12, "revenue_cost") is False
    with pytest.raises(MobilePinAccessDeniedError):
        assert_employee_allows_module(cur, 3, 12, "checklist")


def test_temporary_unmarked_org_missing_row_allows_all():
    """Bounded deploy-window fallback: unmarked org + missing row → Role + Take a Break."""
    cur = FakeCursor()
    with patch(
        "backend.employee_mobile_pin_access.ensure_org_mobile_pin_access_backfill",
        side_effect=lambda cursor, oid: None,
    ), patch(
        "backend.employee_mobile_pin_access._org_is_backfilled", return_value=False
    ), patch(
        "backend.employee_mobile_pin_access.get_access_row", return_value=None
    ), patch(
        "backend.employee_mobile_pin_access.ensure_employee_mobile_pin_access_tables"
    ):
        access = resolve_employee_mobile_pin_access(cur, 3, 99)
        assert access["switch_role"] is True
        assert access["take_break"] is True
        assert access["clock"] is False
        assert access["checklist"] is False
        assert access["team_status"] is False


def test_save_and_audit_only_changed():
    cur = FakeCursor()
    cur.pin_users = [(3, 10)]
    _legacy_backfill(cur, 3)
    events = []

    def audit(*args, **kwargs):
        events.append((args, kwargs))

    save_employee_mobile_pin_access(
        cur,
        3,
        10,
        grants={
            "clock": True,
            "switch_role": False,
            "take_break": True,
            "checklist": True,
            "inventory": True,
            "revenue_cost": False,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": False,
        },
        actor_user_id=5,
        write_audit_fn=audit,
    )
    assert len(events) == 1
    assert events[0][0][3] == AUDIT_ACTION
    modules = events[0][1]["new"]["modules"]
    assert set(modules.keys()) == {"switch_role", "checklist", "inventory"}
    assert modules["switch_role"] is False

    # No-op save → no audit
    events.clear()
    save_employee_mobile_pin_access(
        cur,
        3,
        10,
        grants={
            "clock": True,
            "switch_role": False,
            "take_break": True,
            "checklist": True,
            "inventory": True,
            "revenue_cost": False,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": False,
        },
        actor_user_id=5,
        write_audit_fn=audit,
    )
    assert events == []


def test_team_status_save_reload_roundtrip():
    """People → Mobile PIN Access Team Status must persist allow_team_status."""
    cur = FakeCursor()
    cur.users = [(3, 23)]
    cur.pin_users = [(3, 23)]
    cur.backfill_orgs[3] = 0
    cur.access[(3, 23)] = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }

    assert "team_status" in MODULE_KEYS
    assert COLUMN_BY_KEY["team_status"] == "allow_team_status"

    after = save_employee_mobile_pin_access(
        cur,
        3,
        23,
        grants={
            "clock": False,
            "switch_role": True,
            "take_break": True,
            "checklist": False,
            "inventory": False,
            "revenue_cost": True,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": True,
        },
        actor_user_id=1,
    )
    assert after["team_status"] is True
    assert resolve_employee_mobile_pin_access(cur, 3, 23)["team_status"] is True
    assert serialize_mobile_pin_access(cur, 3, 23)["team_status"] is True
    payload = manager_mobile_pin_access_payload(cur, 3, 23)
    assert payload["team_status"] is True

    # Uncheck removes the grant; other modules stay put.
    after_off = save_employee_mobile_pin_access(
        cur,
        3,
        23,
        grants={
            "clock": False,
            "switch_role": True,
            "take_break": True,
            "checklist": False,
            "inventory": False,
            "revenue_cost": True,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": False,
        },
        actor_user_id=1,
    )
    assert after_off["team_status"] is False
    reloaded = resolve_employee_mobile_pin_access(cur, 3, 23)
    assert reloaded["team_status"] is False
    assert reloaded["switch_role"] is True
    assert reloaded["revenue_cost"] is True


def test_take_break_save_reload_roundtrip():
    """People → Mobile PIN Access Take a Break must persist allow_take_break."""
    cur = FakeCursor()
    cur.users = [(3, 35)]
    cur.pin_users = [(3, 35)]
    cur.backfill_orgs[3] = 0
    cur.access[(3, 35)] = {
        "clock": True,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }

    assert "take_break" in MODULE_KEYS
    assert COLUMN_BY_KEY["take_break"] == "allow_take_break"

    after = save_employee_mobile_pin_access(
        cur,
        3,
        35,
        grants={
            "clock": True,
            "switch_role": True,
            "take_break": False,
            "checklist": False,
            "inventory": False,
            "revenue_cost": False,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": False,
        },
        actor_user_id=1,
    )
    assert after["take_break"] is False
    assert resolve_employee_mobile_pin_access(cur, 3, 35)["take_break"] is False
    payload = manager_mobile_pin_access_payload(cur, 3, 35)
    assert payload["take_break"] is False
    assert payload["switch_role"] is True

    after_on = save_employee_mobile_pin_access(
        cur,
        3,
        35,
        grants={
            "clock": True,
            "switch_role": True,
            "take_break": True,
            "checklist": False,
            "inventory": False,
            "revenue_cost": False,
            "cleaning_tasks": False,
            "cleaning_task_review": False,
            "team_status": False,
        },
        actor_user_id=1,
    )
    assert after_on["take_break"] is True
    assert resolve_employee_mobile_pin_access(cur, 3, 35)["take_break"] is True


def test_role_take_break_defaults_migration_preserves_deliberate_grants():
    from backend.employee_mobile_pin_access import (
        ROLE_TAKE_BREAK_DEFAULTS_MIGRATION,
        ensure_role_take_break_defaults_migration,
    )

    cur = FakeCursor()
    cur.skip_defaults_migration = False
    cur.users = [(3, 10), (3, 11), (3, 12), (3, 15)]
    cur.user_roles = {15: {"PLATFORM_ADMIN", "SUPER_ADMIN"}}
    cur.access[(3, 10)] = {
        "clock": True,
        "switch_role": True,
        "take_break": True,
        "checklist": True,
        "inventory": True,
        "revenue_cost": True,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "team_status": False,
        "updated_by_user_id": None,
    }
    cur.access[(3, 11)] = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": True,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "team_status": True,
        "updated_by_user_id": 15,
    }
    cur.access[(3, 15)] = {
        "clock": True,
        "switch_role": True,
        "take_break": True,
        "checklist": True,
        "inventory": True,
        "revenue_cost": True,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "team_status": False,
        "updated_by_user_id": None,
    }

    report = ensure_role_take_break_defaults_migration(cur, 3)
    assert report["applied"] is True
    assert report["migration_key"] == ROLE_TAKE_BREAK_DEFAULTS_MIGRATION
    assert 10 in report["user_ids_updated"]
    assert 15 not in report["user_ids_updated"]  # system user skipped
    assert cur.access[(3, 10)] == {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "updated_by_user_id": None,
    }
    # Deliberate Revenue + Team Status preserved; Role + Take a Break forced on.
    assert cur.access[(3, 11)]["revenue_cost"] is True
    assert cur.access[(3, 11)]["team_status"] is True
    assert cur.access[(3, 11)]["switch_role"] is True
    assert cur.access[(3, 11)]["take_break"] is True
    assert cur.access[(3, 11)]["clock"] is False
    # System user untouched
    assert cur.access[(3, 15)]["checklist"] is True
    assert cur.access[(3, 15)]["clock"] is True

    report2 = ensure_role_take_break_defaults_migration(cur, 3)
    assert report2["skipped_already"] is True


def test_assert_denies_module():
    from backend.employee_mobile_pin_access import (
        ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES,
        assert_optional_pin_hub_module,
    )

    assert ENFORCED_EMPLOYEE_MOBILE_PIN_MODULES == frozenset(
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
    cur = FakeCursor()
    cur.backfill_orgs[3] = 0
    cur.access[(3, 10)] = {
        "clock": False,
        "switch_role": False,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    with pytest.raises(MobilePinAccessDeniedError):
        assert_employee_allows_module(cur, 3, 10, "switch_role")
    with pytest.raises(MobilePinAccessDeniedError):
        assert_employee_allows_module(cur, 3, 10, "checklist")
    with pytest.raises(MobilePinAccessDeniedError):
        assert_employee_allows_module(cur, 3, 10, "inventory")
    with pytest.raises(MobilePinAccessDeniedError):
        assert_employee_allows_module(cur, 3, 10, "revenue_cost")
    # Clock remains stored but not enforced.
    assert_employee_allows_module(cur, 3, 10, "clock")
    # Optional unlock helper: omitted module is a no-op; enforced modules deny.
    assert_optional_pin_hub_module(cur, 3, 10, None)
    assert_optional_pin_hub_module(cur, 3, 10, "")
    with pytest.raises(MobilePinAccessDeniedError):
        assert_optional_pin_hub_module(cur, 3, 10, "inventory")
    with pytest.raises(MobilePinAccessDeniedError):
        assert_optional_pin_hub_module(cur, 3, 10, "revenue_cost")


def test_resolve_hub_features_enforces_role_checklist_inventory_and_revenue_cost():
    """Employee OFF hides Role, Checklist, Inventory, and Revenue & Cost."""
    from backend.employee_pin_hub import resolve_hub_features

    matched = {"id": 10, "_roles": []}
    emp = {
        "clock": True,
        "switch_role": False,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={
            "enabled": True,
            "allow_clock_from_hub": True,
            "features": {
                "switch_role": True,
                "take_break": True,
                "checklist": True,
                "inventory": True,
                "revenue_cost": True,
                },
        },
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched=matched,
            employee_module_access=emp,
        )
    assert feats["switch_role"]["allowed"] is False
    assert feats["switch_role"]["employee_allowed"] is False
    assert feats["checklist"]["allowed"] is False
    assert feats["checklist"]["employee_allowed"] is False
    assert feats["inventory"]["allowed"] is False
    assert feats["inventory"]["employee_allowed"] is False
    assert feats["revenue_cost"]["allowed"] is False
    assert feats["revenue_cost"]["employee_allowed"] is False


def test_resolve_hub_features_role_allowed_when_employee_grants():
    from backend.employee_pin_hub import resolve_hub_features

    matched = {"id": 10, "_roles": []}
    emp = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={
            "enabled": True,
            "allow_clock_from_hub": True,
            "features": {
                "switch_role": True,
                "take_break": True,
                "checklist": True,
                "inventory": True,
                "revenue_cost": True,
                },
        },
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched=matched,
            employee_module_access=emp,
        )
    assert feats["switch_role"]["allowed"] is True
    assert feats["switch_role"]["employee_allowed"] is True
    assert feats["inventory"]["allowed"] is False
    assert feats["inventory"]["employee_allowed"] is False


def test_resolve_hub_features_inventory_off_hides_tile():
    from backend.employee_pin_hub import resolve_hub_features

    matched = {"id": 10, "_roles": []}
    emp = {
        "clock": False,
        "switch_role": False,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={
            "enabled": True,
            "allow_clock_from_hub": True,
            "features": {
                "switch_role": True,
                "take_break": True,
                "checklist": True,
                "inventory": True,
                "revenue_cost": True,
                },
        },
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(),
            org_id=3,
            matched=matched,
            employee_module_access=emp,
        )
    assert feats["inventory"]["allowed"] is False
    assert feats["inventory"]["employee_allowed"] is False
    assert feats["inventory"]["org_enabled"] is True
    assert feats["switch_role"]["allowed"] is False


def test_org_feature_off_overrides_employee_allow():
    from backend.employee_pin_hub import resolve_hub_features

    matched = {"id": 10, "_roles": []}
    emp = {k: True for k in ("clock", "switch_role", "take_break", "checklist", "inventory", "revenue_cost", "team_status")}
    emp["team_status"] = False
    with patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={
            "enabled": True,
            "allow_clock_from_hub": True,
            "features": {
                "switch_role": False,
                "take_break": True,
                "checklist": True,
                "inventory": True,
                "revenue_cost": True,
                },
        },
    ), patch(
        "backend.employee_pin_hub.is_category_role_tracking_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._tenant_module_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub._permission_keys", return_value=set()
    ):
        feats = resolve_hub_features(
            MagicMock(), org_id=3, matched=matched, employee_module_access=emp
        )
    assert feats["switch_role"]["org_enabled"] is False
    assert feats["switch_role"]["allowed"] is False


def test_attendance_snapshot_employee_allow_clock():
    from backend.employee_pin_hub import attendance_snapshot_for_hub

    with patch(
        "backend.employee_pin_hub.shared_device_attendance_enabled", return_value=True
    ), patch(
        "backend.employee_pin_hub.load_pin_menu_settings",
        return_value={"enabled": True, "allow_clock_from_hub": False, "features": {}},
    ), patch(
        "backend.employee_pin_hub._active_shift", return_value=None
    ):
        snap = attendance_snapshot_for_hub(
            MagicMock(),
            3,
            10,
            employee_module_access={
                "clock": False,
                "switch_role": True,
                "take_break": True,
                "checklist": True,
                "inventory": True,
                "revenue_cost": True,
                },
        )
    assert snap["allow_clock_from_hub"] is False
    # Clock In/Out is org hub policy only — employee allow_clock is unused.
    assert snap["employee_allow_clock"] is True


def test_role_switch_open_denied_without_employee_access():
    from backend.attendance_pin_role_switch import perform_pin_role_switch

    conn = MagicMock()
    access_cur = FakeCursor()
    access_cur.backfill_orgs[3] = 1
    access_cur.access[(3, 10)] = {
        "clock": True,
        "switch_role": False,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    conn.cursor.return_value = access_cur

    with patch(
        "backend.attendance_pin_role_switch.payroll_profiles_active", return_value=True
    ), patch(
        "backend.attendance_pin_role_switch.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch(
        "backend.attendance_pin_role_switch.shared_device_attendance_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.is_rate_limited", return_value=False
    ), patch(
        "backend.attendance_pin_role_switch.resolve_user_by_attendance_pin",
        return_value={"id": 10, "display_name": "Test"},
    ), patch(
        "backend.attendance_pin_role_switch._active_shift",
        return_value={"id": 99},
    ), patch(
        "backend.attendance_pin_role_switch.is_category_role_tracking_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.record_pin_attempt"
    ):
        body, status = perform_pin_role_switch(
            conn, "veewash", "1234", lambda *_: [], "1.1.1.1"
        )
    assert status == 403
    assert DENIED_MODULE_MESSAGE in body["error"]


def test_role_change_mutation_denied_without_employee_access():
    from backend.attendance_pin_role_switch import perform_pin_role_switch

    conn = MagicMock()
    access_cur = FakeCursor()
    access_cur.backfill_orgs[3] = 1
    access_cur.access[(3, 10)] = {
        "clock": True,
        "switch_role": False,
        "take_break": True,
        "checklist": True,
        "inventory": True,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    conn.cursor.return_value = access_cur

    with patch(
        "backend.attendance_pin_role_switch.payroll_profiles_active", return_value=True
    ), patch(
        "backend.attendance_pin_role_switch.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch(
        "backend.attendance_pin_role_switch.shared_device_attendance_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.is_rate_limited", return_value=False
    ), patch(
        "backend.attendance_pin_role_switch.resolve_user_by_attendance_pin",
        return_value={"id": 10, "display_name": "Test"},
    ), patch(
        "backend.attendance_pin_role_switch._active_shift",
        return_value={"id": 99},
    ), patch(
        "backend.attendance_pin_role_switch.is_category_role_tracking_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.record_pin_attempt"
    ), patch(
        "backend.attendance_pin_role_switch.start_category_role_segment"
    ) as start_seg:
        body, status = perform_pin_role_switch(
            conn,
            "veewash",
            "1234",
            lambda *_: [],
            "1.1.1.1",
            category_id=1,
            role_id=2,
            idempotency_key="abc",
        )
    assert status == 403
    assert DENIED_MODULE_MESSAGE in body["error"]
    start_seg.assert_not_called()


def test_role_mutation_revoked_mid_session_blocks_next_call():
    """Open succeeds while allowed; after revoke, mutation re-reads DB and denies."""
    from backend.attendance_pin_role_switch import perform_pin_role_switch

    conn = MagicMock()
    access_cur = FakeCursor()
    access_cur.backfill_orgs[3] = 1
    access_cur.access[(3, 10)] = {
        "clock": True,
        "switch_role": True,
        "take_break": True,
        "checklist": True,
        "inventory": True,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    conn.cursor.return_value = access_cur

    with patch(
        "backend.attendance_pin_role_switch.payroll_profiles_active", return_value=True
    ), patch(
        "backend.attendance_pin_role_switch.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch(
        "backend.attendance_pin_role_switch.shared_device_attendance_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.is_rate_limited", return_value=False
    ), patch(
        "backend.attendance_pin_role_switch.resolve_user_by_attendance_pin",
        return_value={"id": 10, "display_name": "Test"},
    ), patch(
        "backend.attendance_pin_role_switch._active_shift",
        return_value={"id": 99},
    ), patch(
        "backend.attendance_pin_role_switch.is_category_role_tracking_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.record_pin_attempt"
    ), patch(
        "backend.attendance_pin_role_switch.get_open_job_segment", return_value=None
    ), patch(
        "backend.attendance_pin_role_switch.list_active_selection_tree",
        return_value={"categories": []},
    ):
        open_body, open_status = perform_pin_role_switch(
            conn, "veewash", "1234", lambda *_: [], "1.1.1.1"
        )
    assert open_status == 200
    assert open_body.get("needs_selection") is True

    # Revoke while "page" is open
    access_cur.access[(3, 10)]["switch_role"] = False

    with patch(
        "backend.attendance_pin_role_switch.payroll_profiles_active", return_value=True
    ), patch(
        "backend.attendance_pin_role_switch.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch(
        "backend.attendance_pin_role_switch.shared_device_attendance_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.is_rate_limited", return_value=False
    ), patch(
        "backend.attendance_pin_role_switch.resolve_user_by_attendance_pin",
        return_value={"id": 10, "display_name": "Test"},
    ), patch(
        "backend.attendance_pin_role_switch._active_shift",
        return_value={"id": 99},
    ), patch(
        "backend.attendance_pin_role_switch.is_category_role_tracking_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.record_pin_attempt"
    ), patch(
        "backend.attendance_pin_role_switch.start_category_role_segment"
    ) as start_seg:
        mut_body, mut_status = perform_pin_role_switch(
            conn,
            "veewash",
            "1234",
            lambda *_: [],
            "1.1.1.1",
            category_id=1,
            role_id=2,
            idempotency_key="revoked-1",
        )
    assert mut_status == 403
    assert DENIED_MODULE_MESSAGE in mut_body["error"]
    start_seg.assert_not_called()


def test_role_allowed_returns_unfiltered_selection_tree():
    """Stage A only gates the module; selection tree behavior is unchanged."""
    from backend.attendance_pin_role_switch import perform_pin_role_switch

    conn = MagicMock()
    access_cur = FakeCursor()
    access_cur.backfill_orgs[3] = 1
    access_cur.access[(3, 10)] = {
        "clock": True,
        "switch_role": True,
        "take_break": True,
        "checklist": True,
        "inventory": True,
        "revenue_cost": True,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    conn.cursor.return_value = access_cur
    tree = {
        "categories": [
            {"id": 1, "name": "Rinse WF", "roles": [{"role_id": 10, "role_name": "Operator"}]}
        ]
    }

    with patch(
        "backend.attendance_pin_role_switch.payroll_profiles_active", return_value=True
    ), patch(
        "backend.attendance_pin_role_switch.fetch_organization_by_slug",
        return_value={"id": 3, "slug": "veewash"},
    ), patch(
        "backend.attendance_pin_role_switch.shared_device_attendance_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.is_rate_limited", return_value=False
    ), patch(
        "backend.attendance_pin_role_switch.resolve_user_by_attendance_pin",
        return_value={"id": 10, "display_name": "Test"},
    ), patch(
        "backend.attendance_pin_role_switch._active_shift",
        return_value={"id": 99},
    ), patch(
        "backend.attendance_pin_role_switch.is_category_role_tracking_enabled",
        return_value=True,
    ), patch(
        "backend.attendance_pin_role_switch.record_pin_attempt"
    ), patch(
        "backend.attendance_pin_role_switch.get_open_job_segment", return_value=None
    ), patch(
        "backend.attendance_pin_role_switch.list_active_selection_tree",
        return_value=tree,
    ) as list_tree:
        body, status = perform_pin_role_switch(
            conn, "veewash", "1234", lambda *_: [], "1.1.1.1"
        )
    assert status == 200
    assert body["selection_tree"] == tree
    list_tree.assert_called_once()
    assert list_tree.call_args.args[1] == 3


def test_issues_module_access_is_explicit_and_independent_of_other_tiles():
    from backend.employee_mobile_pin_access import mobile_pin_access_grants_from_body
    from backend.management_pin_access import issues_module_allowed

    cur = FakeCursor()
    cur.users = [(3, 28), (3, 15)]
    cur.user_roles = {28: ["CLOCK"], 15: ["ADMIN"]}
    cur.backfill_orgs[3] = 0
    base = {
        "clock": False,
        "switch_role": True,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
    }
    cur.access[(3, 28)] = dict(base)
    cur.access[(3, 15)] = dict(base)
    with patch(
        "backend.employee_mobile_pin_access.table_has_column", return_value=True
    ):
        assert issues_module_allowed(cur, 3, 28, ["CLOCK"]) is False
        assert issues_module_allowed(cur, 3, 15, ["ADMIN"]) is True
        cur.access[(3, 28)]["cleaning_task_review"] = True
        assert issues_module_allowed(cur, 3, 28, ["CLOCK"]) is False
        assert manager_mobile_pin_access_payload(cur, 3, 28)["issues_effective"] is False
        cur.access[(3, 28)]["cleaning_task_review"] = False
        inherited = manager_mobile_pin_access_payload(cur, 3, 28)
        assert inherited["issues_access"] == "inherited"
        assert inherited["issues_effective"] is False
        admin = manager_mobile_pin_access_payload(cur, 3, 15)
        assert admin["issues_access"] == "inherited"
        assert admin["issues_effective"] is True

        unrelated = mobile_pin_access_grants_from_body({**base, "inventory": True})
        assert "issues" not in unrelated
        save_employee_mobile_pin_access(cur, 3, 28, grants=unrelated, actor_user_id=15)
        assert "issues" not in cur.access[(3, 28)]
        assert issues_module_allowed(cur, 3, 28, ["CLOCK"]) is False
        assert cur.access[(3, 28)]["inventory"] is True

        save_employee_mobile_pin_access(
            cur,
            3,
            28,
            grants=mobile_pin_access_grants_from_body({**base, "issues": True}),
            actor_user_id=15,
        )
        assert issues_module_allowed(cur, 3, 28, ["CLOCK"]) is True
        allowed = manager_mobile_pin_access_payload(cur, 3, 28)
        assert allowed["issues_access"] == "allow"
        assert allowed["issues_effective"] is True
        assert resolve_employee_mobile_pin_access(cur, 3, 28)["cleaning_task_review"] is False

        save_employee_mobile_pin_access(
            cur,
            3,
            28,
            grants=mobile_pin_access_grants_from_body({**base, "checklist": True, "issues": None}),
            actor_user_id=15,
        )
        assert "issues" not in cur.access[(3, 28)]
        assert cur.access[(3, 28)]["checklist"] is True
        assert issues_module_allowed(cur, 3, 28, ["CLOCK"]) is False
        assert manager_mobile_pin_access_payload(cur, 3, 28)["issues_access"] == "inherited"

        save_employee_mobile_pin_access(
            cur,
            3,
            15,
            grants=mobile_pin_access_grants_from_body({**base, "issues": False}),
            actor_user_id=15,
        )
        assert issues_module_allowed(cur, 3, 15, ["ADMIN"]) is False
        denied = manager_mobile_pin_access_payload(cur, 3, 15)
        assert denied["issues_access"] == "deny"
        assert denied["issues_effective"] is False
        assert resolve_employee_mobile_pin_access(cur, 3, 15)["switch_role"] is True

        save_employee_mobile_pin_access(
            cur, 3, 15, grants=mobile_pin_access_grants_from_body(base), actor_user_id=15
        )
        assert issues_module_allowed(cur, 3, 15, ["ADMIN"]) is False
        assert manager_mobile_pin_access_payload(cur, 3, 15)["issues_access"] == "deny"
