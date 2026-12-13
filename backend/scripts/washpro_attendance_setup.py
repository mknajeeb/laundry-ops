"""Prepare the initial Washpro picker. Default mode is a read-only preview.

Run with the target database environment:
  python -m backend.scripts.washpro_attendance_setup
  python -m backend.scripts.washpro_attendance_setup --apply REVIEWED_SHA256

The second command is for the release coordinator after approval. Requires
attendance customer and picker-presentation SQL. Does not enable tracking.
"""

from __future__ import annotations

import argparse
import hashlib
import json

from backend.category_role_tracking_settings import SETTING_KEY, _truthy
from backend.db import get_db
from backend.ta_helpers import table_exists, table_has_column

ORG = 1
CATEGORIES = "ta_task_categories"
ROLES = "ta_task_roles"
ASSIGNMENTS = "ta_task_category_roles"
CUSTOMERS = "attendance_role_customers"
LINKS = "attendance_role_customer_roles"
FIELDS = {
    CATEGORIES: "code, name, sort_order, active, picker_group, picker_logo_url",
    ROLES: "code, name, sort_order, active, picker_label",
    ASSIGNMENTS: "category_id, role_id, sort_order, active",
    CUSTOMERS: "code, name, active, display_order, logo_url",
    LINKS: "customer_id, role_id, category_id, active, display_order",
}
OPTIONAL_COLUMNS = {
    CATEGORIES: {"picker_group", "picker_logo_url"},
    ROLES: {"picker_label"},
    LINKS: {"category_id"},
}


def _unique(rows, predicate, description):
    found = [row for row in rows if predicate(row)]
    if len(found) > 1:
        raise ValueError(f"Multiple matches for {description}; resolve the ambiguity before setup")
    return found[0] if found else None


def build_plan(snapshot):
    """Make deterministic row operations. Match existing IDs only by explicit identity."""
    plan = []

    def change(table, row, after, key):
        diff = {field: value for field, value in after.items() if not row or row.get(field) != value}
        if diff:
            plan.append({
                "table": table, "key": key, "id": row["id"] if row else None,
                "before": {field: row[field] for field in diff} if row else None,
                "after": diff,
            })
        return row["id"] if row else key

    def named(table, codes, name, **values):
        row = _unique(snapshot[table], lambda r: r["code"].upper() in codes, f"{table}: {codes}")
        if not row:
            # Do not silently duplicate a differently coded product of prior setup.
            if any(r["name"].casefold() == name.casefold() for r in snapshot[table]):
                raise ValueError(f"{table}: {name} has an unexpected code")
            values = {"code": codes[0], "name": name, **values}
        return change(table, row, values, f"{table}:{codes[0]}")

    rinse = named(CATEGORIES, ("RINSE", "RINSE_WF"), "Rinse Wash & Fold",
                  sort_order=0, active=1, picker_group="Rinse", picker_logo_url=None)
    hang = named(CATEGORIES, ("RINSE_HD", "RINSE_HANG_DRY"), "Rinse Hang Dry",
                 sort_order=1, active=1, picker_group="Rinse", picker_logo_url=None)
    washpro = named(CATEGORIES, ("WASHPRO",), "Washpro",
                    sort_order=2, active=1, picker_group="Washpro", picker_logo_url=None)
    wash = named(ROLES, ("OPERATOR", "WASH_DRY"), "Operator", active=1, picker_label="Wash-Dry")
    fold = named(ROLES, ("FOLDER", "FOLD"), "Folder", active=1, picker_label="Fold")
    hang_role = named(ROLES, ("HANG_DRY",), "Hang Dry", active=1, picker_label="Hang Dry")
    targets = [(rinse, wash), (rinse, fold), (hang, hang_role), (washpro, wash), (washpro, fold)]
    for row in snapshot[CATEGORIES]:
        if row["id"] not in (rinse, hang, washpro):
            change(CATEGORIES, row, {"active": 0}, row["code"])
    for row in snapshot[ASSIGNMENTS]:
        pair = (row["category_id"], row["role_id"])
        if row["category_id"] in (rinse, hang, washpro) and pair not in targets:
            change(ASSIGNMENTS, row, {"active": 0}, f"{pair}")
    for (cid, rid), order in zip(targets, (0, 1, 0, 0, 1)):
        row = _unique(snapshot[ASSIGNMENTS], lambda r: (r["category_id"], r["role_id"]) == (cid, rid), (cid, rid))
        change(ASSIGNMENTS, row, {"category_id": cid, "role_id": rid, "active": 1, "sort_order": order}, f"{cid}/{rid}")

    customer_ids = []
    for order, (codes, name) in enumerate((
        (("YWCA",), "YWCA"), (("DHS",), "DHS"), (("DROPOFFPD", "DROPOFF_PD"), "DropOff/PD"),
    )):
        # Customer display names are part of the approved hierarchy; preserve any stored logo.
        cid = named(CUSTOMERS, codes, name, active=1, display_order=order)
        if isinstance(cid, int):
            row = next(r for r in snapshot[CUSTOMERS] if r["id"] == cid)
            change(CUSTOMERS, row, {"name": name}, row["code"])
        customer_ids.append(cid)
    customer_targets = [(cid, rid, washpro) for cid in customer_ids for rid in (wash, fold)]
    visible_scopes = {(rid, cid) for cid, rid in targets}
    visible_scopes.update({(wash, None), (fold, None), (hang_role, None)})
    for row in snapshot[LINKS]:
        pair = (row["customer_id"], row["role_id"], row["category_id"])
        if pair not in customer_targets and (row["role_id"], row["category_id"]) in visible_scopes:
            change(LINKS, row, {"active": 0}, str(pair))
    for pair in customer_targets:
        cid, rid, category = pair
        row = _unique(snapshot[LINKS], lambda r: (r["customer_id"], r["role_id"], r["category_id"]) == pair, pair)
        change(LINKS, row, {"customer_id": cid, "role_id": rid, "category_id": category, "active": 1}, str(pair))
    return plan


def read_snapshot(cursor, *, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    cursor.execute("SELECT id, slug FROM organizations WHERE id=%s" + suffix, (ORG,))
    if (cursor.fetchone() or {}).get("slug") != "washpro":
        raise ValueError("Expected Washpro organization 1")
    snapshot = {}
    for table, names in FIELDS.items():
        if not table_exists(cursor, table):
            if lock:
                raise ValueError(f"{table} is missing; install the attendance schema before apply")
            snapshot[table] = []
            continue
        columns = []
        for name in names.split(", "):
            if name in OPTIONAL_COLUMNS.get(table, ()) and not table_has_column(cursor, table, name):
                if lock:
                    raise ValueError(f"{table}.{name} is missing; install the attendance schema before apply")
                columns.append(f"NULL AS {name}")
            else:
                columns.append(name)
        cursor.execute(
            f"SELECT id, {', '.join(columns)} FROM {table} WHERE organization_id=%s ORDER BY id" + suffix,
            (ORG,),
        )
        snapshot[table] = cursor.fetchall()
    return snapshot


def apply_plan(cursor, plan):
    ids = {}
    created = []
    for op in plan:
        table, rid = op["table"], op["id"]
        keys = list(op["after"])
        values = [ids.get(value, value) for value in op["after"].values()]
        if rid is None:
            cols = ", ".join(["organization_id", *keys])
            placeholders = ", ".join(["%s"] * (len(keys) + 1))
            cursor.execute(f"INSERT INTO {table} ({cols}) VALUES ({placeholders})", (ORG, *values))
            ids[op["key"]] = cursor.lastrowid
            created.append({"table": table, "key": op["key"], "id": cursor.lastrowid})
        else:
            assignments = ", ".join(f"{key}=%s" for key in keys)
            cursor.execute(f"UPDATE {table} SET {assignments} WHERE organization_id=%s AND id=%s", (*values, ORG, rid))
    return created


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", metavar="REVIEWED_SHA256")
    args = parser.parse_args()
    conn = get_db()
    try:
        cursor = conn.cursor(dictionary=True)
        if args.apply:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor.execute("START TRANSACTION " + ("READ WRITE" if args.apply else "READ ONLY"))
        cursor.execute(
            "SELECT svalue FROM system_settings WHERE organization_id=%s AND skey=%s"
            + (" FOR UPDATE" if args.apply else ""), (ORG, SETTING_KEY),
        )
        setting = cursor.fetchone()
        enabled = _truthy(setting["svalue"] if setting else None)
        snapshot = read_snapshot(cursor, lock=bool(args.apply))
        plan = build_plan(snapshot)
        counts = {
            table: {
                "before": len(rows),
                "after": len(rows) + sum(op["id"] is None for op in plan if op["table"] == table),
            }
            for table, rows in snapshot.items()
        }
        result = {
            "organization_id": ORG, "tracking_enabled": enabled,
            "counts": counts, "before": snapshot, "changes": plan,
        }
        digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        print(json.dumps({**result, "sha256": digest}, indent=2), flush=True)
        if args.apply:
            if enabled:
                raise ValueError("Washpro Role Selection must already be off; this tool does not modify the setting")
            if digest != args.apply:
                raise ValueError("The reviewed state has changed. Generate and review a new preview.")
            created = apply_plan(cursor, plan)
            if build_plan(read_snapshot(cursor)):
                raise ValueError("Configuration did not settle to the reviewed target")
            conn.commit()
            print(json.dumps({"created": created}, indent=2))
    finally:
        conn.rollback()
        conn.close()


if __name__ == "__main__":
    main()
