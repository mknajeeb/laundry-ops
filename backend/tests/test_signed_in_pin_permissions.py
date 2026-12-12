"""Signed-in Scan and Machines checks on an isolated MySQL database.

Sessions are real auth rows. Production is not contacted, and the database is
dropped at the end.
"""

from __future__ import annotations

import pytest

pytest.importorskip("mysql.connector")
import mysql.connector
from flask import Flask

from backend.app import attendance_pin_unlock, require_user, user_org_id
from backend.employee_pin_hub import issue_hub_session_token, resolve_hub_features
from backend.facility_operations_routes import register_facility_operations_routes
from backend.rinse_shift_analysis_routes import register_rinse_shift_analysis_routes

HOST = "127.0.0.1"
PORT = 3307
DB = "pin_permission_isolated"


def _server():
    try:
        conn = mysql.connector.connect(host=HOST, port=PORT, user="root", connection_timeout=3)
    except Exception:
        pytest.skip("isolated MySQL is not running on 127.0.0.1:3307")
    return conn


def _schema(cur):
    cur.execute(
        """
        CREATE TABLE organizations (
          id INT PRIMARY KEY,
          slug VARCHAR(64) NOT NULL,
          display_name VARCHAR(128) NOT NULL,
          active TINYINT NOT NULL DEFAULT 1
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE users (
          id INT PRIMARY KEY,
          organization_id INT NOT NULL,
          username VARCHAR(64) NOT NULL,
          display_name VARCHAR(128) NOT NULL,
          active TINYINT NOT NULL DEFAULT 1
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE roles (
          id INT PRIMARY KEY,
          code VARCHAR(64) NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE user_roles (
          user_id INT NOT NULL,
          role_id INT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE tenant_entitlements (
          organization_id INT NOT NULL,
          module_key VARCHAR(64) NOT NULL,
          enabled TINYINT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE employee_mobile_pin_access (
          organization_id INT NOT NULL,
          user_id INT NOT NULL,
          allow_clock TINYINT NOT NULL DEFAULT 0,
          allow_switch_role TINYINT NOT NULL DEFAULT 1,
          allow_take_break TINYINT NOT NULL DEFAULT 1,
          allow_checklist TINYINT NOT NULL DEFAULT 0,
          allow_inventory TINYINT NOT NULL DEFAULT 0,
          allow_revenue_cost TINYINT NOT NULL DEFAULT 0,
          allow_team_status TINYINT NOT NULL DEFAULT 0,
          allow_cleaning_tasks TINYINT NOT NULL DEFAULT 0,
          allow_cleaning_task_review TINYINT NOT NULL DEFAULT 0,
          allow_issues TINYINT NULL,
          allow_checkout TINYINT NOT NULL DEFAULT 0,
          allow_rush_checkout TINYINT NOT NULL DEFAULT 0,
          allow_scan_chronology TINYINT NOT NULL DEFAULT 0,
          allow_machines TINYINT NOT NULL DEFAULT 0,
          allow_report_issue TINYINT NOT NULL DEFAULT 0,
          allow_ops_dashboard TINYINT NOT NULL DEFAULT 0,
          allow_payroll TINYINT NOT NULL DEFAULT 0,
          clock_in_required_json JSON NULL,
          updated_at DATETIME NULL,
          updated_by_user_id INT NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (organization_id, user_id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE auth_sessions (
          id INT AUTO_INCREMENT PRIMARY KEY,
          user_id INT NOT NULL,
          token VARCHAR(64) NOT NULL,
          expires_at DATETIME NOT NULL,
          revoked TINYINT NOT NULL DEFAULT 0,
          created_at DATETIME NOT NULL,
          last_seen_at DATETIME NULL,
          pin_hub_module VARCHAR(32) NULL
        )
        """
    )
    cur.execute("CREATE TABLE payroll_profiles (user_id INT PRIMARY KEY, attendance_pin_hash VARCHAR(255) NULL)")
    cur.execute(
        """
        CREATE TABLE shift_sessions (
          id INT AUTO_INCREMENT PRIMARY KEY,
          user_id INT NOT NULL,
          status VARCHAR(16) NOT NULL
        )
        """
    )
    cur.execute(
        """
        INSERT INTO organizations (id, slug, display_name, active) VALUES
          (91, 'washpro-test', 'Washpro Isolated', 1),
          (93, 'veewash-test', 'VeeWash Isolated', 1)
        """
    )
    cur.execute(
        """
        INSERT INTO roles (id, code) VALUES
          (1, 'CLOCK'), (2, 'ADMIN'), (3, 'FINANCE'), (4, 'CHECKOUT')
        """
    )
    cur.execute(
        """
        INSERT INTO tenant_entitlements (organization_id, module_key, enabled) VALUES
          (91, 'maintenance', 1), (91, 'scoreboard', 0), (91, 'issues', 1), (91, 'payroll', 1),
          (93, 'maintenance', 1), (93, 'scoreboard', 1), (93, 'issues', 1), (93, 'payroll', 1)
        """
    )
    people = [
        (9101, 91, "wp-clock", "Washpro Clock", 1, 0, 0, 0),
        (9102, 91, "wp-checkout", "Washpro Checkout", 4, 0, 0, 0),
        (9103, 91, "wp-admin", "Washpro Admin", 2, 0, 0, 0),
        (9301, 93, "vw-review", "VeeWash Review", 1, 1, 0, 0),
        (9302, 93, "vw-finance", "VeeWash Finance", 3, 0, 0, 0),
        (9303, 93, "vw-operator", "VeeWash Operator", 1, 0, 0, 0),
    ]
    for uid, org, username, name, role_id, review, scan, machines in people:
        cur.execute(
            "INSERT INTO users (id, organization_id, username, display_name, active) VALUES (%s,%s,%s,%s,1)",
            (uid, org, username, name),
        )
        cur.execute("INSERT INTO user_roles (user_id, role_id) VALUES (%s,%s)", (uid, role_id))
        cur.execute(
            """
            INSERT INTO employee_mobile_pin_access
              (organization_id, user_id, allow_cleaning_task_review, allow_scan_chronology, allow_machines)
            VALUES (%s,%s,%s,%s,%s)
            """,
            (org, uid, review, scan, machines),
        )
        cur.execute("INSERT INTO payroll_profiles (user_id) VALUES (%s)", (uid,))


class _Conn:
    def __init__(self, raw):
        self.raw = raw

    def cursor(self, *args, **kwargs):
        return self.raw.cursor(*args, **kwargs)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        return None


def test_signed_in_scan_and_machines_follow_the_stored_grant(monkeypatch):
    admin = _server()
    setup = admin.cursor()
    setup.execute(f"DROP DATABASE IF EXISTS {DB}")
    setup.execute(f"CREATE DATABASE {DB}")
    admin.commit()
    setup.close()
    admin.close()
    raw = mysql.connector.connect(host=HOST, port=PORT, user="root", database=DB)
    cur = raw.cursor()
    _schema(cur)
    raw.commit()
    cur.close()

    from backend.ta_helpers import invalidate_schema_cache

    invalidate_schema_cache()
    holder = {"raw": raw}

    def get_db():
        return _Conn(holder["raw"])

    monkeypatch.setattr("backend.app.get_db", get_db)
    monkeypatch.setattr("backend.rinse_shift_analysis_routes.get_db", get_db)
    monkeypatch.setattr("backend.facility_operations_routes.get_db", get_db)
    monkeypatch.setattr(
        "backend.rinse_scan_chronology.build_scan_chronology_payload",
        lambda *args, **kwargs: {"rows": []},
    )
    seen_orgs = []
    monkeypatch.setattr(
        "backend.facility_operations_routes.list_machines",
        lambda cursor, org_id, **kwargs: seen_orgs.append(int(org_id))
        or [{"machine_code": "W1", "operational_status": "operational"}],
    )

    app = Flask(__name__)
    app.config["SECRET_KEY"] = "isolated-pin-test"
    app.add_url_rule("/api/attendance/pin-unlock", view_func=attendance_pin_unlock, methods=["POST"])
    register_rinse_shift_analysis_routes(
        app,
        require_user=require_user,
        require_admin=lambda _cursor: (None, ({"error": "no"}, 403)),
        user_org_id=user_org_id,
        parse_date_value=lambda _value: None,
    )
    register_facility_operations_routes(
        app,
        require_user=require_user,
        user_org_id=user_org_id,
        fetch_user_roles=lambda _cursor, _uid: [],
    )
    client = app.test_client()

    def unlock(org_slug, user_id, module):
        with app.app_context():
            hub = issue_hub_session_token(organization_id=93 if org_slug.startswith("veewash") else 91, employee_id=user_id)
        response = client.post(
            "/api/attendance/pin-unlock",
            json={"organization_slug": org_slug, "hub_token": hub, "pin_hub_module": module},
        )
        body = response.get_json() or {}
        if response.status_code >= 500:
            raise AssertionError(response.get_data(as_text=True)[:2000])
        return response.status_code, body.get("token")

    def bearer(token):
        return {"Authorization": f"Bearer {token}"}

    try:
        scan_code, scan_token = unlock("veewash-test", 9301, "scan_chronology")
        machine_code, _machine_token = unlock("veewash-test", 9301, "machines")
        issues_code, _issues_token = unlock("veewash-test", 9301, "issues")
        payroll_code, _payroll_token = unlock("veewash-test", 9301, "payroll")
        dashboard_code, _dashboard_token = unlock("veewash-test", 9301, "ops_dashboard")
        assert scan_code == 403
        assert machine_code == 403
        assert issues_code == 403
        assert payroll_code == 403
        assert dashboard_code == 403
        assert scan_token is None

        finance_code, finance_token = unlock("veewash-test", 9302, "scan_chronology")
        finance_machines, _finance_machine_token = unlock("veewash-test", 9302, "machines")
        assert finance_code == 200
        assert finance_machines == 403
        scan_body = client.get("/rinse/shift-analysis/scan-chronology", headers=bearer(finance_token))
        assert scan_body.status_code == 200

        admin_scan, _admin_scan_token = unlock("washpro-test", 9103, "scan_chronology")
        admin_machines, _admin_machine_token = unlock("washpro-test", 9103, "machines")
        checkout_machines, _checkout_token = unlock("washpro-test", 9102, "machines")
        assert admin_scan == 403
        assert admin_machines == 403
        assert checkout_machines == 403

        with app.app_context():
            denied = resolve_hub_features(
                holder["raw"],
                org_id=93,
                matched={"id": 9301, "_roles": ["CLOCK"]},
                employee_module_access={"cleaning_task_review": True, "scan_chronology": False, "machines": False},
                pin_menu={"enabled": True, "features": {"scan_chronology": True, "machines": True}},
            )
        assert denied["scan_chronology"]["allowed"] is False
        assert denied["machines"]["allowed"] is False

        work = holder["raw"].cursor()
        work.execute(
            "UPDATE employee_mobile_pin_access SET allow_scan_chronology=1, allow_machines=1 WHERE user_id=9303"
        )
        holder["raw"].commit()
        work.close()
        granted_scan, granted_token = unlock("veewash-test", 9303, "scan_chronology")
        granted_machines, machine_token = unlock("veewash-test", 9303, "machines")
        assert granted_scan == 200
        assert granted_machines == 200
        assert client.get("/rinse/shift-analysis/scan-chronology", headers=bearer(granted_token)).status_code == 200
        machines = client.get("/api/facility-machines", headers=bearer(machine_token))
        assert machines.status_code == 200
        assert machines.get_json()["machines"][0]["machine_code"] == "W1"
        assert seen_orgs == [93]

        work = holder["raw"].cursor()
        work.execute("UPDATE employee_mobile_pin_access SET allow_machines=0 WHERE user_id=9303")
        holder["raw"].commit()
        work.close()
        reloaded = client.get("/api/facility-machines", headers=bearer(machine_token))
        assert reloaded.status_code == 403

        work = holder["raw"].cursor()
        work.execute("UPDATE auth_sessions SET revoked=1 WHERE token=%s", (granted_token,))
        holder["raw"].commit()
        work.close()
        locked = client.get("/rinse/shift-analysis/scan-chronology", headers=bearer(granted_token))
        assert locked.status_code == 401

        again_code, again_token = unlock("veewash-test", 9303, "scan_chronology")
        assert again_code == 200
        assert client.get("/rinse/shift-analysis/scan-chronology", headers=bearer(again_token)).status_code == 200
        other_company = client.get("/api/facility-machines", headers=bearer(again_token))
        assert other_company.status_code == 403

        work = holder["raw"].cursor()
        work.execute(
            """
            UPDATE employee_mobile_pin_access
            SET allow_machines=1, clock_in_required_json=%s
            WHERE user_id=9303
            """,
            ('{"machines": true}',),
        )
        holder["raw"].commit()
        work.close()
        closed_code, _closed_token = unlock("veewash-test", 9303, "machines")
        assert closed_code == 403
        work = holder["raw"].cursor()
        work.execute("INSERT INTO shift_sessions (user_id, status) VALUES (9303, 'active')")
        holder["raw"].commit()
        work.close()
        open_code, open_token = unlock("veewash-test", 9303, "machines")
        assert open_code == 200
        work = holder["raw"].cursor()
        work.execute("DELETE FROM shift_sessions WHERE user_id=9303")
        holder["raw"].commit()
        work.close()
        after_clock_out = client.get("/api/facility-machines", headers=bearer(open_token))
        assert after_clock_out.status_code == 403
        assert (after_clock_out.get_json() or {}).get("code") == "clock_in_required"
    finally:
        holder["raw"].close()
        admin = mysql.connector.connect(host=HOST, port=PORT, user="root")
        cleanup = admin.cursor()
        cleanup.execute(f"DROP DATABASE IF EXISTS {DB}")
        admin.commit()
        cleanup.close()
        admin.close()
