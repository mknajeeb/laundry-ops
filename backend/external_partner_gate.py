"""Default-deny app API perimeter for external partner sessions.

Existing legacy handlers still make all entitlement and row-scope decisions. This
gate can only narrow those decisions; it cannot grant access to data or writes.
"""

from flask import jsonify, request

from backend.external_partner_access import COMPANY_ID, partner_for_user, partner_module_allowed
from backend.rinse_partner_access import rinse_partner_performance_enabled

_WEEK = "/rinse/shift-analysis/weekly-schedule"
_TASK = "/api/management/task-dashboard"
_PERF = "/api/rinse-dashboard"
_READ_RULES = {
    f"{_PERF}/meta": "performance",
    **{
        f"{_PERF}/performance/{path}": "performance"
        for path in (
            "overview", "roles", "roles/<role_key>", "daily", "employees",
            "employees/<employee_id>", "employees/<employee_id>/roles/<role_key>",
        )
    },
    _WEEK: "weekly_schedule",
    f"{_WEEK}/display-settings": "weekly_schedule",
    f"{_WEEK}/roles": "weekly_schedule",
    _TASK: "task_review",
    f"{_TASK}/monthly": "task_review",
    "/api/management/task-completion-photos/<token>": "task_review",
    "/inventory/bootstrap": "inventory",
    "/inventory/rinse/shared": "inventory",
    "/inventory/orders/<int:order_id>/files/<file_id>": "inventory",
}
_SESSION_RULES = {
    ("GET", "/auth/me"),
    ("GET", "/auth/external-partner-access/me"),
    ("POST", "/auth/logout"),
    ("PUT", "/auth/me/password"),
}
_BOOTSTRAP_RULES = {"/api/ta/bootstrap", "/api/ta/auth/me"}
_EQUIPMENT_READ = "/api/management/recording-equipment"


def register_external_partner_gate(app, *, get_db, require_user):
    @app.before_request
    def enforce_external_partner_perimeter():
        if (
            request.url_rule is None
            or request.method == "OPTIONS"
            or not request.headers.get("Authorization", "").startswith("Bearer ")
        ):
            return None
        method = "GET" if request.method == "HEAD" else request.method
        rule = request.url_rule.rule
        # These endpoints authenticate themselves and expose only account/session data.
        if (method, rule) in _SESSION_RULES:
            return None
        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            try:
                me, error, _ = require_user(cursor)
                if error is not None or me.get("organization_id") != COMPANY_ID or not partner_for_user(me):
                    return None
                if method == "GET":
                    if rule in _BOOTSTRAP_RULES:
                        # Do not initialize attendance or payroll for partner sessions.
                        user = {
                            "id": me["user_id"],
                            "washpro_user_id": me["user_id"],
                            "username": me["username"],
                            "display_name": me.get("display_name"),
                            "organization_id": me["organization_id"],
                            "roles": me["roles"],
                        }
                        response = jsonify({"user": user, "permissions": []})
                        response.cache_control.no_store = True
                        return response
                    if rule == _EQUIPMENT_READ:
                        # Equipment has its own explicit permission and data-scope gate.
                        return None
                    module = _READ_RULES.get(rule)
                    if module == "performance" and not rinse_partner_performance_enabled():
                        pass
                    elif module and partner_module_allowed(cursor, me, module):
                        return None
                response = jsonify({"error": "External partner access is not available for this request.",
                                    "code": "partner_access_denied"})
                response.cache_control.no_store = True
                return response, 403
            finally:
                cursor.close()
        finally:
            conn.close()
