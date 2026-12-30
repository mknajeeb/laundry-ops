"""Internal Rinse reporting layer.

Approved productivity, calculated productivity, internal assigned rates, and
payroll stay unchanged. A percentage adjustment changes only the Rinse
reporting rate. External Rinse access and publishing stay disabled.
"""

from __future__ import annotations

import json
from datetime import date
from math import isfinite
from typing import Any, Mapping, Sequence

from backend.rinse_partner_access import rinse_partner_performance_enabled
from backend.ta_helpers import table_exists

MIGRATION = "backend/sql/rinse_reporting_v1.sql"
PUBLISHING_DISABLED = "Rinse publishing stays disabled pending approval."
PERCENT_MIN = -100.0
PERCENT_MAX = 100.0


class ReportingMigrationRequired(RuntimeError):
    def __init__(self) -> None:
        super().__init__(f"Apply {MIGRATION} before using Rinse reporting adjustments")


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def adjusted_reporting_rate(approved_rate: Any, percent: Any) -> float | None:
    rate = _num(approved_rate)
    adjustment = _num(percent) or 0.0
    if rate is None:
        return None
    return round(rate * (1.0 + adjustment / 100.0), 4)


def validate_percent(body: Mapping[str, Any]) -> dict[str, Any]:
    percent = _num(body.get("percent"))
    reason = str(body.get("reason") or body.get("remarks") or "").strip()
    if percent is None:
        raise ValueError("A percentage adjustment is required")
    if percent < PERCENT_MIN or percent > PERCENT_MAX:
        raise ValueError("The percentage adjustment must be between -100 and 100")
    if not reason:
        raise ValueError("An adjustment rationale is required")
    employee_user_id = body.get("employee_user_id")
    if employee_user_id in ("", None):
        employee_user_id = None
    else:
        employee_user_id = int(employee_user_id)
    return {
        "percent": round(percent, 4),
        "reason": reason[:255],
        "employee_user_id": employee_user_id,
    }


def _tables_ready(cursor) -> bool:
    return (
        table_exists(cursor, "rinse_reporting_adjustments")
        and table_exists(cursor, "rinse_reporting_publications")
        and table_exists(cursor, "rinse_reporting_publication_events")
    )


def list_adjustments(cursor, organization_id: int, business_date: date) -> list[dict[str, Any]]:
    if not table_exists(cursor, "rinse_reporting_adjustments"):
        return []
    cursor.execute(
        """
        SELECT id, employee_user_id, percent, reason, actor_name, created_at
        FROM rinse_reporting_adjustments
        WHERE organization_id=%s AND business_date_et=%s AND reversed_at IS NULL
        ORDER BY id
        """,
        (int(organization_id), business_date),
    )
    return [dict(row) for row in (cursor.fetchall() or [])]


def publication_row(cursor, organization_id: int, business_date: date) -> dict[str, Any] | None:
    if not table_exists(cursor, "rinse_reporting_publications"):
        return None
    cursor.execute(
        """
        SELECT id, status, exception_count, reason, actor_name, updated_at
        FROM rinse_reporting_publications
        WHERE organization_id=%s AND business_date_et=%s
        """,
        (int(organization_id), business_date),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def _active_percent(rows: Sequence[Mapping[str, Any]], employee_user_id: Any) -> tuple[float, str | None, int | None]:
    bulk = 0.0
    bulk_reason = None
    bulk_id = None
    employee = None
    for row in rows:
        if row.get("employee_user_id") is None:
            bulk = float(row.get("percent") or 0)
            bulk_reason = row.get("reason")
            bulk_id = row.get("id")
        elif employee_user_id is not None and int(row.get("employee_user_id")) == int(employee_user_id):
            employee = row
    if employee is not None:
        return float(employee.get("percent") or 0), employee.get("reason"), employee.get("id")
    return bulk, bulk_reason, bulk_id


def outstanding_exceptions(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    exceptions = []
    pending = int(payload.get("pending_session_count") or 0)
    if pending:
        exceptions.append({"kind": "pending_sessions", "count": pending})
    categories = ((payload.get("reconciliation") or {}).get("categories") or {})
    outside = int(categories.get("outside_session") or 0)
    if outside:
        exceptions.append({"kind": "outside_session", "count": outside})
    missing = sum(1 for row in (payload.get("employees") or []) if row.get("missing_session"))
    if missing:
        exceptions.append({"kind": "missing_session", "count": missing})
    return exceptions


def attach_rinse_reporting(cursor, organization_id: int, business_date: date, payload: dict[str, Any]) -> dict[str, Any]:
    """Annotate the supervisor day. Approved and calculated rates are left unchanged."""
    rows = list_adjustments(cursor, organization_id, business_date)
    publication = publication_row(cursor, organization_id, business_date)
    status = str((publication or {}).get("status") or "draft")
    bulk_percent, bulk_reason, bulk_id = _active_percent(rows, None)
    for employee in payload.get("employees") or []:
        percent, reason, adjustment_id = _active_percent(rows, employee.get("user_id"))
        approved = employee.get("reported_rate")
        employee["rinse_adjustment_percent"] = percent
        employee["rinse_adjustment_reason"] = reason
        employee["rinse_adjustment_id"] = adjustment_id
        employee["rinse_reporting_rate"] = adjusted_reporting_rate(approved, percent)
        employee["rinse_reporting_adjusted"] = bool(percent)
        employee["rinse_publication_status"] = status
    exceptions = outstanding_exceptions(payload)
    payload["rinse_reporting"] = {
        "bulk_percent": bulk_percent,
        "bulk_reason": bulk_reason,
        "bulk_adjustment_id": bulk_id,
        "publication_status": status,
        "publishing_enabled": False,
        "partner_access_enabled": rinse_partner_performance_enabled(),
        "exceptions": exceptions,
        "exception_count": sum(int(item["count"]) for item in exceptions),
        "note": "Rinse reporting adjustments do not change approved productivity, internal rates, or payroll.",
    }
    return payload


def preview_dataset(payload: Mapping[str, Any]) -> dict[str, Any]:
    employees = []
    for employee in payload.get("employees") or []:
        if employee.get("reported_rate") is None:
            continue
        employees.append(
            {
                "user_id": employee.get("user_id"),
                "employee": employee.get("payroll_name") or employee.get("employee"),
                "approved_rate": employee.get("reported_rate"),
                "rinse_adjustment_percent": employee.get("rinse_adjustment_percent") or 0,
                "rinse_reporting_rate": employee.get("rinse_reporting_rate"),
                "adjusted": bool(employee.get("rinse_reporting_adjusted")),
                "publication_status": employee.get("rinse_publication_status") or "draft",
            }
        )
    reporting = payload.get("rinse_reporting") or {}
    return {
        "date_et": payload.get("date_et"),
        "publication_status": reporting.get("publication_status") or "draft",
        "publishing_enabled": False,
        "partner_access_enabled": False,
        "exceptions": reporting.get("exceptions") or [],
        "employees": employees,
        "note": "Adjusted Rinse reporting rates are identified separately from approved productivity.",
    }


def save_adjustment(cursor, organization_id: int, business_date: date, payload: Mapping[str, Any], actor: Mapping[str, Any]) -> dict[str, Any]:
    if not _tables_ready(cursor):
        raise ReportingMigrationRequired()
    cursor.execute(
        """
        UPDATE rinse_reporting_adjustments
        SET reversed_at=CURRENT_TIMESTAMP, reversed_by=%s, reversal_reason=%s
        WHERE organization_id=%s AND business_date_et=%s AND reversed_at IS NULL
          AND ((%s IS NULL AND employee_user_id IS NULL) OR employee_user_id=%s)
        """,
        (
            actor.get("id"),
            "Replaced by a later reporting adjustment",
            int(organization_id),
            business_date,
            payload.get("employee_user_id"),
            payload.get("employee_user_id"),
        ),
    )
    cursor.execute(
        """
        INSERT INTO rinse_reporting_adjustments (
          organization_id, business_date_et, employee_user_id, percent, reason, actor_user_id, actor_name
        ) VALUES (%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            int(organization_id),
            business_date,
            payload.get("employee_user_id"),
            payload.get("percent"),
            payload.get("reason"),
            actor.get("id"),
            actor.get("name"),
        ),
    )
    return {"ok": True, "id": cursor.lastrowid}


def approve_publication(cursor, organization_id: int, business_date: date, preview: Mapping[str, Any], reason: str, actor: Mapping[str, Any]) -> dict[str, Any]:
    if not _tables_ready(cursor):
        raise ReportingMigrationRequired()
    rationale = str(reason or "").strip()
    if not rationale:
        raise ValueError("An approval rationale is required")
    current = publication_row(cursor, organization_id, business_date)
    previous = str((current or {}).get("status") or "draft")
    exception_count = sum(int(item.get("count") or 0) for item in (preview.get("exceptions") or []))
    encoded = json.dumps(preview, default=str)
    if current:
        cursor.execute(
            """
            UPDATE rinse_reporting_publications
            SET status='approved', preview_json=%s, exception_count=%s, reason=%s,
                actor_user_id=%s, actor_name=%s
            WHERE organization_id=%s AND business_date_et=%s
            """,
            (encoded, exception_count, rationale[:255], actor.get("id"), actor.get("name"), int(organization_id), business_date),
        )
        publication_id = current["id"]
    else:
        cursor.execute(
            """
            INSERT INTO rinse_reporting_publications (
              organization_id, business_date_et, status, preview_json, exception_count, reason, actor_user_id, actor_name
            ) VALUES (%s,%s,'approved',%s,%s,%s,%s,%s)
            """,
            (int(organization_id), business_date, encoded, exception_count, rationale[:255], actor.get("id"), actor.get("name")),
        )
        publication_id = cursor.lastrowid
    cursor.execute(
        """
        INSERT INTO rinse_reporting_publication_events (
          organization_id, business_date_et, publication_id, action, previous_status, new_status, reason, actor_user_id, actor_name
        ) VALUES (%s,%s,%s,'approve',%s,'approved',%s,%s,%s)
        """,
        (int(organization_id), business_date, publication_id, previous, rationale[:255], actor.get("id"), actor.get("name")),
    )
    return {"ok": True, "status": "approved", "publishing_enabled": False}


def refuse_publish() -> dict[str, Any]:
    return {"ok": False, "error": PUBLISHING_DISABLED, "publishing_enabled": False}
