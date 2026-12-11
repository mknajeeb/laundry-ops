"""Authenticated lab for the isolated inventory database. Not for production.

    python3 -m backend.scripts.inventory_v2_lab
"""

from __future__ import annotations

import mysql.connector
from flask import Flask, jsonify, request

HOST = "127.0.0.1"
PORT = 3307
DATABASE = "inventory_v2_test"

PEOPLE = {
    "admin": {"id": 1, "name": "Manager Quinn", "roles": ["ADMIN"], "organization_id": 1, "organization_slug": "washpro"},
    "veewash": {"id": 2, "name": "Manager Quinn", "roles": ["ADMIN"], "organization_id": 3, "organization_slug": "veewash"},
    "floor": {"id": 3, "name": "Floor Ana", "roles": ["FRONT_DESK"], "organization_id": 1, "organization_slug": "washpro"},
    "rinse": {"id": 4, "name": "Rinse Reviewer", "roles": ["RINSE"], "organization_id": 3, "organization_slug": "veewash"},
}


def local_db():
    if DATABASE in ("laundryapp", "ops_planner_test"):
        raise RuntimeError("refusing a protected database")
    return mysql.connector.connect(host=HOST, port=PORT, user="root", database=DATABASE)


def _permissions(user: dict) -> list[str]:
    roles = set(user.get("roles") or [])
    if roles & {"ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"}:
        return [
            "inventory.view", "inventory.dashboard.view", "inventory.check.view",
            "inventory.orders.view", "inventory.invoices.view", "inventory.invoices.manage",
            "inventory.reports.view", "inventory.settings.view", "inventory.settings.manage",
            "inventory.rinse.manage",
        ]
    if "RINSE" in roles:
        return ["inventory.rinse.view"]
    if "FRONT_DESK" in roles:
        return ["inventory.view", "inventory.dashboard.view", "inventory.check.view"]
    return []


def main() -> None:
    import backend.inventory_routes as inventory_routes
    import backend.inventory_v3_routes as inventory_v3_routes

    inventory_routes.get_db = local_db
    inventory_v3_routes.get_db = local_db

    app = Flask(__name__)
    current = {"user": PEOPLE["admin"]}

    def require_user(_cursor):
        return current["user"], None, None

    def require_admin(_cursor):
        roles = set(current["user"]["roles"])
        if roles & {"ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"}:
            return current["user"], None, None
        return None, jsonify({"error": "Forbidden"}), 403

    def require_admin_or_ops(_cursor):
        roles = set(current["user"]["roles"])
        if roles & {"ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN", "OPS"}:
            return current["user"], None, None
        return None, jsonify({"error": "Forbidden"}), 403

    def user_org_id(me):
        return int(me["organization_id"])

    inventory_routes.register_inventory_routes(
        app,
        require_user=require_user,
        require_admin=require_admin,
        require_admin_or_ops=require_admin_or_ops,
        user_org_id=user_org_id,
        parse_date_value=lambda value: value,
    )

    @app.post("/auth/login")
    def login():
        body = request.get_json(silent=True) or {}
        key = str(body.get("username") or "admin").strip().lower()
        current["user"] = dict(PEOPLE.get(key, PEOPLE["admin"]))
        user = dict(current["user"])
        user["email"] = f"{key}@lab.test"
        return jsonify({"token": "lab-token", "user": user})

    @app.get("/api/ta/bootstrap")
    def bootstrap():
        user = dict(current["user"])
        user["email"] = f"{user['name'].split()[0].lower()}@lab.test"
        return jsonify({"user": user, "permissions": _permissions(user), "ops_ui": {}})

    @app.get("/auth/me")
    def me():
        user = dict(current["user"])
        user["email"] = f"{user['name'].split()[0].lower()}@lab.test"
        return jsonify(user)

    @app.get("/health")
    def health():
        return jsonify({"ok": True, "database": DATABASE})

    @app.route("/<path:path>", methods=["GET", "POST", "PUT", "DELETE"])
    def other(path):
        return jsonify([])

    app.run(host="127.0.0.1", port=8091, debug=False)


if __name__ == "__main__":
    main()
