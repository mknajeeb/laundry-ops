"""
Persistent Rinse bag registry + scan history (survives daily operational reset).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any, Mapping, Sequence

import pandas as pd

logger = logging.getLogger(__name__)

from backend.rinse_bag_completion import (
    COMPLETION_COMPLETED,
    COMPLETION_INCOMPLETE,
    COMPLETION_REJECTED,
    REASON_NO_CLEAN_SCAN,
    CompletionResult,
    completion_result_references_persisted_events,
    evaluate_bag_completion,
    normalize_bag_id,
)
from backend.rinse_scan_event_identity import compute_scan_event_dedupe_key, dedupe_key_from_row
from backend.rinse_scan_time import (
    RINSE_SCAN_SOURCE_TIMEZONE,
    normalize_rack_value,
    parse_rinse_scanned_at,
)


def ensure_rinse_bag_registry_table(cursor) -> None:
    from backend.schema_ensure_cache import run_schema_ensure_once

    def _ensure() -> None:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS rinse_bag_registry (
                id INT AUTO_INCREMENT PRIMARY KEY,
                organization_id INT NOT NULL,
                bag_id VARCHAR(64) NOT NULL,
                completion_status VARCHAR(32) NOT NULL DEFAULT 'INCOMPLETE',
                completed_at DATETIME NULL,
                completion_reason VARCHAR(64) NULL,
                first_clean_scan_at DATETIME NULL,
                first_clean_scan_event_id INT NULL,
                trigger_scan_at DATETIME NULL,
                trigger_scan_event_id INT NULL,
                trigger_kind VARCHAR(32) NULL,
                name_clean VARCHAR(255) NULL,
                weight_num DECIMAL(8,2) NULL,
                service_type VARCHAR(10) NULL,
                date_clean DATE NULL,
                last_upload_batch_id INT NULL,
                last_staging_order_id INT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                UNIQUE KEY uq_rinse_bag_org_bag (organization_id, bag_id),
                KEY idx_rinse_bag_org_status (organization_id, completion_status),
                KEY idx_rinse_bag_completed_at (organization_id, completed_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        # Widen legacy completion_status columns to hold longer lifecycle states
        # (e.g. COMPLETION_REVIEW_REQUIRED = 26 chars).
        cursor.execute(
            """
            SELECT CHARACTER_MAXIMUM_LENGTH AS len FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'rinse_bag_registry'
              AND COLUMN_NAME = 'completion_status'
            """
        )
        row = cursor.fetchone()
        cur_len = None
        if row is not None:
            cur_len = row.get("len") if isinstance(row, dict) else row[0]
        if cur_len is not None and int(cur_len) < 32:
            cursor.execute(
                "ALTER TABLE rinse_bag_registry "
                "MODIFY COLUMN completion_status VARCHAR(32) NOT NULL DEFAULT 'INCOMPLETE'"
            )

    run_schema_ensure_once("rinse_bag_registry", _ensure)


def _scan_events_table_has_column(cursor, col_name: str) -> bool:
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'rinse_bag_scan_events'
          AND COLUMN_NAME = %s
        """,
        (col_name,),
    )
    row = cursor.fetchone()
    n = int(row["c"] if isinstance(row, dict) else row[0])
    return n > 0


def _scan_events_table_has_index(cursor, index_name: str) -> bool:
    cursor.execute(
        """
        SELECT COUNT(*) AS c FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'rinse_bag_scan_events'
          AND INDEX_NAME = %s
        """,
        (index_name,),
    )
    row = cursor.fetchone()
    n = int(row["c"] if isinstance(row, dict) else row[0])
    return n > 0


def ensure_rinse_bag_scan_events_dedupe_schema(cursor) -> None:
    """Add dedupe_key column + unique (org, bag, dedupe_key) when missing."""
    from backend.schema_ensure_cache import run_schema_ensure_once

    def _ensure() -> None:
        ensure_rinse_bag_scan_events_table(cursor)
        if not _scan_events_table_has_column(cursor, "dedupe_key"):
            cursor.execute(
                "ALTER TABLE rinse_bag_scan_events ADD COLUMN dedupe_key VARCHAR(64) NULL AFTER bag_id"
            )
        if not _scan_events_table_has_index(cursor, "uq_rbse_org_bag_dedupe"):
            backfill_scan_event_dedupe_keys(cursor)
            delete_duplicate_scan_events(cursor)
            cursor.execute(
                """
                CREATE UNIQUE INDEX uq_rbse_org_bag_dedupe
                ON rinse_bag_scan_events (organization_id, bag_id, dedupe_key)
                """
            )

    run_schema_ensure_once("rinse_bag_scan_events_dedupe", _ensure)


def ensure_rinse_bag_scan_events_table(cursor) -> None:
    """Create base table (without calling dedupe migration — avoids recursion)."""
    from backend.schema_ensure_cache import run_schema_ensure_once

    def _ensure() -> None:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS rinse_bag_scan_events (
                id INT AUTO_INCREMENT PRIMARY KEY,
                organization_id INT NOT NULL,
                bag_id VARCHAR(64) NOT NULL,
                dedupe_key VARCHAR(64) NULL,
                scan_index INT NULL,
                rack VARCHAR(128) NULL,
                time_scanned_raw VARCHAR(255) NULL,
                scanned_at_parsed DATETIME NULL,
                source_timezone VARCHAR(64) NOT NULL DEFAULT 'America/New_York',
                user_name VARCHAR(255) NULL,
                purpose VARCHAR(255) NULL,
                last_location VARCHAR(8) NULL,
                last_scan VARCHAR(8) NULL,
                source_upload_batch_id INT NULL,
                source_filename VARCHAR(512) NULL,
                last_seen_at DATETIME NULL,
                raw_json JSON NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                KEY idx_rbse_org_bag (organization_id, bag_id),
                KEY idx_rbse_org_bag_time (organization_id, bag_id, scanned_at_parsed, scan_index),
                KEY idx_rbse_batch (source_upload_batch_id),
                KEY idx_rbse_org_batch_bag (organization_id, source_upload_batch_id, bag_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        _ensure_rinse_bag_scan_events_audit_columns(cursor)

    run_schema_ensure_once("rinse_bag_scan_events", _ensure)


def _ensure_rinse_bag_scan_events_audit_columns(cursor) -> None:
    for col, ddl in (
        ("source_timezone", "VARCHAR(64) NOT NULL DEFAULT 'America/New_York'"),
        ("last_seen_at", "DATETIME NULL"),
    ):
        if not _scan_events_table_has_column(cursor, col):
            cursor.execute(
                f"ALTER TABLE rinse_bag_scan_events ADD COLUMN {col} {ddl}"
            )


def ensure_rinse_bag_tables(cursor) -> None:
    from backend.schema_ensure_cache import run_schema_ensure_once

    def _ensure() -> None:
        ensure_rinse_bag_registry_table(cursor)
        ensure_rinse_bag_scan_events_table(cursor)
        ensure_rinse_bag_scan_events_dedupe_schema(cursor)

    run_schema_ensure_once("rinse_bag_tables", _ensure)


def fetch_pre_existing_completed_bag_ids(
    cursor, organization_id: int, bag_ids: list[str]
) -> set[str]:
    """Bag IDs whose *current* order occurrence is already COMPLETED.

    Prior completed order instances for the same physical bag do not count when
    a newer order_instance exists (or when falling back, registry-only bags).
    """
    from backend.rinse_order_instances import is_current_order_instance_completed

    normalized = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    if not normalized:
        return set()
    out: set[str] = set()
    org = int(organization_id)
    for bid in normalized:
        if is_current_order_instance_completed(cursor, org, bid, service_type="WF"):
            out.add(bid)
    return out


def is_bag_already_completed(cursor, organization_id: int, bag_id: str) -> bool:
    """True when the bag's *current* order occurrence is already completed.

    Physical bag_id reuse is allowed: a prior completed order instance does not
    block a later authoritative cycle. Prefer order_instances; fall back to
    rinse_bag_registry when no instances exist yet.
    """
    from backend.rinse_order_instances import is_current_order_instance_completed

    return is_current_order_instance_completed(
        cursor, int(organization_id), bag_id, service_type="WF"
    )


def is_bag_portal_scrape_rejected(cursor, organization_id: int, bag_id: str) -> bool:
    """True when registry marks bag rejected for disappearing from a full portal scrape."""
    from backend.rinse_bag_completion import (
        COMPLETION_REJECTED,
        REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE,
    )

    row = get_registry_row(cursor, organization_id, bag_id)
    if not row:
        return False
    return (
        str(row.get("completion_status") or "").upper() == COMPLETION_REJECTED
        and str(row.get("completion_reason") or "").strip()
        == REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE
    )


def mark_registry_rejected_portal_absence(
    cursor,
    organization_id: int,
    bag_id: str,
    *,
    upload_batch_id: int,
    rejected_at: datetime | None = None,
    force: bool = False,
) -> bool:
    """
    Mark bag REJECTED because it was incomplete and missing from the latest full portal upload.
    """
    from backend.rinse_bag_completion import (
        COMPLETION_REJECTED,
        REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE,
        TRIGGER_KIND_PORTAL_SCRAPE_ABSENCE_REJECT,
    )

    bid = normalize_bag_id(bag_id)
    if not bid:
        return False
    org = int(organization_id)
    ensure_rinse_bag_registry_table(cursor)
    existing = get_registry_row(cursor, org, bid)
    if existing and str(existing.get("completion_status") or "").upper() in (
        COMPLETION_REJECTED,
        COMPLETION_COMPLETED,
    ):
        if is_bag_portal_scrape_rejected(cursor, org, bid):
            return False
        if (
            not force
            and str(existing.get("completion_status") or "").upper() == COMPLETION_COMPLETED
        ):
            return False

    when = rejected_at or datetime.utcnow()
    batch_id = int(upload_batch_id)
    cursor.execute(
        """
        INSERT INTO rinse_bag_registry (
            organization_id, bag_id, completion_status, completion_reason,
            completed_at, trigger_kind, last_upload_batch_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
        ON DUPLICATE KEY UPDATE
            completion_status = VALUES(completion_status),
            completion_reason = VALUES(completion_reason),
            completed_at = VALUES(completed_at),
            trigger_kind = VALUES(trigger_kind),
            last_upload_batch_id = VALUES(last_upload_batch_id),
            updated_at = NOW()
        """,
        (
            org,
            bid,
            COMPLETION_REJECTED,
            REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE,
            when,
            TRIGGER_KIND_PORTAL_SCRAPE_ABSENCE_REJECT,
            batch_id,
        ),
    )
    return True


def mark_registry_rejected_create_issue_portal_departure(
    cursor,
    organization_id: int,
    bag_id: str,
    *,
    upload_batch_id: int,
    rejected_at: datetime | None = None,
    create_issue_at: datetime | None = None,
    force: bool = False,
) -> bool:
    """Mark bag REJECTED after create-issue workflow with no valid completion before portal departure."""
    from backend.rinse_bag_completion import (
        COMPLETION_REJECTED,
        REASON_CREATE_ISSUE_NO_COMPLETION_PORTAL_DEPARTURE,
        TRIGGER_KIND_CREATE_ISSUE_PORTAL_DEPARTURE_REJECT,
    )

    bid = normalize_bag_id(bag_id)
    if not bid:
        return False
    org = int(organization_id)
    ensure_rinse_bag_registry_table(cursor)
    existing = get_registry_row(cursor, org, bid)
    if existing and str(existing.get("completion_status") or "").upper() == COMPLETION_COMPLETED:
        if not force:
            return False

    when = rejected_at or datetime.utcnow()
    trigger_at = create_issue_at or when
    batch_id = int(upload_batch_id)
    cursor.execute(
        """
        INSERT INTO rinse_bag_registry (
            organization_id, bag_id, completion_status, completion_reason,
            completed_at, trigger_kind, trigger_scan_at, last_upload_batch_id,
            created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
        ON DUPLICATE KEY UPDATE
            completion_status = VALUES(completion_status),
            completion_reason = VALUES(completion_reason),
            completed_at = VALUES(completed_at),
            trigger_kind = VALUES(trigger_kind),
            trigger_scan_at = VALUES(trigger_scan_at),
            last_upload_batch_id = VALUES(last_upload_batch_id),
            updated_at = NOW()
        """,
        (
            org,
            bid,
            COMPLETION_REJECTED,
            REASON_CREATE_ISSUE_NO_COMPLETION_PORTAL_DEPARTURE,
            when,
            TRIGGER_KIND_CREATE_ISSUE_PORTAL_DEPARTURE_REJECT,
            trigger_at,
            batch_id,
        ),
    )
    return True


def deactivate_at_vendor_presence_for_bags(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> int:
    """Deactivate live At Vendor presence rows for rejected / departed bags."""
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return 0
    org = int(organization_id)
    normalized = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    if not normalized:
        return 0
    deactivated = 0
    chunk_size = 200
    now = datetime.utcnow()
    for i in range(0, len(normalized), chunk_size):
        chunk = normalized[i : i + chunk_size]
        placeholders = ",".join(["%s"] * len(chunk))
        cursor.execute(
            f"""
            UPDATE rinse_cleaner_ticket_presence
            SET active = 0, last_seen_at = %s
            WHERE organization_id = %s
              AND portal_status = %s
              AND active = 1
              AND UPPER(TRIM(bag_id)) IN ({placeholders})
            """,
            (now, org, PORTAL_STATUS_AT_VENDOR, *[b.upper() for b in chunk]),
        )
        deactivated += int(cursor.rowcount or 0)
    return deactivated


def mark_registry_completed_portal_absence(
    cursor,
    organization_id: int,
    bag_id: str,
    *,
    upload_batch_id: int,
    completed_at: datetime | None = None,
) -> bool:
    """
    Mark bag COMPLETED because it was missing from the latest full portal upload.
    Inserts a registry row when the bag only existed on staging.
    """
    from backend.rinse_bag_completion import (
        COMPLETION_COMPLETED,
        REASON_MISSING_FROM_LATEST_PORTAL_UPLOAD,
        TRIGGER_KIND_PORTAL_ABSENCE,
    )

    bid = normalize_bag_id(bag_id)
    if not bid:
        return False
    org = int(organization_id)
    ensure_rinse_bag_registry_table(cursor)
    existing = get_registry_row(cursor, org, bid)
    if existing and str(existing.get("completion_status") or "").upper() == COMPLETION_COMPLETED:
        return False

    when = completed_at or datetime.utcnow()
    batch_id = int(upload_batch_id)
    cursor.execute(
        """
        INSERT INTO rinse_bag_registry (
            organization_id, bag_id, completion_status, completion_reason,
            completed_at, trigger_kind, last_upload_batch_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
        ON DUPLICATE KEY UPDATE
            completion_status = VALUES(completion_status),
            completion_reason = VALUES(completion_reason),
            completed_at = VALUES(completed_at),
            trigger_kind = VALUES(trigger_kind),
            last_upload_batch_id = VALUES(last_upload_batch_id),
            updated_at = NOW()
        """,
        (
            org,
            bid,
            COMPLETION_COMPLETED,
            REASON_MISSING_FROM_LATEST_PORTAL_UPLOAD,
            when,
            TRIGGER_KIND_PORTAL_ABSENCE,
            batch_id,
        ),
    )
    return True


def get_registry_row(cursor, organization_id: int, bag_id: str) -> dict | None:
    bid = normalize_bag_id(bag_id)
    if not bid:
        return None
    ensure_rinse_bag_registry_table(cursor)
    cursor.execute(
        """
        SELECT * FROM rinse_bag_registry
        WHERE organization_id = %s AND bag_id = %s
        LIMIT 1
        """,
        (int(organization_id), bid),
    )
    return cursor.fetchone()


def get_registry_rows_for_bags(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Batch SELECT * for many bags. Missing bags omitted from the map."""
    ensure_rinse_bag_registry_table(cursor)
    org = int(organization_id)
    ids = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    out: dict[str, dict[str, Any]] = {}
    if not ids:
        return out
    chunk = 200
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT * FROM rinse_bag_registry
            WHERE organization_id = %s AND bag_id IN ({ph})
            """,
            (org, *part),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = normalize_bag_id(row.get("bag_id"))
            if bid:
                out[bid] = dict(row)
    return out


def fetch_persistent_scan_events_for_bags(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[str, list[dict[str, Any]]]:
    """Batch-load persistent timelines for many bags (same columns as single-bag fetch).

    Pre-``wf_reset_epoch_at`` rows are excluded (central WF clean-reset fence).
    """
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    from backend.wf_ops_reset_epoch import epoch_sql_predicate

    org = int(organization_id)
    ids = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    out: dict[str, list[dict[str, Any]]] = {bid: [] for bid in ids}
    if not ids:
        return out
    epoch_sql, epoch_params = epoch_sql_predicate(cursor, org)
    # full_row=False columns match fetch_persistent_scan_events_for_bag
    chunk = 100
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT id, bag_id, rack, user_name, scanned_at_parsed, scan_index, purpose,
                   source_filename, weight_lbs, raw_json
            FROM rinse_bag_scan_events
            WHERE organization_id = %s AND bag_id IN ({ph}){epoch_sql}
            ORDER BY bag_id ASC, scanned_at_parsed ASC, scan_index ASC, id ASC
            """,
            (org, *part, *epoch_params),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = normalize_bag_id(row.get("bag_id"))
            if not bid:
                continue
            out.setdefault(bid, []).append(dict(row))
    return out


def fetch_existing_scan_dedupe_rows(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Map (bag_id, dedupe_key) → existing scan row for merge skip/update."""
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    org = int(organization_id)
    ids = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    out: dict[tuple[str, str], dict[str, Any]] = {}
    if not ids:
        return out
    chunk = 200
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT id, bag_id, dedupe_key, user_name, purpose, last_location, last_scan,
                   source_filename, raw_json, weight_lbs, weight_source, weight_role
            FROM rinse_bag_scan_events
            WHERE organization_id = %s AND bag_id IN ({ph})
              AND dedupe_key IS NOT NULL AND dedupe_key != ''
            """,
            (org, *part),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = normalize_bag_id(row.get("bag_id"))
            dk = str(row.get("dedupe_key") or "")
            if bid and dk and row.get("id") is not None:
                out[(bid, dk)] = dict(row)
    return out


def fetch_existing_scan_dedupe_ids(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[tuple[str, str], int]:
    """Map (bag_id, dedupe_key) → row id for bags in a merge batch."""
    return {
        key: int(row["id"])
        for key, row in fetch_existing_scan_dedupe_rows(cursor, organization_id, bag_ids).items()
        if row.get("id") is not None
    }


def _scan_text(value: Any) -> str:
    return str(value or "").strip()


def _scan_raw_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value).strip()


def scan_metadata_unchanged(
    existing: Mapping[str, Any] | None,
    *,
    user_name: str | None,
    purpose: str | None,
    last_location: str | None,
    last_scan: str | None,
    source_filename: str | None,
    raw_json: str | None,
    weight_lbs: float | None,
    weight_source: str | None,
    weight_role: str | None,
    overwrite_weight: bool,
) -> bool:
    """True when a re-import would not change stored scan facts or weights.

    source_filename is batch provenance. Scheduled scrapes stamp a new
    batch_confirm_<id> name on every run, so filename is not a scan-fact change.
    """
    if not isinstance(existing, Mapping):
        return False

    def _keep_or_same(incoming: Any, stored: Any) -> bool:
        text = _scan_text(incoming)
        return (not text) or text == _scan_text(stored)

    if not _keep_or_same(user_name, existing.get("user_name")):
        return False
    if not _keep_or_same(purpose, existing.get("purpose")):
        return False
    if not _keep_or_same(last_location, existing.get("last_location")):
        return False
    if not _keep_or_same(last_scan, existing.get("last_scan")):
        return False
    if raw_json is not None and _scan_raw_text(raw_json) != _scan_raw_text(existing.get("raw_json")):
        return False
    stored_weight = existing.get("weight_lbs")
    if weight_lbs is not None:
        if overwrite_weight or stored_weight is None:
            try:
                if stored_weight is None or float(stored_weight) != float(weight_lbs):
                    return False
            except (TypeError, ValueError):
                return False
        if weight_source and (
            overwrite_weight or not _scan_text(existing.get("weight_source"))
        ) and _scan_text(weight_source) != _scan_text(existing.get("weight_source")):
            return False
        if weight_role and (
            overwrite_weight or not _scan_text(existing.get("weight_role"))
        ) and _scan_text(weight_role) != _scan_text(existing.get("weight_role")):
            return False
    return True


def _scan_index_int(val: Any) -> int | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return None


def _scan_events_timeline_list_sql(*, full_row: bool, limit: int | None = None) -> str:
    """
    All persisted scan rows for a bag in ET timeline order.

    Do not GROUP BY dedupe_key — distinct logical scans remain visible even when
    dedupe_key was null/blank on legacy rows.
    """
    if full_row:
        cols = """
            id, bag_id, scan_index, rack, user_name, purpose,
            time_scanned_raw, scanned_at_parsed, source_timezone, dedupe_key,
            source_upload_batch_id, source_filename, weight_lbs, raw_json,
            created_at, updated_at, last_seen_at
        """
    else:
        cols = (
            "id, rack, user_name, scanned_at_parsed, scan_index, purpose, "
            "source_filename, weight_lbs, raw_json"
        )
    lim = f" LIMIT {int(limit)}" if limit is not None else ""
    return f"""
        SELECT {cols}
        FROM rinse_bag_scan_events
        WHERE organization_id = %s AND bag_id = %s
        ORDER BY scanned_at_parsed ASC, scan_index ASC, id ASC
        {lim}
    """


def upsert_scan_event_row(
    cursor,
    *,
    organization_id: int,
    bag_id: str,
    dedupe_key: str,
    scan_index: int | None,
    rack: str | None,
    time_scanned_raw: str | None,
    scanned_at_parsed,
    user_name: str | None,
    purpose: str | None,
    last_location: str | None,
    last_scan: str | None,
    source_upload_batch_id: int,
    source_filename: str | None,
    raw_json: str | None,
    credential_sourced: bool = False,
    weight_lbs: float | None = None,
    weight_source: str | None = None,
    weight_role: str | None = None,
    overwrite_weight: bool = False,
    schema_ready: bool = False,
    owner_checked: bool = False,
    existing_row_id: int | None = None,
    existing_row: Mapping[str, Any] | None = None,
) -> str:
    """
    Insert a new scan row, or touch metadata only when dedupe_key matches.

    Scan facts (time, rack, user, purpose, scan_index, bag_id) are immutable after
    insert. A different timestamp/rack/user/purpose yields a different dedupe_key
    and therefore a new row.

    schema_ready / owner_checked / existing_row_id: hot-path opts used by merge
    after a single ensure_* + owner filter + dedupe prefetch. Output rows identical.
    """
    from backend.rinse_bag_operational_owner import assert_operational_write_allowed
    from backend.rinse_workload_bag_weight import ensure_scan_events_weight_lbs_column
    from backend.rinse_scan_weight_enrichment import ensure_scan_weight_enrichment_columns
    from backend.ta_helpers import table_has_column

    if not owner_checked:
        allowed, _, _ = assert_operational_write_allowed(
            cursor,
            int(organization_id),
            bag_id,
            context="scan_event_upsert",
            assign_on_first=True,
            credential_sourced=credential_sourced,
        )
        if not allowed:
            return "rejected_operational_owner"

    if not schema_ready:
        ensure_rinse_bag_scan_events_table(cursor)
        ensure_rinse_bag_scan_events_dedupe_schema(cursor)
        ensure_scan_events_weight_lbs_column(cursor)
        ensure_scan_weight_enrichment_columns(cursor)
    has_weight_col = table_has_column(cursor, "rinse_bag_scan_events", "weight_lbs")
    has_source_col = table_has_column(cursor, "rinse_bag_scan_events", "weight_source")
    has_role_col = table_has_column(cursor, "rinse_bag_scan_events", "weight_role")
    row_id = existing_row_id
    if row_id is None and isinstance(existing_row, Mapping) and existing_row.get("id") is not None:
        row_id = existing_row.get("id")
    if row_id is None:
        cursor.execute(
            """
            SELECT id FROM rinse_bag_scan_events
            WHERE organization_id = %s AND bag_id = %s AND dedupe_key = %s
            LIMIT 1
            """,
            (int(organization_id), bag_id, dedupe_key),
        )
        existing = cursor.fetchone()
        if existing:
            row_id = existing["id"] if isinstance(existing, dict) else existing[0]
    if row_id is not None:
        row_id = int(row_id)
        if scan_metadata_unchanged(
            existing_row,
            user_name=user_name,
            purpose=purpose,
            last_location=last_location,
            last_scan=last_scan,
            source_filename=source_filename,
            raw_json=raw_json,
            weight_lbs=weight_lbs,
            weight_source=weight_source,
            weight_role=weight_role,
            overwrite_weight=overwrite_weight,
        ):
            return "metadata_unchanged"
        if has_weight_col and weight_lbs is not None:
            weight_sql = (
                "weight_lbs = %s"
                if overwrite_weight
                else "weight_lbs = COALESCE(weight_lbs, %s)"
            )
            extra_sets = ""
            extra_vals: list = []
            if has_source_col and weight_source:
                if overwrite_weight:
                    extra_sets += ", weight_source = %s"
                    extra_vals.append(weight_source)
                else:
                    extra_sets += ", weight_source = COALESCE(weight_source, %s)"
                    extra_vals.append(weight_source)
            if has_role_col and weight_role:
                if overwrite_weight:
                    extra_sets += ", weight_role = %s"
                    extra_vals.append(weight_role)
                else:
                    extra_sets += ", weight_role = COALESCE(weight_role, %s)"
                    extra_vals.append(weight_role)
            cursor.execute(
                f"""
                UPDATE rinse_bag_scan_events
                SET
                    source_upload_batch_id = COALESCE(%s, source_upload_batch_id),
                    source_filename = COALESCE(NULLIF(%s, ''), source_filename),
                    user_name = COALESCE(NULLIF(%s, ''), user_name),
                    purpose = COALESCE(NULLIF(%s, ''), purpose),
                    last_location = COALESCE(NULLIF(%s, ''), last_location),
                    last_scan = COALESCE(NULLIF(%s, ''), last_scan),
                    raw_json = COALESCE(%s, raw_json),
                    {weight_sql}{extra_sets},
                    last_seen_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    int(source_upload_batch_id),
                    source_filename,
                    user_name,
                    purpose,
                    last_location,
                    last_scan,
                    raw_json,
                    weight_lbs,
                    *extra_vals,
                    int(row_id),
                ),
            )
        else:
            cursor.execute(
                """
                UPDATE rinse_bag_scan_events
                SET
                    source_upload_batch_id = COALESCE(%s, source_upload_batch_id),
                    source_filename = COALESCE(NULLIF(%s, ''), source_filename),
                    user_name = COALESCE(NULLIF(%s, ''), user_name),
                    purpose = COALESCE(NULLIF(%s, ''), purpose),
                    last_location = COALESCE(NULLIF(%s, ''), last_location),
                    last_scan = COALESCE(NULLIF(%s, ''), last_scan),
                    raw_json = COALESCE(%s, raw_json),
                    last_seen_at = NOW(),
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    int(source_upload_batch_id),
                    source_filename,
                    user_name,
                    purpose,
                    last_location,
                    last_scan,
                    raw_json,
                    int(row_id),
                ),
            )
        return "metadata_updated"

    if has_weight_col and has_source_col:
        role_col = ", weight_role" if has_role_col else ""
        role_ph = ", %s" if has_role_col else ""
        cursor.execute(
            f"""
            INSERT INTO rinse_bag_scan_events (
                organization_id, bag_id, dedupe_key, scan_index, rack,
                time_scanned_raw, scanned_at_parsed, source_timezone,
                user_name, purpose,
                last_location, last_scan, source_upload_batch_id, source_filename,
                last_seen_at, raw_json, weight_lbs, weight_source{role_col}
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s, %s{role_ph})
            """,
            (
                int(organization_id),
                bag_id,
                dedupe_key,
                scan_index,
                rack,
                time_scanned_raw,
                scanned_at_parsed,
                RINSE_SCAN_SOURCE_TIMEZONE,
                user_name,
                purpose,
                last_location,
                last_scan,
                int(source_upload_batch_id),
                source_filename,
                raw_json,
                weight_lbs,
                weight_source,
                *((weight_role,) if has_role_col else ()),
            ),
        )
    elif has_weight_col:
        cursor.execute(
            """
            INSERT INTO rinse_bag_scan_events (
                organization_id, bag_id, dedupe_key, scan_index, rack,
                time_scanned_raw, scanned_at_parsed, source_timezone,
                user_name, purpose,
                last_location, last_scan, source_upload_batch_id, source_filename,
                last_seen_at, raw_json, weight_lbs
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s)
            """,
            (
                int(organization_id),
                bag_id,
                dedupe_key,
                scan_index,
                rack,
                time_scanned_raw,
                scanned_at_parsed,
                RINSE_SCAN_SOURCE_TIMEZONE,
                user_name,
                purpose,
                last_location,
                last_scan,
                int(source_upload_batch_id),
                source_filename,
                raw_json,
                weight_lbs,
            ),
        )
    else:
        cursor.execute(
            """
            INSERT INTO rinse_bag_scan_events (
                organization_id, bag_id, dedupe_key, scan_index, rack,
                time_scanned_raw, scanned_at_parsed, source_timezone,
                user_name, purpose,
                last_location, last_scan, source_upload_batch_id, source_filename,
                last_seen_at, raw_json
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s)
            """,
            (
                int(organization_id),
                bag_id,
                dedupe_key,
                scan_index,
                rack,
                time_scanned_raw,
                scanned_at_parsed,
                RINSE_SCAN_SOURCE_TIMEZONE,
                user_name,
                purpose,
                last_location,
                last_scan,
                int(source_upload_batch_id),
                source_filename,
                raw_json,
            ),
        )
    return "inserted"


def delete_persistent_scan_events_for_bags(
    cursor,
    organization_id: int,
    bag_ids: list[str] | tuple[str, ...],
) -> int:
    """Remove all persistent scan rows for bags before a full portal-timeline replace."""
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    org = int(organization_id)
    normalized = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
    if not normalized:
        return 0
    deleted = 0
    chunk_size = 200
    for i in range(0, len(normalized), chunk_size):
        chunk = normalized[i : i + chunk_size]
        placeholders = ",".join(["%s"] * len(chunk))
        cursor.execute(
            f"""
            DELETE FROM rinse_bag_scan_events
            WHERE organization_id = %s AND bag_id IN ({placeholders})
            """,
            (org, *chunk),
        )
        deleted += int(cursor.rowcount or 0)
    return deleted


def _incoming_scan_bounds_from_rows(bag_rows: pd.DataFrame) -> tuple[datetime | None, int]:
    """Max scanned_at + count of parseable rows in an events-CSV slice."""
    max_ts: datetime | None = None
    count = 0
    if bag_rows is None or bag_rows.empty:
        return None, 0
    for _, row in bag_rows.iterrows():
        time_raw = str(row.get("Time Scanned", "") or "").strip()
        if not time_raw:
            continue
        scanned = parse_rinse_scanned_at(time_raw)
        if scanned is None:
            continue
        count += 1
        if max_ts is None or scanned > max_ts:
            max_ts = scanned
    return max_ts, count


_COMPLETION_STAGE_PURPOSES = (
    "garments-reviewed",
    "complete-cleaning",
    "assembly-printed-ct",
    "ready-for-delivery",
)


def _execute_scan_bag_query(cursor, sql: str, params: tuple[Any, ...]) -> None:
    try:
        cursor.execute(sql.format(hint=" FORCE INDEX (idx_rbse_org_bag)"), params)
    except Exception as exc:
        if "idx_rbse_org_bag" not in str(exc):
            raise
        cursor.execute(sql.format(hint=""), params)


def _touch_unchanged_scan_provenance(
    cursor,
    organization_id: int,
    source_upload_batch_id: int,
    source_filename: str | None,
    row_ids: Sequence[int],
) -> None:
    """Keep batch provenance current without rewriting unchanged scan facts."""
    ids = [int(rid) for rid in row_ids if rid]
    if not ids:
        return
    filename = (source_filename or "")[:512]
    chunk = 200
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            UPDATE rinse_bag_scan_events
            SET
                source_upload_batch_id = COALESCE(%s, source_upload_batch_id),
                source_filename = COALESCE(NULLIF(%s, ''), source_filename),
                last_seen_at = NOW(),
                updated_at = NOW()
            WHERE organization_id = %s AND id IN ({ph})
            """,
            (int(source_upload_batch_id), filename, int(organization_id), *part),
        )


def _persistent_scan_bounds_for_bags(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[str, tuple[datetime | None, int]]:
    """Existing max(scanned_at_parsed) + count per bag."""
    out: dict[str, tuple[datetime | None, int]] = {
        normalize_bag_id(b): (None, 0) for b in bag_ids if normalize_bag_id(b)
    }
    ids = sorted(out.keys())
    if not ids:
        return out
    chunk = 200
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        _execute_scan_bag_query(
            cursor,
            f"""
            SELECT bag_id, COUNT(*) AS n, MAX(scanned_at_parsed) AS mx
            FROM rinse_bag_scan_events{{hint}}
            WHERE organization_id = %s AND bag_id IN ({ph})
            GROUP BY bag_id
            """,
            (int(organization_id), *part),
        )
        for row in cursor.fetchall() or []:
            bid = normalize_bag_id(row.get("bag_id") if isinstance(row, dict) else row[0])
            if not bid:
                continue
            if isinstance(row, dict):
                out[bid] = (row.get("mx"), int(row.get("n") or 0))
            else:
                out[bid] = (row[2], int(row[1] or 0))
    return out


def _persistent_completion_stage_counts(
    cursor,
    organization_id: int,
    bag_ids: Sequence[str],
) -> dict[str, int]:
    """Count completion-stage purposes already persisted per bag."""
    out: dict[str, int] = {
        normalize_bag_id(b): 0 for b in bag_ids if normalize_bag_id(b)
    }
    ids = sorted(out.keys())
    if not ids:
        return out
    purpose_ph = ",".join(["%s"] * len(_COMPLETION_STAGE_PURPOSES))
    chunk = 200
    for i in range(0, len(ids), chunk):
        part = ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        _execute_scan_bag_query(
            cursor,
            f"""
            SELECT bag_id,
                   SUM(
                     CASE
                       WHEN LOWER(REPLACE(TRIM(purpose), '_', '-')) IN ({purpose_ph})
                       THEN 1 ELSE 0
                     END
                   ) AS n
            FROM rinse_bag_scan_events{{hint}}
            WHERE organization_id = %s AND bag_id IN ({ph})
            GROUP BY bag_id
            """,
            (*_COMPLETION_STAGE_PURPOSES, int(organization_id), *part),
        )
        for row in cursor.fetchall() or []:
            if isinstance(row, dict):
                bid = normalize_bag_id(row.get("bag_id"))
                n = int(row.get("n") or 0)
            else:
                bid = normalize_bag_id(row[0])
                n = int(row[1] or 0)
            if bid:
                out[bid] = n
    return out


def _should_replace_scan_timeline(
    *,
    existing_max: datetime | None,
    existing_n: int,
    incoming_max: datetime | None,
    incoming_n: int,
    existing_completion_events: int = 0,
    incoming_completion_events: int = 0,
    event_id_overlap: int | None = None,
    import_complete: bool = True,
) -> bool:
    """
    Replace only when the incoming export is complete and not materially thinner.

    A newer max timestamp alone must never delete a richer persisted timeline.
    Truncated / partial scrapes preserve existing events (additive upsert still runs).
    """
    from backend.rinse_scan_chronology_gate import evaluate_timeline_replace_decision

    decision = evaluate_timeline_replace_decision(
        existing_max=existing_max,
        existing_n=existing_n,
        incoming_max=incoming_max,
        incoming_n=incoming_n,
        existing_completion_events=existing_completion_events,
        incoming_completion_events=incoming_completion_events,
        event_id_overlap=event_id_overlap,
        import_complete=import_complete,
    )
    return bool(decision.get("replace"))


def _count_completion_stage_events(purposes: Sequence[Any] | None) -> int:
    """Count garments-reviewed / complete-cleaning style lifecycle events."""
    n = 0
    for raw in purposes or []:
        p = str(raw or "").strip().lower().replace("_", "-")
        if p in (
            "garments-reviewed",
            "complete-cleaning",
            "assembly-printed-ct",
            "ready-for-delivery",
        ):
            n += 1
    return n


def merge_scan_events_from_upload(
    cursor,
    organization_id: int,
    upload_batch_id: int,
    events_df: pd.DataFrame,
    source_filename: str = "",
    *,
    replace_existing: bool = True,
    credential_sourced: bool = False,
) -> dict[str, Any]:
    """
    Copy scan-events into rinse_bag_scan_events.

    When replace_existing=True (default), each bag's prior persistent timeline is
    deleted first so the portal export fully replaces old cycle scans.
    Upserts by (organization_id, bag_id, dedupe_key) within the import batch.
    Ensures registry row exists per bag.
    """
    ensure_rinse_bag_tables(cursor)
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    org = int(organization_id)
    batch_id = int(upload_batch_id)
    t_merge = time.perf_counter()

    if events_df.empty:
        return {"bags_merged": 0, "events_inserted": 0, "bag_ids": []}

    df = events_df.copy()
    if "Bag ID" not in df.columns:
        raise ValueError("Events CSV missing Bag ID column")

    df["Bag ID"] = df["Bag ID"].map(normalize_bag_id)
    df = df.loc[df["Bag ID"].astype(str).str.len() > 0]

    from backend.rinse_bag_operational_owner import filter_bag_ids_for_operational_write

    raw_bag_ids = sorted(df["Bag ID"].unique().tolist())
    allowed_ids, owner_rejected = filter_bag_ids_for_operational_write(
        cursor,
        org,
        raw_bag_ids,
        context="scan_import",
        assign_on_first=True,
        credential_sourced=credential_sourced,
    )
    bag_ids = sorted(allowed_ids)
    events_deleted = 0
    bags_replace: list[str] = []
    bags_preserve_existing: list[str] = []
    bags_preserve_reasons: dict[str, list[str]] = {}
    bags_projection_eligible: list[str] = []
    bags_projection_deferred: list[str] = []
    bags_projection_deferred_reasons: dict[str, list[str]] = {}
    preserved_weight_enrichment: dict[tuple[str, str], dict[str, Any]] = {}
    if replace_existing and bag_ids:
        # Never wipe a richer persisted timeline with a truncated scrape export.
        # Additive upsert still runs for preserved bags so new rows can land.
        # Incomplete bags defer only their own Stage-B projection — safe bags
        # in the same batch remain projection-eligible (no global freeze).
        from backend.rinse_scan_chronology_gate import evaluate_timeline_replace_decision

        existing_bounds = _persistent_scan_bounds_for_bags(cursor, org, bag_ids)
        existing_completion = _persistent_completion_stage_counts(cursor, org, bag_ids)
        for bag_id in bag_ids:
            bag_rows = df.loc[df["Bag ID"] == bag_id]
            incoming_max, incoming_n = _incoming_scan_bounds_from_rows(bag_rows)
            existing_max, existing_n = existing_bounds.get(bag_id, (None, 0))
            incoming_purposes = [
                row.get("Purpose") for _, row in bag_rows.iterrows()
            ] if not bag_rows.empty else []
            decision = evaluate_timeline_replace_decision(
                existing_max=existing_max,
                existing_n=existing_n,
                incoming_max=incoming_max,
                incoming_n=incoming_n,
                existing_completion_events=int(existing_completion.get(bag_id) or 0),
                incoming_completion_events=_count_completion_stage_events(incoming_purposes),
                import_complete=True,
            )
            eligible = bool(
                decision.get(
                    "projection_eligible",
                    not bool(decision.get("incomplete")),
                )
            )
            if decision.get("replace"):
                bags_replace.append(bag_id)
                bags_projection_eligible.append(bag_id)
            else:
                bags_preserve_existing.append(bag_id)
                reasons = list(decision.get("reasons") or [])
                bags_preserve_reasons[bag_id] = reasons
                if eligible:
                    bags_projection_eligible.append(bag_id)
                else:
                    bags_projection_deferred.append(bag_id)
                    bags_projection_deferred_reasons[bag_id] = reasons
                logger.warning(
                    "scan timeline preserve org=%s bag=%s reasons=%s "
                    "existing_n=%s incoming_n=%s existing_max=%s incoming_max=%s "
                    "projection_eligible=%s "
                    "(partial export will not delete richer timeline)",
                    org,
                    bag_id,
                    reasons,
                    existing_n,
                    incoming_n,
                    existing_max,
                    incoming_max,
                    eligible,
                )
        if bags_projection_deferred and bags_projection_eligible:
            logger.warning(
                "scan chronology selective projection org=%s deferred_bags=%s "
                "eligible_bags=%s replaced_bags=%s — Stage B projects eligible only",
                org,
                len(bags_projection_deferred),
                len(bags_projection_eligible),
                len(bags_replace),
            )
        elif bags_projection_deferred and not bags_projection_eligible:
            logger.warning(
                "scan chronology import incomplete org=%s deferred_bags=%s "
                "replaced_bags=%s — Stage B must not persist provisional Step-1 counts",
                org,
                len(bags_projection_deferred),
                len(bags_replace),
            )
        elif bags_preserve_existing:
            logger.info(
                "scan chronology preserved richer timelines org=%s preserved_bags=%s "
                "replaced_bags=%s — Stage B may proceed (additive upsert retained new rows)",
                org,
                len(bags_preserve_existing),
                len(bags_replace),
            )
        if bags_replace:
            # Events CSV never carries Weight — a full timeline replace deletes
            # the rows that previously had portal weight_num attached. Snapshot
            # before delete and restore after the upsert loop so enrichment
            # (weight_lbs + provenance) survives the rebuild.
            from backend.rinse_scan_weight_enrichment import snapshot_weight_enrichment

            preserved_weight_enrichment = snapshot_weight_enrichment(cursor, org, bags_replace)
            events_deleted = delete_persistent_scan_events_for_bags(cursor, org, bags_replace)
    elif bag_ids:
        bags_projection_eligible = list(bag_ids)
    inserted = 0
    metadata_updated = 0
    metadata_unchanged = 0
    unchanged_row_ids: list[int] = []
    skipped_no_time = 0
    rejected_owner = len(owner_rejected)

    # Schema once for the whole merge — not per event.
    from backend.rinse_workload_bag_weight import ensure_scan_events_weight_lbs_column
    from backend.rinse_scan_weight_enrichment import ensure_scan_weight_enrichment_columns
    from backend.rinse_wf_weight_events import normalize_scan_weight_lbs, parse_weight_lbs_from_scan_event

    ensure_rinse_bag_scan_events_table(cursor)
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    ensure_scan_events_weight_lbs_column(cursor)
    ensure_scan_weight_enrichment_columns(cursor)

    # Prefetch existing dedupe → id so upsert skips per-row SELECT.
    # After replace deletes, replaced bags have no rows; preserved bags still do.
    existing_dedupe_rows = (
        fetch_existing_scan_dedupe_rows(cursor, org, bag_ids) if bag_ids else {}
    )
    existing_dedupe_ids = {
        key: int(row["id"])
        for key, row in existing_dedupe_rows.items()
        if row.get("id") is not None
    }

    _AUTHORITATIVE = frozenset(
        {
            "rinse_preclean_info",
            "rinse_postclean_info",
            "rinse_workitem_wf_lbs",
        }
    )

    for bag_id in bag_ids:
        bag_rows = df.loc[df["Bag ID"] == bag_id]
        for _, row in bag_rows.iterrows():
            scan_index = _scan_index_int(row.get("Scan Index"))
            rack = normalize_rack_value(str(row.get("Rack", "") or ""))
            if rack:
                rack = rack[:128]
            time_raw = str(row.get("Time Scanned", "") or "").strip()
            if not time_raw:
                skipped_no_time += 1
                continue
            time_raw_db = time_raw[:255]
            scanned_db = parse_rinse_scanned_at(time_raw)
            user_name = str(row.get("User", "") or "")[:255] or None
            purpose = str(row.get("Purpose", "") or "")[:255] or None
            last_loc = str(row.get("Last Location", "") or "")[:8] or None
            last_scan_flag = str(row.get("Last Scan", "") or "")[:8] or None
            raw = {
                k: ("" if pd.isna(row.get(k)) else str(row.get(k)))
                for k in row.index
            }

            weight_lbs = None
            for key in ("Weight", "weight", "# WF LBS", "WF LBS", "weight_lbs", "weight_num", "pounds", "lbs"):
                if key in row.index:
                    weight_lbs = normalize_scan_weight_lbs(row.get(key), allow_unit_suffix=True)
                    if weight_lbs is not None:
                        break
            if weight_lbs is None:
                weight_lbs = parse_weight_lbs_from_scan_event({"raw_json": raw, "purpose": purpose})

            weight_source = None
            for key in ("Weight Source", "weight_source", "WeightSource"):
                if key in row.index and str(row.get(key) or "").strip():
                    weight_source = str(row.get(key)).strip()[:64]
                    break
            weight_role = None
            for key in ("Weight Role", "weight_role", "WeightRole"):
                if key in row.index and str(row.get(key) or "").strip():
                    weight_role = str(row.get(key)).strip()[:32]
                    break

            # Authoritative Rinse DOM capture may overwrite prior portal proxy lbs.
            overwrite_weight = bool(weight_source and weight_source in _AUTHORITATIVE)
            try:
                dedupe_key = compute_scan_event_dedupe_key(
                    organization_id=org,
                    bag_id=bag_id,
                    rack=rack,
                    user_name=user_name,
                    purpose=purpose,
                    time_scanned_raw=time_raw_db,
                    scanned_at_parsed=scanned_db,
                    last_location=last_loc,
                )
            except ValueError:
                skipped_no_time += 1
                continue
            action = upsert_scan_event_row(
                cursor,
                organization_id=org,
                bag_id=bag_id,
                dedupe_key=dedupe_key,
                scan_index=scan_index,
                rack=rack,
                time_scanned_raw=time_raw_db,
                scanned_at_parsed=scanned_db,
                user_name=user_name,
                purpose=purpose,
                last_location=last_loc,
                last_scan=last_scan_flag,
                source_upload_batch_id=batch_id,
                source_filename=(source_filename or "")[:512] or None,
                raw_json=json.dumps(raw),
                credential_sourced=credential_sourced,
                weight_lbs=weight_lbs,
                weight_source=weight_source,
                weight_role=weight_role,
                overwrite_weight=overwrite_weight,
                schema_ready=True,
                owner_checked=True,
                existing_row_id=existing_dedupe_ids.get((bag_id, dedupe_key)),
                existing_row=existing_dedupe_rows.get((bag_id, dedupe_key)),
            )
            if action == "rejected_operational_owner":
                rejected_owner += 1
                continue
            if action == "metadata_unchanged":
                metadata_unchanged += 1
                metadata_updated += 1
                rid = existing_dedupe_ids.get((bag_id, dedupe_key))
                if rid:
                    unchanged_row_ids.append(int(rid))
            elif action == "metadata_updated":
                metadata_updated += 1
            else:
                inserted += 1
                last_id = getattr(cursor, "lastrowid", None)
                if last_id:
                    existing_dedupe_ids[(bag_id, dedupe_key)] = int(last_id)

        cursor.execute(
            """
            INSERT INTO rinse_bag_registry (organization_id, bag_id, last_upload_batch_id)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE
                last_upload_batch_id = VALUES(last_upload_batch_id),
                updated_at = NOW()
            """,
            (org, bag_id, batch_id),
        )

    _touch_unchanged_scan_provenance(
        cursor,
        org,
        batch_id,
        (source_filename or "")[:512] or None,
        unchanged_row_ids,
    )

    weight_enrichment_restored = 0
    weight_enrichment_restore_stats: dict = {}
    if preserved_weight_enrichment:
        from backend.rinse_scan_weight_enrichment import restore_weight_enrichment

        weight_enrichment_restore_stats = restore_weight_enrichment(
            cursor, org, preserved_weight_enrichment
        )
        weight_enrichment_restored = int(
            weight_enrichment_restore_stats.get("updated") or 0
        )

    # Global Stage-B freeze only when every bag in this merge is projection-ineligible.
    # One anomalous bag must not block unrelated safe bags.
    stage_b_global_incomplete = bool(
        bags_projection_deferred and not bags_projection_eligible
    )

    return {
        "bags_merged": len(bag_ids),
        "events_inserted": inserted,
        "events_deleted": events_deleted,
        "events_already_present": metadata_updated,
        "events_metadata_updated": metadata_updated - metadata_unchanged,
        "events_metadata_unchanged": metadata_unchanged,
        "events_updated": metadata_updated - metadata_unchanged,
        "merge_scan_events_sec": round(time.perf_counter() - t_merge, 3),
        "events_skipped_no_time": skipped_no_time,
        "bags_rejected_operational_owner": rejected_owner,
        "operational_owner_rejected": owner_rejected,
        "replace_existing": replace_existing,
        "bags_replaced": bags_replace if replace_existing else list(bag_ids),
        "bags_preserve_existing_timeline": bags_preserve_existing,
        "bags_preserve_reasons": bags_preserve_reasons,
        "bags_projection_eligible": bags_projection_eligible,
        "bags_projection_deferred": bags_projection_deferred,
        "bags_projection_deferred_reasons": bags_projection_deferred_reasons,
        "has_projection_deferred_bags": bool(bags_projection_deferred),
        "stage_b_global_incomplete": stage_b_global_incomplete,
        # Legacy aliases: global incomplete only (selective deferred ≠ freeze).
        "import_incomplete": stage_b_global_incomplete,
        "timeline_replacement_deferred": stage_b_global_incomplete,
        "bag_ids": bag_ids,
        "weight_enrichment_preserved": len(preserved_weight_enrichment),
        "weight_enrichment_restored": weight_enrichment_restored,
        "weight_enrichment_restore_stats": weight_enrichment_restore_stats,
    }


def fetch_persistent_scan_events_for_bag(
    cursor, organization_id: int, bag_id: str
) -> list[dict[str, Any]]:
    """Load one bag timeline. Pre-``wf_reset_epoch_at`` rows are excluded."""
    bid = normalize_bag_id(bag_id)
    if not bid:
        return []
    # Prefer the batch path so epoch fencing stays in one place.
    by_bag = fetch_persistent_scan_events_for_bags(cursor, organization_id, [bid])
    return list(by_bag.get(bid) or [])


def apply_completion_to_registry(
    cursor,
    organization_id: int,
    bag_id: str,
    *,
    events: Sequence[Mapping[str, Any]] | None = None,
    existing_row: Mapping[str, Any] | None = None,
    open_ois: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    from backend.rinse_bag_completion import (
        REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE,
        STATUS_COMPLETION_REVIEW_REQUIRED,
    )

    bid = normalize_bag_id(bag_id)
    org = int(organization_id)
    if existing_row is None:
        existing_row = get_registry_row(cursor, org, bid)
    rejected = (
        existing_row is not None
        and str(existing_row.get("completion_status") or "").upper() == COMPLETION_REJECTED
        and str(existing_row.get("completion_reason") or "").strip()
        == REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE
    )
    if rejected:
        return {
            "bag_id": bid,
            "completion_status": COMPLETION_REJECTED,
            "skipped": "portal_scrape_rejected",
        }
    review_required = (
        existing_row is not None
        and str(existing_row.get("completion_status") or "").upper()
        == STATUS_COMPLETION_REVIEW_REQUIRED
    )
    if events is None:
        events = fetch_persistent_scan_events_for_bag(cursor, organization_id, bid)
    else:
        events = list(events)
    result = evaluate_bag_completion(events)
    if result.completion_status != COMPLETION_COMPLETED:
        from backend.rinse_bag_activity_rules import evaluate_bag_completion_v2
        from backend.rinse_bag_completion import (
            REASON_STRONG_COMPLETION_EVIDENCE,
            _event_id_from_mapping,
            order_events_for_completion,
        )
        from backend.rinse_bag_stage_bounds import event_ts, gaming_events_from_records, ts_valid

        v2 = evaluate_bag_completion_v2(gaming_events_from_records(events))
        if v2.completed and ts_valid(v2.completion_at):
            result = CompletionResult(
                completion_status=COMPLETION_COMPLETED,
                completion_reason=REASON_STRONG_COMPLETION_EVIDENCE,
                first_clean_scan_at=None,
                first_clean_scan_event_id=None,
                trigger_scan_at=v2.completion_at,
                trigger_scan_event_id=_event_id_from_mapping(
                    next(
                        (
                            ev
                            for ev in order_events_for_completion(events)
                            if event_ts(ev) == v2.completion_at
                        ),
                        {},
                    )
                ),
                trigger_kind=v2.completion_kind,
            )
    if result.completion_status == COMPLETION_COMPLETED and not completion_result_references_persisted_events(
        result, events
    ):
        result = CompletionResult(
            completion_status=COMPLETION_INCOMPLETE,
            completion_reason=REASON_NO_CLEAN_SCAN,
            first_clean_scan_at=None,
            first_clean_scan_event_id=None,
            trigger_scan_at=None,
            trigger_scan_event_id=None,
            trigger_kind=None,
        )
    # A bag already routed to Completion Review must not be silently downgraded to
    # INCOMPLETE by a scan-only recompute — only a real completion may promote it.
    if review_required and result.completion_status != COMPLETION_COMPLETED:
        return {
            "bag_id": bid,
            "completion_status": STATUS_COMPLETION_REVIEW_REQUIRED,
            "skipped": "completion_review_required",
        }

    fields = result.to_registry_update()

    ensure_rinse_bag_registry_table(cursor)
    org = int(organization_id)
    cursor.execute(
        """
        INSERT INTO rinse_bag_registry (organization_id, bag_id)
        VALUES (%s, %s)
        ON DUPLICATE KEY UPDATE updated_at = NOW()
        """,
        (org, bid),
    )
    cursor.execute(
        """
        UPDATE rinse_bag_registry
        SET
            completion_status = %s,
            completion_reason = %s,
            completed_at = %s,
            first_clean_scan_at = %s,
            first_clean_scan_event_id = %s,
            trigger_scan_at = %s,
            trigger_scan_event_id = %s,
            trigger_kind = %s,
            updated_at = NOW()
        WHERE organization_id = %s AND bag_id = %s
        """,
        (
            fields["completion_status"],
            fields["completion_reason"],
            fields["completed_at"],
            fields["first_clean_scan_at"],
            fields["first_clean_scan_event_id"],
            fields["trigger_scan_at"],
            fields["trigger_scan_event_id"],
            fields["trigger_kind"],
            org,
            bid,
        ),
    )
    out = {"bag_id": bid, **fields}
    if fields.get("completion_status") == COMPLETION_COMPLETED:
        # Lifecycle-owning open OI must close when canonical completion is accepted.
        try:
            from backend.rinse_order_instances import (
                list_open_wf_order_instances,
                stamp_open_oi_from_lifecycle_completion_evidence,
            )
            from backend.rinse_wf_current_workload import (
                _next_oi_cycle_anchor,
                evaluate_oi_lifecycle_completion_evidence,
            )

            if open_ois is None:
                loaded_open_ois = [
                    r
                    for r in list_open_wf_order_instances(cursor, org, service_type="WF")
                    if normalize_bag_id(r.get("bag_id")) == bid
                ]
            else:
                loaded_open_ois = [
                    r for r in open_ois if normalize_bag_id(r.get("bag_id")) == bid
                ]
            open_ois = loaded_open_ois
            for oi in loaded_open_ois:
                anchor = oi.get("cycle_anchor_at")
                if not isinstance(anchor, datetime):
                    continue
                end = _next_oi_cycle_anchor(cursor, org, bid, anchor)
                # Prefer OI whose window contains registry completion_at.
                reg_at = fields.get("completed_at")
                if isinstance(reg_at, datetime):
                    if reg_at < anchor:
                        continue
                    if end is not None and reg_at >= end:
                        continue
                evidence = evaluate_oi_lifecycle_completion_evidence(
                    cursor,
                    org,
                    bag_id=bid,
                    cycle_anchor_at=anchor,
                    lifecycle_end_exclusive=end,
                )
                if evidence is None:
                    continue
                stamp = stamp_open_oi_from_lifecycle_completion_evidence(
                    cursor, org, oi, evidence=evidence, dry_run=False
                )
                out["oi_stamp"] = stamp
                break
        except Exception as exc:
            out["oi_stamp_error"] = str(exc)[:240]
    if fields.get("completion_status") != COMPLETION_COMPLETED:
        from backend.rinse_folding_registry import delete_folding_performance_for_bag

        if delete_folding_performance_for_bag(cursor, organization_id, bid):
            out["folding_performance_deleted"] = True
    return out


def recompute_completion_for_bags(
    cursor, organization_id: int, bag_ids: list[str]
) -> dict[str, Any]:
    summaries = []
    completed = 0
    ids = []
    seen: set[str] = set()
    for raw in bag_ids:
        bid = normalize_bag_id(raw)
        if not bid or bid in seen:
            continue
        seen.add(bid)
        ids.append(bid)
    events_by_bag = fetch_persistent_scan_events_for_bags(cursor, organization_id, ids) if ids else {}
    registry_by_bag = get_registry_rows_for_bags(cursor, organization_id, ids) if ids else {}
    open_ois_by_bag: dict[str, list[dict[str, Any]]] = {bid: [] for bid in ids}
    if ids:
        from backend.rinse_order_instances import list_open_wf_order_instances

        for row in list_open_wf_order_instances(cursor, organization_id, service_type="WF"):
            bid = normalize_bag_id(row.get("bag_id"))
            if bid in open_ois_by_bag:
                open_ois_by_bag[bid].append(row)
    for bid in ids:
        summary = apply_completion_to_registry(
            cursor,
            organization_id,
            bid,
            events=events_by_bag.get(bid) or [],
            existing_row=registry_by_bag.get(bid),
            open_ois=open_ois_by_bag.get(bid) or [],
        )
        summaries.append(summary)
        if summary.get("completion_status") == COMPLETION_COMPLETED:
            completed += 1
    return {
        "bags_recomputed": len(summaries),
        "bags_completed": completed,
        "bags": summaries,
    }


def list_registry_rows(
    cursor,
    organization_id: int,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    ensure_rinse_bag_registry_table(cursor)
    lim = max(1, min(int(limit), 500))
    off = max(0, int(offset))
    sql = "SELECT * FROM rinse_bag_registry WHERE organization_id = %s"
    args: list[Any] = [int(organization_id)]
    if status:
        sql += " AND completion_status = %s"
        args.append(str(status).strip().upper()[:24])
    sql += " ORDER BY updated_at DESC, id DESC LIMIT %s OFFSET %s"
    args.extend([lim, off])
    cursor.execute(sql, tuple(args))
    return list(cursor.fetchall() or [])


def list_scan_events_for_bag(
    cursor, organization_id: int, bag_id: str, *, limit: int = 500
) -> list[dict]:
    bid = normalize_bag_id(bag_id)
    if not bid:
        return []
    ensure_rinse_bag_scan_events_dedupe_schema(cursor)
    org = int(organization_id)
    lim = max(1, min(int(limit), 2000))
    cursor.execute(
        _scan_events_timeline_list_sql(full_row=True, limit=lim),
        (org, bid),
    )
    return list(cursor.fetchall() or [])


def backfill_scan_event_dedupe_keys(cursor, organization_id: int | None = None) -> int:
    """Set dedupe_key on rows where it is null/empty. Returns rows updated."""
    ensure_rinse_bag_scan_events_table(cursor)
    if not _scan_events_table_has_column(cursor, "dedupe_key"):
        cursor.execute(
            "ALTER TABLE rinse_bag_scan_events ADD COLUMN dedupe_key VARCHAR(64) NULL AFTER bag_id"
        )
    sql = """
        SELECT id, organization_id, bag_id, scan_index, rack, user_name, purpose,
               time_scanned_raw, scanned_at_parsed
        FROM rinse_bag_scan_events
        WHERE dedupe_key IS NULL OR dedupe_key = ''
    """
    args: list[Any] = []
    if organization_id is not None:
        sql += " AND organization_id = %s"
        args.append(int(organization_id))
    cursor.execute(sql, tuple(args))
    rows = cursor.fetchall() or []
    n = 0
    for r in rows:
        dk = dedupe_key_from_row(r if isinstance(r, dict) else {})
        if not isinstance(r, dict):
            continue
        cursor.execute(
            "UPDATE rinse_bag_scan_events SET dedupe_key = %s WHERE id = %s",
            (dk, int(r["id"])),
        )
        n += 1
    return n


def delete_duplicate_scan_events(cursor, organization_id: int | None = None) -> int:
    """
    Delete exact duplicate scan rows (same org, bag, dedupe_key), keeping MIN(id).
    Does not touch rinse_bag_registry.
    """
    backfill_scan_event_dedupe_keys(cursor, organization_id)
    org_filter = ""
    args: list[Any] = []
    if organization_id is not None:
        org_filter = " AND e.organization_id = %s"
        args.append(int(organization_id))
    cursor.execute(
        f"""
        DELETE e FROM rinse_bag_scan_events e
        INNER JOIN rinse_bag_scan_events e2
          ON e.organization_id = e2.organization_id
          AND e.bag_id = e2.bag_id
          AND e.dedupe_key = e2.dedupe_key
          AND e.dedupe_key IS NOT NULL
          AND e.dedupe_key != ''
          AND e.id > e2.id
        WHERE 1=1{org_filter}
        """,
        tuple(args),
    )
    return int(cursor.rowcount or 0)
