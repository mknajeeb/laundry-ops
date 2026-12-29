"""Review unmatched Rinse scan names and confirm mappings to users.id.

Scan names are not assumed to belong to the tenant workforce. A mapping is
written only after a manager confirms it. Names are never matched automatically.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from backend.business_time import business_today
from backend.rinse_folding_user_productivity import (
    delete_user_map,
    get_user_map,
    list_user_maps,
    upsert_user_map,
)
from backend.supervisor_portal.employee_identity import load_identity_maps, user_id_for_rinse_name
from backend.ta_helpers import table_exists

CLASSIFICATIONS = frozenset(
    {
        "unresolved",
        "employee_candidate",
        "external_rinse",
        "test_account",
        "other_non_employee",
    }
)
NON_EMPLOYEE = frozenset({"external_rinse", "test_account", "other_non_employee"})


def _reviews_ready(cursor) -> bool:
    return table_exists(cursor, "rinse_identity_reviews")


def _tenant_user(cursor, organization_id: int, user_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT u.id, u.organization_id, u.username, u.display_name,
               TRIM(CONCAT(COALESCE(pp.first_name, ''), ' ', COALESCE(pp.last_name, ''))) AS payroll_name
        FROM users u
        LEFT JOIN payroll_profiles pp ON pp.user_id = u.id
        WHERE u.id=%s AND u.organization_id=%s
        LIMIT 1
        """,
        (int(user_id), int(organization_id)),
    )
    row = cursor.fetchone()
    return dict(row) if isinstance(row, dict) else None


def list_reviews(cursor, organization_id: int) -> dict[str, dict[str, Any]]:
    if not _reviews_ready(cursor):
        return {}
    cursor.execute(
        """
        SELECT rinse_user_name, classification, notes, reviewed_by, reviewed_at
        FROM rinse_identity_reviews
        WHERE organization_id=%s
        """,
        (int(organization_id),),
    )
    out = {}
    for row in cursor.fetchall() or []:
        name = str(row.get("rinse_user_name") or "").strip()
        if name:
            out[name.casefold()] = dict(row)
    return out


def unmatched_identities(cursor, organization_id: int, *, days: int = 14) -> list[dict[str, Any]]:
    maps = load_identity_maps(cursor, organization_id)
    reviews = list_reviews(cursor, organization_id)
    end = business_today() + timedelta(days=1)
    start = end - timedelta(days=max(1, int(days)))
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return []
    # The organization+time index keeps this review off a full tenant scan.
    cursor.execute(
        """
        SELECT user_name AS rinse_user_name,
               DATE(scanned_at_parsed) AS scan_day,
               COUNT(*) AS scan_count,
               MIN(scanned_at_parsed) AS first_seen,
               MAX(scanned_at_parsed) AS last_seen
        FROM rinse_bag_scan_events FORCE INDEX (idx_rbse_org_scanned_at)
        WHERE organization_id=%s
          AND scanned_at_parsed >= %s
          AND scanned_at_parsed < %s
          AND user_name IS NOT NULL
          AND user_name <> ''
        GROUP BY user_name, DATE(scanned_at_parsed)
        """,
        (int(organization_id), f"{start.isoformat()} 00:00:00", f"{end.isoformat()} 00:00:00"),
    )
    grouped: dict[str, dict[str, Any]] = {}
    for row in cursor.fetchall() or []:
        name = str(row.get("rinse_user_name") or "").strip()
        if not name or user_id_for_rinse_name(maps, name) is not None:
            continue
        current = grouped.get(name)
        if current is None:
            grouped[name] = {
                "rinse_user_name": name,
                "scan_count": int(row.get("scan_count") or 0),
                "scan_days": 1,
                "first_seen": row.get("first_seen"),
                "last_seen": row.get("last_seen"),
            }
            continue
        current["scan_count"] += int(row.get("scan_count") or 0)
        current["scan_days"] += 1
        if row.get("first_seen") and (current["first_seen"] is None or row["first_seen"] < current["first_seen"]):
            current["first_seen"] = row["first_seen"]
        if row.get("last_seen") and (current["last_seen"] is None or row["last_seen"] > current["last_seen"]):
            current["last_seen"] = row["last_seen"]
    rows = []
    for name, current in grouped.items():
        review = reviews.get(name.casefold()) or {}
        rows.append(
            {
                **current,
                "classification": review.get("classification") or "unresolved",
                "notes": review.get("notes"),
                "reviewed_by": review.get("reviewed_by"),
                "reviewed_at": review.get("reviewed_at"),
                "mapped_user_id": None,
            }
        )
    rows.sort(key=lambda item: (-int(item["scan_count"]), item["rinse_user_name"]))
    return rows


def review_identity(
    cursor,
    organization_id: int,
    *,
    rinse_user_name: str,
    classification: str,
    notes: str | None,
    reviewed_by: int | None,
) -> dict[str, Any]:
    if not _reviews_ready(cursor):
        raise ValueError("Identity review table is not installed")
    name = str(rinse_user_name or "").strip()
    kind = str(classification or "").strip().lower()
    if not name:
        raise ValueError("rinse_user_name required")
    if kind not in CLASSIFICATIONS:
        raise ValueError("Unknown classification")
    cursor.execute(
        """
        INSERT INTO rinse_identity_reviews (
          organization_id, rinse_user_name, classification, notes, reviewed_by, reviewed_at
        ) VALUES (%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)
        ON DUPLICATE KEY UPDATE
          classification=VALUES(classification),
          notes=VALUES(notes),
          reviewed_by=VALUES(reviewed_by),
          reviewed_at=CURRENT_TIMESTAMP
        """,
        (int(organization_id), name, kind, (notes or "").strip() or None, reviewed_by),
    )
    return {
        "rinse_user_name": name,
        "classification": kind,
        "notes": (notes or "").strip() or None,
    }


def confirm_mapping(
    cursor,
    organization_id: int,
    *,
    rinse_user_name: str,
    user_id: int,
    notes: str | None = None,
    replace: bool = False,
    reviewed_by: int | None = None,
) -> dict[str, Any]:
    name = str(rinse_user_name or "").strip()
    if not name:
        raise ValueError("rinse_user_name required")
    user = _tenant_user(cursor, organization_id, int(user_id))
    if not user:
        raise ValueError("Employee is not in this organization")
    reviews = list_reviews(cursor, organization_id)
    current_review = reviews.get(name.casefold()) or {}
    if str(current_review.get("classification") or "") in NON_EMPLOYEE:
        raise ValueError("This Rinse name is classified as a non-employee identity")
    existing = get_user_map(cursor, organization_id, name)
    if existing and int(existing.get("user_id") or 0) != int(user_id) and not replace:
        raise ValueError("This Rinse name is already mapped to another employee")
    maps = load_identity_maps(cursor, organization_id)
    current = user_id_for_rinse_name(maps, name)
    if current is not None and int(current) != int(user_id) and not replace:
        raise ValueError("This Rinse name is already mapped to another employee")
    row = upsert_user_map(
        cursor,
        organization_id,
        rinse_user_name=name,
        user_id=int(user_id),
        active=True,
        notes=notes,
    )
    if _reviews_ready(cursor):
        review_identity(
            cursor,
            organization_id,
            rinse_user_name=name,
            classification="employee_candidate",
            notes=notes,
            reviewed_by=reviewed_by,
        )
    return row


def mapping_audit(cursor, organization_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
    if not table_exists(cursor, "audit_log"):
        return []
    cursor.execute(
        """
        SELECT id, actor_user_id, entity_id, action, old_value, new_value, remarks, created_at
        FROM audit_log
        WHERE organization_id=%s
          AND entity_type IN ('rinse_folding_user_map', 'rinse_identity_review')
        ORDER BY id DESC
        LIMIT %s
        """,
        (int(organization_id), int(limit)),
    )
    return [dict(row) for row in (cursor.fetchall() or [])]


def mapping_workspace(cursor, organization_id: int, *, days: int = 14) -> dict[str, Any]:
    return {
        "canonical_key": "organization_id + users.id",
        "mapping_table": "rinse_folding_user_map",
        "mappings": list_user_maps(cursor, organization_id),
        "unmatched": unmatched_identities(cursor, organization_id, days=days),
        "classifications": sorted(CLASSIFICATIONS),
        "audit": mapping_audit(cursor, organization_id),
        "review_table_ready": _reviews_ready(cursor),
    }


def remove_mapping(cursor, organization_id: int, map_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT id, rinse_user_name, user_id
        FROM rinse_folding_user_map
        WHERE organization_id=%s AND id=%s
        LIMIT 1
        """,
        (int(organization_id), int(map_id)),
    )
    row = cursor.fetchone()
    if not row:
        return None
    delete_user_map(cursor, organization_id, int(map_id))
    return dict(row)
