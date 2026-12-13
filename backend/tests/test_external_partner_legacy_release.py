"""W5 f138c8b7 vs W6 HTTP release QA. Run this file only; no real database.

Set W5_RELEASE_CHECKOUT if the clean baseline is not in the default sibling
checkout. Each Flask app is loaded in a fresh macOS network-denied subprocess.
"""

import errno
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from datetime import date
from unittest.mock import patch

import pytest


BASE_REVISION = "f138c8b79fe16ffbf8262ba6140cea3be91bde46"
DAY = "2026-08-03"  # Monday, business-local ET.
PDF = {1: b"%PDF-1.4\n% synthetic Washpro\n%%EOF\n", 3: b"%PDF-1.4\n% synthetic VeeWash\n%%EOF\n"}
PHOTO = "c" * 32
PHOTO_BYTES = b"synthetic checklist photo"
PERF = "/api/rinse-dashboard"
WEEK = "/rinse/shift-analysis/weekly-schedule"
TASK = "/api/management/task-dashboard"
FILES = "/inventory/orders"
ROUTES = {
    "performance": {
        "meta": (f"{PERF}/meta", 200),
        "overview": (f"{PERF}/performance/overview?week_start={DAY}", 200),
        "roles": (f"{PERF}/performance/roles?week_start={DAY}", 200),
        "role": (f"{PERF}/performance/roles/FOLDER?week_start={DAY}", 200),
        "daily": (f"{PERF}/performance/daily?date={DAY}", 200),
        "employees": (f"{PERF}/performance/employees?week_start={DAY}", 200),
        "employee": (f"{PERF}/performance/employees/501?week_start={DAY}", 200),
        "employee_role": (f"{PERF}/performance/employees/501/roles/FOLDER?week_start={DAY}", 200),
        "bad_daily": (f"{PERF}/performance/daily", 400),
    },
    "weekly_schedule": {
        "week": (f"{WEEK}?week_start={DAY}", 200),
        "schedule_roles": (f"{WEEK}/roles", 200),
        "schedule_settings": (f"{WEEK}/display-settings", 403),
        "past_week": (f"{WEEK}?week_start=2026-07-27", 403),
    },
    "task_review": {
        "task_day": (f"{TASK}?date={DAY}", 200),
        "task_month": (f"{TASK}/monthly?year=2026&month=8&include_assignments=1", 200),
        "photo": (f"/api/management/task-completion-photos/{PHOTO}", None),
    },
    "inventory": {
        "inventory_bootstrap": ("/inventory/bootstrap", 200),
        "invoice_list": ("/inventory/rinse/shared", 200),
        "shared_pdf": (f"{FILES}/701/files/invoice.pdf", 200),
        "private_pdf": (f"{FILES}/701/files/private.pdf", 403),
        "unshared_order_pdf": (f"{FILES}/702/files/invoice.pdf", 403),
        "missing_pdf": (f"{FILES}/701/files/missing.pdf", 404),
        "veewash_only_pdf": (f"{FILES}/703/files/invoice.pdf", None),
    },
}


@pytest.fixture(scope="module")
def releases(tmp_path_factory):
    sandbox = shutil.which("sandbox-exec")
    if not sandbox:
        pytest.skip("macOS sandbox-exec required; refusing to run QA without network denial")
    test_file = Path(__file__).resolve()
    w6 = test_file.parents[2]
    w5 = Path(os.environ.get(
        "W5_RELEASE_CHECKOUT", w6.parent / "laundry-ops-recording-equipment-active-assignee"
    )).resolve()
    if "W5_RELEASE_CHECKOUT" not in os.environ and not (w5 / "backend/app.py").is_file():
        pytest.skip("set W5_RELEASE_CHECKOUT to the exact W5 checkout for comparative release QA")
    assert w5 != w6 and (w5 / "backend/app.py").is_file(), "Need the clean W5 f138c8b7 checkout"
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w5, text=True).strip() == BASE_REVISION
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "backend"], cwd=w5, check=True)
    tmp = tmp_path_factory.mktemp("partner-legacy-release")
    results = {}
    profile = '(version 1) (allow default) (deny network*) (deny file-read* (regex #"(^|/)[.]env([./]|$)"))'
    for version, root in (("w5", w5), ("w6", w6)):
        isolated = tmp / version
        isolated.mkdir()
        output = isolated / "responses.json"
        result = subprocess.run(
            [sandbox, "-p", profile, sys.executable, "-B", str(test_file), version, str(output)],
            cwd=root,
            env={
                "PATH": "/usr/bin:/bin", "HOME": str(isolated), "TMPDIR": str(isolated),
                "PYTHONPATH": str(root), "PYTHON_DOTENV_DISABLED": "1",
                "INVENTORY_UPLOAD_DIR": str(isolated / "uploads"),
            },
            capture_output=True, text=True, timeout=50,
        )
        assert result.returncode == 0, f"{version} harness failed:\n{result.stdout}\n{result.stderr}"
        results[version] = json.loads(output.read_text())
    return results


@pytest.mark.parametrize("org", ["1", "3"], ids=["Washpro", "VeeWash"])
@pytest.mark.parametrize("module", ROUTES)
def test_inherited_legacy_status_and_payload_parity(releases, org, module):
    old = releases["w5"]["inherited"][org]
    new = releases["w6"]["inherited"][org]
    for name, (path, status) in ROUTES[module].items():
        if status is None:
            status = (404 if name == "photo" else 403) if org == "1" else 200
        assert old[name]["status"] == status, (path, old[name])
        assert new[name] == old[name], path

    if module == "performance":
        assert new["overview"]["body"]["organization_id"] == int(org)
        assert new["employee_role"]["body"]["employee_id"] == "501"
    elif module == "weekly_schedule":
        assert new["week"]["body"]["entries"] == [{"id": int(org) * 100, "role": "folder"}]
    elif module == "task_review":
        assert new["task_day"]["body"]["shared_assignments"][0]["id"] == int(org) * 100
        for name in ("task_day", "task_month"):
            assert new[name]["body"]["read_only"] is True
            assert new[name]["body"]["can_approve"] is False
            assert new[name]["body"]["hide_labor_metrics"] is True
        assert new["task_month"]["body"]["assignments"] == [{"id": int(org) * 100}]
        assert new["photo"]["body"] == (PHOTO_BYTES.hex() if org == "3" else {"error": "Photo not found"})
    else:
        _assert_invoice_bytes(new["shared_pdf"], int(org))
        assert new["private_pdf"]["body"] == new["unshared_order_pdf"]["body"] == {"error": "Forbidden"}
        assert new["missing_pdf"]["body"] == {"error": "File not found"}
        expected_attachments = [{"id": "invoice.pdf", "name": "Invoice.pdf"}, {"id": "missing.pdf", "name": "Missing.pdf"}]
        invoices = new["invoice_list"]["body"]["invoices"]
        if org == "1":
            assert invoices == []  # Existing Washpro list policy is distinct from direct links.
        else:
            assert invoices[0]["attachments"] == expected_attachments


def _assert_invoice_bytes(result, org):
    assert result["status"] == 200
    assert result["body"] == PDF[org].hex()
    assert result["mimetype"] == "application/pdf"
    assert result["disposition"] == "attachment; filename=invoice.pdf"


def test_legacy_invoice_link_does_not_inherit_company_sharing_setting(releases):
    for org in ("1", "3"):
        w5, w6 = (releases[version]["sharing_off"][org] for version in ("w5", "w6"))
        assert w6 == w5
        assert w6["invoice_list"]["body"]["invoices"] == []
        _assert_invoice_bytes(w6["shared_pdf"], int(org))


def test_veewash_inventory_navigation_keeps_inherited_visibility_with_sharing_off(releases):
    states = releases["w6"]
    # W5's TenantNavAccessBoundary allowed /inventory based on the Inventory
    # entitlement. W6's boundary instead consumes this endpoint's module map.
    for mode in ("partner_nav_inherited", "partner_nav_sharing_off"):
        result = states[mode]["3"]["partner_nav"]
        assert result["status"] == 200
        assert result["body"]["modules"] == {
            "performance": True, "weekly_schedule": True, "task_review": True,
            "inventory": True, "recording_equipment": False,
        }, mode


@pytest.mark.parametrize("module", ROUTES)
def test_disable_is_module_local_and_veewash_only_on_same_session(releases, module):
    baseline = releases["w5"]["inherited"]
    result = releases["w6"][f"disabled_{module}"]
    assert result["1"] == baseline["1"]
    for name, response in result["3"].items():
        if name in ROUTES[module]:
            assert response["status"] == 403
            assert response["body"]["code"] == "partner_access_denied"
            assert response["cache"] == "no-store"
        else:
            assert response == baseline["3"][name]


def test_missing_w6_config_table_and_legacy_permission_denials(releases):
    assert releases["w6"]["missing_table"] == releases["w5"]["inherited"]
    assert releases["w6"]["legacy_denials"] == releases["w5"]["legacy_denials"]
    for org in ("1", "3"):
        denied = releases["w6"]["legacy_denials"][org]
        assert denied["shared_pdf"]["body"] == {"error": "Forbidden"}
        assert denied["shared_pdf"]["status"] == 403
        assert denied["task_month"]["body"] == {"error": "Module is not enabled for this organization"}
        assert denied["task_month"]["status"] == 403


def _exercise(version, output):
    """Run only as a worker: real Flask app, synthetic cursor and read-model fixtures."""
    from mysql.connector import ProgrammingError

    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", 1)) in {errno.EPERM, errno.EACCES}, "network not sandboxed"
    assert "PYTHON_DOTENV_DISABLED" in os.environ

    from backend import db, daily_reset_scheduler, folder_auto_approve_scheduler

    cols = {
        "users": {"organization_id"}, "organizations": {"slug"}, "auth_sessions": set(),
        "tenant_entitlements": set(), "permissions": set(), "role_permissions": set(), "user_roles": set(),
        "inventory_items": {"balance_confirmed"}, "inventory_rinse_submissions": set(),
        "inventory_settings": {"organization_id"}, "task_completion_photos": set(),
    }
    users = {
        f"release-session-{org}": {
            "user_id": 900 + org, "organization_id": org, "active": True,
            "username": f"synthetic-rinse-{org}",
        } for org in (1, 3)
    }
    slugs = {1: "washpro", 3: "veewash"}
    shared = [{"id": "invoice.pdf", "name": "Invoice.pdf"}, {"id": "missing.pdf", "name": "Missing.pdf"}]
    orders = {
        (org, order): {"rinse_shared": order != 702, "shared_attachment_json": json.dumps(shared)}
        for org, order in ((1, 701), (3, 701), (1, 702), (3, 702), (3, 703))
    }
    state = {"mode": "inherited", "unexpected_sql": []}
    for (org, order) in orders:
        folder = Path(os.environ["INVENTORY_UPLOAD_DIR"]) / str(org) / str(order)
        folder.mkdir(parents=True)
        (folder / "invoice.pdf").write_bytes(PDF[org])
        (folder / "private.pdf").write_bytes(b"%PDF-1.4\n% synthetic private\n%%EOF\n")

    class Cursor:
        def execute(self, query, params=()):
            sql = " ".join(query.lower().split())
            mode = state["mode"]
            if "information_schema.tables" in sql:
                self.rows = [{"exists": 1}] if params[0] in cols else []
            elif sql.startswith("show tables like"):
                self.rows = [{"table": params[0]}] if params[0] in cols else []
            elif sql.startswith("show columns from"):
                self.rows = [{"Field": params[0]}] if params[0] in cols.get(sql.split()[3], ()) else []
            elif "information_schema.columns" in sql:
                if len(params) == 1:
                    self.rows = [{"COLUMN_NAME": column} for column in cols.get(params[0], ())]
                else:
                    self.rows = [{"c": int(params[1] in cols.get(params[0], ()))}]
            elif "from auth_sessions s" in sql:
                self.rows = [users[params[0]]] if params[0] in users else []
            elif "select r.code from user_roles" in sql:
                assert params[0] in {901, 903}
                self.rows = [{"code": "RINSE"}]
            elif "from tenant_entitlements" in sql:
                assert params[0] in slugs
                self.rows = [{"module_key": k, "enabled": int(k != "task_review" or mode != "legacy_denials")}
                             for k in ("scoreboard", "task_review", "inventory")]
            elif "from external_partner_access_configs" in sql:
                assert version == "w6" and params == (3, "rinse")
                if mode == "missing_table":
                    raise ProgrammingError("synthetic missing table", errno=1146)
                self.rows = []
                if mode.startswith("disabled_"):
                    modules = dict.fromkeys(ROUTES, None)
                    modules.update(recording_equipment=False)
                    modules[mode.removeprefix("disabled_")] = False
                    config = {"account_ids": None, "modules": modules,
                              "equipment": {"customer_key": None, "phone_numbers": [], "account_ids": []}}
                    self.rows = [{"config_json": json.dumps(config), "version": 1}]
            elif "select distinct p.perm_key from user_roles" in sql:
                assert params[0] in {901, 903}
                permission = "inventory.dashboard.view" if mode == "legacy_denials" else "inventory.rinse.view"
                self.rows = [{"perm_key": permission}]
            elif "select rinse_shared, shared_attachment_json from inventory_orders" in sql:
                row = orders.get((params[1], params[0]))
                self.rows = [row] if row else []
            elif "select id, shared_attachment_json from inventory_orders" in sql:
                self.rows = [{"id": order, **row} for (org, order), row in orders.items()
                             if org == params[0] and row["rinse_shared"]]
            elif "select slug from organizations" in sql:
                self.rows = [{"slug": slugs[params[0]]}]
            elif "select setting_value from inventory_settings" in sql:
                assert params[0] in slugs and params[1] == "inventory.rinse_sharing"
                self.rows = [{"setting_value": "0"}] if mode.endswith("sharing_off") else []
            elif "from task_completion_photos" in sql:
                self.rows = [{"content_type": "image/jpeg", "image_blob": PHOTO_BYTES}] if params == (3, PHOTO) else []
            else:
                state["unexpected_sql"].append((sql, params))
                raise AssertionError(f"Unfixtureable SQL: {sql}")

        def fetchone(self):
            return dict(self.rows.pop(0)) if self.rows else None

        def fetchall(self):
            return [dict(row) for row in self.rows]

        def close(self):
            pass

    class Connection:
        def cursor(self, *, dictionary):
            assert dictionary
            return Cursor()

        def commit(self):
            pass

        def close(self):
            pass

    with (
        patch.object(db, "get_db", Connection),
        patch.object(daily_reset_scheduler, "start_daily_reset_scheduler"),
        patch.object(folder_auto_approve_scheduler, "start_folder_auto_approve_scheduler"),
    ):
        from backend import app, business_time, cleaning_task_activity_routes, cleaning_task_dashboard_analytics
        from backend import inventory_v3, planned_weekly_schedule, rinse_dashboard_routes
        from backend import weekly_schedule_roles, weekly_schedule_template

        assert Path(app.__file__).resolve().parents[1] == Path.cwd()
        assert any(fn.__name__ == "enforce_external_partner_perimeter"
                   for fn in app.app.before_request_funcs[None]) == (version == "w6")
        business_time.business_today = lambda: date.fromisoformat(DAY)

        def snapshot(name):
            def read(_cursor, org, **kwargs):
                return {"fixture": name, "organization_id": org, **kwargs}
            return read

        for builder in ("build_rinse_meta", "build_performance_overview", "build_roles_summary",
                        "build_role_period_board", "build_role_leaderboard", "build_daily_board",
                        "build_employees_list", "build_employee_detail", "build_employee_period_history",
                        "build_employee_role_history"):
            setattr(rinse_dashboard_routes, builder, snapshot(builder))
        rinse_dashboard_routes.ensure_employee_day_publications_for_range = lambda *_a, **_kw: {"ok": True}
        rinse_dashboard_routes.ensure_employee_day_publications_for_week = lambda *_a, **_kw: {"ok": True}
        weekly_schedule_template.ensure_cleaning_tasks_migrated = lambda *_: None
        planned_weekly_schedule.ensure_week_schedule_carried_forward = lambda *_a, **_kw: None
        planned_weekly_schedule.build_week_payload = lambda _conn, _cursor, org, **kw: {
            "week_start": kw["week_start"].isoformat(), "entries": [{"id": org * 100, "role": "folder"}],
        }
        weekly_schedule_roles.list_role_catalog = lambda _cursor, org: [{"code": "folder", "id": org * 100}]
        weekly_schedule_roles.role_groups_payload = lambda *_: []
        cleaning_task_activity_routes.dashboard_summary = lambda _cursor, org, **_kw: {
            "shared_assignments": [{"id": org * 100}, {"id": -1, "has_manual_completion": True}],
            "activity_log": [{"id": -1}], "approval_policy_label": "internal",
        }

        def monthly(_cursor, org, **kw):
            assert kw["rinse_eligible_only"] and kw["include_assignments"]
            return {"assignments": [{"id": org * 100, "started_at": "private clock"}]}

        cleaning_task_dashboard_analytics.monthly_task_performance = monthly

        def invoice_rows(_cursor, org, *, shared_only, limit):
            assert shared_only and limit in {300, 1000}
            return [{"id": 701, "internal_number": f"QA-{org}", "vendor": "Synthetic vendor",
                     "vendor_invoice_number": None, "invoice_date": DAY, "rinse_claim_amount": 7,
                     "rinse_status": "NOT_SUBMITTED", "amount_reimbursed": 0, "outstanding_amount": 7}]

        inventory_v3.list_invoices = invoice_rows
        app.app.testing = True
        client = app.app.test_client()

        def request_case(path, org):
            with client.get(path, headers={"Authorization": f"Bearer release-session-{org}"}) as response:
                return {
                    "status": response.status_code, "mimetype": response.mimetype,
                    "body": response.get_json() if response.is_json else response.data.hex(),
                    "disposition": response.headers.get("Content-Disposition"),
                    "cache": response.headers.get("Cache-Control"),
                }

        cases = {name: path for routes in ROUTES.values() for name, (path, _) in routes.items()}
        stages = {
            "inherited": cases,
            "sharing_off": {name: cases[name] for name in ("invoice_list", "shared_pdf")},
            "legacy_denials": {name: cases[name] for name in ("task_month", "shared_pdf")},
        }
        if version == "w6":
            stages.update(
                missing_table=cases, **{f"disabled_{module}": cases for module in ROUTES},
                partner_nav_inherited={"partner_nav": "/auth/external-partner-access/me"},
                partner_nav_sharing_off={"partner_nav": "/auth/external-partner-access/me"},
            )
        results = {}
        for mode, paths in stages.items():
            state["mode"] = mode
            results[mode] = {str(org): {name: request_case(path, org) for name, path in paths.items()}
                             for org in slugs}
        assert not state["unexpected_sql"], state["unexpected_sql"]
        output.write_text(json.dumps(results))


if __name__ == "__main__":
    _exercise(sys.argv[1], Path(sys.argv[2]))
