"""Organization-owned attendance customers.

Customers, logos, and which operational roles offer them are stored per
organization. The shared attendance screen reads those rows. It does not
contain company names. Tables come from
backend/sql/attendance_role_customers_v1.sql. Clock-in, the selection tree,
and a settings save do not create them. A missing table returns no customers
on the clock path and refuses a save until the migration is applied.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from backend.ta_helpers import table_exists, table_has_column

CUSTOMERS = "attendance_role_customers"
LINKS = "attendance_role_customer_roles"
CHOICES = "shift_role_customer_choices"

_CODE = re.compile(r"[^a-z0-9_]+")


def _code(name: str, explicit: str | None = None) -> str:
    raw = (explicit or name or "").strip().lower().replace("-", "_").replace(" ", "_")
    cleaned = _CODE.sub("", raw).strip("_")[:40]
    return cleaned or "customer"


def customer_tables_ready(cursor) -> bool:
    return (
        table_exists(cursor, CUSTOMERS)
        and table_exists(cursor, LINKS)
        and table_exists(cursor, CHOICES)
        and table_has_column(cursor, LINKS, "category_id")
    )


def require_customer_tables(cursor) -> None:
    if customer_tables_ready(cursor):
        return
    raise ValueError(
        "Attendance customer tables are not installed. "
        "Apply backend/sql/attendance_role_customers_v1.sql."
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
            row["category_ids"] = []
            row["role_links"] = []
        return rows
    ids = [int(row["id"]) for row in rows]
    placeholders = ", ".join(["%s"] * len(ids))
    category_sql = ", category_id" if table_has_column(cursor, LINKS, "category_id") else ""
    cursor.execute(
        f"""
        SELECT customer_id, role_id{category_sql}
        FROM {LINKS}
        WHERE organization_id=%s AND customer_id IN ({placeholders}) AND active=1
        ORDER BY display_order, id
        """,
        (int(organization_id), *ids),
    )
    by_customer: dict[int, list[int]] = {}
    categories: dict[int, list[int]] = {}
    links: dict[int, list[dict]] = {}
    for link in cursor.fetchall() or []:
        if not isinstance(link, dict):
            continue
        customer_key = int(link["customer_id"])
        role_id = int(link["role_id"])
        if role_id not in by_customer.setdefault(customer_key, []):
            by_customer[customer_key].append(role_id)
        category_id = link.get("category_id")
        pair = {"role_id": role_id, "category_id": category_id}
        if pair not in links.setdefault(customer_key, []):
            links[customer_key].append(pair)
        if category_id not in (None, ""):
            category_key = int(category_id)
            if category_key not in categories.setdefault(customer_key, []):
                categories[customer_key].append(category_key)
    for row in rows:
        row["role_ids"] = by_customer.get(int(row["id"]), [])
        row["category_ids"] = categories.get(int(row["id"]), [])
        row["role_links"] = links.get(int(row["id"]), [])
        row["active"] = bool(row.get("active"))
    return rows


def save_customer(cursor, organization_id: int, payload: Mapping[str, Any], customer_id: int | None = None) -> dict[str, Any]:
    require_customer_tables(cursor)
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
    if "role_links" in payload:
        pairs = _validate_role_links(cursor, oid, payload["role_links"])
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
    if "role_links" in payload:
        _save_role_links(cursor, oid, saved_id, pairs)
    elif isinstance(role_ids, Sequence) and not isinstance(role_ids, (str, bytes)):
        _replace_role_links(cursor, oid, saved_id, role_ids, payload.get("category_ids"))
    found = next((row for row in list_customers(cursor, oid, include_inactive=True) if int(row["id"]) == saved_id), None)
    if not found:
        raise ValueError("Customer was not saved.")
    return found


def _validate_role_links(cursor, oid: int, raw_links) -> list[tuple[int, int | None]]:
    if not isinstance(raw_links, list):
        raise ValueError("Customer role links must be a list.")
    pairs = []
    for link in raw_links:
        try:
            role_id = int(link["role_id"])
            category_id = int(link["category_id"]) if link.get("category_id") is not None else None
        except (TypeError, ValueError, KeyError) as exc:
            raise ValueError("Invalid customer role link.") from exc
        cursor.execute("SELECT id FROM ta_task_roles WHERE organization_id=%s AND id=%s", (oid, role_id))
        if not cursor.fetchone():
            raise ValueError("Customer role is not in this organization.")
        if category_id is not None:
            cursor.execute(
                "SELECT id FROM ta_task_categories WHERE organization_id=%s AND id=%s", (oid, category_id),
            )
            if not cursor.fetchone():
                raise ValueError("Customer work type is not in this organization.")
        if (role_id, category_id) not in pairs:
            pairs.append((role_id, category_id))
    return pairs


def _save_role_links(cursor, oid: int, customer_id: int, pairs) -> None:
    cursor.execute(
        f"SELECT id, role_id, category_id, active FROM {LINKS} WHERE organization_id=%s AND customer_id=%s ORDER BY id",
        (oid, customer_id),
    )
    remaining = list(pairs)
    for row in cursor.fetchall():
        pair = (row["role_id"], row["category_id"])
        active = pair in remaining
        if active:
            remaining.remove(pair)
        if bool(row["active"]) != active:
            cursor.execute(
                f"UPDATE {LINKS} SET active=%s WHERE organization_id=%s AND id=%s",
                (int(active), oid, row["id"]),
            )
    for role_id, category_id in remaining:
        cursor.execute(
            f"INSERT INTO {LINKS} (organization_id, customer_id, role_id, category_id) VALUES (%s,%s,%s,%s)",
            (oid, customer_id, role_id, category_id),
        )


def _id_list(values: Sequence[Any] | None) -> list[int]:
    cleaned: list[int] = []
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        return cleaned
    for item in values:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in cleaned:
            cleaned.append(value)
    return cleaned


def _replace_role_links(
    cursor,
    organization_id: int,
    customer_id: int,
    role_ids: Sequence[Any],
    category_ids: Sequence[Any] | None = None,
) -> None:
    cleaned = _id_list(role_ids)
    categories = _id_list(category_ids)
    targets: list[int | None] = categories or [None]
    has_category = table_has_column(cursor, LINKS, "category_id")
    cursor.execute(
        f"DELETE FROM {LINKS} WHERE organization_id=%s AND customer_id=%s",
        (int(organization_id), int(customer_id)),
    )
    order = 0
    for role_id in cleaned:
        for category_id in targets:
            if has_category:
                cursor.execute(
                    f"""
                    INSERT INTO {LINKS}
                      (organization_id, customer_id, role_id, category_id, active, display_order)
                    VALUES (%s,%s,%s,%s,1,%s)
                    """,
                    (int(organization_id), int(customer_id), role_id, category_id, order),
                )
            else:
                cursor.execute(
                    f"""
                    INSERT INTO {LINKS} (organization_id, customer_id, role_id, active, display_order)
                    VALUES (%s,%s,%s,1,%s)
                    """,
                    (int(organization_id), int(customer_id), role_id, order),
                )
            order += 1


def customers_by_role(cursor, organization_id: int) -> dict[int, list[dict[str, Any]]]:
    """Read-only. Missing tables return an empty map and do not create anything."""
    if not table_exists(cursor, CUSTOMERS) or not table_exists(cursor, LINKS):
        return {}
    category_sql = ", l.category_id" if table_has_column(cursor, LINKS, "category_id") else ", NULL AS category_id"
    cursor.execute(
        f"""
        SELECT c.id, c.name, c.code, c.logo_url, c.display_order, l.role_id{category_sql}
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
            "category_id": row.get("category_id"),
        })
    return grouped


def attach_customers_to_tree(cursor, organization_id: int, tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped = customers_by_role(cursor, organization_id)
    if not grouped:
        return tree
    # Selection trees are process-cached. Customer links are live configuration:
    # do not leave a removed customer behind on the next request.
    tree = [
        {**category, "roles": [dict(role) for role in category.get("roles") or []]}
        for category in tree
    ]
    for category in tree:
        try:
            category_id = int(category.get("id"))
        except (TypeError, ValueError):
            category_id = None
        for role in category.get("roles") or []:
            role_id = role.get("role_id") or role.get("id")
            try:
                key = int(role_id)
            except (TypeError, ValueError):
                continue
            seen: set[int] = set()
            customers = []
            for customer in grouped.get(key, []):
                limited = customer.get("category_id")
                if limited not in (None, "") and category_id is not None and int(limited) != category_id:
                    continue
                customer_id = int(customer["id"])
                if customer_id in seen:
                    continue
                seen.add(customer_id)
                customers.append({
                    "id": customer_id,
                    "name": customer.get("name"),
                    "code": customer.get("code"),
                    "logo_url": customer.get("logo_url"),
                })
            role["customers"] = customers
    return tree


def read_segment_customer(cursor, organization_id: int, segment_id: int | None) -> dict:
    """Return the persisted choice (including inactive customers) for this tenant's segment."""
    if not segment_id or not table_exists(cursor, CHOICES) or not table_exists(cursor, CUSTOMERS):
        return {}
    cursor.execute(
        f"""
        SELECT choice.customer_id, customer.name AS customer_name
        FROM {CHOICES} choice
        LEFT JOIN {CUSTOMERS} customer
          ON customer.id=choice.customer_id AND customer.organization_id=choice.organization_id
        WHERE choice.organization_id=%s AND choice.segment_id=%s
        ORDER BY choice.id DESC
        LIMIT 1
        """,
        (int(organization_id), int(segment_id)),
    )
    row = cursor.fetchone()
    return row if isinstance(row, dict) and row.get("customer_id") is not None else {}


def segment_customer(conn, organization_id: int, segment_id: int | None) -> dict:
    if not segment_id:
        return {}
    cursor = conn.cursor(dictionary=True)
    try:
        return read_segment_customer(cursor, organization_id, segment_id)
    finally:
        cursor.close()


def role_customer_is_available(
    cursor,
    organization_id: int,
    customer_id: int,
    role_id: int,
    category_id: int | None = None,
) -> bool:
    if not all(table_exists(cursor, table) for table in (CHOICES, LINKS, CUSTOMERS)):
        return False
    params: list[Any] = [int(organization_id), int(customer_id), int(role_id or 0)]
    category_sql = ""
    if category_id and table_has_column(cursor, LINKS, "category_id"):
        category_sql = " AND (link.category_id IS NULL OR link.category_id=%s)"
        params.append(int(category_id))
    cursor.execute(
        f"""
        SELECT link.id FROM {LINKS} link
        JOIN {CUSTOMERS} customer
          ON customer.id=link.customer_id AND customer.organization_id=link.organization_id
        WHERE link.organization_id=%s AND link.customer_id=%s AND link.role_id=%s
          AND link.active=1 AND customer.active=1
        {category_sql}
        LIMIT 1
        """,
        tuple(params),
    )
    return bool(cursor.fetchone())


def record_customer_choice(
    cursor,
    organization_id: int,
    segment_id: int | None,
    customer_id: int | None,
    role_id: int | None,
    category_id: int | None = None,
) -> None:
    """Store the chosen customer beside the segment. Never changes payroll or the segment row."""
    if not segment_id or not customer_id:
        return
    if not role_customer_is_available(cursor, organization_id, customer_id, role_id, category_id):
        return
    insert_customer_choice(cursor, organization_id, segment_id, customer_id)


def insert_customer_choice(cursor, organization_id: int, segment_id: int, customer_id: int) -> None:
    """Persist a choice validated by the caller in the same transaction."""
    cursor.execute(
        f"""
        INSERT INTO {CHOICES} (organization_id, segment_id, customer_id)
        VALUES (%s,%s,%s)
        """,
        (int(organization_id), int(segment_id), int(customer_id)),
    )
