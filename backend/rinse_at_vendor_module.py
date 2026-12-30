"""
At Vendor Shift Monitor module — sent-to-vendor scope, lightweight queries.

Independent of CFS/staging/registry population. Uses selected ET day only.

Day's Load (Shift Monitor invariant)
====================================
**Day's Load** = every bag that entered today's ET operational workload.

Included:
  - Carry-in bags open at midnight.
  - New sent-to-vendor bags created today.
  - Bags completed today (even if they later leave the vendor portal).
  - Repeat-trip bags that begin a new lifecycle today (same-day sent-to-vendor).

Excluded:
  - Bags completed before midnight.
  - Phantom pending bags (registry-terminal, off-portal stale carry).
  - Portal-scrape rejected bags.
  - Invalid/stale bags that never belonged to today's workload.

Principle: a bag does **not** leave Day's Load because it was completed or
disappeared from the vendor portal. Completion moves Pending ↓ and Completed
Today ↑; it does not reduce Day's Load.

Day's Load may decrease only for: invalid/stale correction, portal-scrape
rejection, explicit administrative removal, or data-integrity correction.

Accounting invariant (after exclusions)::

    Day's Load == Pending + Completed Today

See ``validate_days_load_invariant`` and ``TestDaysLoadInvariant``.
Repeat-trip lifecycle rules: docs/postmortems/repeat_trip_scan_cycle_fix_2026-06-25.md
"""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Sequence

from backend.rinse_folding_et import (
    naive_et_day_end_exclusive,
    naive_et_day_end_inclusive,
    naive_et_day_start,
)
from backend.rinse_bag_stage_bounds import (
    event_ts,
    events_on_or_after,
    gaming_events_from_records,
    lifecycle_anchor,
    ts_valid,
)
from backend.rinse_bag_activity_rules import unique_occurrence_times
from backend.rinse_scan_purpose import (
    is_add_photos_purpose,
    is_assembly_printed_ct_purpose,
    is_complete_cleaning_purpose,
    is_hd_add_photos_interruption_purpose,
    is_sent_to_vendor_purpose,
    is_weight_entry_purpose,
    normalize_scan_purpose,
)
from backend.rinse_scan_time import system_datetime_to_et, naive_system_utc
from backend.ta_helpers import table_exists, table_has_column

# Scan purposes needed for At Vendor scope/completion (no full lifecycle history).
_AT_VENDOR_PURPOSE_EXACT = (
    "weight-entry",
    "add-photos",
    "complete-cleaning",
    "garments-reviewed",
    "assembly-printed-ct",
    "workitems-added",
    "create-bulk-workitem",
    "create-workitem-bulk",
)


def _normalize_purpose_sql_expr(column: str = "purpose") -> str:
    base = f"LOWER(REPLACE(COALESCE({column}, ''), ' ', '-'))"
    return f"REGEXP_REPLACE({base}, '-last-[a-z0-9-]+$', '')"


def _at_vendor_purpose_sql_filter(column: str = "purpose") -> str:
    expr = _normalize_purpose_sql_expr(column)
    exact = ", ".join(f"'{p}'" for p in _AT_VENDOR_PURPOSE_EXACT)
    return f"({expr} IN ({exact}) OR LOCATE('sent-to-vendor', {expr}) > 0)"


def _wf_completion_supplement_sql_filter(column: str = "purpose") -> str:
    expr = _normalize_purpose_sql_expr(column)
    return (
        f"(LOCATE('processed-by-vendor', {expr}) > 0 "
        f"OR LOCATE('delivery-prep-completed', {expr}) > 0 "
        f"OR LOCATE('move-bag', {expr}) > 0 "
        f"OR LOCATE('complete-cleaning', {expr}) > 0)"
    )


def _pending_explanation_supplement_sql_filter(column: str = "purpose") -> str:
    """Extra scan purposes for display-only pending explanations (not completion)."""
    expr = _normalize_purpose_sql_expr(column)
    return (
        f"((LOCATE('cleaning', {expr}) > 0 AND LOCATE('complete-cleaning', {expr}) = 0) "
        f"OR LOCATE('start-cleaning', {expr}) > 0 "
        f"OR LOCATE('create-issue', {expr}) > 0 "
        f"OR LOCATE('create-workitem', {expr}) > 0 "
        f"OR LOCATE('received-from-vendor', {expr}) > 0)"
    )


def _purpose_matches_at_vendor(raw: str | None) -> bool:
    if is_sent_to_vendor_purpose(raw):
        return True
    if is_weight_entry_purpose(raw):
        return True
    if is_add_photos_purpose(raw):
        return True
    if is_complete_cleaning_purpose(raw):
        return True
    if is_assembly_printed_ct_purpose(raw):
        return True
    if _is_garments_reviewed_purpose(raw):
        return True
    norm = normalize_scan_purpose(raw)
    return norm in ("workitems-added", "create-bulk-workitem", "create-workitem-bulk")


def _format_et_display(ts: datetime | None) -> str | None:
    """Format Rinse scan-derived naive ET wall times (not UTC system timestamps)."""
    if not ts_valid(ts):
        return None
    from backend.rinse_scan_time import format_rinse_wall_et_display

    return format_rinse_wall_et_display(ts)


def _completion_date_et(completion_ts: datetime | None) -> date | None:
    if not ts_valid(completion_ts):
        return None
    from backend.business_time import completed_at_to_et_date

    return completed_at_to_et_date(completion_ts)


def _vendor_departure_purpose_sql_filter(column: str = "purpose") -> str:
    expr = _normalize_purpose_sql_expr(column)
    return (
        f"(LOCATE('received-from-vendor', {expr}) > 0 "
        f"OR LOCATE('actual-delivery', {expr}) > 0 "
        f"OR LOCATE('load-out', {expr}) > 0 "
        f"OR LOCATE('at-delivery-location', {expr}) > 0)"
    )


def _purpose_matches_vendor_departure(raw: str | None) -> bool:
    from backend.rinse_scan_purpose import scan_purpose_indicates_vendor_cycle_departed

    return scan_purpose_indicates_vendor_cycle_departed(raw)


def _vendor_cycle_departed_after_anchor(
    departure_events: Sequence[Mapping[str, Any]],
    *,
    anchor_ts: datetime,
    before: datetime,
) -> bool:
    """True when the bag left the vendor cycle after anchor and before ``before``."""
    from backend.rinse_bag_stage_bounds import event_ts, ts_valid

    for ev in departure_events:
        ts = event_ts(ev)
        if not ts_valid(ts):
            continue
        if ts <= anchor_ts or ts >= before:
            continue
        if _purpose_matches_vendor_departure(ev.get("purpose")):
            return True
    return False


def _load_vendor_departure_events_for_bags(
    cursor,
    organization_id: int,
    bag_ids: list[str],
    *,
    scanned_before: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    org = int(organization_id)
    out: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_scan_events"):
        return out
    purpose_filter = _vendor_departure_purpose_sql_filter()
    time_sql = ""
    time_args: list[Any] = []
    if scanned_before is not None:
        time_sql = " AND scanned_at_parsed < %s"
        time_args.append(scanned_before)
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = [b for b in bag_ids[i : i + chunk] if b]
        if not part:
            continue
        placeholders = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT bag_id, purpose, scanned_at_parsed, scan_index, id
            FROM rinse_bag_scan_events
            WHERE organization_id = %s
              AND UPPER(TRIM(bag_id)) IN ({placeholders})
              AND {purpose_filter}
              {time_sql}
            ORDER BY bag_id, scanned_at_parsed, scan_index, id
            """,
            (org, *part, *time_args),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            if not _purpose_matches_vendor_departure(row.get("purpose")):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid:
                out.setdefault(bid, []).append(row)
    return out


def _classify_baseline_seed_bag(
    events: Sequence[Mapping[str, Any]],
    *,
    service_type: str,
    selected_date_et: date,
    departure_events: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[str, str | None, datetime | None, datetime | None]:
    """Classify a baseline snapshot bag at selected ET day start.

    Same-day sent-to-vendor opens a fresh cycle for repeat-trip bags; see
    docs/postmortems/repeat_trip_scan_cycle_fix_2026-06-25.md.
    """
    start_of_day_et = naive_et_day_start(selected_date_et)
    end_excl = naive_et_day_end_exclusive(selected_date_et)
    today_sent_ts = _latest_sent_to_vendor_ts(
        events, on_or_after=start_of_day_et, before=end_excl
    )
    if today_sent_ts is not None:
        return DAILY_CLASS_OPEN_AT_DAY_START, None, None, today_sent_ts

    prior_day_end = naive_et_day_end_inclusive(selected_date_et - timedelta(days=1))
    anchor_ts = _latest_sent_to_vendor_ts(events, before=start_of_day_et)
    if (
        anchor_ts is not None
        and departure_events
        and _vendor_cycle_departed_after_anchor(
            departure_events,
            anchor_ts=anchor_ts,
            before=start_of_day_et,
        )
    ):
        return DAILY_CLASS_DEPARTED_BEFORE_DAY_START, None, None, anchor_ts

    status, signal, comp_ts, sent_ts, _ = _evaluate_bag_as_of(
        events,
        service_type=service_type,
        as_of_end=prior_day_end,
        anchor_ts_override=anchor_ts,
    )
    if status == AV_STATUS_COMPLETED:
        return DAILY_CLASS_COMPLETED_BEFORE_DAY_START, signal, comp_ts, sent_ts
    return DAILY_CLASS_OPEN_AT_DAY_START, None, None, sent_ts


MOD_AT_VENDOR_TOTAL = "mod_at_vendor_total"
MOD_AT_VENDOR_PENDING = "mod_at_vendor_pending"
MOD_AT_VENDOR_COMPLETED = "mod_at_vendor_completed"
MOD_AT_VENDOR_CHANGED_RUSH = "mod_at_vendor_changed_rush"
# Disappeared-between-scrapes bags awaiting operator confirmation. Part of the
# day's workload total, but NOT ordinary Pending and NOT Completed.
MOD_AT_VENDOR_IN_REVIEW = "mod_at_vendor_in_review"

AV_RUSH = "RUSH"
AV_NON_RUSH = "NON_RUSH"
AV_UNKNOWN = "UNKNOWN_REVIEW"

AV_STATUS_PENDING = "Pending"
AV_STATUS_COMPLETED = "Completed"
AV_STATUS_IN_REVIEW = "In Review"

DAILY_CLASS_OPEN_AT_DAY_START = "OPEN_AT_DAY_START"
DAILY_CLASS_COMPLETED_BEFORE_DAY_START = "COMPLETED_BEFORE_DAY_START"
DAILY_CLASS_DEPARTED_BEFORE_DAY_START = "DEPARTED_BEFORE_DAY_START"
DAILY_CLASS_COMPLETED_DURING_SELECTED_DAY = "COMPLETED_DURING_SELECTED_DAY"
DAILY_CLASS_PENDING_AS_OF_SELECTED_DAY_END_OR_NOW = "PENDING_AS_OF_SELECTED_DAY_END_OR_NOW"

CHANGED_RUSH_REASON_DAY_ADVANCE = (
    "Changed to Rush because selected ET date advanced and bag remained pending"
)
CHANGED_RUSH_REASON_EDD = (
    "Changed to Rush because EDD changed from future date to selected ET date"
)


def _parse_date(raw: Any) -> date | None:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        et = system_datetime_to_et(raw)
        return et.date() if et else raw.date()
    if raw is not None and str(raw).strip():
        try:
            return date.fromisoformat(str(raw).strip()[:10])
        except ValueError:
            return None
    return None


def _event_et_date(ts: datetime | None) -> date | None:
    """ET calendar date for Rinse scan walls stored as America/New_York naive times."""
    if not ts_valid(ts):
        return None
    if ts.tzinfo is None:
        return ts.date()
    from zoneinfo import ZoneInfo

    return ts.astimezone(ZoneInfo("America/New_York")).date()


def _normalize_service(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if text in ("WF", "WASH & FOLD", "WASH AND FOLD"):
        return "WF"
    if text in ("HD", "HANG DRY", "HANG-DRY", "HOME DELIVERY"):
        return "HD"
    if "WASH" in text and "FOLD" in text:
        return "WF"
    if ("HANG" in text and "DRY" in text) or ("HOME" in text and "DELIV" in text):
        return "HD"
    if text in ("WF", "HD"):
        return text
    return AV_UNKNOWN


def _has_today_label(texts: Sequence[str]) -> bool:
    for text in texts:
        if text and "TODAY" in str(text).upper():
            return True
    return False


def _presence_raw_json(row: Mapping[str, Any]) -> dict[str, Any]:
    import json

    rj = row.get("raw_row_json")
    if isinstance(rj, dict):
        return rj
    if isinstance(rj, str) and rj.strip():
        try:
            parsed = json.loads(rj)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _enrich_presence_delivery_meta(
    meta: Mapping[str, Any],
    live: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Backfill EDD and portal fields from live presence when snapshot/carry meta is incomplete."""
    out = dict(meta)
    if not live:
        return out
    if not _parse_date(out.get("estimated_delivery_date")):
        live_edd = live.get("estimated_delivery_date")
        if live_edd is not None:
            out["estimated_delivery_date"] = live_edd
    if not _presence_raw_json(out):
        live_raw = live.get("raw_row_json")
        if live_raw is not None:
            out["raw_row_json"] = live_raw
    for key in ("customer_name", "service_type", "rush_flag"):
        if not out.get(key) and live.get(key):
            out[key] = live.get(key)
    return out


def classify_at_vendor_rush(
    *,
    latest_edd: date | None,
    delivery_texts: Sequence[str],
    selected_date_et: date,
    pending: bool,
) -> tuple[str, str]:
    if _has_today_label(delivery_texts):
        return AV_RUSH, "Rush because delivery/date text contains TODAY"
    if latest_edd is None:
        return AV_UNKNOWN, "Unknown because EDD missing or invalid"
    if latest_edd == selected_date_et:
        return AV_RUSH, f"Rush because EDD equals selected ET date {selected_date_et.isoformat()}"
    if latest_edd < selected_date_et:
        if pending:
            return AV_RUSH, f"Rush because EDD {latest_edd.isoformat()} is before selected ET date and bag is pending"
        return AV_RUSH, f"Rush because EDD {latest_edd.isoformat()} is before selected ET date"
    if latest_edd > selected_date_et:
        return AV_NON_RUSH, f"Non-Rush because EDD {latest_edd.isoformat()} is after selected ET date"
    return AV_UNKNOWN, "Unknown review"


def _load_registry_service_types(
    cursor,
    organization_id: int,
    bag_ids: list[str],
) -> dict[str, str | None]:
    org = int(organization_id)
    out: dict[str, str | None] = {bid: None for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_registry"):
        return out
    chunk = 200
    for i in range(0, len(bag_ids), chunk):
        part = bag_ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT UPPER(TRIM(bag_id)) AS bag_id, service_type
            FROM rinse_bag_registry
            WHERE organization_id = %s AND UPPER(TRIM(bag_id)) IN ({ph})
            """,
            (org, *part),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid and row.get("service_type"):
                out[bid] = row.get("service_type")
    return out


def _load_portal_scrape_rejected_bag_ids(cursor, organization_id: int) -> set[str]:
    from backend.rinse_bag_completion import (
        COMPLETION_REJECTED,
        REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE,
    )

    org = int(organization_id)
    if not table_exists(cursor, "rinse_bag_registry"):
        return set()
    cursor.execute(
        """
        SELECT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_registry
        WHERE organization_id = %s
          AND UPPER(COALESCE(completion_status, '')) = %s
          AND completion_reason = %s
        """,
        (org, COMPLETION_REJECTED, REASON_MISSING_FROM_LATEST_PORTAL_SCRAPE),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _load_off_portal_registry_terminal_bag_ids(cursor, organization_id: int) -> set[str]:
    """Completed registry bags gone from portal and live presence.

    Used with ``_apply_off_portal_workload_row_filter`` to drop stale *pending*
    carry only; completed rows stay in Day's Load.
    """
    from backend.rinse_bag_completion import COMPLETION_COMPLETED
    from backend.rinse_off_portal_scan_refresh import (
        bag_in_portal_crawl_batch,
        get_latest_successful_crawl_batch_id,
    )

    org = int(organization_id)
    excluded = _load_portal_scrape_rejected_bag_ids(cursor, org)
    if not table_exists(cursor, "rinse_bag_registry"):
        return excluded

    batch_id = get_latest_successful_crawl_batch_id(cursor, org)
    if not batch_id:
        return excluded

    live_by_bag = _load_active_at_vendor_presence_by_bag(cursor, org)
    cursor.execute(
        """
        SELECT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_registry
        WHERE organization_id = %s
          AND UPPER(COALESCE(completion_status, '')) = %s
        """,
        (org, COMPLETION_COMPLETED),
    )
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        bid = str(row.get("bag_id") or "").strip().upper()
        if not bid or bid in live_by_bag:
            continue
        if not bag_in_portal_crawl_batch(cursor, org, int(batch_id), bid):
            excluded.add(bid)
    return excluded


# ---------------------------------------------------------------------------
# Day's Load row filter — see module docstring for the permanent definition.
# Off-portal registry-terminal IDs must NOT remove completed-today rows.
# ---------------------------------------------------------------------------


def validate_days_load_invariant(module: Mapping[str, Any]) -> None:
    """Assert Shift Monitor Day's Load accounting (permanent regression guard).

    Raises ``AssertionError`` when::

        Day's Load != Pending + Completed Today

    after all valid population exclusions have been applied.
    """
    days_load = int(
        module.get("days_load_total")
        or module.get("daily_workload_total")
        or module.get("total")
        or 0
    )
    pending = int(module.get("pending") if module.get("pending") is not None else module.get("pending_count") or 0)
    completed = int(
        module.get("completed")
        if module.get("completed") is not None
        else module.get("completed_today_count") or 0
    )
    rows = module.get("rows") or []
    assert days_load == pending + completed, (
        "Day's Load invariant violated: "
        f"days_load={days_load} pending={pending} completed={completed}"
    )
    assert days_load == len(rows), (
        f"Operational workload rows must equal pending+completed: "
        f"days_load={days_load} rows={len(rows)}"
    )
    if module.get("total_equals_pending_plus_completed") is not None:
        assert module.get("total_equals_pending_plus_completed") is True


def validate_pending_completed_disjoint(module: Mapping[str, Any]) -> None:
    """No bag may be both Completed for the current lifecycle and in WF/HD Pending."""
    pending_ids: set[str] = set()
    completed_ids: set[str] = set()
    for row in module.get("rows") or []:
        if not isinstance(row, Mapping):
            continue
        bid = str(row.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        tags = row.get("module_tags") or []
        status = str(row.get("at_vendor_status") or "")
        if MOD_AT_VENDOR_PENDING in tags or status == AV_STATUS_PENDING:
            pending_ids.add(bid)
        if (
            MOD_AT_VENDOR_COMPLETED in tags
            or status == AV_STATUS_COMPLETED
            or row.get("completed_during_et_day")
        ):
            completed_ids.add(bid)
    overlap = sorted(pending_ids & completed_ids)
    assert not overlap, (
        "Pending/Completed conflict for current lifecycle: " + ", ".join(overlap)
    )


def validate_no_scrape_rejected_operational_pending(
    module: Mapping[str, Any],
    *,
    portal_scrape_rejected_ids: set[str] | None = None,
) -> None:
    """Portal-scrape REJECTED bags must not appear as operational Pending."""
    rejected = {
        str(b).strip().upper() for b in (portal_scrape_rejected_ids or set()) if b
    }
    if not rejected:
        rejected = {
            str(b).strip().upper()
            for b in (module.get("portal_scrape_rejected_excluded") or [])
            if b
        }
    if not rejected:
        return
    bad = sorted(
        str(row.get("bag_id") or "").strip().upper()
        for row in (module.get("rows") or [])
        if isinstance(row, Mapping)
        and str(row.get("bag_id") or "").strip().upper() in rejected
        and (
            MOD_AT_VENDOR_PENDING in (row.get("module_tags") or [])
            or str(row.get("at_vendor_status") or "") == AV_STATUS_PENDING
            or row.get("off_portal_operational_pending")
        )
    )
    assert not bad, (
        "Portal-scrape rejected bags must not appear as operational Pending: "
        + ", ".join(bad)
    )


def _apply_off_portal_workload_row_filter(
    rows: list[dict[str, Any]],
    *,
    off_portal_terminal_ids: set[str],
    portal_scrape_rejected_ids: set[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Drop stale off-portal *pending* rows; keep completed in Day's Load.

    Portal-scrape-rejected bags stay excluded regardless of status (operator review).
    Completed-today bags must remain in rows when they leave the vendor portal.
    See module docstring — completion must not shrink Day's Load.
    """
    if not off_portal_terminal_ids and not portal_scrape_rejected_ids:
        return rows, {
            "off_portal_stale_pending_excluded": [],
            "portal_scrape_rejected_excluded": [],
            "off_portal_completed_retained_in_days_load": [],
        }
    kept: list[dict[str, Any]] = []
    off_portal_stale_pending_excluded: list[str] = []
    portal_scrape_rejected_excluded: list[str] = []
    off_portal_completed_retained: list[str] = []
    for row in rows:
        bid = str(row.get("bag_id") or "").strip().upper()
        if not bid:
            kept.append(row)
            continue
        if bid in portal_scrape_rejected_ids:
            portal_scrape_rejected_excluded.append(bid)
            continue
        if bid in off_portal_terminal_ids:
            tags = row.get("module_tags") or []
            if (
                MOD_AT_VENDOR_COMPLETED in tags
                or row.get("completed_during_et_day")
                or row.get("daily_classification") == DAILY_CLASS_COMPLETED_DURING_SELECTED_DAY
            ):
                off_portal_completed_retained.append(bid)
                kept.append(row)
                continue
            if MOD_AT_VENDOR_PENDING in tags:
                off_portal_stale_pending_excluded.append(bid)
                continue
        kept.append(row)
    return kept, {
        "off_portal_stale_pending_excluded": sorted(set(off_portal_stale_pending_excluded)),
        "portal_scrape_rejected_excluded": sorted(set(portal_scrape_rejected_excluded)),
        "off_portal_completed_retained_in_days_load": sorted(set(off_portal_completed_retained)),
    }


INCLUSION_CARRY_IN = "carry_in_open_at_midnight"
INCLUSION_NEW_SENT = "new_sent_to_vendor_today"
INCLUSION_CLEAN_SCRAPE_SEED = "clean_veewash_scrape_seed"
INCLUSION_POST_BASELINE_SENT = "post_baseline_sent_to_vendor"
INCLUSION_DAILY_BASELINE_SEED = "daily_baseline_scrape_seed"
INCLUSION_SAME_DAY_SENT = "same_day_sent_to_vendor"
INCLUSION_SAME_DAY_SCRAPE = "same_day_scrape_arrival"

DAILY_METRICS_STATUS_OK = "OK"
DAILY_METRICS_STATUS_INCOMPLETE_BASELINE = "INCOMPLETE_BASELINE_SNAPSHOT"
DAILY_METRICS_UI_WARNING = (
    "Historical baseline incomplete — daily totals may be understated or duplicated."
)
DAILY_METRICS_STATUS_STALE_PRESENCE = "STALE_PRESENCE"
DAILY_METRICS_STALE_PRESENCE_UI_WARNING = (
    "At Vendor presence snapshot is stale — daily workload uses baseline carry-in only until the next successful sync."
)


def _build_daily_metrics_reliability(
    *,
    baseline_seed_incomplete: bool,
    baseline_seed_original_row_count: int,
    baseline_seed_query_row_count: int,
) -> dict[str, Any]:
    if baseline_seed_incomplete:
        return {
            "daily_metrics_reliable": False,
            "daily_metrics_status": DAILY_METRICS_STATUS_INCOMPLETE_BASELINE,
            "daily_metrics_warning": (
                f"Daily baseline snapshot is incomplete: "
                f"{baseline_seed_query_row_count} of {baseline_seed_original_row_count} rows available."
            ),
            "daily_metrics_ui_warning": DAILY_METRICS_UI_WARNING,
        }
    return {
        "daily_metrics_reliable": True,
        "daily_metrics_status": DAILY_METRICS_STATUS_OK,
        "daily_metrics_warning": None,
        "daily_metrics_ui_warning": None,
    }


def _evaluation_as_of_end(selected_date_et: date) -> datetime:
    """Past ET days through 23:59:59; today ET through current clock (capped at day end)."""
    day_end = naive_et_day_end_inclusive(selected_date_et)
    now_et = system_datetime_to_et(naive_system_utc(datetime.utcnow()))
    if now_et is None:
        return day_end
    now_naive = now_et.replace(tzinfo=None)
    if now_naive.date() != selected_date_et:
        return day_end
    return min(now_naive, day_end)


def _load_carry_in_open_at_midnight_bag_ids(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    new_sent_scan_ids: set[str] | None = None,
    sent_before_ids: set[str] | None = None,
) -> tuple[set[str], list[str], dict[str, list[dict[str, Any]]]]:
    """
    Bags sent-to-vendor before selected ET midnight and not completed before midnight.
    Loads purpose-filtered pre-midnight events for sent-before candidates only.
    Returns pre-midnight events for reuse when building final rows.
    """
    org = int(organization_id)
    start = naive_et_day_start(selected_date_et)
    prior_day_end = naive_et_day_end_inclusive(selected_date_et - timedelta(days=1))
    new_sent = new_sent_scan_ids or set()
    empty_events: dict[str, list[dict[str, Any]]] = {}
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set(), [], empty_events

    candidates = sent_before_ids
    if candidates is None:
        candidates = _load_sent_to_vendor_bag_ids_before_et_day(
            cursor, org, selected_date_et=selected_date_et
        )
    if not candidates:
        return set(), [], empty_events

    registry_service = _load_registry_service_types(cursor, org, sorted(candidates))
    events_by_bag = _load_at_vendor_scan_events_for_bags(
        cursor,
        org,
        sorted(candidates),
        scanned_before=start,
    )
    departure_by_bag = _load_vendor_departure_events_for_bags(
        cursor,
        org,
        sorted(candidates),
        scanned_before=start,
    )

    carry_in: set[str] = set()
    excluded: list[str] = []
    for bid in candidates:
        svc = _normalize_service(registry_service.get(bid))
        midnight_anchor = _latest_sent_to_vendor_ts(
            events_by_bag.get(bid) or [],
            before=start,
        )
        if (
            midnight_anchor is not None
            and _vendor_cycle_departed_after_anchor(
                departure_by_bag.get(bid) or [],
                anchor_ts=midnight_anchor,
                before=start,
            )
        ):
            excluded.append(bid)
            continue
        if midnight_anchor is not None:
            status, _, _, _, _ = _evaluate_bag_as_of(
                events_by_bag.get(bid) or [],
                service_type=svc,
                as_of_end=prior_day_end,
                anchor_ts_override=midnight_anchor,
            )
        else:
            status = _bag_status_as_of(
                events_by_bag.get(bid) or [],
                service_type=svc,
                as_of_end=prior_day_end,
            )
        if status == AV_STATUS_COMPLETED:
            if bid not in new_sent:
                excluded.append(bid)
            continue
        carry_in.add(bid)
    return carry_in, excluded, events_by_bag


def _load_bag_organization_ownership(
    cursor,
    bag_ids: list[str],
) -> dict[str, set[int]]:
    """Org IDs that own a bag per registry, scan events, and staging (not presence)."""
    out: dict[str, set[int]] = {bid: set() for bid in bag_ids if bid}
    if not bag_ids:
        return out
    chunk = 1000
    parts: list[str] = []
    args: list[Any] = []

    if table_exists(cursor, "rinse_bag_registry"):
        parts.append(
            """
            SELECT UPPER(TRIM(bag_id)) AS bag_id, organization_id
            FROM rinse_bag_registry
            WHERE UPPER(TRIM(bag_id)) IN ({ph})
            """
        )
    if table_exists(cursor, "rinse_bag_scan_events"):
        parts.append(
            """
            SELECT UPPER(TRIM(bag_id)) AS bag_id, organization_id
            FROM rinse_bag_scan_events
            WHERE UPPER(TRIM(bag_id)) IN ({ph})
            GROUP BY UPPER(TRIM(bag_id)), organization_id
            """
        )
    if table_exists(cursor, "orders_staging") and table_has_column(cursor, "orders_staging", "ticket_id"):
        if table_has_column(cursor, "orders_staging", "organization_id"):
            parts.append(
                """
                SELECT UPPER(TRIM(ticket_id)) AS bag_id, organization_id
                FROM orders_staging
                WHERE UPPER(TRIM(ticket_id)) IN ({ph})
                GROUP BY UPPER(TRIM(ticket_id)), organization_id
                """
            )

    if not parts:
        return out

    for i in range(0, len(bag_ids), chunk):
        part = bag_ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        union_sql = " UNION ALL ".join(p.replace("{ph}", ph) for p in parts)
        cursor.execute(union_sql, tuple(part * len(parts)))
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            oid = row.get("organization_id")
            if bid in out and oid is not None:
                out[bid].add(int(oid))
    return out


def _configured_washpro_org_ids() -> set[int]:
    from backend.rinse_vendor_config import _parse_id_set

    return _parse_id_set(os.getenv("RINSE_WASHPRO_ORG_IDS") or "1") or {1}


def _configured_veewash_org_ids() -> set[int]:
    from backend.rinse_vendor_config import _parse_id_set

    return _parse_id_set(os.getenv("RINSE_VEEWASH_ORG_IDS") or "3") or {3}


def _load_registry_created_at_by_org(
    cursor,
    bag_ids: list[str],
) -> dict[str, dict[int, datetime]]:
    """Earliest rinse_bag_registry.created_at per (bag_id, organization_id)."""
    out: dict[str, dict[int, datetime]] = {bid: {} for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_registry"):
        return out
    if not table_has_column(cursor, "rinse_bag_registry", "created_at"):
        return out
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = bag_ids[i : i + chunk]
        ph = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT UPPER(TRIM(bag_id)) AS bag_id, organization_id, MIN(created_at) AS created_at
            FROM rinse_bag_registry
            WHERE UPPER(TRIM(bag_id)) IN ({ph})
            GROUP BY UPPER(TRIM(bag_id)), organization_id
            """,
            tuple(part),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            oid = row.get("organization_id")
            created = row.get("created_at")
            if bid in out and oid is not None and isinstance(created, datetime):
                out[bid][int(oid)] = created
    return out


def _is_washpro_canonical_for_veewash_presence(
    *,
    veewash_org: int,
    owner_orgs: set[int],
    registry_created: Mapping[int, datetime],
    washpro_orgs: set[int],
) -> tuple[bool, str | None]:
    """
    True when a bag must not be activated in VeeWash presence.

    Covers Washpro-only ownership and dual-registry rows where Washpro registry
    predates the VeeWash registry (portal scrape / import contamination).
    """
    wp_owners = owner_orgs & washpro_orgs
    if not wp_owners:
        return False, None
    if veewash_org not in owner_orgs:
        return True, "cross_org_washpro_owned"
    vee_created = registry_created.get(veewash_org)
    wp_created = [
        registry_created[o]
        for o in wp_owners
        if isinstance(registry_created.get(o), datetime)
    ]
    if not wp_created:
        return False, None
    earliest_wp = min(wp_created)
    if vee_created is None:
        return True, "cross_org_washpro_owned"
    if earliest_wp < vee_created:
        return True, "cross_org_washpro_canonical_registry"
    return False, None


def filter_veewash_presence_cross_org_bags(
    cursor,
    organization_id: int,
    bag_ids: set[str],
) -> tuple[set[str], list[dict[str, Any]]]:
    """
    Presence-scrape guard: block VeeWash activation for Washpro-canonical bags.
    """
    org = int(organization_id)
    veewash_orgs = _configured_veewash_org_ids()
    if org not in veewash_orgs or not bag_ids:
        return set(bag_ids), []
    washpro_orgs = _configured_washpro_org_ids()
    sorted_ids = sorted(bag_ids)
    ownership = _load_bag_organization_ownership(cursor, sorted_ids)
    registry_created = _load_registry_created_at_by_org(cursor, sorted_ids)
    kept: set[str] = set()
    excluded: list[dict[str, Any]] = []
    for bid in sorted_ids:
        owner_orgs = ownership.get(bid) or set()
        reg = registry_created.get(bid) or {}
        reject, reason = _is_washpro_canonical_for_veewash_presence(
            veewash_org=org,
            owner_orgs=owner_orgs,
            registry_created=reg,
            washpro_orgs=washpro_orgs,
        )
        if reject:
            excluded.append(
                {
                    "bag_id": bid,
                    "owner_organization_ids": sorted(owner_orgs),
                    "washpro_registry_orgs": sorted(owner_orgs & washpro_orgs),
                    "reason": reason or "cross_org_washpro_owned",
                }
            )
            continue
        kept.add(bid)
    return kept, excluded


def _filter_cross_org_contaminated_bags(
    cursor,
    organization_id: int,
    bag_ids: set[str],
) -> tuple[set[str], list[dict[str, Any]]]:
    """
    Drop bags whose registry/scan/staging ownership is exclusively another org.
    Prevents Washpro rows scraped into VeeWash presence from entering At Vendor.
    """
    org = int(organization_id)
    if not bag_ids:
        return set(), []
    ownership = _load_bag_organization_ownership(cursor, sorted(bag_ids))
    kept: set[str] = set()
    excluded: list[dict[str, Any]] = []
    for bid in sorted(bag_ids):
        owner_orgs = ownership.get(bid) or set()
        if owner_orgs and org not in owner_orgs:
            excluded.append(
                {
                    "bag_id": bid,
                    "owner_organization_ids": sorted(owner_orgs),
                    "reason": "Bag owned by another organization in registry/scans/staging",
                }
            )
            continue
        kept.add(bid)
    return kept, excluded


def _bag_status_as_of(
    events: Sequence[Mapping[str, Any]],
    *,
    service_type: str,
    as_of_end: datetime,
) -> str:
    status, _, _, _, _ = _evaluate_bag_as_of(events, service_type=service_type, as_of_end=as_of_end)
    return status


def _load_sent_to_vendor_bag_id_sets_for_et_day(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> tuple[set[str], set[str]]:
    """Return (sent_before_midnight_ids, sent_during_day_ids) in one SQL round trip."""
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set(), set()
    start = naive_et_day_start(selected_date_et)
    end_excl = naive_et_day_end_exclusive(selected_date_et)
    org = int(organization_id)
    purpose_expr = _normalize_purpose_sql_expr()
    cursor.execute(
        f"""
        SELECT UPPER(TRIM(bag_id)) AS bag_id,
               MAX(CASE WHEN scanned_at_parsed < %s THEN 1 ELSE 0 END) AS sent_before,
               MAX(CASE WHEN scanned_at_parsed >= %s AND scanned_at_parsed < %s THEN 1 ELSE 0 END) AS sent_during
        FROM rinse_bag_scan_events
        WHERE organization_id = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND scanned_at_parsed IS NOT NULL
          AND LOCATE('sent-to-vendor', {purpose_expr}) > 0
        GROUP BY UPPER(TRIM(bag_id))
        """,
        (start, start, end_excl, org),
    )
    before: set[str] = set()
    during: set[str] = set()
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        bid = str(row.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        if int(row.get("sent_before") or 0):
            before.add(bid)
        if int(row.get("sent_during") or 0):
            during.add(bid)
    return before, during


def _load_sent_to_vendor_bag_ids_before_et_day(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> set[str]:
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set()
    start = naive_et_day_start(selected_date_et)
    org = int(organization_id)
    purpose_expr = _normalize_purpose_sql_expr()
    cursor.execute(
        f"""
        SELECT DISTINCT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_scan_events
        WHERE organization_id = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND scanned_at_parsed IS NOT NULL
          AND scanned_at_parsed < %s
          AND LOCATE('sent-to-vendor', {purpose_expr}) > 0
        """,
        (org, start),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _load_sent_to_vendor_bag_ids_during_et_day(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> set[str]:
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set()
    start = naive_et_day_start(selected_date_et)
    end_excl = naive_et_day_end_exclusive(selected_date_et)
    org = int(organization_id)
    purpose_expr = _normalize_purpose_sql_expr()
    cursor.execute(
        f"""
        SELECT DISTINCT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_scan_events
        WHERE organization_id = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND scanned_at_parsed IS NOT NULL
          AND scanned_at_parsed >= %s
          AND scanned_at_parsed < %s
          AND LOCATE('sent-to-vendor', {purpose_expr}) > 0
        """,
        (org, start, end_excl),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _load_presence_carry_in_candidates(
    cursor,
    organization_id: int,
    *,
    start_of_day_et: datetime,
) -> list[dict[str, Any]]:
    """Bags seen at_vendor before midnight that were still on portal during selected ET day."""
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR

    org = int(organization_id)
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return []
    has_status_first = table_has_column(cursor, "rinse_cleaner_ticket_presence", "portal_status_first_seen_at")
    first_seen_expr = (
        "COALESCE(portal_status_first_seen_at, first_seen_at)"
        if has_status_first
        else "first_seen_at"
    )
    cursor.execute(
        f"""
        SELECT bag_id, portal_status, customer_name, estimated_delivery_date,
               service_type, raw_row_json, active, last_seen_at, first_seen_at
               {", portal_status_first_seen_at" if has_status_first else ""}
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s
          AND portal_status = %s
          AND {first_seen_expr} < %s
          AND last_seen_at >= %s
        ORDER BY UPPER(TRIM(bag_id))
        """,
        (org, PORTAL_STATUS_AT_VENDOR, start_of_day_et, start_of_day_et),
    )
    out: list[dict[str, Any]] = []
    for raw in cursor.fetchall() or []:
        if not isinstance(raw, dict):
            continue
        bid = str(raw.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        out.append(dict(raw, bag_id=bid))
    return out


def _load_at_vendor_bag_ids_seen_during_et_day(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> set[str]:
    """Bag IDs with at_vendor presence activity during the selected ET day (active or since deactivated)."""
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR

    org = int(organization_id)
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return set()
    day_start = naive_et_day_start(selected_date_et)
    day_end = naive_et_day_end_inclusive(selected_date_et)
    cursor.execute(
        """
        SELECT DISTINCT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s
          AND portal_status = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND last_seen_at >= %s
          AND last_seen_at <= %s
        """,
        (org, PORTAL_STATUS_AT_VENDOR, day_start, day_end),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _load_active_at_vendor_presence_by_bag(
    cursor,
    organization_id: int,
) -> dict[str, dict[str, Any]]:
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR
    from backend.rinse_current_facility_snapshot import portal_at_vendor_yet_to_process

    org = int(organization_id)
    out: dict[str, dict[str, Any]] = {}
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return out
    cursor.execute(
        """
        SELECT bag_id, portal_status, customer_name, estimated_delivery_date,
               service_type, raw_row_json, active, last_seen_at
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s AND active = 1 AND portal_status = %s
        """,
        (org, PORTAL_STATUS_AT_VENDOR),
    )
    for raw in cursor.fetchall() or []:
        if not isinstance(raw, dict):
            continue
        bid = str(raw.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        out[bid] = {
            "bag_id": bid,
            "customer_name": raw.get("customer_name"),
            "service_type": raw.get("service_type"),
            "estimated_delivery_date": raw.get("estimated_delivery_date"),
            "raw_row_json": raw.get("raw_row_json"),
            "delivery_source": "presence",
            "portal_status": PORTAL_STATUS_AT_VENDOR,
            "active_presence": True,
            "portal_yet_to_process": portal_at_vendor_yet_to_process(raw),
        }
    return out


def _load_scrape_batch_presence_by_bag(
    cursor,
    organization_id: int,
    *,
    source_batch_id: str,
    active_only: bool = True,
) -> dict[str, dict[str, Any]]:
    """at_vendor presence rows from a specific scrape batch."""
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR
    from backend.rinse_current_facility_snapshot import portal_at_vendor_yet_to_process
    from backend.rinse_shift_monitor_baseline import is_contaminated_presence_batch

    org = int(organization_id)
    batch_id = str(source_batch_id or "").strip()
    out: dict[str, dict[str, Any]] = {}
    if not batch_id or is_contaminated_presence_batch(batch_id):
        return out
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return out
    active_clause = " AND active = 1" if active_only else ""
    cursor.execute(
        f"""
        SELECT bag_id, portal_status, customer_name, estimated_delivery_date,
               service_type, raw_row_json, active, last_seen_at, source_batch_id
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s AND portal_status = %s{active_clause}
          AND source_batch_id = %s
        ORDER BY UPPER(TRIM(bag_id))
        """,
        (org, PORTAL_STATUS_AT_VENDOR, batch_id),
    )
    for raw in cursor.fetchall() or []:
        if not isinstance(raw, dict):
            continue
        bid = str(raw.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        out[bid] = {
            "bag_id": bid,
            "customer_name": raw.get("customer_name"),
            "service_type": raw.get("service_type"),
            "estimated_delivery_date": raw.get("estimated_delivery_date"),
            "raw_row_json": raw.get("raw_row_json"),
            "delivery_source": "presence",
            "portal_status": PORTAL_STATUS_AT_VENDOR,
            "active_presence": bool(raw.get("active")),
            "portal_yet_to_process": portal_at_vendor_yet_to_process(raw),
            "source_batch_id": raw.get("source_batch_id"),
        }
    return out


def _load_clean_scrape_seed_presence_by_bag(
    cursor,
    organization_id: int,
    *,
    source_batch_id: str,
) -> dict[str, dict[str, Any]]:
    """Active at_vendor presence rows from the approved clean VeeWash scrape batch."""
    return _load_scrape_batch_presence_by_bag(
        cursor, organization_id, source_batch_id=source_batch_id, active_only=True
    )


def _load_same_day_scrape_arrival_bag_ids(
    cursor,
    organization_id: int,
    *,
    day_start_et: datetime,
    eval_end: datetime,
    exclude_run_id: int | None,
    exclude_batch_id: str | None,
    seed_ids: set[str],
) -> tuple[set[str], dict[str, dict[str, Any]]]:
    from backend.rinse_shift_monitor_baseline import list_clean_at_vendor_scrapes_finished_in_window

    org = int(organization_id)
    arrival_ids: set[str] = set()
    meta_by_bag: dict[str, dict[str, Any]] = {}
    exclude_batch = str(exclude_batch_id or "").strip()
    for run in list_clean_at_vendor_scrapes_finished_in_window(
        cursor,
        org,
        start_exclusive=day_start_et,
        end_inclusive=eval_end,
        exclude_run_id=exclude_run_id,
    ):
        batch_id = str(run.get("source_batch_id") or "").strip()
        if not batch_id or batch_id == exclude_batch:
            continue
        batch_rows = _load_scrape_batch_presence_by_bag(
            cursor, org, source_batch_id=batch_id, active_only=False
        )
        for bid, row in batch_rows.items():
            if bid in seed_ids or bid in arrival_ids:
                continue
            arrival_ids.add(bid)
            meta_by_bag[bid] = row
    return arrival_ids, meta_by_bag


def _load_post_baseline_sent_to_vendor_bag_ids(
    cursor,
    organization_id: int,
    *,
    baseline_start_naive_et: datetime,
    through_end: datetime,
) -> set[str]:
    """Bags with sent-to-vendor scan on/after baseline through selected-day end."""
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set()
    org = int(organization_id)
    purpose_expr = _normalize_purpose_sql_expr()
    cursor.execute(
        f"""
        SELECT DISTINCT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_scan_events
        WHERE organization_id = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND scanned_at_parsed IS NOT NULL
          AND scanned_at_parsed >= %s
          AND scanned_at_parsed <= %s
          AND LOCATE('sent-to-vendor', {purpose_expr}) > 0
        """,
        (org, baseline_start_naive_et, through_end),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _count_contaminated_active_presence_rows(cursor, organization_id: int) -> int:
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR
    from backend.rinse_shift_monitor_baseline import is_contaminated_presence_batch

    org = int(organization_id)
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        return 0
    cursor.execute(
        """
        SELECT source_batch_id
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s AND portal_status = %s AND active = 1
        """,
        (org, PORTAL_STATUS_AT_VENDOR),
    )
    count = 0
    for row in cursor.fetchall() or []:
        if isinstance(row, dict) and is_contaminated_presence_batch(row.get("source_batch_id")):
            count += 1
    return count


def _load_baseline_gated_at_vendor_population(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    baseline_ctx: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Daily ET At Vendor population:
      baseline scrape seed (midnight baseline rule)
      + same-day sent-to-vendor arrivals
      + same-day scrape arrivals not already in seed.
    """
    from backend.rinse_cleaner_ticket_presence import (
        PORTAL_STATUS_AT_VENDOR,
        backfill_presence_run_snapshot_from_live_batch,
        count_presence_run_snapshot_rows,
        load_presence_run_snapshot_by_bag,
    )
    from backend.rinse_shift_monitor_baseline import (
        _format_presence_scrape_timestamps,
        _presence_run_finished_naive_et,
        select_daily_at_vendor_baseline_scrape,
    )

    org = int(organization_id)
    start_of_day_et = naive_et_day_start(selected_date_et)
    end_of_day_et = naive_et_day_end_inclusive(selected_date_et)
    eval_end = _evaluation_as_of_end(selected_date_et)

    baseline_run, baseline_selection_type = select_daily_at_vendor_baseline_scrape(
        cursor, org, selected_date_et
    )
    if not baseline_run:
        return [], {
            "available": False,
            "reason": "No clean VeeWash at_vendor presence scrape available for selected ET day",
            "start_of_day_et": start_of_day_et.isoformat(),
            "end_of_day_et": end_of_day_et.isoformat(),
            "day_start_et": start_of_day_et.isoformat(),
            "day_end_et": end_of_day_et.isoformat(),
        }

    source_batch_id = str(baseline_run.get("source_batch_id") or "").strip()
    baseline_run_id = int(baseline_run.get("id") or 0) or None
    baseline_finished = _presence_run_finished_naive_et(baseline_run)
    baseline_ts = _format_presence_scrape_timestamps(
        baseline_run, field_prefix="baseline_scrape"
    )
    baseline_seed_original_row_count = int(baseline_run.get("rows_found") or 0)

    seed_by_bag = load_presence_run_snapshot_by_bag(
        cursor, org, presence_run_id=int(baseline_run_id or 0)
    )
    baseline_seed_query_row_count = count_presence_run_snapshot_rows(
        cursor, org, presence_run_id=int(baseline_run_id or 0)
    )
    if baseline_seed_query_row_count == 0 and baseline_run_id:
        backfill_presence_run_snapshot_from_live_batch(
            cursor,
            org,
            presence_run_id=baseline_run_id,
            source_batch_id=source_batch_id,
            portal_status=PORTAL_STATUS_AT_VENDOR,
            rinse_vendor=str(baseline_run.get("rinse_vendor") or "").strip().lower() or None,
        )
        seed_by_bag = load_presence_run_snapshot_by_bag(
            cursor, org, presence_run_id=baseline_run_id
        )
        baseline_seed_query_row_count = count_presence_run_snapshot_rows(
            cursor, org, presence_run_id=baseline_run_id
        )
    if baseline_seed_query_row_count == 0:
        seed_by_bag = _load_scrape_batch_presence_by_bag(
            cursor, org, source_batch_id=source_batch_id, active_only=False
        )
        baseline_seed_query_row_count = len(seed_by_bag)
        baseline_seed_source = "live_batch_fallback"
    else:
        baseline_seed_source = "presence_run_snapshot"
        live_active = _load_active_at_vendor_presence_by_bag(cursor, org)
        for bid, seed in seed_by_bag.items():
            seed["active_presence"] = bid in live_active
            if bid in live_active and live_active[bid].get("portal_yet_to_process") is not None:
                seed["portal_yet_to_process"] = live_active[bid].get("portal_yet_to_process")

    baseline_seed_incomplete = (
        baseline_seed_original_row_count > 0
        and baseline_seed_query_row_count < baseline_seed_original_row_count
    )
    seed_ids = set(seed_by_bag.keys())
    live_by_bag = _load_active_at_vendor_presence_by_bag(cursor, org)

    for bid, pres in live_by_bag.items():
        if pres.get("portal_yet_to_process") is None and bid in seed_by_bag:
            pres["portal_yet_to_process"] = seed_by_bag[bid].get("portal_yet_to_process")

    _, same_day_sent_raw = _load_sent_to_vendor_bag_id_sets_for_et_day(
        cursor, org, selected_date_et=selected_date_et
    )
    same_day_sent_ids = same_day_sent_raw - seed_ids

    scrape_arrival_ids, scrape_arrival_meta = _load_same_day_scrape_arrival_bag_ids(
        cursor,
        org,
        day_start_et=start_of_day_et,
        eval_end=eval_end,
        exclude_run_id=baseline_run_id,
        exclude_batch_id=source_batch_id,
        seed_ids=seed_ids,
    )
    scrape_arrival_candidates = scrape_arrival_ids - seed_ids
    scrape_arrival_ids = scrape_arrival_candidates - same_day_sent_ids

    day_at_vendor_ids = _load_at_vendor_bag_ids_seen_during_et_day(
        cursor, org, selected_date_et=selected_date_et
    )
    at_vendor_evidence_ids = day_at_vendor_ids | set(live_by_bag.keys())
    evidenced_same_day_sent_ids = same_day_sent_ids & at_vendor_evidence_ids
    scan_only_sent_ids = same_day_sent_ids - at_vendor_evidence_ids

    population_ids = seed_ids | evidenced_same_day_sent_ids | scrape_arrival_ids | day_at_vendor_ids
    cross_org_candidates = set(population_ids) | set(live_by_bag.keys())
    kept_ids, cross_org_excluded = _filter_cross_org_contaminated_bags(
        cursor, org, cross_org_candidates
    )
    population_ids = kept_ids & population_ids
    seed_ids &= population_ids
    evidenced_same_day_sent_ids &= population_ids
    scrape_arrival_ids &= population_ids
    same_day_sent_ids = evidenced_same_day_sent_ids
    scan_only_arrivals_blocked_count = len(
        scan_only_sent_ids | (scrape_arrival_candidates - population_ids)
    )

    from backend.rinse_presence_sync_status import evaluate_at_vendor_presence_freshness

    presence_fresh, presence_stale_reason, latest_presence_run = evaluate_at_vendor_presence_freshness(
        cursor, org
    )
    if not presence_fresh:
        scan_only_arrivals_blocked_count = len(same_day_sent_raw - seed_ids) + len(
            scrape_arrival_candidates
        )
        same_day_sent_ids = set()
        evidenced_same_day_sent_ids = set()
        scrape_arrival_ids = set()
        population_ids = seed_ids & kept_ids

    live_presence_ids = kept_ids & set(live_by_bag.keys())
    current_live_vendor_home_total = len(live_presence_ids)
    from backend.rinse_current_facility_snapshot import summarize_portal_snapshot_yet_to_process

    live_presence_rows = [live_by_bag[bid] for bid in sorted(live_presence_ids) if bid in live_by_bag]
    portal_ytp_meta = summarize_portal_snapshot_yet_to_process(live_presence_rows)
    portal_snapshot_yet_to_process = portal_ytp_meta.get("portal_snapshot_yet_to_process")

    registry_service = _load_registry_service_types(cursor, org, sorted(population_ids))
    meta_by_bag = _load_delivery_meta(cursor, org, sorted(population_ids))

    population: list[dict[str, Any]] = []
    for bid in sorted(population_ids):
        tags: list[str] = []
        if bid in seed_ids:
            tags.append(INCLUSION_DAILY_BASELINE_SEED)
        if bid in same_day_sent_ids:
            tags.append(INCLUSION_SAME_DAY_SENT)
        if bid in scrape_arrival_ids:
            tags.append(INCLUSION_SAME_DAY_SCRAPE)
        inclusion = "+".join(tags) if tags else INCLUSION_DAILY_BASELINE_SEED
        if len(tags) > 1:
            inclusion_reason = "Daily baseline seed plus same-day At Vendor arrival"
        elif bid in seed_ids:
            inclusion_reason = "Start-of-day carry-in from daily baseline at_vendor scrape seed"
        elif bid in same_day_sent_ids:
            inclusion_reason = "Same-day sent-to-vendor arrival during selected ET day"
        else:
            inclusion_reason = "Same-day at_vendor scrape arrival during selected ET day"

        meta = dict(meta_by_bag.get(bid) or {"bag_id": bid})
        if bid in seed_by_bag:
            meta = {**meta, **seed_by_bag[bid]}
        elif bid in scrape_arrival_meta:
            meta = {**meta, **scrape_arrival_meta[bid]}
        elif not meta.get("service_type") and registry_service.get(bid):
            meta["service_type"] = registry_service.get(bid)
        if bid in live_by_bag:
            meta = _enrich_presence_delivery_meta(meta, live_by_bag[bid])
        meta.setdefault("active_presence", bid in live_by_bag)

        population.append(
            {
                **meta,
                "bag_id": bid,
                "population_inclusion": inclusion,
                "inclusion_reason": inclusion_reason,
                "currently_on_vendor_home": bid in live_by_bag,
            }
        )
    contaminated_excluded = _count_contaminated_active_presence_rows(cursor, org)
    start_of_day_carry_in_count = len(seed_ids)
    same_day_arrivals_count = len(same_day_sent_ids | scrape_arrival_ids)
    daily_metrics = _build_daily_metrics_reliability(
        baseline_seed_incomplete=baseline_seed_incomplete,
        baseline_seed_original_row_count=baseline_seed_original_row_count,
        baseline_seed_query_row_count=baseline_seed_query_row_count,
    )
    if not presence_fresh:
        daily_metrics = {
            "daily_metrics_reliable": False,
            "daily_metrics_status": DAILY_METRICS_STATUS_STALE_PRESENCE,
            "daily_metrics_warning": presence_stale_reason,
            "daily_metrics_ui_warning": DAILY_METRICS_STALE_PRESENCE_UI_WARNING,
        }

    return population, {
        "available": True,
        "reason": None,
        "selected_date_et": selected_date_et.isoformat(),
        "day_start_et": start_of_day_et.isoformat(),
        "day_end_et": end_of_day_et.isoformat(),
        "start_of_day_et": start_of_day_et.isoformat(),
        "end_of_day_et": end_of_day_et.isoformat(),
        "evaluated_as_of_et": eval_end.isoformat(),
        "baseline_scrape_run_id": baseline_run_id,
        "baseline_source_batch_id": source_batch_id,
        "baseline_scrape_finished_at_et": baseline_ts.get("baseline_scrape_et"),
        "baseline_scrape_finished_at_utc": baseline_ts.get("baseline_scrape_utc"),
        "baseline_scrape_finished_at_db_naive": baseline_ts.get("baseline_scrape_db_naive"),
        "baseline_selection_type": baseline_selection_type,
        "baseline_seed_original_row_count": baseline_seed_original_row_count,
        "baseline_seed_query_row_count": baseline_seed_query_row_count,
        "baseline_seed_source": baseline_seed_source,
        "baseline_seed_incomplete": baseline_seed_incomplete,
        **daily_metrics,
        "population_source": "clean_veewash_daily_et",
        "latest_at_vendor_presence_run_id": (
            latest_presence_run.get("id") if isinstance(latest_presence_run, dict) else None
        ),
        "at_vendor_presence_stale": not presence_fresh,
        "at_vendor_stale_reason": presence_stale_reason,
        "scan_only_arrivals_blocked_count": scan_only_arrivals_blocked_count,
        "current_portal_snapshot_total": current_live_vendor_home_total,
        "portal_snapshot_yet_to_process": portal_snapshot_yet_to_process,
        "portal_snapshot_yet_to_process_reliable": portal_ytp_meta.get(
            "portal_snapshot_yet_to_process_reliable"
        ),
        "portal_snapshot_yet_to_process_source": portal_ytp_meta.get(
            "portal_snapshot_yet_to_process_source"
        ),
        "baseline_snapshot_bag_ids": sorted(seed_ids),
        "same_day_arrival_bag_ids": sorted(same_day_sent_ids | scrape_arrival_ids),
        "start_of_day_carry_in_count": start_of_day_carry_in_count,
        "same_day_arrivals_count": same_day_arrivals_count,
        "same_day_arrivals_from_sent_to_vendor_count": len(same_day_sent_ids),
        "same_day_arrivals_from_scrape_count": len(scrape_arrival_ids),
        "selected_day_at_vendor_total": len(population_ids),
        "clean_scrape_seed_count": start_of_day_carry_in_count,
        "post_baseline_sent_count": len(same_day_sent_ids),
        "post_baseline_sent_total_count": len(same_day_sent_ids),
        "carry_in_open_at_midnight_count": start_of_day_carry_in_count,
        "new_sent_to_vendor_today_count": len(same_day_sent_ids),
        "portal_live_supplement_count": len(scrape_arrival_ids),
        "new_during_selected_day_count": same_day_arrivals_count,
        "overlap_carry_in_and_new_sent_count": len(seed_ids & same_day_sent_ids),
        "pre_baseline_carry_in_excluded_count": None,
        "contaminated_presence_rows_excluded_count": contaminated_excluded,
        "cross_org_excluded_bags": cross_org_excluded,
        "cross_org_excluded_from_live_presence": [
            entry
            for entry in cross_org_excluded
            if str(entry.get("bag_id") or "").strip().upper() in seed_by_bag
        ],
        "current_live_vendor_home_total": current_live_vendor_home_total,
        "scope": "clean_veewash_daily_et",
        "population_source": "clean_veewash_daily_et",
        "uses_clean_veewash_baseline": True,
    }


def _load_selected_day_at_vendor_population(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Cumulative selected ET-day At Vendor population:
      carry-in open at 12:00 AM ET (not completed before midnight)
      + new sent-to-vendor during selected ET day.
    """
    org = int(organization_id)
    start_of_day_et = naive_et_day_start(selected_date_et)
    end_of_day_et = naive_et_day_end_inclusive(selected_date_et)
    prior_day_end = naive_et_day_end_inclusive(selected_date_et - timedelta(days=1))

    live_presence_by_bag = _load_active_at_vendor_presence_by_bag(cursor, org)

    has_scans = table_exists(cursor, "rinse_bag_scan_events")
    has_presence = table_exists(cursor, "rinse_cleaner_ticket_presence")
    if not has_scans and not has_presence:
        return [], {
            "available": False,
            "reason": "Scan events and cleaner-ticket presence tables unavailable",
            "start_of_day_et": start_of_day_et.isoformat(),
            "end_of_day_et": end_of_day_et.isoformat(),
            "current_live_vendor_home_total": len(live_presence_by_bag),
        }

    sent_before_ids: set[str] = set()
    new_sent_scan_ids: set[str] = set()
    if has_scans:
        sent_before_ids, new_sent_scan_ids = _load_sent_to_vendor_bag_id_sets_for_et_day(
            cursor, org, selected_date_et=selected_date_et
        )
    presence_carry_rows = (
        _load_presence_carry_in_candidates(cursor, org, start_of_day_et=start_of_day_et)
        if has_presence
        else []
    )
    presence_carry_by_bag = {r["bag_id"]: r for r in presence_carry_rows}

    carry_in_ids: set[str] = set()
    excluded_completed_before_midnight: list[str] = []
    carry_in_pre_midnight_events: dict[str, list[dict[str, Any]]] = {}
    if has_scans:
        carry_in_ids, excluded_completed_before_midnight, carry_in_pre_midnight_events = (
            _load_carry_in_open_at_midnight_bag_ids(
                cursor,
                org,
                selected_date_et=selected_date_et,
                new_sent_scan_ids=new_sent_scan_ids,
                sent_before_ids=sent_before_ids,
            )
        )

    excluded_before_midnight_ids = set(excluded_completed_before_midnight)
    for bid, pres in presence_carry_by_bag.items():
        if (
            bid in carry_in_ids
            or bid in new_sent_scan_ids
            or bid in excluded_before_midnight_ids
        ):
            continue
        carry_in_ids.add(bid)

    registry_service: dict[str, str | None] = {}
    if carry_in_ids or new_sent_scan_ids or presence_carry_by_bag:
        registry_service = _load_registry_service_types(
            cursor, org, sorted(carry_in_ids | new_sent_scan_ids | set(presence_carry_by_bag.keys()))
        )

    new_sent_ids = set(new_sent_scan_ids)
    population_ids = carry_in_ids | new_sent_ids

    portal_live_supplement_ids: set[str] = set()
    for bid in live_presence_by_bag:
        if bid not in population_ids:
            portal_live_supplement_ids.add(bid)
            population_ids.add(bid)
            new_sent_ids.add(bid)

    cross_org_candidates = population_ids | set(live_presence_by_bag.keys())
    kept_ids, cross_org_excluded = _filter_cross_org_contaminated_bags(
        cursor, org, cross_org_candidates
    )
    live_cross_org_excluded = [
        entry
        for entry in cross_org_excluded
        if str(entry.get("bag_id") or "").strip().upper() in live_presence_by_bag
    ]
    live_presence_by_bag = {
        bid: live_presence_by_bag[bid] for bid in live_presence_by_bag if bid in kept_ids
    }
    current_live_vendor_home_total = len(live_presence_by_bag)
    population_ids = kept_ids & population_ids
    carry_in_ids &= population_ids
    new_sent_ids &= population_ids
    portal_live_supplement_ids &= population_ids

    meta_by_bag = _load_delivery_meta(cursor, org, sorted(population_ids))

    population: list[dict[str, Any]] = []
    for bid in sorted(population_ids):
        is_carry = bid in carry_in_ids
        is_new = bid in new_sent_ids
        is_portal_supplement = bid in portal_live_supplement_ids
        if is_portal_supplement and not is_carry:
            inclusion = "portal_live_at_vendor"
            inclusion_reason = (
                "Active at_vendor portal presence during selected ET day "
                "(no sent-to-vendor scan in scope yet)"
            )
        elif is_carry and is_new and not is_portal_supplement:
            inclusion = f"{INCLUSION_CARRY_IN}+{INCLUSION_NEW_SENT}"
            inclusion_reason = (
                "Open at vendor before midnight and new sent-to-vendor during selected ET day"
            )
        elif is_carry and is_new:
            inclusion = f"{INCLUSION_CARRY_IN}+{INCLUSION_NEW_SENT}"
            inclusion_reason = (
                "Open at vendor before midnight and new sent-to-vendor during selected ET day"
            )
        elif is_new:
            inclusion = INCLUSION_NEW_SENT
            inclusion_reason = "New sent-to-vendor during selected ET day"
        else:
            inclusion = INCLUSION_CARRY_IN
            inclusion_reason = "Open at vendor before midnight and not completed before midnight"

        meta = dict(meta_by_bag.get(bid) or {"bag_id": bid})
        if bid in live_presence_by_bag:
            meta = {**meta, **live_presence_by_bag[bid]}
        elif bid in presence_carry_by_bag:
            pres = presence_carry_by_bag[bid]
            meta.setdefault("customer_name", pres.get("customer_name"))
            meta.setdefault("service_type", pres.get("service_type"))
            meta.setdefault("estimated_delivery_date", pres.get("estimated_delivery_date"))
            meta.setdefault("raw_row_json", pres.get("raw_row_json"))
            meta.setdefault("delivery_source", "presence")
            meta.setdefault("portal_status", pres.get("portal_status"))
            meta["active_presence"] = bool(pres.get("active"))
        else:
            meta.setdefault("active_presence", False)
        if bid in live_presence_by_bag:
            meta = _enrich_presence_delivery_meta(meta, live_presence_by_bag[bid])

        if not meta.get("service_type") and registry_service.get(bid):
            meta["service_type"] = registry_service.get(bid)

        population.append(
            {
                **meta,
                "bag_id": bid,
                "population_inclusion": inclusion,
                "inclusion_reason": inclusion_reason,
                "currently_on_vendor_home": bid in live_presence_by_bag,
            }
        )

    excluded_completed_before_midnight = sorted(set(excluded_completed_before_midnight))
    overlap_carry_and_new_ids = sorted(carry_in_ids & new_sent_ids)
    new_scan_only_ids = sorted(new_sent_scan_ids - carry_in_ids)
    gone_but_counted = sorted(bid for bid in population_ids if bid not in live_presence_by_bag)

    return population, {
        "available": True,
        "reason": None,
        "start_of_day_et": start_of_day_et.isoformat(),
        "end_of_day_et": end_of_day_et.isoformat(),
        "current_live_vendor_home_total": current_live_vendor_home_total,
        "carry_in_open_at_midnight_count": len(carry_in_ids),
        "new_sent_to_vendor_today_count": len(new_sent_scan_ids),
        "portal_live_supplement_count": len(portal_live_supplement_ids),
        "new_during_selected_day_count": len(new_sent_ids),
        "overlap_carry_in_and_new_sent_count": len(overlap_carry_and_new_ids),
        "selected_day_at_vendor_total": len(population_ids),
        "bags_completed_before_midnight_excluded": excluded_completed_before_midnight,
        "bags_entered_after_midnight": sorted(new_sent_scan_ids),
        "bags_new_sent_only_today": new_scan_only_ids,
        "bags_gone_from_vendor_home_but_counted": gone_but_counted,
        "cross_org_excluded_bags": cross_org_excluded,
        "cross_org_excluded_from_live_presence": live_cross_org_excluded,
        "carry_in_candidate_bags_scanned": len(carry_in_ids) + len(excluded_completed_before_midnight),
        "sent_before_candidate_count": len(sent_before_ids) if has_scans else 0,
        "carry_in_pre_midnight_events": carry_in_pre_midnight_events,
        "registry_service_cache": registry_service,
        "scope": "selected_day_cumulative",
        "population_source": "selected_day_cumulative",
    }


def _load_at_vendor_presence_population(
    cursor,
    organization_id: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Live Vendor Home orders-at-VeeWash population from active cleaner-ticket presence."""
    from backend.rinse_cleaner_ticket_presence import PORTAL_STATUS_AT_VENDOR
    from backend.rinse_current_facility_snapshot import portal_at_vendor_yet_to_process

    org = int(organization_id)
    meta: dict[str, Any] = {
        "available": False,
        "vendor_home_at_veewash_total": 0,
        "reason": "No active at_vendor presence rows",
    }
    if not table_exists(cursor, "rinse_cleaner_ticket_presence"):
        meta["reason"] = "rinse_cleaner_ticket_presence table unavailable"
        return [], meta

    cursor.execute(
        """
        SELECT bag_id, portal_status, customer_name, estimated_delivery_date,
               service_type, raw_row_json, active, last_seen_at
        FROM rinse_cleaner_ticket_presence
        WHERE organization_id = %s AND active = 1 AND portal_status = %s
        ORDER BY UPPER(TRIM(bag_id))
        """,
        (org, PORTAL_STATUS_AT_VENDOR),
    )
    rows: list[dict[str, Any]] = []
    for raw in cursor.fetchall() or []:
        if not isinstance(raw, dict):
            continue
        bid = str(raw.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        rows.append(
            {
                "bag_id": bid,
                "customer_name": raw.get("customer_name"),
                "service_type": raw.get("service_type"),
                "estimated_delivery_date": raw.get("estimated_delivery_date"),
                "raw_row_json": raw.get("raw_row_json"),
                "delivery_source": "presence",
                "portal_status": PORTAL_STATUS_AT_VENDOR,
                "active_presence": True,
                "portal_yet_to_process": portal_at_vendor_yet_to_process(raw),
                "inclusion_reason": (
                    "Active at_vendor cleaner-ticket presence (Vendor Home orders at VeeWash)"
                ),
            }
        )

    if rows:
        meta = {
            "available": True,
            "vendor_home_at_veewash_total": len(rows),
            "reason": None,
        }
    return rows, meta


def _unavailable_at_vendor_module(
    selected_date_et: date,
    *,
    reason: str,
    population_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    meta = dict(population_meta or {})
    start_of_day_et = meta.get("start_of_day_et") or naive_et_day_start(selected_date_et).isoformat()
    return {
        "live": False,
        "unavailable_reason": reason,
        "selected_date_et": selected_date_et.isoformat(),
        "start_of_day_et": start_of_day_et,
        "end_of_day_et": meta.get("end_of_day_et") or naive_et_day_end_inclusive(selected_date_et).isoformat(),
        "rows": [],
        "cards": [],
        "total": None,
        "pending": None,
        "completed": None,
        "changed_to_rush": None,
        "total_equals_pending_plus_completed": None,
        "uses_scans": True,
        "scope": "selected_day_cumulative",
        "population_source": "selected_day_cumulative",
        "current_live_vendor_home_total": meta.get("current_live_vendor_home_total"),
        "vendor_home_at_veewash_total": meta.get("current_live_vendor_home_total"),
        "selected_day_at_vendor_total": None,
        "population_meta": meta,
        "presence_meta": meta,
    }


def explain_historical_scope_vs_presence(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    historical_rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Diagnostic helper: compare old sent-to-vendor historical scope to live presence population.
    """
    presence_population, presence_meta = _load_at_vendor_presence_population(cursor, organization_id)
    presence_ids = {str(p.get("bag_id") or "").strip().upper() for p in presence_population if p.get("bag_id")}
    presence_by_id = {p["bag_id"]: p for p in presence_population}

    as_of_end = naive_et_day_end_inclusive(selected_date_et)
    org = int(organization_id)
    if historical_rows is None:
        candidate_ids = sorted(_load_sent_to_vendor_bag_ids(cursor, org, through_date=selected_date_et))
        service_by_bag = _load_registry_service_types(cursor, org, candidate_ids)
        events_by_bag = _load_at_vendor_scan_events_for_bags(cursor, org, candidate_ids)
        meta_by_bag = _load_delivery_meta(cursor, org, candidate_ids)
        historical_rows = []
        for bid in candidate_ids:
            svc = _normalize_service(service_by_bag.get(bid))
            if not _bag_in_at_vendor_scope(
                events_by_bag.get(bid) or [],
                service_type=svc,
                selected_date_et=selected_date_et,
                as_of_end=as_of_end,
            ):
                continue
            meta = dict(meta_by_bag.get(bid) or {"bag_id": bid})
            if not meta.get("service_type") and service_by_bag.get(bid):
                meta["service_type"] = service_by_bag.get(bid)
            row = _build_row(
                bag_id=bid,
                meta=meta,
                events=events_by_bag.get(bid) or [],
                selected_date_et=selected_date_et,
                as_of_end=as_of_end,
            )
            if row:
                historical_rows.append(row)

    historical_ids = {str(r.get("bag_id") or "").strip().upper() for r in historical_rows if r.get("bag_id")}
    extra_ids = sorted(historical_ids - presence_ids)
    missing_ids = sorted(presence_ids - historical_ids)
    hist_by_id = {r["bag_id"]: r for r in historical_rows if r.get("bag_id")}

    extras: list[dict[str, Any]] = []
    for bid in extra_ids:
        row = hist_by_id.get(bid) or {}
        pres = presence_by_id.get(bid) or {}
        extras.append(
            {
                "bag_id": bid,
                "service_type": row.get("service_bucket") or row.get("service_type"),
                "sent_to_vendor_time": row.get("sent_to_vendor_time_et") or row.get("sent_to_vendor_time"),
                "completion_signal": row.get("completion_signal"),
                "at_vendor_status": row.get("at_vendor_status"),
                "active_in_cleaner_ticket_presence": bool(pres.get("active_presence")),
                "portal_status": pres.get("portal_status"),
                "reason_included_by_old_logic": (
                    "Historical sent-to-vendor scope included bag not in live at_vendor presence"
                ),
            }
        )

    return {
        "selected_date_et": selected_date_et.isoformat(),
        "vendor_home_at_veewash_total": len(presence_ids),
        "historical_scope_total": len(historical_ids),
        "difference": len(historical_ids) - len(presence_ids),
        "extra_in_historical_not_presence": extras,
        "missing_from_historical_in_presence": missing_ids,
        "presence_meta": presence_meta,
    }


def _load_delivery_meta(
    cursor,
    organization_id: int,
    bag_ids: list[str],
) -> dict[str, dict[str, Any]]:
    org = int(organization_id)
    out: dict[str, dict[str, Any]] = {bid: {"bag_id": bid} for bid in bag_ids if bid}
    if not bag_ids:
        return out

    if table_exists(cursor, "rinse_cleaner_ticket_presence"):
        chunk = 1000
        for i in range(0, len(bag_ids), chunk):
            part = bag_ids[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            cursor.execute(
                f"""
                SELECT bag_id, estimated_delivery_date, customer_name, service_type, raw_row_json, active
                FROM rinse_cleaner_ticket_presence
                WHERE organization_id = %s AND portal_status = 'at_vendor'
                  AND UPPER(TRIM(bag_id)) IN ({ph})
                ORDER BY active DESC, last_seen_at DESC
                """,
                (org, *part),
            )
            for row in cursor.fetchall() or []:
                if not isinstance(row, dict):
                    continue
                bid = str(row.get("bag_id") or "").strip().upper()
                if bid and not out.get(bid, {}).get("delivery_source"):
                    out[bid] = {
                        **out.get(bid, {}),
                        **row,
                        "delivery_source": "presence",
                        "active_presence": bool(row.get("active")),
                    }

    if table_exists(cursor, "orders_staging") and table_has_column(cursor, "orders_staging", "ticket_id"):
        chunk = 1000
        for i in range(0, len(bag_ids), chunk):
            part = bag_ids[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            org_clause = " AND organization_id = %s" if table_has_column(cursor, "orders_staging", "organization_id") else ""
            args: list[Any] = list(part)
            if org_clause:
                args.append(org)
            notes_sel = "notes" if table_has_column(cursor, "orders_staging", "notes") else "NULL AS notes"
            cursor.execute(
                f"""
                SELECT UPPER(TRIM(ticket_id)) AS bag_id, date_clean, name_clean, service_type, {notes_sel}
                FROM orders_staging
                WHERE UPPER(TRIM(ticket_id)) IN ({ph}){org_clause}
                """,
                tuple(args),
            )
            for row in cursor.fetchall() or []:
                if not isinstance(row, dict):
                    continue
                bid = str(row.get("bag_id") or "").strip().upper()
                if bid and out.get(bid, {}).get("delivery_source") != "presence":
                    out[bid] = {**out.get(bid, {}), **row, "delivery_source": "orders_staging"}

    if table_exists(cursor, "rinse_bag_registry"):
        chunk = 1000
        for i in range(0, len(bag_ids), chunk):
            part = bag_ids[i : i + chunk]
            ph = ",".join(["%s"] * len(part))
            cursor.execute(
                f"""
                SELECT bag_id, date_clean, name_clean, service_type
                FROM rinse_bag_registry
                WHERE organization_id = %s AND UPPER(TRIM(bag_id)) IN ({ph})
                """,
                (org, *part),
            )
            for row in cursor.fetchall() or []:
                if not isinstance(row, dict):
                    continue
                bid = str(row.get("bag_id") or "").strip().upper()
                if bid and not out.get(bid, {}).get("delivery_source"):
                    out[bid] = {**out.get(bid, {}), **row, "delivery_source": "registry"}

    return out


def resolve_delivery_fields(meta: Mapping[str, Any]) -> tuple[date | None, list[str], str]:
    source = str(meta.get("delivery_source") or "unknown")
    texts: list[str] = []
    edd: date | None = None
    presence_like = meta.get("delivery_source") in ("presence", "presence_run_snapshot")

    if presence_like:
        edd = _parse_date(meta.get("estimated_delivery_date"))
        rj = _presence_raw_json(meta)
        for key in ("estimated_delivery_text", "Date_Clean", "Date"):
            val = rj.get(key)
            if val is not None and str(val).strip():
                texts.append(str(val).strip())
        if meta.get("customer_name"):
            texts.append(str(meta.get("customer_name")))
    elif meta.get("delivery_source") == "orders_staging":
        edd = _parse_date(meta.get("date_clean"))
        if meta.get("notes"):
            texts.append(str(meta.get("notes")))
        if meta.get("name_clean"):
            texts.append(str(meta.get("name_clean")))
    else:
        edd = _parse_date(meta.get("date_clean"))
        if meta.get("name_clean"):
            texts.append(str(meta.get("name_clean")))

    if edd is None:
        for text in texts:
            parsed = _parse_date(text)
            if parsed is not None:
                edd = parsed
                break
    return edd, texts, source


def _is_garments_reviewed_purpose(raw: str | None) -> bool:
    return "garments-reviewed" in normalize_scan_purpose(raw)


def _is_hd_completion_purpose(raw: str | None) -> bool:
    return (
        is_complete_cleaning_purpose(raw)
        or is_assembly_printed_ct_purpose(raw)
        or _is_garments_reviewed_purpose(raw)
    )


def _events_as_of(timeline: Sequence[Mapping[str, Any]], as_of_end: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ev in timeline:
        ts = event_ts(ev)
        if ts_valid(ts) and ts <= as_of_end:
            out.append(dict(ev))
    return out


def _wf_completion_signal(
    timeline: Sequence[Mapping[str, Any]],
    *,
    anchor_ts: datetime,
    as_of_end: datetime,
) -> tuple[str | None, datetime | None, dict[str, Any] | None]:
    """WF completion via shared ``rinse_cycle_boundary`` (not a separate rule).

    Display weight fields still use derive_wf_clean_weight_fields for At Vendor
    UI; the completion decision itself requires the shared cycle chain:
    sent-to-vendor → configured entry → garments-reviewed → earliest later
    weight-entry.
    """
    from backend.rinse_cycle_boundary import (
        COMPLETION_SOURCE_POST_REVIEW_WEIGHT,
        resolve_current_cycle,
    )
    from backend.rinse_processing_settings import DEFAULT_FACILITY_ENTRY_RACKS
    from backend.rinse_wf_weight_events import derive_wf_clean_weight_fields

    selected_date_et = as_of_end.date() if isinstance(as_of_end, datetime) else as_of_end
    cycle = resolve_current_cycle(
        timeline,
        selected_date_et=selected_date_et,
        entry_racks=list(DEFAULT_FACILITY_ENTRY_RACKS),
        as_of_end=as_of_end,
        cycle_anchor_override=anchor_ts,
    )
    anchor_for_fields = cycle.cycle_anchor_at or anchor_ts
    weight_fields = derive_wf_clean_weight_fields(
        timeline, anchor_ts=anchor_for_fields, as_of_end=as_of_end
    )
    display_fields = _wf_weight_fields_from_clean_weights(weight_fields)
    if (
        cycle.effective_status == "completed"
        and cycle.completion_at is not None
        and cycle.completion_at <= as_of_end
    ):
        return (
            cycle.completion_source or COMPLETION_SOURCE_POST_REVIEW_WEIGHT,
            cycle.completion_at,
            display_fields,
        )
    return None, None, display_fields


def _wf_weight_fields_from_clean_weights(fields: Mapping[str, Any]) -> dict[str, Any]:
    pre_ts = fields.get("pre_clean_weight_time")
    post_ts = fields.get("post_clean_weight_time")
    pre_dt = datetime.fromisoformat(pre_ts) if isinstance(pre_ts, str) and pre_ts else None
    post_dt = datetime.fromisoformat(post_ts) if isinstance(post_ts, str) and post_ts else None
    return {
        "pre_clean_weight": fields.get("pre_clean_weight"),
        "pre_clean_weight_time": pre_ts,
        "pre_clean_weight_time_et": _format_et_display(pre_dt),
        "post_clean_weight": fields.get("post_clean_weight"),
        "post_clean_weight_time": post_ts,
        "post_clean_weight_time_et": _format_et_display(post_dt),
        "clean_weight_delta": fields.get("clean_weight_delta"),
        "latest_processing_time": fields.get("latest_processing_time"),
        "latest_processing_purpose": fields.get("latest_processing_purpose"),
    }


def _wf_weight_fields(hit: Any) -> dict[str, Any]:
    """Backward-compatible weight field builder from completion hit objects."""
    return _wf_weight_fields_from_clean_weights(
        {
            "pre_clean_weight": hit.first_weight_lbs,
            "pre_clean_weight_time": hit.first_weight_timestamp.isoformat()
            if hit.first_weight_timestamp is not None
            else None,
            "post_clean_weight": hit.second_weight_lbs,
            "post_clean_weight_time": hit.second_weight_timestamp.isoformat()
            if hit.second_weight_timestamp is not None
            else None,
            "clean_weight_delta": hit.weight_delta,
        }
    )


def _first_hd_add_photos_interruption_ts_after_anchor(
    anchored: Sequence[Mapping[str, Any]],
) -> datetime | None:
    first: datetime | None = None
    for ev in anchored:
        if not is_hd_add_photos_interruption_purpose(ev.get("purpose")):
            continue
        ts = event_ts(ev)
        if not ts_valid(ts):
            continue
        if first is None or ts < first:
            first = ts
    return first


def _load_completed_before_day_start_still_present(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Live At Vendor snapshot bags completed before selected day start (monitoring only).

    Bags with same-day sent-to-vendor are skipped (new lifecycle); see
    docs/postmortems/repeat_trip_scan_cycle_fix_2026-06-25.md.
    """
    live_by_bag = _load_active_at_vendor_presence_by_bag(cursor, organization_id)
    if not live_by_bag:
        return [], set()
    prior_day_end = naive_et_day_end_inclusive(selected_date_et - timedelta(days=1))
    day_start = naive_et_day_start(selected_date_et)
    day_end_excl = naive_et_day_end_exclusive(selected_date_et)
    bag_ids = sorted(live_by_bag.keys())
    events_by_bag = _load_at_vendor_scan_events_for_bags(cursor, organization_id, bag_ids)
    registry = _load_registry_service_types(cursor, organization_id, bag_ids)
    rows: list[dict[str, Any]] = []
    ids: set[str] = set()
    for bid in bag_ids:
        pres = live_by_bag[bid]
        svc = _normalize_service(pres.get("service_type") or registry.get(bid))
        bag_events = events_by_bag.get(bid) or []
        if _latest_sent_to_vendor_ts(
            bag_events, on_or_after=day_start, before=day_end_excl
        ) is not None:
            continue
        cycle_anchor = _latest_sent_to_vendor_ts(bag_events, before=day_start)
        if cycle_anchor is None:
            continue
        st, sig, comp_ts, sent_ts, _ = _evaluate_bag_as_of(
            bag_events,
            service_type=svc,
            as_of_end=prior_day_end,
            anchor_ts_override=cycle_anchor,
        )
        if st != AV_STATUS_COMPLETED or comp_ts is None:
            continue
        ids.add(bid)
        display_meta = {
            **pres,
            "service_type": svc,
            "delivery_source": pres.get("delivery_source") or "presence",
        }
        latest_edd, delivery_texts, delivery_source = resolve_delivery_fields(display_meta)
        rush_bucket, rush_reason = classify_at_vendor_rush(
            latest_edd=latest_edd,
            delivery_texts=delivery_texts,
            selected_date_et=selected_date_et,
            pending=False,
        )
        rows.append(
            {
                "bag_id": bid,
                "service_type": svc,
                "service_bucket": svc,
                "customer_name": pres.get("customer_name"),
                "completion_signal": sig,
                "completion_timestamp": comp_ts.isoformat(),
                "completion_time_et": _format_et_display(comp_ts),
                "sent_to_vendor_time_et": _format_et_display(sent_ts),
                "monitoring_bucket": "completed_before_day_start_still_present",
                "estimated_delivery_date": latest_edd.isoformat() if latest_edd else None,
                "date_clean": latest_edd.isoformat() if latest_edd else None,
                "delivery_source": delivery_source,
                "rush_bucket": rush_bucket,
                "rush_label": (
                    "Rush"
                    if rush_bucket == AV_RUSH
                    else ("Non-Rush" if rush_bucket == AV_NON_RUSH else "Unknown Review")
                ),
                "rush_reason": rush_reason,
                "facility_status": "completed",
                "at_vendor_status": AV_STATUS_COMPLETED,
            }
        )
    return rows, ids


def _evaluate_bag_as_of(
    events: Sequence[Mapping[str, Any]],
    *,
    service_type: str,
    as_of_end: datetime,
    anchor_ts_override: datetime | None = None,
) -> tuple[str, str | None, datetime | None, datetime | None, dict[str, Any] | None]:
    timeline = gaming_events_from_records(events)
    selected_date_et = as_of_end.date() if isinstance(as_of_end, datetime) else as_of_end

    anchor_ts = anchor_ts_override
    if anchor_ts is None:
        from backend.rinse_cycle_boundary import resolve_cycle_anchor
        from backend.rinse_processing_settings import DEFAULT_FACILITY_ENTRY_RACKS

        anchor_ts = resolve_cycle_anchor(
            timeline,
            selected_date_et=selected_date_et,
            entry_racks=list(DEFAULT_FACILITY_ENTRY_RACKS),
        )
    if anchor_ts is None:
        for ev in timeline:
            if is_sent_to_vendor_purpose(ev.get("purpose")):
                ts = event_ts(ev)
                if ts_valid(ts):
                    anchor_ts = ts
                    break
    if anchor_ts is None or not ts_valid(anchor_ts):
        return AV_STATUS_PENDING, None, None, None, None

    svc = service_type if service_type in ("WF", "HD") else AV_UNKNOWN
    wf_weight_fields: dict[str, Any] | None = None
    if svc == "HD":
        signal, comp_ts = _hd_completion_signal(timeline, anchor_ts=anchor_ts, as_of_end=as_of_end)
    else:
        signal, comp_ts, wf_weight_fields = _wf_completion_signal(
            timeline, anchor_ts=anchor_ts, as_of_end=as_of_end
        )
        from backend.rinse_cycle_boundary import resolve_cycle_anchor
        from backend.rinse_processing_settings import DEFAULT_FACILITY_ENTRY_RACKS

        shared_anchor = resolve_cycle_anchor(
            timeline,
            selected_date_et=selected_date_et,
            entry_racks=list(DEFAULT_FACILITY_ENTRY_RACKS),
        )
        if shared_anchor is not None:
            anchor_ts = shared_anchor

    if comp_ts is not None:
        return AV_STATUS_COMPLETED, signal, comp_ts, anchor_ts, wf_weight_fields
    return AV_STATUS_PENDING, None, None, anchor_ts, wf_weight_fields


def _hd_completion_signal(
    timeline: Sequence[Mapping[str, Any]],
    *,
    anchor_ts: datetime,
    as_of_end: datetime,
) -> tuple[str | None, datetime | None]:
    anchored = events_on_or_after(timeline, anchor_ts)
    anchored = _events_as_of(anchored, as_of_end)
    best: tuple[datetime, str] | None = None
    for ev in anchored:
        purpose = ev.get("purpose")
        ts = event_ts(ev)
        if not ts_valid(ts):
            continue
        if _is_hd_completion_purpose(purpose):
            if best is None or ts < best[0]:
                best = (ts, str(purpose or "hd-completion"))
    add_photos = unique_occurrence_times(anchored, is_add_photos_purpose)
    if len(add_photos) >= 2:
        first_ts = add_photos[0][1]
        _, second_ts = add_photos[1]
        interruption_ts = _first_hd_add_photos_interruption_ts_after_anchor(anchored)
        second_add_photos_valid = (
            first_ts > anchor_ts
            and second_ts > first_ts
            and (interruption_ts is None or second_ts < interruption_ts)
        )
        if second_add_photos_valid:
            if best is None or second_ts < best[0]:
                best = (second_ts, "second add-photos")
    if best is None:
        return None, None
    return best[1], best[0]


def _latest_sent_to_vendor_ts(
    events: Sequence[Mapping[str, Any]],
    *,
    on_or_after: datetime | None = None,
    before: datetime | None = None,
) -> datetime | None:
    best: datetime | None = None
    for ev in gaming_events_from_records(events):
        if not is_sent_to_vendor_purpose(ev.get("purpose")):
            continue
        ts = event_ts(ev)
        if not ts_valid(ts):
            continue
        if on_or_after is not None and ts < on_or_after:
            continue
        if before is not None and ts >= before:
            continue
        if best is None or ts > best:
            best = ts
    return best


def _resolve_selected_day_anchor_ts(
    events: Sequence[Mapping[str, Any]],
    selected_date_et: date,
) -> datetime | None:
    start = naive_et_day_start(selected_date_et)
    end_excl = naive_et_day_end_exclusive(selected_date_et)
    during = _latest_sent_to_vendor_ts(events, on_or_after=start, before=end_excl)
    if during is not None:
        return during
    return _latest_sent_to_vendor_ts(events, before=start)


def _sent_to_vendor_anchor_timestamps(
    timeline: Sequence[Mapping[str, Any]],
    *,
    before: datetime,
) -> list[datetime]:
    anchors: list[datetime] = []
    for ev in timeline:
        if not is_sent_to_vendor_purpose(ev.get("purpose")):
            continue
        ts = event_ts(ev)
        if ts_valid(ts) and ts <= before:
            anchors.append(ts)
    return sorted(set(anchors))


def resolve_immutable_et_day_completion(
    events: Sequence[Mapping[str, Any]],
    *,
    service_type: str,
    selected_date_et: date,
    as_of_end: datetime,
) -> tuple[datetime, str, dict[str, Any] | None, datetime] | None:
    """Immutable ET-day completion from chronology — survives repeat trips / vendor departure."""
    timeline = gaming_events_from_records(events)
    svc = service_type if service_type in ("WF", "HD") else AV_UNKNOWN
    if svc not in ("WF", "HD"):
        return None

    from backend.rinse_wf_weight_events import WF_POST_PROCESSING_WEIGHT_SIGNAL

    best: tuple[datetime, str, dict[str, Any] | None, datetime] | None = None
    for anchor_ts in _sent_to_vendor_anchor_timestamps(timeline, before=as_of_end):
        if svc == "HD":
            signal, comp_ts = _hd_completion_signal(
                timeline, anchor_ts=anchor_ts, as_of_end=as_of_end
            )
            wf_weight_fields = None
        else:
            signal, comp_ts, wf_weight_fields = _wf_completion_signal(
                timeline, anchor_ts=anchor_ts, as_of_end=as_of_end
            )
        if comp_ts is None or not ts_valid(comp_ts) or comp_ts > as_of_end:
            continue
        if _completion_date_et(comp_ts) != selected_date_et:
            continue
        if best is None or comp_ts > best[0]:
            best = (comp_ts, signal or WF_POST_PROCESSING_WEIGHT_SIGNAL, wf_weight_fields, anchor_ts)
    return best


def _load_sent_to_vendor_bag_ids(cursor, organization_id: int, *, through_date: date) -> set[str]:
    if not table_exists(cursor, "rinse_bag_scan_events"):
        return set()
    end_excl = naive_et_day_end_exclusive(through_date)
    org = int(organization_id)
    purpose_expr = _normalize_purpose_sql_expr()
    cursor.execute(
        f"""
        SELECT DISTINCT UPPER(TRIM(bag_id)) AS bag_id
        FROM rinse_bag_scan_events
        WHERE organization_id = %s
          AND bag_id IS NOT NULL AND TRIM(bag_id) != ''
          AND scanned_at_parsed IS NOT NULL
          AND scanned_at_parsed < %s
          AND LOCATE('sent-to-vendor', {purpose_expr}) > 0
        """,
        (org, end_excl),
    )
    return {
        str(row.get("bag_id") or "").strip().upper()
        for row in (cursor.fetchall() or [])
        if isinstance(row, dict) and row.get("bag_id")
    }


def _load_at_vendor_scan_events_for_bags(
    cursor,
    organization_id: int,
    bag_ids: list[str],
    *,
    scanned_before: datetime | None = None,
    scanned_on_or_after: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    org = int(organization_id)
    out: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_scan_events"):
        return out
    weight_col = ", weight_lbs" if table_has_column(cursor, "rinse_bag_scan_events", "weight_lbs") else ""
    purpose_filter = _at_vendor_purpose_sql_filter()
    time_clauses: list[str] = []
    time_args: list[Any] = []
    if scanned_before is not None:
        time_clauses.append("scanned_at_parsed < %s")
        time_args.append(scanned_before)
    if scanned_on_or_after is not None:
        time_clauses.append("scanned_at_parsed >= %s")
        time_args.append(scanned_on_or_after)
    time_sql = (" AND " + " AND ".join(time_clauses)) if time_clauses else ""
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = [b for b in bag_ids[i : i + chunk] if b]
        if not part:
            continue
        placeholders = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT bag_id, id, rack, user_name, purpose, scanned_at_parsed, scan_index, raw_json{weight_col}
            FROM rinse_bag_scan_events
            WHERE organization_id = %s
              AND UPPER(TRIM(bag_id)) IN ({placeholders})
              AND {purpose_filter}
              {time_sql}
            ORDER BY bag_id, scanned_at_parsed, scan_index, id
            """,
            (org, *part, *time_args),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            if not _purpose_matches_at_vendor(row.get("purpose")):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid:
                out.setdefault(bid, []).append(row)
    return out


def _merge_scan_event_rows(
    primary: Sequence[Mapping[str, Any]],
    supplement: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    for ev in primary:
        if not isinstance(ev, dict):
            continue
        ev_id = ev.get("id")
        if ev_id is not None:
            merged[int(ev_id)] = dict(ev)
    for ev in supplement:
        if not isinstance(ev, dict):
            continue
        ev_id = ev.get("id")
        if ev_id is None:
            continue
        key = int(ev_id)
        if key not in merged:
            merged[key] = dict(ev)
    return sorted(merged.values(), key=lambda row: (row.get("scanned_at_parsed") or datetime.min, row.get("scan_index") or 0, row.get("id") or 0))


def _load_wf_completion_supplement_for_bags(
    cursor,
    organization_id: int,
    bag_ids: list[str],
    *,
    scanned_before: datetime | None = None,
    scanned_on_or_after: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    org = int(organization_id)
    out: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_scan_events"):
        return out
    purpose_filter = _wf_completion_supplement_sql_filter()
    time_clauses: list[str] = []
    time_args: list[Any] = []
    if scanned_before is not None:
        time_clauses.append("scanned_at_parsed < %s")
        time_args.append(scanned_before)
    if scanned_on_or_after is not None:
        time_clauses.append("scanned_at_parsed >= %s")
        time_args.append(scanned_on_or_after)
    time_sql = (" AND " + " AND ".join(time_clauses)) if time_clauses else ""
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = [b for b in bag_ids[i : i + chunk] if b]
        if not part:
            continue
        placeholders = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT bag_id, id, rack, user_name, purpose, scanned_at_parsed, scan_index, raw_json
            FROM rinse_bag_scan_events
            WHERE organization_id = %s
              AND UPPER(TRIM(bag_id)) IN ({placeholders})
              AND {purpose_filter}
              {time_sql}
            ORDER BY bag_id, scanned_at_parsed, scan_index, id
            """,
            (org, *part, *time_args),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid:
                out.setdefault(bid, []).append(dict(row))
    return out


def _load_pending_explanation_supplement_for_bags(
    cursor,
    organization_id: int,
    bag_ids: list[str],
    *,
    scanned_before: datetime | None = None,
    scanned_on_or_after: datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    org = int(organization_id)
    out: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "rinse_bag_scan_events"):
        return out
    purpose_filter = _pending_explanation_supplement_sql_filter()
    time_clauses: list[str] = []
    time_args: list[Any] = []
    if scanned_before is not None:
        time_clauses.append("scanned_at_parsed < %s")
        time_args.append(scanned_before)
    if scanned_on_or_after is not None:
        time_clauses.append("scanned_at_parsed >= %s")
        time_args.append(scanned_on_or_after)
    time_sql = (" AND " + " AND ".join(time_clauses)) if time_clauses else ""
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = [b for b in bag_ids[i : i + chunk] if b]
        if not part:
            continue
        placeholders = ",".join(["%s"] * len(part))
        cursor.execute(
            f"""
            SELECT bag_id, id, rack, user_name, purpose, scanned_at_parsed, scan_index, raw_json
            FROM rinse_bag_scan_events
            WHERE organization_id = %s
              AND UPPER(TRIM(bag_id)) IN ({placeholders})
              AND {purpose_filter}
              {time_sql}
            ORDER BY bag_id, scanned_at_parsed, scan_index, id
            """,
            (org, *part, *time_args),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid:
                out.setdefault(bid, []).append(dict(row))
    return out


def _merge_wf_completion_events_by_bag(
    events_by_bag: Mapping[str, Sequence[Mapping[str, Any]]],
    supplement_by_bag: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    merged: dict[str, list[dict[str, Any]]] = {}
    bag_ids = sorted(set(events_by_bag.keys()) | set(supplement_by_bag.keys()))
    for bid in bag_ids:
        merged[bid] = _merge_scan_event_rows(
            events_by_bag.get(bid) or [],
            supplement_by_bag.get(bid) or [],
        )
    return merged


def _load_prior_edd_from_batches_bulk(
    cursor,
    organization_id: int,
    bag_ids: list[str],
) -> dict[str, tuple[date | None, str | None]]:
    out: dict[str, tuple[date | None, str | None]] = {bid: (None, None) for bid in bag_ids if bid}
    if not bag_ids or not table_exists(cursor, "upload_batch_rows") or not table_exists(cursor, "upload_batches"):
        return out
    if not table_has_column(cursor, "upload_batch_rows", "ticket_id"):
        return out
    org = int(organization_id)
    batch_pk = "id" if table_has_column(cursor, "upload_batches", "id") else "batch_id"
    row_batch_col = (
        "upload_batch_id"
        if table_has_column(cursor, "upload_batch_rows", "upload_batch_id")
        else "batch_id"
    )
    org_clause = " AND ub.organization_id = %s" if table_has_column(cursor, "upload_batches", "organization_id") else ""
    chunk = 1000
    for i in range(0, len(bag_ids), chunk):
        part = [b for b in bag_ids[i : i + chunk] if b]
        if not part:
            continue
        placeholders = ",".join(["%s"] * len(part))
        args: list[Any] = list(part)
        if org_clause:
            args.append(org)
        cursor.execute(
            f"""
            SELECT bag_id, date_clean
            FROM (
                SELECT UPPER(TRIM(ubr.ticket_id)) AS bag_id,
                       ubr.date_clean,
                       ROW_NUMBER() OVER (
                           PARTITION BY UPPER(TRIM(ubr.ticket_id))
                           ORDER BY ub.confirmed_at DESC
                       ) AS rn
                FROM upload_batch_rows ubr
                INNER JOIN upload_batches ub ON ub.{batch_pk} = ubr.{row_batch_col}
                WHERE UPPER(TRIM(ubr.ticket_id)) IN ({placeholders})
                  AND ub.confirmed_at IS NOT NULL{org_clause}
            ) ranked
            WHERE rn = 2
            """,
            tuple(args),
        )
        for row in cursor.fetchall() or []:
            if not isinstance(row, dict):
                continue
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid in out:
                out[bid] = (_parse_date(row.get("date_clean")), "upload_batch_rows")
    return out


def _bag_in_at_vendor_scope(
    events: Sequence[Mapping[str, Any]],
    *,
    service_type: str,
    selected_date_et: date,
    as_of_end: datetime,
) -> tuple[str, str | None, datetime | None, datetime | None] | None:
    status, completion_signal, completion_ts, sent_ts, _ = _evaluate_bag_as_of(
        events, service_type=service_type, as_of_end=as_of_end
    )
    if sent_ts is None:
        return None
    sent_date = _event_et_date(sent_ts)
    if sent_date is None or sent_date > selected_date_et:
        return None
    if status == AV_STATUS_COMPLETED and completion_ts is not None:
        comp_date = _event_et_date(completion_ts)
        if comp_date is not None and comp_date < selected_date_et:
            return None
    return status, completion_signal, completion_ts, sent_ts


def _apply_prior_edd_changed_to_rush(
    row: dict[str, Any],
    *,
    prior_edd: date | None,
    prior_source: str | None,
    selected_date_et: date,
) -> None:
    if prior_edd is None:
        return
    row["previous_edd"] = prior_edd.isoformat()
    row["prior_edd_source"] = prior_source
    prior_rush_at_selected, _ = classify_at_vendor_rush(
        latest_edd=prior_edd,
        delivery_texts=[],
        selected_date_et=selected_date_et,
        pending=True,
    )
    if (
        row.get("at_vendor_status") == AV_STATUS_PENDING
        and row.get("rush_bucket") == AV_RUSH
        and prior_rush_at_selected == AV_NON_RUSH
        and MOD_AT_VENDOR_CHANGED_RUSH not in row.get("module_tags", [])
    ):
        row["changed_to_rush"] = True
        row["changed_to_rush_reason"] = CHANGED_RUSH_REASON_EDD
        row["previous_rush_bucket"] = prior_rush_at_selected
        row["module_tags"] = list(row.get("module_tags") or []) + [MOD_AT_VENDOR_CHANGED_RUSH]
        row["drilldown_tags"] = row["module_tags"]


def _build_row(
    *,
    bag_id: str,
    meta: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    selected_date_et: date,
    as_of_end: datetime,
    prior_edd_info: tuple[date | None, str | None] | None = None,
    completion_window_start: datetime | None = None,
    daily_et_attribution: bool = False,
    explanation_events: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    svc = _normalize_service(meta.get("service_type"))
    anchor_ts = _resolve_selected_day_anchor_ts(events, selected_date_et)
    status, completion_signal, completion_ts, sent_ts, wf_weight_fields = _evaluate_bag_as_of(
        events,
        service_type=svc,
        as_of_end=as_of_end,
        anchor_ts_override=anchor_ts,
    )
    daily_classification = None
    completed_during_et_day = False
    immutable_completion = (
        resolve_immutable_et_day_completion(
            events,
            service_type=svc,
            selected_date_et=selected_date_et,
            as_of_end=as_of_end,
        )
        if daily_et_attribution
        else None
    )
    if daily_et_attribution and immutable_completion is not None:
        completion_ts, completion_signal, wf_weight_fields, _immutable_anchor = immutable_completion
        status = AV_STATUS_COMPLETED
        daily_classification = DAILY_CLASS_COMPLETED_DURING_SELECTED_DAY
        completed_during_et_day = True
    elif daily_et_attribution:
        comp_date = _completion_date_et(completion_ts) if status == AV_STATUS_COMPLETED else None
        if (
            status == AV_STATUS_COMPLETED
            and comp_date == selected_date_et
            and completion_ts is not None
            and completion_ts <= as_of_end
        ):
            daily_classification = DAILY_CLASS_COMPLETED_DURING_SELECTED_DAY
            completed_during_et_day = True
        else:
            daily_classification = DAILY_CLASS_PENDING_AS_OF_SELECTED_DAY_END_OR_NOW
            status = AV_STATUS_PENDING
            completion_signal = None
            completion_ts = None
            wf_weight_fields = None
    elif (
        status == AV_STATUS_COMPLETED
        and completion_ts is not None
        and completion_window_start is not None
        and (completion_ts < completion_window_start or completion_ts > as_of_end)
    ):
        status = AV_STATUS_PENDING
        completion_signal = None
        completion_ts = None

    latest_edd, delivery_texts, delivery_source = resolve_delivery_fields(meta)
    pending = status == AV_STATUS_PENDING
    rush_bucket, rush_reason = classify_at_vendor_rush(
        latest_edd=latest_edd,
        delivery_texts=delivery_texts,
        selected_date_et=selected_date_et,
        pending=pending,
    )
    prev_day = selected_date_et - timedelta(days=1)
    previous_rush, _ = classify_at_vendor_rush(
        latest_edd=latest_edd,
        delivery_texts=delivery_texts,
        selected_date_et=prev_day,
        pending=True,
    )

    changed_to_rush = False
    changed_reason = None
    previous_edd = None
    prior_edd_source = None
    if pending and rush_bucket == AV_RUSH and previous_rush == AV_NON_RUSH:
        changed_to_rush = True
        changed_reason = CHANGED_RUSH_REASON_DAY_ADVANCE

    module_tags = [MOD_AT_VENDOR_TOTAL]
    if status == AV_STATUS_PENDING:
        module_tags.append(MOD_AT_VENDOR_PENDING)
    else:
        module_tags.append(MOD_AT_VENDOR_COMPLETED)
    if changed_to_rush:
        module_tags.append(MOD_AT_VENDOR_CHANGED_RUSH)

    customer = meta.get("customer_name") or meta.get("name_clean")
    row = {
        "bag_id": bag_id,
        "customer": customer,
        "customer_name": customer,
        "service_type": svc if svc in ("WF", "HD") else None,
        "service_bucket": svc,
        "rush_bucket": rush_bucket,
        "rush_label": (
            "Rush"
            if rush_bucket == AV_RUSH
            else ("Non-Rush" if rush_bucket == AV_NON_RUSH else "Unknown Review")
        ),
        "estimated_delivery_date": latest_edd.isoformat() if latest_edd else None,
        "date_clean": latest_edd.isoformat() if latest_edd else None,
        "has_today_label": _has_today_label(delivery_texts),
        "today_label": "yes" if _has_today_label(delivery_texts) else "no",
        "sent_to_vendor_time": sent_ts.isoformat() if sent_ts else None,
        "sent_to_vendor_time_et": _format_et_display(sent_ts),
        "completion_signal": completion_signal,
        "completion_time": completion_ts.isoformat() if completion_ts else None,
        "completion_time_et": _format_et_display(completion_ts),
        "completion_date_et": _completion_date_et(completion_ts).isoformat()
        if completion_ts is not None and _completion_date_et(completion_ts)
        else None,
        **(wf_weight_fields or {}),
        "at_vendor_status": status,
        "daily_classification": daily_classification,
        "facility_status": status.lower(),
        "reason": rush_reason,
        "rush_reason": rush_reason,
        "status_reason": (
            "Pending — sent-to-vendor scan missing"
            if sent_ts is None
            else (
                "Pending — post-processing weight-entry missing"
                if status == AV_STATUS_PENDING and svc == "WF"
                else (
                    "Pending — HD completion signal missing"
                    if status == AV_STATUS_PENDING
                    else f"Completed — {completion_signal}"
                )
            )
        ),
        "portal_yet_to_process": meta.get("portal_yet_to_process"),
        "active_presence": meta.get("active_presence", True),
        "portal_status": meta.get("portal_status"),
        "inclusion_reason": meta.get(
            "inclusion_reason",
            "Active at_vendor cleaner-ticket presence (Vendor Home orders at VeeWash)",
        ),
        "population_source": meta.get("population_source", "presence"),
        "delivery_source": delivery_source,
        "selected_date_et": selected_date_et.isoformat(),
        "population_inclusion": meta.get("population_inclusion"),
        "currently_on_vendor_home": meta.get("currently_on_vendor_home"),
        "left_vendor_home_but_counted": (
            meta.get("currently_on_vendor_home") is False
            and bool(meta.get("population_inclusion"))
        ),
        "completed_during_et_day": completed_during_et_day,
        "previous_rush_bucket": previous_rush,
        "previous_edd": previous_edd.isoformat() if previous_edd else None,
        "prior_edd_source": prior_edd_source,
        "changed_to_rush": changed_to_rush,
        "changed_to_rush_reason": changed_reason,
        "module_tags": module_tags,
        "drilldown_tags": module_tags,
    }
    if pending:
        from backend.rinse_at_vendor_pending_explanation import derive_pending_explanation

        row.update(
            derive_pending_explanation(
                service_type=svc,
                events=explanation_events or events,
                anchor_ts=anchor_ts,
                as_of_end=as_of_end,
            )
        )
    if prior_edd_info is not None:
        prior_edd, prior_source = prior_edd_info
        _apply_prior_edd_changed_to_rush(
            row,
            prior_edd=prior_edd,
            prior_source=prior_source,
            selected_date_et=selected_date_et,
        )
    return row


def _cursor_connection(cursor):
    return getattr(cursor, "connection", None) or getattr(cursor, "_connection", None)


def _is_operational_workload_row(row: Mapping[str, Any]) -> bool:
    """Operational dashboard: Pending or Completed only (changed-rush counts as pending)."""
    tags = row.get("module_tags") or []
    return (
        MOD_AT_VENDOR_PENDING in tags
        or MOD_AT_VENDOR_COMPLETED in tags
        or MOD_AT_VENDOR_CHANGED_RUSH in tags
    )


def _is_operational_pending_row(row: Mapping[str, Any]) -> bool:
    tags = row.get("module_tags") or []
    if MOD_AT_VENDOR_COMPLETED in tags or row.get("completed_during_et_day"):
        return False
    if str(row.get("at_vendor_status") or "").lower() == str(AV_STATUS_COMPLETED).lower():
        return False
    return MOD_AT_VENDOR_PENDING in tags or MOD_AT_VENDOR_CHANGED_RUSH in tags


def _soft_removed_bag_ids(off_portal_filter_meta: Mapping[str, Any]) -> set[str]:
    stale = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("off_portal_stale_pending_excluded") or [])
    }
    rejected = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("portal_scrape_rejected_excluded") or [])
    }
    return stale | rejected


def _should_retain_active_pending_in_operational_workload(
    row: Mapping[str, Any],
    *,
    membership_tier: str | None,
    scrape_rejected: bool = False,
) -> bool:
    """Active-tier pending bags that left the live board may stay in Today's Workload.

    Portal-scrape REJECTED bags must never be retained as operational Pending — that
    resurfaces stale presence customer/EDD rows as phantom WF Pending.
    """
    from backend.rinse_workload_ledger import is_active_membership_tier

    if scrape_rejected:
        return False
    if not is_active_membership_tier(membership_tier):
        return False
    return _is_operational_pending_row(row)


def _merge_operational_active_pending_rows(
    rows: list[dict[str, Any]],
    pre_filter_rows_by_bag: Mapping[str, dict[str, Any]],
    *,
    active_bag_ids: set[str],
    off_portal_filter_meta: Mapping[str, Any],
    membership_tiers_by_bag: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Re-add active-tier pending bags dropped as off-portal *stale* only.

    Never reinject ``portal_scrape_rejected_excluded`` bags. Those were correctly
    removed by ``_apply_off_portal_workload_row_filter`` and must stay out of
    operational Pending / WF Pending.
    """
    stale_only = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("off_portal_stale_pending_excluded") or [])
    }
    scrape_rejected = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("portal_scrape_rejected_excluded") or [])
    }
    reinject_candidates = stale_only - scrape_rejected
    present = {str(r.get("bag_id") or "").strip().upper() for r in rows if r.get("bag_id")}
    merged = list(rows)
    for bid in sorted(active_bag_ids):
        if bid not in reinject_candidates or bid in present:
            continue
        pre = pre_filter_rows_by_bag.get(bid)
        if not pre or not _should_retain_active_pending_in_operational_workload(
            pre,
            membership_tier=membership_tiers_by_bag.get(bid),
            scrape_rejected=bid in scrape_rejected,
        ):
            continue
        merged.append(
            {
                **dict(pre),
                "bag_id": bid,
                "ledger_retained": True,
                "off_portal_operational_pending": True,
                "currently_on_vendor_home": False,
                "membership_tier": membership_tiers_by_bag.get(bid),
            }
        )
        present.add(bid)
    return merged


def _needs_verification_reason(bid: str, *, stale_pending: set[str], scrape_rejected: set[str]) -> str:
    if bid in scrape_rejected:
        return "missing_from_latest_portal_scrape"
    if bid in stale_pending:
        return "off_portal_stale_pending"
    return "unexplained_portal_departure"


def _needs_verification_reason_label(reason: str) -> str:
    labels = {
        "missing_from_latest_portal_scrape": "Missing from latest portal scrape",
        "off_portal_stale_pending": "Left vendor portal while still pending",
        "unexplained_portal_departure": "Unexplained portal departure",
    }
    return labels.get(reason, reason.replace("_", " ").title())


def _build_needs_verification_exception_rows(
    pre_filter_rows_by_bag: Mapping[str, dict[str, Any]],
    off_portal_filter_meta: Mapping[str, Any],
    *,
    active_bag_ids: set[str] | None = None,
    membership_tiers_by_bag: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build operational exception rows for bags that left the board unexplained."""
    stale_pending = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("off_portal_stale_pending_excluded") or [])
    }
    scrape_rejected = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("portal_scrape_rejected_excluded") or [])
    }
    candidate_ids = sorted(stale_pending | scrape_rejected)
    out: list[dict[str, Any]] = []
    for bid in candidate_ids:
        if active_bag_ids is not None and bid not in active_bag_ids:
            continue
        pre = pre_filter_rows_by_bag.get(bid)
        if not pre:
            continue
        tier = (membership_tiers_by_bag or {}).get(bid)
        if _should_retain_active_pending_in_operational_workload(
            pre,
            membership_tier=tier,
            scrape_rejected=bid in scrape_rejected,
        ):
            continue
        tags = pre.get("module_tags") or []
        if MOD_AT_VENDOR_COMPLETED in tags or pre.get("completed_during_et_day"):
            continue
        if str(pre.get("at_vendor_status") or "").lower() == str(AV_STATUS_COMPLETED).lower():
            continue
        reason = _needs_verification_reason(
            bid, stale_pending=stale_pending, scrape_rejected=scrape_rejected
        )
        out.append(
            {
                **dict(pre),
                "bag_id": bid,
                "operational_state": "needs_verification",
                "exception_reason": reason,
                "exception_reason_label": _needs_verification_reason_label(reason),
                "membership_tier": (membership_tiers_by_bag or {}).get(bid),
            }
        )
    return out


def _merge_operational_completed_rows(
    rows: list[dict[str, Any]],
    pre_filter_rows_by_bag: Mapping[str, dict[str, Any]],
    *,
    active_bag_ids: set[str],
) -> list[dict[str, Any]]:
    """Ensure completed active-tier bags remain in operational workload when off-portal."""
    present = {str(r.get("bag_id") or "").strip().upper() for r in rows if r.get("bag_id")}
    merged = list(rows)
    for bid in sorted(active_bag_ids):
        if bid in present:
            continue
        pre = pre_filter_rows_by_bag.get(bid)
        if not pre or not _is_operational_workload_row(pre):
            continue
        if MOD_AT_VENDOR_COMPLETED not in (pre.get("module_tags") or []):
            if not pre.get("completed_during_et_day"):
                continue
        merged.append(
            {
                **dict(pre),
                "bag_id": bid,
                "ledger_retained": True,
                "currently_on_vendor_home": False,
            }
        )
        present.add(bid)
    return merged


def _commit_cursor(cursor) -> None:
    conn = _cursor_connection(cursor)
    if conn is not None and hasattr(conn, "commit"):
        conn.commit()


def _rollback_cursor(cursor) -> None:
    conn = _cursor_connection(cursor)
    if conn is not None and hasattr(conn, "rollback"):
        try:
            conn.rollback()
        except Exception:
            pass


def _build_immutable_workload_ledger(
    cursor,
    organization_id: int,
    selected_date_et: date,
    *,
    kept_rows: list[dict[str, Any]],
    pre_filter_rows_by_bag: Mapping[str, dict[str, Any]],
    off_portal_filter_meta: Mapping[str, Any],
    portal_scrape_rejected_ids: set[str],
    events_by_bag: Mapping[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Persist and reconcile the immutable ET-day workload ledger.

    Membership is append-only. Every bag in the pre-filter population is classified
    into Active Today, Historical Backlog, or Excluded/Cleanup. The headline total
    is Active Today only (new + carry-over + re-sends). Completed active bags that
    drop out of the live population are re-injected so active completed counts never
    shrink when bags leave the portal.
    """
    from backend.rinse_at_vendor_module import (
        MOD_AT_VENDOR_COMPLETED,
        _load_at_vendor_scan_events_for_bags,
        _normalize_service,
    )
    from backend.rinse_workload_ledger import (
        LEDGER_STATUS_COMPLETED,
        LEDGER_STATUS_REJECTED,
        REMOVAL_REASON_NEEDS_VERIFICATION,
        REMOVAL_REASON_REJECTED,
        build_membership_record,
        build_membership_records,
        classify_bag_membership_tier,
        is_active_membership_tier,
        load_workload_ledger,
        persist_workload_membership_isolated,
        reconcile_active_ledger_breakout,
        record_workload_membership,
    )

    org = int(organization_id)
    stale_pending = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("off_portal_stale_pending_excluded") or [])
    }
    rejected_excluded = {
        str(b).strip().upper()
        for b in (off_portal_filter_meta.get("portal_scrape_rejected_excluded") or [])
    } | {
        str(b).strip().upper() for b in (portal_scrape_rejected_ids or set()) if b
    }

    all_bag_ids = sorted(pre_filter_rows_by_bag.keys())
    kept_by_bag = {
        str(r.get("bag_id") or "").strip().upper(): r
        for r in kept_rows
        if r.get("bag_id")
    }

    if events_by_bag is None and hasattr(cursor, "execute"):
        events_by_bag = _load_at_vendor_scan_events_for_bags(cursor, org, all_bag_ids)
    events_by_bag = events_by_bag or {}

    membership_tiers: dict[str, str] = {}
    for bid in all_bag_ids:
        base = pre_filter_rows_by_bag.get(bid) or {"bag_id": bid}
        svc = _normalize_service(base.get("service_type"))
        pre_completed = (
            MOD_AT_VENDOR_COMPLETED in (base.get("module_tags") or [])
            or bool(base.get("completed_during_et_day"))
            or str(base.get("at_vendor_status") or "") == "Completed"
        )
        # Pending scrape-rejects are excluded. Completed scrape-rejects stay active so
        # Day's Load can retain confirmed completions after portal disappearance.
        tier = classify_bag_membership_tier(
            events_by_bag.get(bid) or [],
            service_type=svc,
            selected_date_et=selected_date_et,
            explicit_rejected=bid in rejected_excluded and not pre_completed,
        )
        membership_tiers[bid] = tier

    records: list[dict[str, Any]] = []
    for bid in all_bag_ids:
        base = dict(pre_filter_rows_by_bag.get(bid) or {"bag_id": bid})
        base.setdefault("bag_id", bid)
        row = dict(kept_by_bag.get(bid) or base)
        pre_completed = (
            MOD_AT_VENDOR_COMPLETED in (base.get("module_tags") or [])
            or bool(base.get("completed_during_et_day"))
            or str(base.get("at_vendor_status") or "") == "Completed"
        )
        if bid in rejected_excluded and not pre_completed:
            removal_reason = REMOVAL_REASON_REJECTED
        elif bid in stale_pending and not pre_completed:
            removal_reason = REMOVAL_REASON_NEEDS_VERIFICATION
        else:
            removal_reason = None
        records.append(
            build_membership_record(
                row,
                removal_reason=removal_reason,
                membership_tier=membership_tiers.get(bid),
            )
        )
    current_bag_ids = {r["bag_id"] for r in records}

    prior_ledger: dict[str, Any] = {}
    persist_ok = False
    if hasattr(cursor, "execute"):
        try:
            persist_ok = persist_workload_membership_isolated(
                organization_id, selected_date_et, records
            )
        except Exception:
            try:
                record_workload_membership(
                    cursor, organization_id, selected_date_et, records
                )
                _commit_cursor(cursor)
                persist_ok = True
            except Exception:
                _rollback_cursor(cursor)
        try:
            prior_ledger = load_workload_ledger(cursor, organization_id, selected_date_et)
        except Exception:
            prior_ledger = {}

    reinjected_completed_rows: list[dict[str, Any]] = []
    ledger_only_records: list[dict[str, Any]] = []
    for bid, rec in prior_ledger.items():
        if bid in current_bag_ids:
            continue
        if not isinstance(rec, Mapping):
            continue
        tier = str(rec.get("membership_tier") or membership_tiers.get(bid) or "")
        if not is_active_membership_tier(tier):
            ledger_only_records.append(
                {
                    "bag_id": bid,
                    "membership_tier": tier,
                    "current_status": str(rec.get("current_status") or ""),
                    "workflow": rec.get("workflow"),
                    "rush_bucket": rec.get("rush_bucket"),
                }
            )
            continue
        snapshot = rec.get("row_snapshot")
        snapshot = snapshot if isinstance(snapshot, Mapping) else {"bag_id": bid}
        status = str(rec.get("current_status") or "")
        if status == LEDGER_STATUS_REJECTED:
            ledger_only_records.append(
                {
                    "bag_id": bid,
                    "membership_tier": tier,
                    "current_status": LEDGER_STATUS_REJECTED,
                    "workflow": rec.get("workflow"),
                    "rush_bucket": rec.get("rush_bucket"),
                }
            )
            continue
        if status != LEDGER_STATUS_COMPLETED:
            ledger_only_records.append(
                {
                    "bag_id": bid,
                    "membership_tier": tier,
                    "current_status": status,
                    "workflow": rec.get("workflow"),
                    "rush_bucket": rec.get("rush_bucket"),
                }
            )
            continue
        if (
            snapshot.get("bag_id")
            and MOD_AT_VENDOR_COMPLETED in (snapshot.get("module_tags") or [])
        ):
            row = dict(snapshot)
            row["ledger_retained"] = True
            row["membership_tier"] = tier
            row["currently_on_vendor_home"] = False
            reinjected_completed_rows.append(row)
        ledger_only_records.append(
            {
                "bag_id": bid,
                "membership_tier": tier,
                "current_status": LEDGER_STATUS_COMPLETED,
                "workflow": rec.get("workflow"),
                "rush_bucket": rec.get("rush_bucket"),
            }
        )

    all_records = records + ledger_only_records
    summary = reconcile_active_ledger_breakout(all_records)
    active_bag_ids = {
        str(r.get("bag_id"))
        for r in all_records
        if is_active_membership_tier(str(r.get("membership_tier") or ""))
    }

    ledger_block = {
        **summary,
        "original_workload_total": summary["active_today_total"],
        "immutable_workload_total": summary["ledger_total"],
        "persisted": persist_ok,
        "pending_bag_ids": [
            str(r.get("bag_id"))
            for r in all_records
            if str(r.get("current_status") or "") == "pending"
        ],
        "completed_bag_ids": [
            str(r.get("bag_id"))
            for r in all_records
            if str(r.get("current_status") or "") == LEDGER_STATUS_COMPLETED
        ],
        "sent_to_rinse_bag_ids": [
            str(r.get("bag_id"))
            for r in all_records
            if str(r.get("current_status") or "") == "sent_to_rinse"
        ],
        "needs_verification_bag_ids": [
            str(r.get("bag_id"))
            for r in all_records
            if str(r.get("current_status") or "") == "needs_verification"
        ],
        "rejected_bag_ids": [
            str(r.get("bag_id"))
            for r in all_records
            if str(r.get("current_status") or "") == LEDGER_STATUS_REJECTED
        ],
    }
    return {
        "ledger_block": ledger_block,
        "reinjected_completed_rows": reinjected_completed_rows,
        "active_bag_ids": active_bag_ids,
        "membership_tiers_by_bag": membership_tiers,
    }


def build_at_vendor_module(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    baseline_ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from backend.rinse_shift_monitor_baseline import uses_clean_veewash_baseline

    org = int(organization_id)
    as_of_end = _evaluation_as_of_end(selected_date_et)
    start_of_day_et = naive_et_day_start(selected_date_et)
    day_end_et = naive_et_day_end_inclusive(selected_date_et)
    t0 = time.perf_counter()
    step_ms: dict[str, float] = {}
    uses_clean_baseline = uses_clean_veewash_baseline(baseline_ctx)

    t_pop = time.perf_counter()
    if uses_clean_baseline and baseline_ctx:
        population, population_meta = _load_baseline_gated_at_vendor_population(
            cursor, org, selected_date_et=selected_date_et, baseline_ctx=baseline_ctx
        )
    else:
        population, population_meta = _load_selected_day_at_vendor_population(
            cursor, org, selected_date_et=selected_date_et
        )
    step_ms["population_ms"] = round((time.perf_counter() - t_pop) * 1000, 1)
    if not population_meta.get("available"):
        reason = str(
            population_meta.get("reason")
            or "At Vendor selected-day population unavailable"
        )
        return _unavailable_at_vendor_module(
            selected_date_et,
            reason=reason,
            population_meta=population_meta,
        )

    bag_ids = [str(p.get("bag_id") or "").strip().upper() for p in population if p.get("bag_id")]
    carry_in_pre_midnight_events = population_meta.pop("carry_in_pre_midnight_events", None) or {}
    population_meta.pop("registry_service_cache", None)
    baseline_snapshot_ids: set[str] = set()
    same_day_arrival_ids: set[str] = set()
    completed_before_day_start_ids: set[str] = set()
    departed_before_day_start_ids: set[str] = set()
    open_at_day_start_ids: set[str] = set()
    completed_before_day_start_audit: list[dict[str, Any]] = []
    t_events = time.perf_counter()
    if uses_clean_baseline and baseline_ctx:
        baseline_snapshot_ids = {
            str(bid or "").strip().upper()
            for bid in (population_meta.get("baseline_snapshot_bag_ids") or [])
            if str(bid or "").strip()
        }
        same_day_arrival_ids = {
            str(bid or "").strip().upper()
            for bid in (population_meta.get("same_day_arrival_bag_ids") or [])
            if str(bid or "").strip()
        }
        scan_through_exclusive = naive_et_day_end_exclusive(selected_date_et)
        event_bag_ids = sorted(baseline_snapshot_ids | same_day_arrival_ids)
        events_by_bag = _load_at_vendor_scan_events_for_bags(
            cursor,
            org,
            event_bag_ids,
            scanned_before=scan_through_exclusive,
        )
        departure_events_by_bag: dict[str, list[dict[str, Any]]] = {}
        if hasattr(cursor, "execute"):
            departure_events_by_bag = _load_vendor_departure_events_for_bags(
                cursor,
                org,
                event_bag_ids,
                scanned_before=scan_through_exclusive,
            )
        registry_cache = population_meta.get("registry_service_cache") or {}
        registry_service_pre = (
            registry_cache
            if isinstance(registry_cache, dict) and registry_cache
            else _load_registry_service_types(cursor, org, event_bag_ids)
        )
        population_by_bag = {
            str(p.get("bag_id") or "").strip().upper(): p for p in population if p.get("bag_id")
        }
        for bid in sorted(baseline_snapshot_ids):
            pres = population_by_bag.get(bid) or {"bag_id": bid}
            svc = _normalize_service(pres.get("service_type") or registry_service_pre.get(bid))
            daily_class, signal, comp_ts, sent_ts = _classify_baseline_seed_bag(
                events_by_bag.get(bid) or [],
                service_type=svc,
                selected_date_et=selected_date_et,
                departure_events=departure_events_by_bag.get(bid) or [],
            )
            if daily_class == DAILY_CLASS_COMPLETED_BEFORE_DAY_START:
                completed_before_day_start_ids.add(bid)
                completed_before_day_start_audit.append(
                    {
                        "bag_id": bid,
                        "daily_classification": daily_class,
                        "completion_signal": signal,
                        "completion_time": comp_ts.isoformat() if comp_ts else None,
                        "completion_time_et": _format_et_display(comp_ts),
                        "completion_date_et": _completion_date_et(comp_ts).isoformat()
                        if comp_ts
                        else None,
                        "sent_to_vendor_time_et": _format_et_display(sent_ts),
                    }
                )
            elif daily_class == DAILY_CLASS_DEPARTED_BEFORE_DAY_START:
                departed_before_day_start_ids.add(bid)
            else:
                open_at_day_start_ids.add(bid)
        workload_ids = open_at_day_start_ids | same_day_arrival_ids
        population = [population_by_bag[bid] for bid in sorted(workload_ids) if bid in population_by_bag]
        bag_ids = sorted(workload_ids)
        carry_in_events_reused = 0
    else:
        cached_bag_ids = [bid for bid in bag_ids if bid in carry_in_pre_midnight_events]
        uncached_bag_ids = [bid for bid in bag_ids if bid not in carry_in_pre_midnight_events]
        post_midnight_by_bag = _load_at_vendor_scan_events_for_bags(
            cursor,
            org,
            cached_bag_ids,
            scanned_on_or_after=start_of_day_et,
        )
        full_events_by_bag = _load_at_vendor_scan_events_for_bags(cursor, org, uncached_bag_ids)
        events_by_bag: dict[str, list[dict[str, Any]]] = {}
        for bid in cached_bag_ids:
            events_by_bag[bid] = list(carry_in_pre_midnight_events.get(bid) or []) + list(
                post_midnight_by_bag.get(bid) or []
            )
        for bid in uncached_bag_ids:
            events_by_bag[bid] = list(full_events_by_bag.get(bid) or [])
        carry_in_events_reused = sum(
            len(carry_in_pre_midnight_events.get(bid) or []) for bid in cached_bag_ids
        )
    wf_supplement_by_bag: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids}
    explanation_supplement_by_bag: dict[str, list[dict[str, Any]]] = {bid: [] for bid in bag_ids}
    if hasattr(cursor, "execute"):
        scan_before = naive_et_day_end_exclusive(selected_date_et)
        wf_supplement_by_bag = _load_wf_completion_supplement_for_bags(
            cursor,
            org,
            bag_ids,
            scanned_before=scan_before,
        )
        explanation_supplement_by_bag = _load_pending_explanation_supplement_for_bags(
            cursor,
            org,
            bag_ids,
            scanned_before=scan_before,
        )
    completion_events_by_bag = _merge_wf_completion_events_by_bag(events_by_bag, wf_supplement_by_bag)
    explanation_events_by_bag = {
        bid: _merge_scan_event_rows(
            completion_events_by_bag.get(bid) or [],
            explanation_supplement_by_bag.get(bid) or [],
        )
        for bid in bag_ids
    }
    step_ms["final_events_ms"] = round((time.perf_counter() - t_events) * 1000, 1)
    scan_events_loaded = sum(len(events_by_bag.get(bid) or []) for bid in bag_ids)
    registry_cache = population_meta.get("registry_service_cache") or {}
    registry_service = (
        registry_cache
        if isinstance(registry_cache, dict) and registry_cache
        else _load_registry_service_types(cursor, org, bag_ids)
    )

    t_rows = time.perf_counter()
    rows: list[dict[str, Any]] = []
    pending_for_prior_edd: list[str] = []
    for pres in population:
        bid = str(pres.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        meta = dict(pres)
        if not meta.get("service_type") and registry_service.get(bid):
            meta["service_type"] = registry_service.get(bid)
        row = _build_row(
            bag_id=bid,
            meta=meta,
            events=completion_events_by_bag.get(bid) or [],
            selected_date_et=selected_date_et,
            as_of_end=as_of_end,
            completion_window_start=start_of_day_et,
            daily_et_attribution=True,
            explanation_events=explanation_events_by_bag.get(bid) or [],
        )
        rows.append(row)
        if (
            row.get("at_vendor_status") == AV_STATUS_PENDING
            and MOD_AT_VENDOR_CHANGED_RUSH not in row.get("module_tags", [])
        ):
            pending_for_prior_edd.append(bid)
    # Align WF PRE/POST display lbs with shared current-cycle resolver
    # (includes portal observations + audited manual corrections).
    if hasattr(cursor, "execute") and rows:
        try:
            from backend.rinse_veewash_review import load_bag_weight_map

            wf_weight_ids = sorted(
                {
                    str(r.get("bag_id") or "").strip().upper()
                    for r in rows
                    if str(r.get("service_type") or "").strip().upper() == "WF"
                    and r.get("bag_id")
                }
            )
            if wf_weight_ids:
                weight_map = load_bag_weight_map(
                    cursor, org, wf_weight_ids, selected_date_et=selected_date_et
                )
                for row in rows:
                    bid = str(row.get("bag_id") or "").strip().upper()
                    if str(row.get("service_type") or "").strip().upper() != "WF":
                        continue
                    info = weight_map.get(bid) or {}
                    pre = info.get("pre_weight_lbs")
                    post = info.get("post_weight_lbs")
                    if pre is not None:
                        row["pre_clean_weight"] = pre
                    if post is not None or info.get("post_weight_event_exists"):
                        row["post_clean_weight"] = post
                    if info.get("pre_weight_at") is not None:
                        ts = info.get("pre_weight_at")
                        row["pre_clean_weight_time"] = ts.isoformat() if hasattr(ts, "isoformat") else ts
                    if info.get("post_weight_at") is not None:
                        ts = info.get("post_weight_at")
                        row["post_clean_weight_time"] = ts.isoformat() if hasattr(ts, "isoformat") else ts
                    if pre is not None and post is not None:
                        row["clean_weight_delta"] = round(abs(float(post) - float(pre)), 4)
                    if info.get("post_resolution_status") is not None:
                        row["post_resolution_status"] = info.get("post_resolution_status")
                    if info.get("pre_resolution_status") is not None:
                        row["pre_resolution_status"] = info.get("pre_resolution_status")
                    if info.get("settled_bulk_only") is not None:
                        row["settled_bulk_only"] = bool(info.get("settled_bulk_only"))
                    if info.get("authoritative_post_weight_lbs") is not None:
                        row["authoritative_post_weight_lbs"] = info.get(
                            "authoritative_post_weight_lbs"
                        )
                    if info.get("post_weight_valid_for_standard_weight_revenue") is not None:
                        row["post_weight_valid_for_standard_weight_revenue"] = bool(
                            info.get("post_weight_valid_for_standard_weight_revenue")
                        )
        except Exception:
            pass

    # Align selected-day WF completed/pending with Step-1 canonical
    # (cycle + manager + same-day). Do not change HD or attribution.
    if hasattr(cursor, "execute") and rows:
        try:
            from backend.rinse_veewash_workload import load_canonical_completions_v2

            wf_ids = sorted(
                {
                    str(r.get("bag_id") or "").strip().upper()
                    for r in rows
                    if str(r.get("service_type") or "").strip().upper() == "WF"
                    and r.get("bag_id")
                }
            )
            if wf_ids:
                canonical_wf = load_canonical_completions_v2(
                    cursor,
                    org,
                    wf_ids,
                    selected_date_et=selected_date_et,
                    service_type_by_bag={bid: "WF" for bid in wf_ids},
                )
                for row in rows:
                    bid = str(row.get("bag_id") or "").strip().upper()
                    if str(row.get("service_type") or "").strip().upper() != "WF":
                        continue
                    canon = canonical_wf.get(bid)
                    if not canon or not canon.get("completion_at"):
                        continue
                    if row.get("at_vendor_status") == AV_STATUS_COMPLETED:
                        continue
                    comp_ts = canon.get("completion_at")
                    row["at_vendor_status"] = AV_STATUS_COMPLETED
                    row["completion_signal"] = str(
                        canon.get("completion_source") or canon.get("completion_kind") or ""
                    ) or row.get("completion_signal")
                    row["completion_timestamp"] = (
                        comp_ts.isoformat() if hasattr(comp_ts, "isoformat") else str(comp_ts)
                    )
                    row["completed_during_et_day"] = True
                    row["daily_classification"] = DAILY_CLASS_COMPLETED_DURING_SELECTED_DAY
                    tags = [
                        t
                        for t in (row.get("module_tags") or [])
                        if t not in (MOD_AT_VENDOR_PENDING,)
                    ]
                    if MOD_AT_VENDOR_COMPLETED not in tags:
                        tags.append(MOD_AT_VENDOR_COMPLETED)
                    row["module_tags"] = tags
                    row["drilldown_tags"] = list(tags)
                pending_for_prior_edd = [
                    str(r.get("bag_id") or "").strip().upper()
                    for r in rows
                    if r.get("at_vendor_status") == AV_STATUS_PENDING
                    and MOD_AT_VENDOR_CHANGED_RUSH not in (r.get("module_tags") or [])
                    and r.get("bag_id")
                ]
        except Exception:
            pass
    step_ms["rows_ms"] = round((time.perf_counter() - t_rows) * 1000, 1)

    still_present_rows: list[dict[str, Any]] = []
    still_present_ids: set[str] = set()
    if hasattr(cursor, "execute"):
        still_present_rows, still_present_ids = _load_completed_before_day_start_still_present(
            cursor, org, selected_date_et=selected_date_et
        )
    if still_present_ids:
        rows = [r for r in rows if str(r.get("bag_id") or "").strip().upper() not in still_present_ids]

    off_portal_terminal_ids: set[str] = set()
    portal_scrape_rejected_ids: set[str] = set()
    if hasattr(cursor, "execute"):
        off_portal_terminal_ids = _load_off_portal_registry_terminal_bag_ids(cursor, org)
        portal_scrape_rejected_ids = _load_portal_scrape_rejected_bag_ids(cursor, org)
    pre_filter_rows_by_bag = {
        str(r.get("bag_id") or "").strip().upper(): r for r in rows if r.get("bag_id")
    }
    rows, off_portal_filter_meta = _apply_off_portal_workload_row_filter(
        rows,
        off_portal_terminal_ids=off_portal_terminal_ids,
        portal_scrape_rejected_ids=portal_scrape_rejected_ids,
    )

    # Immutable audit ledger (separate from operational dashboard).
    workload_ledger_block: dict[str, Any] = {}
    needs_verification_rows: list[dict[str, Any]] = []
    active_bag_ids: set[str] = set()
    membership_tiers_by_bag: dict[str, str] = {}
    try:
        _ledger = _build_immutable_workload_ledger(
            cursor,
            org,
            selected_date_et,
            kept_rows=rows,
            pre_filter_rows_by_bag=pre_filter_rows_by_bag,
            off_portal_filter_meta=off_portal_filter_meta,
            portal_scrape_rejected_ids=portal_scrape_rejected_ids,
            events_by_bag=events_by_bag,
        )
        workload_ledger_block = _ledger.get("ledger_block") or {}
        active_bag_ids = set(_ledger.get("active_bag_ids") or [])
        membership_tiers_by_bag = dict(_ledger.get("membership_tiers_by_bag") or {})

        for reinj in _ledger.get("reinjected_completed_rows") or []:
            rbid = str(reinj.get("bag_id") or "").strip().upper()
            if rbid and rbid not in {
                str(r.get("bag_id") or "").strip().upper() for r in rows if r.get("bag_id")
            }:
                rows.append(reinj)

        rows = _merge_operational_completed_rows(
            rows,
            pre_filter_rows_by_bag,
            active_bag_ids=active_bag_ids,
        )
        rows = _merge_operational_active_pending_rows(
            rows,
            pre_filter_rows_by_bag,
            active_bag_ids=active_bag_ids,
            off_portal_filter_meta=off_portal_filter_meta,
            membership_tiers_by_bag=membership_tiers_by_bag,
        )
        rows = [
            r
            for r in rows
            if str(r.get("bag_id") or "").strip().upper() in active_bag_ids
            and _is_operational_workload_row(r)
        ]
        for row in rows:
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid in membership_tiers_by_bag:
                row["membership_tier"] = membership_tiers_by_bag[bid]

        needs_verification_rows = _build_needs_verification_exception_rows(
            pre_filter_rows_by_bag,
            off_portal_filter_meta,
            active_bag_ids=active_bag_ids,
            membership_tiers_by_bag=membership_tiers_by_bag,
        )
    except Exception:
        workload_ledger_block = {}
        needs_verification_rows = []
        active_bag_ids = set()

    t_edd = time.perf_counter()
    prior_edd_map = _load_prior_edd_from_batches_bulk(cursor, org, pending_for_prior_edd)
    step_ms["prior_edd_ms"] = round((time.perf_counter() - t_edd) * 1000, 1)
    for row in rows:
        prior_info = prior_edd_map.get(row.get("bag_id") or "")
        if prior_info and prior_info[0] is not None:
            _apply_prior_edd_changed_to_rush(
                row,
                prior_edd=prior_info[0],
                prior_source=prior_info[1],
                selected_date_et=selected_date_et,
            )

    # --- Completion Review: "In Review" segment ---
    # Disappeared-between-scrapes bags awaiting operator confirmation stay in the
    # day's workload total but are neither ordinary Pending nor Completed. Tag any
    # such rows already present, and inject rows for bags that vanished entirely.
    from backend.rinse_workload_ledger import MEMBERSHIP_NEW_TODAY

    completion_review_by_bag: dict[str, dict[str, Any]] = {}
    if hasattr(cursor, "execute"):
        try:
            from backend.rinse_completion_review import (
                list_open_completion_reviews,
                sync_completion_reviews_for_org,
            )

            sync_completion_reviews_for_org(
                cursor, org, selected_date_et=selected_date_et
            )
            for rr in list_open_completion_reviews(
                cursor, org, selected_date_et=selected_date_et
            ):
                rbid = str(rr.get("bag_id") or "").strip().upper()
                if rbid:
                    completion_review_by_bag[rbid] = rr
        except Exception:
            completion_review_by_bag = {}

    if completion_review_by_bag:
        existing_row_ids = {
            str(r.get("bag_id") or "").strip().upper() for r in rows if r.get("bag_id")
        }
        for row in rows:
            bid = str(row.get("bag_id") or "").strip().upper()
            if bid not in completion_review_by_bag:
                continue
            # A genuinely completed bag stays Completed; review only overrides
            # not-yet-completed rows.
            if row.get("at_vendor_status") == AV_STATUS_COMPLETED or row.get(
                "completed_during_et_day"
            ):
                continue
            tags = [t for t in (row.get("module_tags") or []) if t != MOD_AT_VENDOR_PENDING]
            if MOD_AT_VENDOR_IN_REVIEW not in tags:
                tags.append(MOD_AT_VENDOR_IN_REVIEW)
            row["module_tags"] = tags
            row["at_vendor_status"] = AV_STATUS_IN_REVIEW
            row["in_review"] = True

        for bid, rr in completion_review_by_bag.items():
            if bid in existing_row_ids:
                continue
            svc = _normalize_service(rr.get("workflow") or rr.get("service_type") or "WF")
            rush_bucket = rr.get("rush_bucket")
            if rush_bucket not in (AV_RUSH, AV_NON_RUSH):
                edd_val = rr.get("estimated_delivery_date")
                edd_date = None
                if isinstance(edd_val, date):
                    edd_date = edd_val
                elif isinstance(edd_val, str) and edd_val.strip():
                    try:
                        edd_date = date.fromisoformat(edd_val[:10])
                    except ValueError:
                        edd_date = None
                rush_bucket, _ = classify_at_vendor_rush(
                    latest_edd=edd_date,
                    delivery_texts=[],
                    selected_date_et=selected_date_et,
                    pending=True,
                )
            rows.append(
                {
                    "bag_id": bid,
                    "service_type": svc,
                    "service_bucket": svc,
                    "rush_bucket": rush_bucket,
                    "at_vendor_status": AV_STATUS_IN_REVIEW,
                    "in_review": True,
                    "completed_during_et_day": False,
                    "module_tags": [MOD_AT_VENDOR_IN_REVIEW],
                    "customer_name": rr.get("customer_name"),
                    "customer": rr.get("customer_name"),
                    "estimated_delivery_date": rr.get("estimated_delivery_date"),
                    "membership_tier": MEMBERSHIP_NEW_TODAY,
                    "injected_completion_review": True,
                    "daily_classification": DAILY_CLASS_PENDING_AS_OF_SELECTED_DAY_END_OR_NOW,
                }
            )

    def _row_in_review(row: Mapping[str, Any]) -> bool:
        return bool(row.get("in_review")) or MOD_AT_VENDOR_IN_REVIEW in row.get(
            "module_tags", []
        )

    pending_rows = [
        r
        for r in rows
        if MOD_AT_VENDOR_PENDING in r.get("module_tags", []) and not _row_in_review(r)
    ]
    completed_rows = [r for r in rows if MOD_AT_VENDOR_COMPLETED in r.get("module_tags", [])]
    in_review_rows = [r for r in rows if _row_in_review(r)]
    changed_rows = [r for r in rows if MOD_AT_VENDOR_CHANGED_RUSH in r.get("module_tags", [])]

    current_live_vendor_home_total = int(population_meta.get("current_live_vendor_home_total") or 0)
    in_review = len(in_review_rows)
    selected_day_total = len(pending_rows) + len(completed_rows) + in_review
    pending = len(pending_rows)
    completed = len(completed_rows)
    changed_to_rush = len(changed_rows)

    prior_day_end = naive_et_day_end_inclusive(selected_date_et - timedelta(days=1))
    end_excl = naive_et_day_end_exclusive(selected_date_et)
    bags_completed_today: list[str] = []
    for row in completed_rows:
        bid = str(row.get("bag_id") or "").strip().upper()
        if not bid:
            continue
        svc = _normalize_service(row.get("service_type"))
        bag_events = events_by_bag.get(bid) or []
        if _latest_sent_to_vendor_ts(
            bag_events, on_or_after=start_of_day_et, before=end_excl
        ) is not None:
            bags_completed_today.append(bid)
            continue
        midnight_anchor = _latest_sent_to_vendor_ts(
            bag_events,
            before=start_of_day_et,
        )
        if midnight_anchor is not None:
            midnight_status, _, _, _, _ = _evaluate_bag_as_of(
                bag_events,
                service_type=svc,
                as_of_end=prior_day_end,
                anchor_ts_override=midnight_anchor,
            )
        else:
            midnight_status = _bag_status_as_of(
                bag_events,
                service_type=svc,
                as_of_end=prior_day_end,
            )
        if midnight_status != AV_STATUS_COMPLETED:
            bags_completed_today.append(bid)

    gone_but_counted = sorted(
        str(r.get("bag_id") or "").strip().upper()
        for r in rows
        if r.get("bag_id") and r.get("currently_on_vendor_home") is not True
    )

    live_presence_pending = sum(
        1 for r in rows if r.get("currently_on_vendor_home") and r.get("portal_yet_to_process")
    )
    live_presence_completed = max(
        0,
        current_live_vendor_home_total
        - sum(1 for r in rows if r.get("currently_on_vendor_home") and r.get("portal_yet_to_process") is False),
    )
    pending_diff_vs_live = pending - live_presence_pending
    completed_diff_vs_live = completed - live_presence_completed
    timing_tolerance = 2

    population_meta = {
        **population_meta,
        "bags_completed_today": bags_completed_today,
        "bags_gone_from_vendor_home_but_counted": gone_but_counted,
        "selected_day_at_vendor_total": selected_day_total,
        "days_load_total": selected_day_total,
        **off_portal_filter_meta,
        "off_portal_completed_today_count": len(
            [
                bid
                for bid in off_portal_filter_meta.get("off_portal_completed_retained_in_days_load") or []
                if bid in bags_completed_today
            ]
        ),
    }
    if uses_clean_baseline and baseline_ctx:
        baseline_snapshot_count = len(baseline_snapshot_ids)
        completed_before_day_start_count = len(completed_before_day_start_ids)
        departed_before_day_start_count = len(departed_before_day_start_ids)
        start_of_day_open_carry_in_count = len(open_at_day_start_ids)
        same_day_arrivals_count = len(same_day_arrival_ids)
        daily_workload_total = selected_day_total
        completed_during_selected_day_count = completed
        pending_as_of_selected_day_count = pending
        population_meta.update(
            {
                "baseline_snapshot_count": baseline_snapshot_count,
                "completed_before_day_start_count": completed_before_day_start_count,
                "departed_before_day_start_count": departed_before_day_start_count,
                "departed_before_day_start_bag_ids": sorted(departed_before_day_start_ids),
                "start_of_day_open_carry_in_count": start_of_day_open_carry_in_count,
                "start_of_day_carry_in_count": start_of_day_open_carry_in_count,
                "carry_in_open_at_midnight_count": start_of_day_open_carry_in_count,
                "same_day_arrivals_count": same_day_arrivals_count,
                "daily_workload_total": daily_workload_total,
                "completed_during_selected_day_count": completed_during_selected_day_count,
                "pending_as_of_selected_day_count": pending_as_of_selected_day_count,
                "completed_before_day_start_bags": completed_before_day_start_audit,
            }
        )

    carry_in_count = int(population_meta.get("carry_in_open_at_midnight_count") or 0)
    new_sent_count = int(population_meta.get("new_during_selected_day_count") or population_meta.get("new_sent_to_vendor_today_count") or 0)
    portal_supplement = int(population_meta.get("portal_live_supplement_count") or 0)
    overlap_carry_and_new = int(population_meta.get("overlap_carry_in_and_new_sent_count") or 0)
    if uses_clean_baseline:
        seed_count = int(
            population_meta.get("start_of_day_open_carry_in_count")
            or population_meta.get("start_of_day_carry_in_count")
            or population_meta.get("clean_scrape_seed_count")
            or 0
        )
        arrivals_count = int(population_meta.get("same_day_arrivals_count") or 0)
        expected_total = int(
            population_meta.get("daily_workload_total") or (seed_count + arrivals_count)
        )
        scope = "clean_veewash_daily_et"
        population_source = "clean_veewash_daily_et"
        timing_variance_reason = (
            "Daily ET At Vendor uses open midnight baseline carry-in plus same-day arrivals. "
            "Bags completed before day start are audit-only. Status uses completion ET date attribution."
        )
        reconciliation_note = (
            "Daily workload = open carry-in at midnight + same-day arrivals. "
            "Completed counts only bags whose valid completion ET date equals the selected day."
        )
    else:
        expected_total = carry_in_count + new_sent_count - overlap_carry_and_new
        scope = "selected_day_cumulative"
        population_source = "selected_day_cumulative"
        timing_variance_reason = (
            "Current Vendor Home is a live moment-in-time snapshot. Selected-day At Vendor "
            "total uses carry-in at midnight plus new sent-to-vendor during the ET day."
        )
        reconciliation_note = (
            "Current Vendor Home does not control selected-day total. "
            "Selected-day total = carry-in open at midnight + new sent-to-vendor today."
        )

    def _row_svc(row: Mapping[str, Any]) -> str:
        return _normalize_service(row.get("service_type") or row.get("service_bucket"))

    def _row_completed_today(row: Mapping[str, Any]) -> bool:
        return row.get("at_vendor_status") == AV_STATUS_COMPLETED or bool(row.get("completed_during_et_day"))

    def _row_pending_now(row: Mapping[str, Any]) -> bool:
        # Ordinary Pending excludes both Completed and In-Review.
        return not _row_completed_today(row) and not _row_in_review(row)

    rush_total = sum(1 for r in rows if r.get("rush_bucket") == AV_RUSH)
    non_rush_total = sum(1 for r in rows if r.get("rush_bucket") == AV_NON_RUSH)
    rush_pending = sum(
        1 for r in rows if r.get("rush_bucket") == AV_RUSH and _row_pending_now(r)
    )
    from backend.rinse_at_vendor_pending_explanation import summarize_rush_pending_why

    rush_pending_why_summary = summarize_rush_pending_why(
        [r for r in rows if not _row_in_review(r)]
    )

    rush_completed = sum(
        1 for r in rows if r.get("rush_bucket") == AV_RUSH and _row_completed_today(r)
    )
    rush_in_review = sum(
        1 for r in rows if r.get("rush_bucket") == AV_RUSH and _row_in_review(r)
    )
    non_rush_pending = sum(
        1 for r in rows if r.get("rush_bucket") == AV_NON_RUSH and _row_pending_now(r)
    )
    non_rush_completed = sum(
        1 for r in rows if r.get("rush_bucket") == AV_NON_RUSH and _row_completed_today(r)
    )
    non_rush_in_review = sum(
        1 for r in rows if r.get("rush_bucket") == AV_NON_RUSH and _row_in_review(r)
    )
    wf_total = sum(1 for r in rows if _row_svc(r) == "WF")
    wf_pending = sum(
        1 for r in rows if _row_svc(r) == "WF" and _row_pending_now(r)
    )
    wf_completed = sum(
        1 for r in rows if _row_svc(r) == "WF" and _row_completed_today(r)
    )
    wf_in_review = sum(
        1 for r in rows if _row_svc(r) == "WF" and _row_in_review(r)
    )
    hd_total = sum(1 for r in rows if _row_svc(r) == "HD")
    hd_pending = sum(
        1 for r in rows if _row_svc(r) == "HD" and _row_pending_now(r)
    )
    hd_completed = sum(
        1 for r in rows if _row_svc(r) == "HD" and _row_completed_today(r)
    )
    hd_in_review = sum(
        1 for r in rows if _row_svc(r) == "HD" and _row_in_review(r)
    )
    completed_today_count = len(completed_rows)

    t_emp = time.perf_counter()
    from backend.rinse_employee_completed_bags import build_employee_completed_bags_today
    from backend.rinse_simple_shift_performance import _load_bag_metadata

    workload_bag_ids = [
        str(r.get("bag_id") or "").strip().upper() for r in rows if r.get("bag_id")
    ]
    completed_bag_ids = [
        str(r.get("bag_id") or "").strip().upper() for r in completed_rows if r.get("bag_id")
    ]
    if hasattr(cursor, "execute"):
        registry_meta_by_bag = _load_bag_metadata(cursor, org, workload_bag_ids)
        employee_completed_bags_today = build_employee_completed_bags_today(
            cursor,
            org,
            completed_rows=completed_rows,
            workload_rows=rows,
            # Use completion-supplemented events so WF post-processing gates
            # (and productivity attribution) match row completion evaluation.
            events_by_bag=completion_events_by_bag,
            selected_date_et=selected_date_et,
            registry_meta_by_bag=registry_meta_by_bag,
        )
    else:
        employee_completed_bags_today = {
            "employees": [],
            "reconciliation": {
                "ok": True,
                "workload_completed_today": completed,
                "credited_total": 0,
            },
            "reconciliation_banner": {},
            "workload_based_productivity": True,
        }
    step_ms["employee_completed_bags_ms"] = round((time.perf_counter() - t_emp) * 1000, 1)

    cards = [
        {
            "id": "av_daily_workload",
            "label": "Daily Workload",
            "module_tag": MOD_AT_VENDOR_TOTAL,
            "count": selected_day_total,
            "records_count": selected_day_total,
            "clickable": False,
            "level": 1,
        },
        {
            "id": "av_pending",
            "label": "Pending",
            "module_tag": MOD_AT_VENDOR_PENDING,
            "count": pending,
            "records_count": pending,
            "clickable": True,
            "level": 1,
        },
        {
            "id": "av_completed_today",
            "label": "Completed Today",
            "module_tag": MOD_AT_VENDOR_COMPLETED,
            "count": completed,
            "records_count": completed,
            "clickable": True,
            "level": 1,
        },
        {
            "id": "av_in_review",
            "label": "In Review",
            "module_tag": MOD_AT_VENDOR_IN_REVIEW,
            "count": in_review,
            "records_count": in_review,
            "clickable": True,
            "level": 1,
        },
        {
            "id": "av_rush",
            "label": "Rush",
            "module_tag": "at_vendor_rush",
            "count": rush_total,
            "records_count": rush_total,
            "clickable": True,
            "level": 2,
            "parent": "pending",
        },
        {
            "id": "av_non_rush",
            "label": "Non-Rush",
            "module_tag": "at_vendor_non_rush",
            "count": non_rush_total,
            "records_count": non_rush_total,
            "clickable": True,
            "level": 2,
            "parent": "pending",
        },
        {
            "id": "av_wf",
            "label": "WF",
            "module_tag": "at_vendor_wf",
            "count": wf_total,
            "records_count": wf_total,
            "clickable": True,
            "level": 3,
        },
        {
            "id": "av_hd",
            "label": "HD",
            "module_tag": "at_vendor_hd",
            "count": hd_total,
            "records_count": hd_total,
            "clickable": True,
            "level": 3,
        },
        {
            "id": "av_completed_earlier_still_present",
            "label": "Completed Earlier — Still at VeeWash",
            "module_tag": "completed_before_day_start_still_present",
            "count": len(still_present_rows),
            "records_count": len(still_present_rows),
            "clickable": True,
            "level": "monitoring",
            "informational": True,
        },
        {
            "id": "av_changed_rush",
            "label": "Changed to Rush",
            "module_tag": MOD_AT_VENDOR_CHANGED_RUSH,
            "count": changed_to_rush,
            "records_count": changed_to_rush,
            "clickable": True,
            "highlight": True,
        },
    ]

    out = {
        "live": not population_meta.get("at_vendor_presence_stale")
        and population_meta.get("daily_metrics_reliable", True),
        "at_vendor_live": not population_meta.get("at_vendor_presence_stale")
        and population_meta.get("daily_metrics_reliable", True),
        "at_vendor_under_review": bool(population_meta.get("at_vendor_presence_stale"))
        or population_meta.get("daily_metrics_reliable") is False,
        "at_vendor_stale_reason": population_meta.get("at_vendor_stale_reason"),
        "selected_date_et": selected_date_et.isoformat(),
        "day_start_et": start_of_day_et.isoformat(),
        "day_end_et": day_end_et.isoformat(),
        "evaluated_as_of_et": as_of_end.isoformat(),
        "start_of_day_et": start_of_day_et.isoformat(),
        "end_of_day_et": day_end_et.isoformat(),
        "baseline_scrape_run_id": population_meta.get("baseline_scrape_run_id"),
        "baseline_source_batch_id": population_meta.get("baseline_source_batch_id"),
        "baseline_scrape_finished_at_et": population_meta.get("baseline_scrape_finished_at_et"),
        "baseline_selection_type": population_meta.get("baseline_selection_type"),
        "baseline_seed_original_row_count": population_meta.get("baseline_seed_original_row_count"),
        "baseline_seed_query_row_count": population_meta.get("baseline_seed_query_row_count"),
        "baseline_seed_incomplete": population_meta.get("baseline_seed_incomplete"),
        "daily_metrics_reliable": population_meta.get("daily_metrics_reliable", True),
        "daily_metrics_status": population_meta.get("daily_metrics_status"),
        "daily_metrics_warning": population_meta.get("daily_metrics_warning"),
        "daily_metrics_ui_warning": population_meta.get("daily_metrics_ui_warning"),
        "provisional_total": selected_day_total
        if population_meta.get("daily_metrics_reliable") is False
        else None,
        "provisional_pending": pending if population_meta.get("daily_metrics_reliable") is False else None,
        "provisional_completed": completed if population_meta.get("daily_metrics_reliable") is False else None,
        "start_of_day_carry_in_count": population_meta.get("start_of_day_carry_in_count"),
        "same_day_arrivals_count": population_meta.get("same_day_arrivals_count"),
        "same_day_arrivals_from_sent_to_vendor_count": population_meta.get(
            "same_day_arrivals_from_sent_to_vendor_count"
        ),
        "same_day_arrivals_from_scrape_count": population_meta.get("same_day_arrivals_from_scrape_count"),
        "baseline_snapshot_count": population_meta.get("baseline_snapshot_count"),
        "completed_before_day_start_count": population_meta.get("completed_before_day_start_count"),
        "start_of_day_open_carry_in_count": population_meta.get("start_of_day_open_carry_in_count"),
        "daily_workload_total": population_meta.get("daily_workload_total"),
        "completed_during_selected_day_count": population_meta.get("completed_during_selected_day_count"),
        "pending_as_of_selected_day_count": population_meta.get("pending_as_of_selected_day_count"),
        "completed_today_count": completed_today_count,
        "employee_completed_bags_today": employee_completed_bags_today,
        "pending_count": pending,
        "rush_total": rush_total,
        "rush_pending": rush_pending,
        "rush_pending_why_summary": rush_pending_why_summary,
        "rush_completed": rush_completed,
        "rush_in_review": rush_in_review,
        "non_rush_total": non_rush_total,
        "non_rush_pending": non_rush_pending,
        "non_rush_completed": non_rush_completed,
        "non_rush_in_review": non_rush_in_review,
        "wf_total": wf_total,
        "wf_pending": wf_pending,
        "wf_completed": wf_completed,
        "wf_in_review": wf_in_review,
        "hd_total": hd_total,
        "hd_pending": hd_pending,
        "hd_completed": hd_completed,
        "hd_in_review": hd_in_review,
        "in_review": in_review,
        "in_review_count": in_review,
        "completed_before_day_start_still_present_count": len(still_present_rows),
        "completed_before_day_start_still_present_rows": still_present_rows,
        "rows": rows,
        "cards": cards,
        "total": selected_day_total,
        "days_load_total": selected_day_total,
        "pending": pending,
        "completed": completed,
        "off_portal_stale_pending_excluded_count": len(
            off_portal_filter_meta.get("off_portal_stale_pending_excluded") or []
        ),
        "off_portal_completed_retained_count": len(
            off_portal_filter_meta.get("off_portal_completed_retained_in_days_load") or []
        ),
        "portal_scrape_rejected_excluded": list(
            off_portal_filter_meta.get("portal_scrape_rejected_excluded") or []
        ),
        "portal_scrape_rejected_excluded_count": len(
            off_portal_filter_meta.get("portal_scrape_rejected_excluded") or []
        ),
        "changed_to_rush": changed_to_rush,
        "operational_exceptions": {
            "needs_verification_count": len(needs_verification_rows),
            "needs_verification_rows": needs_verification_rows,
        },
        "audit_ledger": {
            "workload_ledger": workload_ledger_block,
            "workload_breakout": {
                "active_today": {
                    "total": workload_ledger_block.get("active_today_total"),
                    "new_today": workload_ledger_block.get("new_today"),
                    "carryover_yesterday": workload_ledger_block.get("carryover_yesterday"),
                    "resends_today": workload_ledger_block.get("resends_today"),
                },
                "historical_backlog": {
                    "total": workload_ledger_block.get("historical_backlog_total"),
                    "needs_verification": workload_ledger_block.get(
                        "historical_backlog_needs_verification"
                    ),
                },
                "excluded_cleanup": {
                    "completed_before_day": workload_ledger_block.get(
                        "excluded_completed_before_day"
                    ),
                    "rejected": workload_ledger_block.get("excluded_rejected"),
                    "total": workload_ledger_block.get("excluded_total"),
                },
                "ledger_total": workload_ledger_block.get("ledger_total"),
                "active_today_reconciles": workload_ledger_block.get("active_today_reconciles"),
                "ledger_total_reconciles": workload_ledger_block.get("ledger_total_reconciles"),
            },
        }
        if workload_ledger_block
        else {},
        # Back-compat for callers still reading workload_ledger at top level.
        "workload_ledger": workload_ledger_block,
        "total_equals_pending_plus_completed": selected_day_total == pending + completed,
        "uses_scans": True,
        "scope": scope,
        "population_source": population_source,
        "uses_clean_veewash_baseline": uses_clean_baseline,
        "current_live_vendor_home_total": current_live_vendor_home_total,
        "vendor_home_at_veewash_total": current_live_vendor_home_total,
        "current_portal_snapshot_total": int(
            population_meta.get("current_portal_snapshot_total") or current_live_vendor_home_total
        ),
        "portal_snapshot_yet_to_process": population_meta.get("portal_snapshot_yet_to_process"),
        "portal_snapshot_yet_to_process_reliable": population_meta.get(
            "portal_snapshot_yet_to_process_reliable"
        ),
        "portal_snapshot_yet_to_process_source": population_meta.get(
            "portal_snapshot_yet_to_process_source"
        ),
        "bags_gone_from_portal_but_in_workload_count": len(gone_but_counted),
        "scan_only_arrivals_blocked_count": population_meta.get("scan_only_arrivals_blocked_count"),
        "selected_day_at_vendor_total": selected_day_total,
        "carry_in_open_at_midnight_count": population_meta.get("carry_in_open_at_midnight_count"),
        "new_sent_to_vendor_today_count": population_meta.get("new_sent_to_vendor_today_count"),
        "total_reconciles_to_vendor_home": False,
        "reconciliation": {
            "current_live_vendor_home_total": current_live_vendor_home_total,
            "selected_day_at_vendor_total": selected_day_total,
            "carry_in_open_at_midnight_count": population_meta.get("carry_in_open_at_midnight_count"),
            "new_sent_to_vendor_today_count": population_meta.get("new_sent_to_vendor_today_count"),
            "portal_live_supplement_count": population_meta.get("portal_live_supplement_count"),
            "new_during_selected_day_count": population_meta.get("new_during_selected_day_count"),
            "at_vendor_total": selected_day_total,
            "at_vendor_pending": pending,
            "at_vendor_completed": completed,
            "difference_total_vs_live_vendor_home": selected_day_total - current_live_vendor_home_total,
            "difference_pending_vs_live_vendor_home": pending_diff_vs_live,
            "difference_completed_vs_live_vendor_home": completed_diff_vs_live,
            "total_reconciles_to_selected_day_formula": (
                selected_day_total == expected_total
            ),
            "overlap_carry_in_and_new_sent_count": overlap_carry_and_new,
            "pending_within_timing_tolerance": abs(pending_diff_vs_live) <= timing_tolerance,
            "completed_within_timing_tolerance": abs(completed_diff_vs_live) <= timing_tolerance,
            "timing_tolerance_bags": timing_tolerance,
            "timing_variance_reason": timing_variance_reason,
            "note": reconciliation_note,
        },
        "population_meta": population_meta,
        "presence_meta": population_meta,
        "perf": {
            "presence_bags": current_live_vendor_home_total,
            "selected_day_bags": selected_day_total,
            "scoped_bags": selected_day_total,
            "scan_events_loaded": scan_events_loaded,
            "carry_in_events_reused": carry_in_events_reused,
            "uses_purpose_filter": True,
            "carry_in_candidate_bags_scanned": population_meta.get("carry_in_candidate_bags_scanned"),
            "sent_before_candidate_count": population_meta.get("sent_before_candidate_count"),
            "total_build_ms": round((time.perf_counter() - t0) * 1000, 1),
            "step_ms": step_ms,
        },
    }
    # Step-1 activation gate (feature-flagged, org 3 + activation date forward).
    _step1_active = False
    try:
        from backend.rinse_veewash_workload import (
            VEEWASH_ORG_ID,
            get_step1_activation_date,
            is_step1_enabled,
        )

        if org == VEEWASH_ORG_ID and is_step1_enabled(cursor, org):
            _act = get_step1_activation_date(cursor, org)
            _step1_active = _act is not None and selected_date_et >= _act
    except Exception:
        _step1_active = False

    if _step1_active:
        # Step 1 is the authoritative read for today/future. The legacy day's-load
        # invariants are known to be inconsistent on live data (the motivation for
        # this redesign) and must not take down the dashboard; record violations.
        legacy_warnings: list[str] = []
        for _validate in (validate_days_load_invariant, validate_pending_completed_disjoint):
            try:
                _validate(out)
            except AssertionError as exc:
                legacy_warnings.append(str(exc))
        try:
            validate_no_scrape_rejected_operational_pending(
                out, portal_scrape_rejected_ids=portal_scrape_rejected_ids
            )
        except AssertionError as exc:
            legacy_warnings.append(str(exc))
        out["veewash_step1_legacy_invariant_warnings"] = legacy_warnings
    else:
        validate_days_load_invariant(out)
        validate_pending_completed_disjoint(out)
        validate_no_scrape_rejected_operational_pending(
            out,
            portal_scrape_rejected_ids=portal_scrape_rejected_ids,
        )
    if hasattr(cursor, "execute"):
        try:
            from backend.rinse_completed_bags_reconciliation import (
                attach_completed_reconciliation_to_module,
            )

            attach_completed_reconciliation_to_module(
                cursor,
                org,
                out,
                selected_date_et=selected_date_et,
            )
        except Exception:
            out.setdefault(
                "completed_bags_reconciliation",
                {"error": "completed_bags_reconciliation_failed"},
            )
        try:
            from backend.rinse_completion_review import (
                build_completion_review_dashboard_block,
            )

            # Already synced + counted as the "In Review" segment during the build
            # (rows tagged / injected, pending & totals adjusted). Here we only
            # attach the dashboard block and keep review bags out of the
            # Needs-Verification exception list.
            review_block = build_completion_review_dashboard_block(
                cursor,
                org,
                selected_date_et=selected_date_et,
                confirmed_completed_count=int(out.get("completed") or 0),
                sync=False,
            )
            out["completion_review"] = review_block
            review_ids = {
                str(b).strip().upper()
                for b in (review_block.get("bag_ids") or [])
                if b
            }
            if review_ids:
                exc = out.get("operational_exceptions")
                if isinstance(exc, dict):
                    nv_rows = [
                        r
                        for r in (exc.get("needs_verification_rows") or [])
                        if str(r.get("bag_id") or "").strip().upper() not in review_ids
                    ]
                    exc["needs_verification_rows"] = nv_rows
                    exc["needs_verification_count"] = len(nv_rows)
        except Exception:
            out.setdefault(
                "completion_review",
                {"error": "completion_review_failed", "review_required_count": 0, "rows": []},
            )

    # --- Step 1 VeeWash workload (feature-flagged; org 3 + activation date forward) ---
    # Read-only. For flag OFF or dates before the activation date this is a no-op and
    # the existing dashboard logic is unchanged. Rollback = veewash_step1_enabled=false.
    try:
        from backend.rinse_veewash_workload import (
            VEEWASH_ORG_ID,
            build_step1_headline_summary,
            build_today_validation,
            build_veewash_daily_workload,
            get_step1_activation_date,
            is_step1_enabled,
        )

        out["veewash_step1_active"] = False
        if org == VEEWASH_ORG_ID and is_step1_enabled(cursor, org):
            activation = get_step1_activation_date(cursor, org)
            if activation is not None and selected_date_et >= activation:
                s1 = build_veewash_daily_workload(
                    cursor, org, selected_date_et=selected_date_et
                )
                s1["today_validation"] = build_today_validation(
                    s1, selected_date_et=selected_date_et
                )
                s1["activation_date_et"] = activation.isoformat()
                out["veewash_step1"] = s1
                out["veewash_step1_active"] = True
                out["veewash_step1_summary"] = build_step1_headline_summary(
                    s1, selected_date_et=selected_date_et, activation_date=activation
                )
    except Exception:
        out.setdefault("veewash_step1_active", False)
        out.setdefault("veewash_step1", {"error": "veewash_step1_failed"})

    return out
