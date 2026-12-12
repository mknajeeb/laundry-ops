"""Organization-owned attendance customers.

Customers, logos, and which operational roles offer them are stored per
organization. The shared attendance screen reads those rows. It does not
contain company names. Creating the tables happens on the settings save
path. Clock-in and the selection tree only read, and they return nothing
when the tables are absent.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from backend.ta_helpers import table_exists

CUSTOMERS = "attendance_role_customers"
LINKS = "attendance_role_customer_roles"
CHOICES = "shift_role_customer_choices"

_CODE = re.compile(r"[^a-z0-9_]+")


def _code(name: str, explicit: str | None = None) -> str:
    raw = (explicit or name or "").strip().lower().replace("-", "_").replace(" ", "_")
    cleaned = _CODE.sub("", raw).strip("_")[:40]
    return cleaned or "customer"


def ensure_customer_tables(cursor) -> None:
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CUSTOMERS} (
          id INT NOT NULL AUTO_INCREMENT,
          organization_id INT NOT NULL,
          code VARCHAR(40) NOT NULL,
          name VARCHAR(80) NOT NULL,
          logo_url VARCHAR(255) NULL,
          active TINYINT NOT NULL DEFAULT 1,
          display_order INT NOT NULL DEFAULT 0,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          PRIMARY KEY (id),
          UNIQUE KEY uq_att_customer_org_code (organization_id, code)
        )
        """
    )
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {LINKS} (
          id INT NOT NULL AUTO_INCREMENT,
          organization_id INT NOT NULL,
          customer_id INT NOT NULL,
          role_id INT NOT NULL,
          active TINYINT NOT NULL DEFAULT 1,
          display_order INT NOT NULL DEFAULT 0,
          PRIMARY KEY (id),
          UNIQUE KEY uq_att_customer_role (organization_id, customer_id, role_id)
        )
        """
    )
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CHOICES} (
          id INT NOT NULL AUTO_INCREMENT,
          organization_id INT NOT NULL,
          segment_id INT NOT NULL,
          customer_id INT NOT NULL,
          created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (id),
          KEY idx_att_choice_segment (organization_id, segment_id)
        )
        """
    )


def list_customers(cursor, organization_id: int, *, include_inactive: bool = False) -> list[dict[str, Any]]:
    if not table_exists(cursor, CUSTOMERS):
        return []
    sql = f"SELECT * FROM {CUSTOMERS} WHERE organization_id=%s"
    if not include_inactive:
        sql += " AND active=1"
    sql += " ORDER BY display_order, name, id"
    cursor.execute(sql, (int(organization_id),))
    rows = [dict(row) for row in (cursor.fetchall() or []) if isinstance(row, dict)]
    if not rows or not table_exists(cursor, LINKS):
        for row in rows:
            row["role_ids"] = []
        return rows
    ids = [int(row["id"]) for row in rows]
    placeholders = ", ".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        SELECT customer_id, role_id
        FROM {LINKS}
        WHERE organization_id=%s AND customer_id IN ({placeholders}) AND active=1
        ORDER BY display_order, id
        """,
        (int(organization_id), *ids),
    )
    by_customer: dict[int, list[int]] = {}
    for link in cursor.fetchall() or []:
        if not isinstance(link, dict):
            continue
        by_customer.setdefault(int(link["customer_id"]), []).append(int(link["role_id"]))
    for row in rows:
        row["role_ids"] = by_customer.get(int(row["id"]), [])
        row["active"] = bool(row.get("active"))
    return rows


def save_customer(cursor, organization_id: int, payload: Mapping[str, Any], customer_id: int | None = None) -> dict[str, Any]:
    ensure_customer_tables(cursor)
    name = " ".join(str(payload.get("name") or "").split())[:80]
    if not name:
        raise ValueError("Customer name is required.")
    code = _code(name, str(payload.get("code") or "") or None)
    logo = str(payload.get("logo_url") or "").strip()[:255] or None
    active = 1 if payload.get("active", True) else 0
    try:
        order = int(payload.get("display_order") or 0)
    except (TypeError, ValueError):
        order = 0
    oid = int(organization_id)
    if customer_id:
        cursor.execute(
            f"""
            UPDATE {CUSTOMERS}
               SET name=%s, logo_url=%s, active=%s, display_order=%s
             WHERE organization_id=%s AND id=%s
            """,
            (name, logo, active, order, oid, int(customer_id)),
        )
        saved_id = int(customer_id)
    else:
        cursor.execute(
            f"""
            INSERT INTO {CUSTOMERS} (organization_id, code, name, logo_url, active, display_order)
            VALUES (%s,%s,%s,%s,%s,%s)
            """,
            (oid, code, name, logo, active, order),
        )
        saved_id = int(cursor.lastrowid)
    role_ids = payload.get("role_ids")
    if isinstance(role_ids, Sequence) and not isinstance(role_ids, (str, bytes)):
        _replace_role_links(cursor, oid, saved_id, role_ids)
    found = next((row for row in list_customers(cursor, oid, include_inactive=True) if int(row["id"]) == saved_id), None)
    if not found:
        raise ValueError("Customer was not saved.")
    return found


def _replace_role_links(cursor, organization_id: int, customer_id: int, role_ids: Sequence[Any]) -> None:
    cleaned: list[int] = []
    for item in role_ids:
        try:
            role_id = int(item)
        except (TypeError, ValueError):
            continue
        if role_id > 0 and role_id not in cleaned:
            cleaned.append(role_id)
    cursor.execute(
        f"DELETE FROM {LINKS} WHERE organization_id=%s AND customer_id=%s",
        (int(organization_id), int(customer_id)),
    )
    for index, role_id in enumerate(cleaned):
        cursor.execute(
            f"""
            INSERT INTO {LINKS} (organization_id, customer_id, role_id, active, display_order)
            VALUES (%s,%s,%s,1,%s)
            """,
            (int(organization_id), int(customer_id), role_id, index),
        )


def customers_by_role(cursor, organization_id: int) -> dict[int, list[dict[str, Any]]]:
    """Read-only. Missing tables return an empty map and do not create anything."""
    if not table_exists(cursor, CUSTOMERS) or not table_exists(cursor, LINKS):
        return {}
    cursor.execute(
        f"""
        SELECT c.id, c.name, c.code, c.logo_url, c.display_order, l.role_id
        FROM {CUSTOMERS} c
        JOIN {LINKS} l ON l.customer_id = c.id AND l.organization_id = c.organization_id
        WHERE c.organization_id=%s AND c.active=1 AND l.active=1
        ORDER BY c.display_order, c.name, c.id
        """,
        (int(organization_id),),
    )
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        grouped.setdefault(int(row["role_id"]), []).append({
            "id": int(row["id"]),
            "name": row.get("name"),
            "code": row.get("code"),
            "logo_url": row.get("logo_url"),
        })
    return grouped


def attach_customers_to_tree(cursor, organization_id: int, tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped = customers_by_role(cursor, organization_id)
    if not grouped:
        return tree
    for category in tree:
        for role in category.get("roles") or []:
            role_id = role.get("role_id") or role.get("id")
            try:
                key = int(role_id)
            except (TypeError, ValueError):
                continue
            role["customers"] = grouped.get(key, [])
    return tree


def record_customer_choice(cursor, organization_id: int, segment_id: int | None, customer_id: int | None, role_id: int | None) -> None:
    """Store the chosen customer beside the segment. Never changes payroll or the segment row."""
    if not segment_id or not customer_id:
        return
    if not table_exists(cursor, CHOICES) or not table_exists(cursor, LINKS):
        return
    cursor.execute(
        f"""
        SELECT id FROM {LINKS}
        WHERE organization_id=%s AND customer_id=%s AND role_id=%s AND active=1
        LIMIT 1
        """,
        (int(organization_id), int(customer_id), int(role_id or 0)),
    )
    if not cursor.fetchone():
        return
    cursor.execute(
        f"""
        INSERT INTO {CHOICES} (organization_id, segment_id, customer_id)
        VALUES (%s,%s,%s)
        """,
        (int(organization_id), int(segment_id), int(customer_id)),
    )
