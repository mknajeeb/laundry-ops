"""Unified investigation read model over existing issue stores.

One company incident stays one record. The reporter is not treated as the
responsible employee. Unconfirmed attribution stays quality-neutral.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from backend.issues_register import load_issue_register
from backend.supervisor_portal.quality import week_start
from backend.supervisor_portal.store import list_incidents
from backend.ta_helpers import json_safe, table_exists


def _name_map(cursor, organization_id: int, user_ids: list[int]) -> dict[int, str]:
    ids = sorted({int(uid) for uid in user_ids if uid is not None})
    if not ids:
        return {}
    placeholders = ",".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        SELECT u.id,
               TRIM(CONCAT(COALESCE(pp.first_name, ''), ' ', COALESCE(pp.last_name, ''))) AS payroll_name,
               u.display_name, u.username
        FROM users u
        LEFT JOIN payroll_profiles pp ON pp.user_id = u.id
        WHERE u.organization_id=%s AND u.id IN ({placeholders})
        """,
        (int(organization_id), *ids),
    )
    out = {}
    for row in cursor.fetchall() or []:
        label = str(row.get("payroll_name") or row.get("display_name") or row.get("username") or "").strip()
        out[int(row["id"])] = label or f"Employee {row['id']}"
    return out


def _register_rows(cursor, organization_id: int, start: date, end: date) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    page = 1
    while page <= 20:
        payload = load_issue_register(
            cursor,
            organization_id,
            date_from=start,
            date_to=end,
            page=page,
            page_size=100,
        )
        chunk = list(payload.get("rows") or [])
        rows.extend(chunk)
        if not chunk or len(rows) >= int(payload.get("total") or 0):
            break
        page += 1
    return rows


def _issue_actors(cursor, organization_id: int, issue_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not issue_ids or not table_exists(cursor, "mgmt_issues"):
        return {}
    placeholders = ",".join(["%s"] * len(issue_ids))
    cursor.execute(
        f"""
        SELECT id, created_by_user_id, updated_by_user_id
        FROM mgmt_issues
        WHERE organization_id=%s AND id IN ({placeholders})
        """,
        (int(organization_id), *issue_ids),
    )
    return {int(row["id"]): dict(row) for row in (cursor.fetchall() or [])}


def _found_actors(cursor, organization_id: int, item_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not item_ids or not table_exists(cursor, "found_items"):
        return {}
    placeholders = ",".join(["%s"] * len(item_ids))
    cursor.execute(
        f"""
        SELECT id, reported_by_user_id, status_changed_by_user_id
        FROM found_items
        WHERE organization_id=%s AND id IN ({placeholders})
        """,
        (int(organization_id), *item_ids),
    )
    return {int(row["id"]): dict(row) for row in (cursor.fetchall() or [])}


def _issue_attributions(cursor, organization_id: int, issue_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not issue_ids or not table_exists(cursor, "mgmt_issue_attributions"):
        return {}
    placeholders = ",".join(["%s"] * len(issue_ids))
    cursor.execute(
        f"""
        SELECT issue_id, employee_user_id, employee_name_snapshot, role_key, is_confirmed, is_not_applicable
        FROM mgmt_issue_attributions
        WHERE organization_id=%s AND issue_id IN ({placeholders})
        """,
        (int(organization_id), *issue_ids),
    )
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in cursor.fetchall() or []:
        grouped.setdefault(int(row["issue_id"]), []).append(dict(row))
    return grouped


def _corrective_training(cursor, organization_id: int, user_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    ids = sorted({int(uid) for uid in user_ids if uid is not None})
    if not ids or not table_exists(cursor, "supervisor_training_assignments"):
        return {}
    placeholders = ",".join(["%s"] * len(ids))
    cursor.execute(
        f"""
        SELECT id, trainee_user_id, reason, status, assigned_on, due_on
        FROM supervisor_training_assignments
        WHERE organization_id=%s AND trainee_user_id IN ({placeholders})
        ORDER BY id DESC
        """,
        (int(organization_id), *ids),
    )
    grouped: dict[int, list[dict[str, Any]]] = {}
    for row in cursor.fetchall() or []:
        grouped.setdefault(int(row["trainee_user_id"]), []).append(dict(row))
    return grouped


def investigation_dashboard(cursor, organization_id: int, selected: date) -> dict[str, Any]:
    start = selected - timedelta(days=13)
    register_rows = _register_rows(cursor, organization_id, start, selected)
    rinse_ids = [int(row["source_id"]) for row in register_rows if row.get("source") == "rinse"]
    found_ids = [int(row["source_id"]) for row in register_rows if row.get("source") == "employee"]
    attributions = _issue_attributions(cursor, organization_id, rinse_ids)
    issue_actors = _issue_actors(cursor, organization_id, rinse_ids)
    found_actors = _found_actors(cursor, organization_id, found_ids)
    incidents = []
    monday = week_start(start)
    while monday <= selected:
        incidents.extend(list_incidents(cursor, organization_id, monday))
        monday += timedelta(days=7)

    user_ids: list[int] = []
    rows = []
    for row in register_rows:
        source = row.get("source")
        source_id = int(row["source_id"])
        reporter_id = None
        investigator_id = None
        confirmed = []
        unconfirmed = []
        external = False
        if source == "employee":
            actors = found_actors.get(source_id) or {}
            reporter_id = actors.get("reported_by_user_id")
            investigator_id = actors.get("status_changed_by_user_id")
        else:
            actors = issue_actors.get(source_id) or {}
            reporter_id = actors.get("created_by_user_id")
            investigator_id = actors.get("updated_by_user_id")
            for attr in attributions.get(source_id) or []:
                person = {
                    "user_id": attr.get("employee_user_id"),
                    "employee_name": attr.get("employee_name_snapshot"),
                    "role_key": attr.get("role_key"),
                }
                if attr.get("is_not_applicable"):
                    external = True
                elif attr.get("is_confirmed") and attr.get("employee_user_id") is not None:
                    confirmed.append(person)
                else:
                    unconfirmed.append(person)
        if reporter_id is not None:
            user_ids.append(int(reporter_id))
        if investigator_id is not None:
            user_ids.append(int(investigator_id))
        for person in confirmed + unconfirmed:
            if person.get("user_id") is not None:
                user_ids.append(int(person["user_id"]))
        if confirmed:
            status = "confirmed"
        elif external and not unconfirmed:
            status = "external"
        else:
            status = "unconfirmed"
        rows.append(
            {
                "incident_key": row.get("key"),
                "source": source,
                "source_id": source_id,
                "category": row.get("category_label") or row.get("category"),
                "status": row.get("status"),
                "business_date": row.get("business_date"),
                "reference": row.get("order_reference"),
                "summary": row.get("summary"),
                "reporter_user_id": reporter_id,
                "investigator_user_id": investigator_id,
                "confirmed_employees": confirmed,
                "unconfirmed_employees": unconfirmed,
                "external_responsibility": external,
                "attribution_status": status,
                "quality_effect": "confirmed" if status == "confirmed" else "neutral",
                "training": None,
            }
        )

    for incident in incidents:
        employees = incident.get("employees") or []
        confirmed = [
            {"user_id": emp.get("user_id"), "employee_name": emp.get("employee_name"), "role_key": emp.get("role_key")}
            for emp in employees
            if emp.get("user_id") is not None
        ]
        for emp in confirmed:
            user_ids.append(int(emp["user_id"]))
        if incident.get("created_by") is not None:
            user_ids.append(int(incident["created_by"]))
        rows.append(
            {
                "incident_key": f"quality:{incident.get('id')}",
                "source": "supervisor_quality",
                "source_id": incident.get("id"),
                "category": incident.get("issue_type"),
                "status": "voided" if incident.get("voided_at") else "confirmed",
                "business_date": str(incident.get("week_start") or ""),
                "reference": incident.get("reference") or incident.get("incident_key"),
                "summary": incident.get("notes"),
                "reporter_user_id": incident.get("created_by"),
                "investigator_user_id": incident.get("created_by"),
                "confirmed_employees": [] if incident.get("voided_at") else confirmed,
                "unconfirmed_employees": [],
                "external_responsibility": False,
                "attribution_status": "voided" if incident.get("voided_at") else "confirmed",
                "quality_effect": "neutral" if incident.get("voided_at") else "confirmed",
                "training": None,
            }
        )

    names = _name_map(cursor, organization_id, user_ids)
    training = _corrective_training(
        cursor,
        organization_id,
        [int(person["user_id"]) for row in rows for person in (row.get("confirmed_employees") or []) if person.get("user_id") is not None],
    )
    for row in rows:
        if row.get("reporter_user_id") is not None:
            row["reporter_name"] = names.get(int(row["reporter_user_id"]))
        if row.get("investigator_user_id") is not None:
            row["investigator_name"] = names.get(int(row["investigator_user_id"]))
        for person in (row.get("confirmed_employees") or []) + (row.get("unconfirmed_employees") or []):
            if person.get("user_id") is not None and not person.get("employee_name"):
                person["employee_name"] = names.get(int(person["user_id"]))
        confirmed_ids = [int(person["user_id"]) for person in (row.get("confirmed_employees") or []) if person.get("user_id") is not None]
        row["training"] = [
            item
            for uid in confirmed_ids
            for item in training.get(uid, [])
            if str(item.get("reason") or "") == "corrective"
        ] or None

    employee_history: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row.get("quality_effect") != "confirmed":
            continue
        for person in row.get("confirmed_employees") or []:
            if person.get("user_id") is None:
                continue
            employee_history.setdefault(str(int(person["user_id"])), []).append(
                {
                    "incident_key": row["incident_key"],
                    "category": row.get("category"),
                    "reference": row.get("reference"),
                    "business_date": row.get("business_date"),
                    "source": row.get("source"),
                }
            )

    return json_safe(
        {
            "date_from": start.isoformat(),
            "date_to": selected.isoformat(),
            "incidents": rows,
            "employee_history": employee_history,
            "counts": {
                "incidents": len(rows),
                "confirmed": sum(1 for row in rows if row.get("attribution_status") == "confirmed"),
                "unconfirmed": sum(1 for row in rows if row.get("attribution_status") == "unconfirmed"),
                "external": sum(1 for row in rows if row.get("attribution_status") == "external"),
                "quality_neutral": sum(1 for row in rows if row.get("quality_effect") == "neutral"),
            },
        }
    )


def employee_quality_history(dashboard: dict[str, Any], user_id: int | None) -> list[dict[str, Any]]:
    if user_id is None:
        return []
    return list((dashboard.get("employee_history") or {}).get(str(int(user_id))) or [])
