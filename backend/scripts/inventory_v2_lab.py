"""Authenticated lab for the isolated inventory database. Not for production.

    python3 -m backend.scripts.inventory_v2_lab
"""

from __future__ import annotations

import os

import mysql.connector
from flask import Flask, jsonify, request

HOST = "127.0.0.1"
PORT = 3307
DATABASE = "inventory_v2_test"

PEOPLE = {
    "admin": {"id": 1, "name": "Quinn Washpro", "roles": ["ADMIN"], "organization_id": 1, "organization_slug": "washpro"},
    "washpro-supervisor": {"id": 5, "name": "Sam Washpro", "roles": ["OPS"], "organization_id": 1, "organization_slug": "washpro"},
    "floor": {"id": 3, "name": "Ana Washpro", "roles": ["FRONT_DESK"], "organization_id": 1, "organization_slug": "washpro"},
    "veewash": {"id": 2, "name": "Quinn VeeWash", "roles": ["ADMIN"], "organization_id": 3, "organization_slug": "veewash"},
    "veewash-supervisor": {"id": 6, "name": "Sam VeeWash", "roles": ["OPS"], "organization_id": 3, "organization_slug": "veewash"},
    "veewash-floor": {"id": 7, "name": "Ana VeeWash", "roles": ["FRONT_DESK"], "organization_id": 3, "organization_slug": "veewash"},
    "rinse": {"id": 4, "name": "Rinse Reviewer", "roles": ["RINSE"], "organization_id": 3, "organization_slug": "veewash"},
}


def local_db():
    if DATABASE in ("laundryapp", "ops_planner_test"):
        raise RuntimeError("refusing a protected database")
    # use_pure avoids the macOS C-extension crash (exit 139) seen in the Flask dev server.
    return mysql.connector.connect(host=HOST, port=PORT, user="root", database=DATABASE, use_pure=True)


def public_user(user: dict) -> dict:
    slug = user["organization_slug"]
    logo = "/icons/washpro-icon-192-v3.png" if slug == "washpro" else ""
    return {
        **user,
        "user_id": user["id"],
        "display_name": user["name"],
        "username": user["name"],
        "email": f"{user['id']}@lab.test",
        "organization_name": "Washpro" if slug == "washpro" else "VeeWash",
        "organization_logo_url": logo,
        "tenant_modules": {"inventory": True, "home": True, "dashboard": True, "notifications": True},
    }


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
        return public_user(current["user"]), None, None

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

    def _select(body: dict) -> dict:
        raw = str(body.get("username") or body.get("email") or "admin").strip().lower()
        key = raw.split("@", 1)[0]
        current["user"] = dict(PEOPLE.get(key, PEOPLE["admin"]))
        return public_user(current["user"])

    @app.post("/auth/login")
    @app.post("/api/ta/auth/login")
    def login():
        user = _select(request.get_json(silent=True) or {})
        return jsonify({"token": f"lab-{user['organization_slug']}-{user['id']}", "user": user})

    @app.get("/api/ta/bootstrap")
    def bootstrap():
        user = public_user(current["user"])
        return jsonify({"user": user, "permissions": _permissions(user), "ops_ui": {}})

    @app.get("/auth/me")
    def me():
        return jsonify(public_user(current["user"]))

    @app.get("/health")
    def health():
        return jsonify({"ok": True, "database": DATABASE})

    @app.route("/<path:path>", methods=["GET", "POST", "PUT", "DELETE"])
    def other(path):
        return jsonify([])

    port = int(os.environ.get("INVENTORY_LAB_PORT", "8095"))
    app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
