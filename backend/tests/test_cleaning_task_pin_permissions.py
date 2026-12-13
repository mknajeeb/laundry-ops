"""Exercise the actual PIN routes and signed hub claims for both companies."""

from unittest.mock import MagicMock

import pytest
from flask import Flask

from backend import attendance_pin_break, cleaning_task_activity_routes as routes, db
from backend.employee_pin_hub import apply_attendance_gates_to_features, issue_hub_session_token, resolve_hub_features
from backend.employee_mobile_pin_access import MODULE_KEYS
from backend.tests.test_employee_mobile_pin_access import FakeCursor

BASE = "/api/public/attendance/pin-cleaning-tasks"
TASK_ROUTES = ("", "/start", "/group-checkoff", "/complete-group", "/remarks", "/complete", "/complete-untimed", "/next")
REVIEW_ROUTES = ("/review", "/verify-queue", "/approve", "/reject", "/resolve-unassigned-verification",
                 "/checklist-verify", "/checklist-reject-item")
ORG_SLUGS = {1: "washpro", 3: "veewash"}


def access(**grants):
    return {**dict.fromkeys(MODULE_KEYS, False), **grants}


class TaskPinCursor(FakeCursor):
    def __init__(self):
        super().__init__()
        self.entitlements = {
            org: {"dashboard": True, "maintenance": True, "tasks": True, "task_review": True}
            for org in ORG_SLUGS
        }
        self.backfill_orgs = {org: 1 for org in ORG_SLUGS}
        self.clock_required = {}
        self.shifts = {}
        self.roles = {}

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if "FROM tenant_entitlements" in text:
            rows = self.entitlements[int(params[0])]
            self._result = {"ok": 1} if rows else None
            self._results = [{"module_key": k, "enabled": v} for k, v in rows.items()]
        elif "SELECT clock_in_required_json FROM" in text:
            self._result = {"clock_in_required_json": self.clock_required.get(tuple(params), {})}
        elif "FROM users u" in text and "INNER JOIN organizations o" in text:
            uid, org, slug = params
            self._result = {"id": uid, "organization_id": org} if (org, uid) in self.users and slug == ORG_SLUGS[org] else None
        else:
            super().execute(sql, params)


@pytest.fixture
def env(monkeypatch):
    cur = TaskPinCursor()
    conn = MagicMock()
    conn.cursor.return_value = cur
    app = Flask(__name__)
    app.config.update(SECRET_KEY="local-test-only", TESTING=True)
    routes.register_cleaning_task_activity_routes(
        app, require_user=lambda *_: None, user_org_id=lambda *_: None,
        fetch_user_roles=lambda _, uid: cur.roles[uid], get_request_ip=lambda: "127.0.0.1",
    )
    monkeypatch.setattr(db, "get_db", lambda: conn)
    monkeypatch.setattr(attendance_pin_break, "payroll_profiles_active", lambda _: True)
    monkeypatch.setattr(attendance_pin_break, "shared_device_attendance_enabled", lambda *_: True)
    monkeypatch.setattr(attendance_pin_break, "is_rate_limited", lambda *_: False)
    monkeypatch.setattr(attendance_pin_break, "fetch_organization_by_slug",
                        lambda _, slug: {"id": next(org for org, name in ORG_SLUGS.items() if name == slug)})
    monkeypatch.setattr(attendance_pin_break, "_active_shift", lambda _, uid: cur.shifts.get(uid))
    monkeypatch.setattr(attendance_pin_break, "record_pin_attempt", MagicMock())
    monkeypatch.setattr("backend.ta_helpers.table_has_column", lambda *_: True)
    monkeypatch.setattr(routes, "ensure_cleaning_task_activity_tables", MagicMock())
    monkeypatch.setattr(routes, "attendance_cleaning_snapshot", lambda *_: {})
    monkeypatch.setattr(routes, "list_employee_day_tasks", lambda _, org, uid, **kw: {
        "actionable": [{"organization_id": org, "user_id": uid}], "completed": [{"history_only": True}],
    })
    monkeypatch.setattr(routes, "list_tasks_to_verify", lambda *args, **kw: {"pending_verification": [{"id": 6}]})
    monkeypatch.setattr(routes, "list_checklists_to_verify", lambda *args, **kw: {"checklists": []})
    monkeypatch.setattr(routes, "list_supervisor_queue", lambda *args, **kw: {"verification_cards": [{"assignment_key": "test"}]})

    def identity(org, role):
        uid = org + 100
        cur.users.add((org, uid))
        cur.roles[uid] = [role]
        with app.app_context():
            token = issue_hub_session_token(organization_id=org, employee_id=uid)
        return uid, {"organization_slug": ORG_SLUGS[org], "hub_token": token}

    return app.test_client(), cur, identity


@pytest.mark.parametrize("org", ORG_SLUGS)
@pytest.mark.parametrize("role", ["EMPLOYEE", "SUPERVISOR", "ADMIN"])
def test_no_grants_denies_all_task_and_review_routes_even_with_team_status(env, org, role):
    client, cur, identity = env
    uid, body = identity(org, role)
    other_org = 3 if org == 1 else 1
    cur.access[(other_org, uid)] = access(cleaning_tasks=True, cleaning_task_review=True)
    for path in (*TASK_ROUTES, *REVIEW_ROUTES):
        assert client.post(BASE + path, json=body).status_code == 403, path
    cur.access[(org, uid)] = access(team_status=True)
    for path in REVIEW_ROUTES:
        assert client.post(BASE + path, json=body).status_code == 403, path


@pytest.mark.parametrize("org", ORG_SLUGS)
@pytest.mark.parametrize("role", ["EMPLOYEE", "SUPERVISOR", "ADMIN"])
def test_independent_entitlements_permissions_and_clock_requirement(env, org, role):
    client, cur, identity = env
    uid, body = identity(org, role)
    grant = cur.access[(org, uid)] = access(cleaning_tasks=True)
    listed = client.post(BASE, json=body)
    assert listed.status_code == 200 and listed.json["completed"] == [{"history_only": True}]
    assert listed.json["actionable"] == [{"organization_id": org, "user_id": uid}]
    assert client.post(BASE + "/review", json=body).status_code == 403
    grant["cleaning_tasks"] = False
    grant["cleaning_task_review"] = True
    del cur.entitlements[org]["tasks"]
    assert client.post(BASE, json=body).status_code == 403
    assert client.post(BASE + "/review", json=body).status_code == 200
    assert client.post(BASE + "/verify-queue", json=body).json["pending_verification"] == [{"id": 6}]
    cur.clock_required[(org, uid)] = {"cleaning_task_review": True}
    for path in REVIEW_ROUTES:
        denied = client.post(BASE + path, json=body)
        assert denied.status_code == 403 and denied.json["code"] == "clock_in_required", path
    cur.shifts[uid] = {"id": 15}
    assert client.post(BASE + "/review", json=body).status_code == 200
    cur.entitlements[org]["task_review"] = False
    assert client.post(BASE + "/review", json=body).status_code == 403
    del cur.entitlements[org]["task_review"]
    assert client.post(BASE + "/review", json=body).status_code == 403


@pytest.mark.parametrize("org", ORG_SLUGS)
def test_task_clock_and_signed_company_boundary(env, org):
    client, cur, identity = env
    uid, body = identity(org, "EMPLOYEE")
    cur.access[(org, uid)] = access(cleaning_tasks=True)
    cur.clock_required[(org, uid)] = {"cleaning_tasks": True}
    for path in TASK_ROUTES:
        denied = client.post(BASE + path, json=body)
        assert denied.status_code == 403 and denied.json["code"] == "clock_in_required", path
    cur.shifts[uid] = {"id": 15}
    assert client.post(BASE, json=body).status_code == 200
    other_slug = ORG_SLUGS[3 if org == 1 else 1]
    assert client.post(BASE, json={**body, "organization_slug": other_slug}).status_code == 401


@pytest.mark.parametrize("org", ORG_SLUGS)
def test_launcher_independence_and_open_timer_does_not_restore_revoked_grant(env, org):
    _, cur, identity = env
    uid, _ = identity(org, "ADMIN")
    conn = MagicMock()
    conn.cursor.return_value = cur
    kwargs = {"org_id": org, "matched": {"id": uid, "_roles": ["ADMIN"]}, "pin_menu": {"enabled": True}}
    granted = {"cleaning_tasks": True, "cleaning_task_review": True, "checklist": True}
    all_on = resolve_hub_features(conn, employee_module_access=granted, **kwargs)
    assert all(all_on[key]["allowed"] for key in granted)
    cur.entitlements[org]["maintenance"] = False
    denied = resolve_hub_features(conn, employee_module_access={"cleaning_task_review": True, "checklist": True}, **kwargs)
    gated = apply_attendance_gates_to_features(denied, {"clocked_in": True, "on_cleaning_task": True})
    assert gated["cleaning_tasks"]["allowed"] is False
    assert denied["checklist"]["allowed"] is False
    assert denied["cleaning_task_review"]["allowed"] is True
