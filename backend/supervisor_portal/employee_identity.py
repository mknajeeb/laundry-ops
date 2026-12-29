"""Tenant-scoped employee identity for Supervisor.

The stable key is ``users.id`` inside one organization. Names are display
attributes. Scan names resolve only through ``rinse_folding_user_map``.
This module does not guess a match from a similar name.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from backend.ta_helpers import table_exists


def load_identity_maps(cursor, organization_id: int) -> dict[str, Any]:
    by_user: dict[int, list[str]] = {}
    by_rinse: dict[str, int] = {}
    ambiguous_rinse: set[str] = set()
    if not table_exists(cursor, "rinse_folding_user_map"):
        return {"by_user": by_user, "by_rinse": by_rinse, "ambiguous_rinse": []}
    from backend.ta_helpers import table_has_column

    active_clause = " AND m.active = 1" if table_has_column(cursor, "rinse_folding_user_map", "active") else ""
    cursor.execute(
        f"""
        SELECT m.rinse_user_name, m.user_id
        FROM rinse_folding_user_map m
        JOIN users u ON u.id = m.user_id AND u.organization_id = m.organization_id
        WHERE m.organization_id = %s{active_clause}
        """,
        (int(organization_id),),
    )
    for row in cursor.fetchall() or []:
        if row.get("user_id") is None:
            continue
        try:
            uid = int(row["user_id"])
        except (TypeError, ValueError):
            continue
        rinse_name = str(row.get("rinse_user_name") or "").strip()
        if not rinse_name:
            continue
        folded = rinse_name.casefold()
        existing = by_rinse.get(folded)
        if existing is not None and existing != uid:
            ambiguous_rinse.add(folded)
            continue
        by_rinse[folded] = uid
        by_user.setdefault(uid, [])
        if rinse_name not in by_user[uid]:
            by_user[uid].append(rinse_name)
    for folded in ambiguous_rinse:
        uid = by_rinse.pop(folded, None)
        if uid is not None:
            by_user[uid] = [name for name in by_user.get(uid, []) if name.casefold() != folded]
    return {"by_user": by_user, "by_rinse": by_rinse, "ambiguous_rinse": sorted(ambiguous_rinse)}


def user_id_for_rinse_name(maps: dict[str, Any], rinse_name: str | None) -> int | None:
    folded = str(rinse_name or "").strip().casefold()
    if not folded or folded in set(maps.get("ambiguous_rinse") or []):
        return None
    uid = (maps.get("by_rinse") or {}).get(folded)
    return int(uid) if uid is not None else None


def rinse_names_for_user(maps: dict[str, Any], user_id: int | None) -> list[str]:
    if user_id is None:
        return []
    return list((maps.get("by_user") or {}).get(int(user_id)) or [])


def display_names(cursor, organization_id: int, user_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not user_ids:
        return {}
    placeholders = ",".join(["%s"] * len(user_ids))
    cursor.execute(
        f"""
        SELECT u.id, u.organization_id, pp.first_name, pp.last_name
        FROM users u
        LEFT JOIN payroll_profiles pp ON pp.user_id = u.id
        WHERE u.organization_id = %s AND u.id IN ({placeholders})
        """,
        (int(organization_id), *user_ids),
    )
    out: dict[int, dict[str, Any]] = {}
    for row in cursor.fetchall() or []:
        uid = int(row["id"])
        payroll_name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
        out[uid] = {
            "user_id": uid,
            "organization_id": int(row["organization_id"]),
            "payroll_name": payroll_name or None,
        }
    return out


def identity_exceptions(cursor, organization_id: int, selected_date, maps: dict[str, Any]) -> dict[str, Any]:
    unmatched_scan_names = 0
    unmatched_scan_rows = 0
    if table_exists(cursor, "rinse_bag_scan_events"):
        cursor.execute(
            """
            SELECT TRIM(user_name) AS rinse_name, COUNT(*) AS n
            FROM rinse_bag_scan_events
            WHERE organization_id=%s
              AND scanned_at_parsed >= %s
              AND scanned_at_parsed < %s
              AND user_name IS NOT NULL
              AND TRIM(user_name) <> ''
            GROUP BY TRIM(user_name)
            """,
            (
                int(organization_id),
                f"{selected_date.isoformat()} 00:00:00",
                f"{(selected_date + timedelta(days=1)).isoformat()} 00:00:00",
            ),
        )
        for row in cursor.fetchall() or []:
            if user_id_for_rinse_name(maps, row.get("rinse_name")) is None:
                unmatched_scan_names += 1
                unmatched_scan_rows += int(row.get("n") or 0)
    return {
        "canonical_key": "organization_id + users.id",
        "mapping_table": "rinse_folding_user_map",
        "unmatched_scan_names": unmatched_scan_names,
        "unmatched_scan_rows": unmatched_scan_rows,
        "ambiguous_rinse_names": len(maps.get("ambiguous_rinse") or []),
    }
