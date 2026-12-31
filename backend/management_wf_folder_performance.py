"""Canonical WF Folder Performance calculation layer (Management → Performance).

Reuses Employee Productivity / Folder dual-rate primitives:
- Evidence PRE only for lbs credit
- RINSE_WF + FOLDER shift_job_segments as session population
- Completion timestamp from day-bag productivity projection

Does NOT use Folding→Clean gaming board rates.
Does NOT manufacture Folder sessions for unmapped bags.

WF PRE pounds: same canonical current-cycle authority as Management Rinse WF
(``load_bag_weight_map`` + ``authoritative_evidence_pre_lbs``). Stale day-bag
``pre_weight_lbs`` / ``productivity_weight_lbs`` must not drive rates.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Sequence

from backend.business_time import business_today
from backend.management_wf_folder_attribution import (
    apply_override_to_bag,
    load_active_attribution_overrides,
)
from backend.management_wf_folder_fold_attribution import (
    EXCEPTION_NEEDS_ATTRIBUTION,
    EXCEPTION_OUTSIDE_FOLDER_SESSION,
    enrich_folder_performance_bags_with_oi_fold_attribution,
    is_provable_folder_employee,
)
from backend.rinse_bag_completion import normalize_bag_id
from backend.rinse_employee_productivity_sessions import (
    ASSIGNMENT_NEEDS_REVIEW,
    ASSIGNMENT_UNASSIGNED,
    DEFAULT_ROLE_FILTER_KEY,
    assign_bag_to_session,
    assign_session_display_codes,
    build_payroll_session,
    customer_name_or_unknown,
    resolve_customer_names_for_bags,
)
from backend.rinse_folding_et import eastern_now
from backend.rinse_folding_folder_role_productivity import (
    CATEGORY_CODE_RINSE_WF,
    ROLE_CODE_FOLDER,
    _bag_credited_lbs_pre,
    _hours,
    _rate,
    load_day_job_segments_by_user,
    load_shift_sessions_by_id,
)
from backend.rinse_step1_productivity_fast import load_completed_productivity_day_bags

# UI presets (engine also supports full comparison set).
COMPARE_TODAY = "today"
COMPARE_SAME_WEEKDAY_LAST_WEEK = "same_weekday_last_week"
COMPARE_7D = "7d"
COMPARE_30D = "30d"
COMPARE_LAST_N = "last_n"
COMPARE_WEEK = "week"
COMPARE_PREV_WEEK = "prev_week"
COMPARE_MONTH = "month"
COMPARE_PREV_MONTH = "prev_month"
COMPARE_PREV_DAY = "prev_day"
COMPARE_CUSTOM = "custom"

DEFAULT_LAST_N_SESSIONS = 10

CREDITED_WEIGHT_BASIS_CANONICAL_PRE = "CANONICAL_CURRENT_CYCLE_PRE"


def apply_canonical_pre_to_folder_performance_bags(
    cursor,
    organization_id: int,
    selected_date_et: date,
    bags: Sequence[Mapping[str, Any]],
    *,
    preloaded_timelines: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Overlay shared canonical PRE onto Folder Performance bag rows.

    Source of truth matches Management Rinse WF PRE:
    manager correction > latest portal wf_lbs_num > approved fallback
    via ``load_bag_weight_map`` / ``authoritative_evidence_pre_lbs``.

    Settled bulk-only credit stays 0 (no standard WF-lb credit).
    Does not rewrite persisted day-bag columns — read-path only.
    """
    from backend.rinse_current_cycle_weight import authoritative_evidence_pre_lbs
    from backend.rinse_settled_bulk_only_weight import (
        PROD_EXCLUSION_SETTLED_BULK_ONLY,
        row_is_settled_bulk_only_for_productivity,
    )
    from backend.rinse_veewash_review import load_bag_weight_map

    out = [dict(b) for b in bags]
    ids = [normalize_bag_id(b.get("bag_id")) for b in out if normalize_bag_id(b.get("bag_id"))]
    if not ids:
        return out
    weight_map = load_bag_weight_map(
        cursor,
        int(organization_id),
        ids,
        selected_date_et=selected_date_et,
        include_settled_bulk_post=False,
        preloaded_timelines=preloaded_timelines,
    )
    for bag in out:
        bid = normalize_bag_id(bag.get("bag_id"))
        if not bid:
            continue
        if row_is_settled_bulk_only_for_productivity(bag):
            bag["credited_weight_lbs"] = 0.0
            bag["credited_lbs"] = 0.0
            bag["credited_weight_source"] = PROD_EXCLUSION_SETTLED_BULK_ONLY
            bag["credited_weight_basis"] = CREDITED_WEIGHT_BASIS_CANONICAL_PRE
            continue
        pre = authoritative_evidence_pre_lbs(weight_map.get(bid) or {})
        if pre is None:
            bag["credited_weight_lbs"] = None
            bag["credited_lbs"] = None
            bag["missing_production_credit_weight"] = True
            bag["credited_weight_basis"] = CREDITED_WEIGHT_BASIS_CANONICAL_PRE
            continue
        pre_f = float(pre)
        bag["credited_weight_lbs"] = pre_f
        bag["credited_lbs"] = pre_f
        bag["pre_weight_lbs"] = pre_f
        bag["evidence_pre_weight_lbs"] = pre_f
        bag["credited_weight_source"] = "EVIDENCE_PRE"
        bag["pre_weight_source"] = "canonical_current_cycle_resolver"
        bag["missing_production_credit_weight"] = False
        bag["credited_weight_basis"] = CREDITED_WEIGHT_BASIS_CANONICAL_PRE
        # Drop stale projected POST-era productivity_weight so PRE keys win.
        bag.pop("productivity_weight_lbs", None)
    return out


def _parse_dt(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo else raw
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return ts.replace(tzinfo=None) if ts.tzinfo else ts


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat(sep=" ", timespec="seconds")


def _fmt_clock(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    hour = dt.hour % 12 or 12
    ampm = "PM" if dt.hour >= 12 else "AM"
    return f"{hour}:{dt.minute:02d} {ampm}"


def _fmt_duration_seconds(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    total = int(round(max(0.0, float(seconds))))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours and mins:
        return f"{hours}h {mins}m"
    if hours:
        return f"{hours}h 00m"
    if mins and secs:
        return f"{mins}m {secs}s"
    if mins:
        return f"{mins}m"
    return f"{secs}s"


def _fmt_duration_hours(hours: float | None) -> str | None:
    if hours is None:
        return None
    return _fmt_duration_seconds(float(hours) * 3600.0)


def _pct_delta(current: float | None, baseline: float | None) -> float | None:
    if current is None or baseline is None or baseline == 0:
        return None
    return round(((float(current) - float(baseline)) / float(baseline)) * 100.0, 1)


def resolve_comparison_window(
    *,
    anchor_date_et: date,
    compare: str,
    last_n: int = DEFAULT_LAST_N_SESSIONS,
    custom_start: date | None = None,
    custom_end: date | None = None,
) -> dict[str, Any]:
    """Reusable comparison engine window resolver."""
    key = str(compare or COMPARE_TODAY).strip().lower()
    n = max(1, int(last_n or DEFAULT_LAST_N_SESSIONS))

    if key == COMPARE_TODAY:
        return {
            "compare": COMPARE_TODAY,
            "label": "Today",
            "mode": "dates",
            "dates": [anchor_date_et],
            "date_start_et": anchor_date_et,
            "date_end_et": anchor_date_et,
        }
    if key == COMPARE_PREV_DAY:
        d = anchor_date_et - timedelta(days=1)
        return {
            "compare": COMPARE_PREV_DAY,
            "label": "Previous Day",
            "mode": "dates",
            "dates": [d],
            "date_start_et": d,
            "date_end_et": d,
        }
    if key == COMPARE_SAME_WEEKDAY_LAST_WEEK:
        d = anchor_date_et - timedelta(days=7)
        return {
            "compare": COMPARE_SAME_WEEKDAY_LAST_WEEK,
            "label": "Same Day Last Week",
            "mode": "dates",
            "dates": [d],
            "date_start_et": d,
            "date_end_et": d,
            "baseline_of": anchor_date_et.isoformat(),
        }
    if key == COMPARE_7D:
        start = anchor_date_et - timedelta(days=6)
        dates = [start + timedelta(days=i) for i in range(7)]
        return {
            "compare": COMPARE_7D,
            "label": "7 Days",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": anchor_date_et,
        }
    if key == COMPARE_30D:
        start = anchor_date_et - timedelta(days=29)
        dates = [start + timedelta(days=i) for i in range(30)]
        return {
            "compare": COMPARE_30D,
            "label": "30 Days",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": anchor_date_et,
        }
    if key == COMPARE_WEEK:
        start = anchor_date_et - timedelta(days=anchor_date_et.weekday())
        dates = [start + timedelta(days=i) for i in range(7)]
        return {
            "compare": COMPARE_WEEK,
            "label": "This Week",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": start + timedelta(days=6),
        }
    if key == COMPARE_PREV_WEEK:
        this_start = anchor_date_et - timedelta(days=anchor_date_et.weekday())
        start = this_start - timedelta(days=7)
        dates = [start + timedelta(days=i) for i in range(7)]
        return {
            "compare": COMPARE_PREV_WEEK,
            "label": "Previous Week",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": start + timedelta(days=6),
        }
    if key == COMPARE_MONTH:
        start = anchor_date_et.replace(day=1)
        if start.month == 12:
            end = date(start.year + 1, 1, 1) - timedelta(days=1)
        else:
            end = date(start.year, start.month + 1, 1) - timedelta(days=1)
        end = min(end, anchor_date_et)
        dates = []
        cur = start
        while cur <= end:
            dates.append(cur)
            cur += timedelta(days=1)
        return {
            "compare": COMPARE_MONTH,
            "label": "This Month",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": end,
        }
    if key == COMPARE_PREV_MONTH:
        first_this = anchor_date_et.replace(day=1)
        end = first_this - timedelta(days=1)
        start = end.replace(day=1)
        dates = []
        cur = start
        while cur <= end:
            dates.append(cur)
            cur += timedelta(days=1)
        return {
            "compare": COMPARE_PREV_MONTH,
            "label": "Previous Month",
            "mode": "dates",
            "dates": dates,
            "date_start_et": start,
            "date_end_et": end,
        }
    if key == COMPARE_LAST_N:
        # Look back enough calendar days to collect N Folder sessions.
        lookback_days = max(14, n * 3)
        start = anchor_date_et - timedelta(days=lookback_days - 1)
        dates = [start + timedelta(days=i) for i in range(lookback_days)]
        return {
            "compare": COMPARE_LAST_N,
            "label": f"Last {n} Sessions",
            "mode": "last_n_sessions",
            "last_n": n,
            "dates": dates,
            "date_start_et": start,
            "date_end_et": anchor_date_et,
        }
    if key == COMPARE_CUSTOM:
        if custom_start is None or custom_end is None:
            raise ValueError("custom_start and custom_end required for custom compare")
        if custom_end < custom_start:
            custom_start, custom_end = custom_end, custom_start
        dates = []
        cur = custom_start
        while cur <= custom_end:
            dates.append(cur)
            cur += timedelta(days=1)
        return {
            "compare": COMPARE_CUSTOM,
            "label": "Custom",
            "mode": "dates",
            "dates": dates,
            "date_start_et": custom_start,
            "date_end_et": custom_end,
        }
    # Default: today
    return resolve_comparison_window(
        anchor_date_et=anchor_date_et, compare=COMPARE_TODAY, last_n=n
    )


def weighted_aggregate_rates(
    *,
    total_orders: int,
    total_pre_lbs: float,
    total_session_hours: float | None,
) -> dict[str, Any]:
    """Canonical aggregate rates — never average individual percentages."""
    hours = float(total_session_hours) if total_session_hours is not None else None
    bags_hr = _rate(total_orders, hours) if hours and hours > 0 else None
    lbs_hr = _rate(total_pre_lbs, hours) if hours and hours > 0 else None
    hours_out = round(hours, 4) if hours is not None else None
    return {
        "orders_completed": int(total_orders),
        "total_pre_lbs": round(float(total_pre_lbs), 2),
        # session_hours / total_hours: Σ credited Folder performance hours
        # (not wall-clock earliest-start → latest-end).
        "session_hours": hours_out,
        "total_hours": hours_out,
        "bags_per_hour": bags_hr,
        "lbs_per_hour": lbs_hr,
        "credited_weight_basis": "EVIDENCE_PRE",
        "aggregate_method": "weighted_totals",
    }


def compute_order_completion_timing(
    orders: Sequence[Mapping[str, Any]],
    *,
    session_start: datetime,
) -> list[dict[str, Any]]:
    """Diagnostic per-order timing from completion chronology (not Folder gaming).

    First order: completion − session start
    Subsequent: completion − previous completion
    End-of-session idle is NOT added to the final bag.
    """
    sorted_orders = sorted(
        [dict(o) for o in orders if isinstance(o, Mapping)],
        key=lambda o: (_parse_dt(o.get("completion_time") or o.get("completion_timestamp")) or datetime.min,
                       str(o.get("bag_id") or "")),
    )
    out: list[dict[str, Any]] = []
    prev_ts: datetime | None = None
    for idx, order in enumerate(sorted_orders):
        ts = _parse_dt(order.get("completion_time") or order.get("completion_timestamp"))
        time_taken_sec = None
        timing_basis = None
        if ts is not None:
            if idx == 0 or prev_ts is None:
                time_taken_sec = max(0.0, (ts - session_start).total_seconds())
                timing_basis = "session_start"
            else:
                time_taken_sec = max(0.0, (ts - prev_ts).total_seconds())
                timing_basis = "prior_completion"
            prev_ts = ts
        row = dict(order)
        row["completion_time_et"] = _iso(ts)
        row["time_taken_seconds"] = (
            int(round(time_taken_sec)) if time_taken_sec is not None else None
        )
        row["time_taken_label"] = _fmt_duration_seconds(time_taken_sec)
        row["timing_basis"] = timing_basis
        row["order_sequence"] = idx + 1
        out.append(row)
    return out


def _is_folder_segment(seg: Mapping[str, Any]) -> bool:
    cat = str(seg.get("category_code") or "").strip().upper()
    role = str(seg.get("role_code") or "").strip().upper()
    return cat == CATEGORY_CODE_RINSE_WF and role == ROLE_CODE_FOLDER


def _segment_is_open(seg: Mapping[str, Any]) -> bool:
    return _parse_dt(seg.get("ended_at")) is None


def _employee_picker_label(rinse_name: str, mapping: Mapping[str, Any] | None) -> str:
    """Show WashPro display name when it differs from the Rinse scan name."""
    rinse = str(rinse_name or "").strip()
    if not isinstance(mapping, Mapping):
        return rinse
    display = str(mapping.get("display_name") or mapping.get("user_name") or "").strip()
    if display and display.casefold() != rinse.casefold():
        return f"{display} · {rinse}"
    return rinse or display


def _build_sessions_from_segments(
    segments: Sequence[Mapping[str, Any]],
    *,
    selected_date_et: date,
    sessions_by_id: Mapping[int, Mapping[str, Any]],
    now_et: datetime | None,
    folder_only: bool = True,
    open_only: bool = False,
    manual_destination_only: bool = False,
) -> list[dict[str, Any]]:
    segs = sorted(
        [s for s in segments if isinstance(s, Mapping)],
        key=lambda s: (_parse_dt(s.get("started_at")) or datetime.min, int(s.get("id") or 0)),
    )
    built: list[dict[str, Any]] = []
    for idx, seg in enumerate(segs):
        if folder_only and not _is_folder_segment(seg):
            continue
        if open_only and not _segment_is_open(seg):
            continue
        sid = None
        try:
            if seg.get("shift_session_id") is not None:
                sid = int(seg["shift_session_id"])
        except (TypeError, ValueError):
            sid = None
        session_row = sessions_by_id.get(sid) if sid is not None else None
        next_start = None
        if idx + 1 < len(segs):
            next_start = _parse_dt(segs[idx + 1].get("started_at"))
        payload = build_payroll_session(
            seg,
            selected_date_et=selected_date_et,
            now_et=now_et,
            session_row=session_row,
            next_segment_start=next_start,
        )
        if payload:
            if manual_destination_only:
                payload["manual_destination_only"] = True
            built.append(payload)
    coded = assign_session_display_codes(built)
    if not manual_destination_only:
        return coded
    out: list[dict[str, Any]] = []
    for payload in coded:
        role = str(payload.get("role") or payload.get("role_code") or "Role").strip()
        tr = str(payload.get("time_range_label") or "").strip()
        if role and tr and not tr.lower().startswith(role.casefold()):
            payload["time_range_label"] = f"{role} · {tr}"
            code = payload.get("session_code") or "SESSION"
            payload["option_label"] = f"{code}\n{payload['time_range_label']}"
        out.append(payload)
    return out


def _clip_overlapping_folder_sessions(
    sessions: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Union Folder intervals. A later Folder segment owns time from its start.

    Operator and other roles are already omitted before this runs. Overlapping
    Folder segments are clipped so their durations are not added twice.
    """
    ordered = sorted(
        (dict(s) for s in sessions or [] if isinstance(s, Mapping)),
        key=lambda s: (
            s.get("_start_dt") or datetime.max,
            int(s.get("segment_id") or 0),
        ),
    )
    kept: list[dict[str, Any]] = []
    for i, sess in enumerate(ordered):
        start = sess.get("_start_dt")
        end = sess.get("_end_dt")
        if not isinstance(start, datetime) or not isinstance(end, datetime):
            kept.append(sess)
            continue
        if i + 1 < len(ordered):
            nxt = ordered[i + 1].get("_start_dt")
            if isinstance(nxt, datetime) and nxt >= start and end > nxt:
                sess["_end_dt"] = nxt
                sess["end_time"] = _iso(nxt)
                sess["role_status"] = "closed"
                sess["end_display"] = _iso(nxt)
                sess["end_source"] = "next_folder_segment_start"
                end = nxt
        if end <= start:
            continue
        kept.append(sess)
    return kept


def _build_folder_sessions_for_user(
    segments: Sequence[Mapping[str, Any]],
    *,
    selected_date_et: date,
    sessions_by_id: Mapping[int, Mapping[str, Any]],
    now_et: datetime | None,
) -> list[dict[str, Any]]:
    built = _build_sessions_from_segments(
        segments,
        selected_date_et=selected_date_et,
        sessions_by_id=sessions_by_id,
        now_et=now_et,
        folder_only=True,
    )
    return _clip_overlapping_folder_sessions(built)


def _public_destination_sessions(sessions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in sessions or []:
        out.append(
            {
                "session_id": s.get("session_id"),
                "session_code": s.get("session_code"),
                "segment_id": s.get("segment_id"),
                "time_range_label": s.get("time_range_label")
                or (
                    f"{_fmt_clock(s.get('_start_dt')) or '—'} – "
                    f"{'Open' if str(s.get('role_status') or '').lower() == 'open' else (_fmt_clock(s.get('_end_dt')) or '—')}"
                ),
                "start_time": s.get("start_time"),
                "end_time": s.get("end_time"),
                "role_status": s.get("role_status"),
                "role_code": s.get("role_code"),
                "manual_destination_only": bool(s.get("manual_destination_only")),
            }
        )
    return out


def _order_completion_ts(order: Mapping[str, Any]) -> datetime | None:
    return _parse_dt(
        order.get("completion_time_et")
        or order.get("completion_time")
        or order.get("completion_timestamp")
    )


def _operational_epoch_wall(cursor, organization_id: int):
    """Naive ET epoch wall for WF operational Performance, or None.

    Payroll/attendance never call this. MagicMock unit-test cursors are skipped
    so schema-cache lookups are not polluted.
    """
    if type(cursor).__module__.startswith("unittest.mock"):
        return None
    from backend.wf_ops_reset_epoch import epoch_scan_wall, get_wf_reset_epoch_at

    try:
        return epoch_scan_wall(get_wf_reset_epoch_at(cursor, int(organization_id)))
    except Exception:
        return None


def clip_folder_segments_to_epoch(
    segs_by_user: dict[int, list[dict[str, Any]]],
    epoch_wall: datetime | None,
) -> dict[int, list[dict[str, Any]]]:
    """Credit only the post-epoch portion of Folder segments.

    Copies rows. Does not update ``shift_job_segments``. A segment that starts
    before the epoch and ends after it keeps ``ended_at`` and moves ``started_at``
    forward to the epoch wall. A segment that ends at or before the epoch is dropped.
    """
    if epoch_wall is None:
        return segs_by_user
    wall = epoch_wall.replace(tzinfo=None) if epoch_wall.tzinfo else epoch_wall
    out: dict[int, list[dict[str, Any]]] = {}
    for uid, segs in (segs_by_user or {}).items():
        kept: list[dict[str, Any]] = []
        for seg in segs or []:
            row = dict(seg)
            start = row.get("started_at")
            end = row.get("ended_at")
            if isinstance(start, datetime) and start < wall:
                row["started_at"] = wall
                row["wf_ops_epoch_clipped"] = True
                start = wall
            if isinstance(end, datetime) and isinstance(start, datetime) and end <= start:
                continue
            kept.append(row)
        out[uid] = kept
    return out


def _load_operational_folder_segments(
    cursor,
    organization_id: int,
    user_ids: Sequence[int],
    *,
    selected_date_et: date,
):
    """Day segments for WF Performance, fenced at wf_reset_epoch_at when set."""
    epoch_wall = _operational_epoch_wall(cursor, organization_id)
    segs = load_day_job_segments_by_user(
        cursor,
        organization_id,
        user_ids,
        selected_date_et=selected_date_et,
        folder_only=False,
        not_ended_before=epoch_wall,
    )
    return clip_folder_segments_to_epoch(segs, epoch_wall)


def _latest_credited_completion_ts(orders: Sequence[Mapping[str, Any]]) -> datetime | None:
    times = [_order_completion_ts(o) for o in orders or []]
    times = [t for t in times if t is not None]
    return max(times) if times else None
    times = [_order_completion_ts(o) for o in orders or []]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def resolve_folder_performance_window(
    sess: Mapping[str, Any],
    orders: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Folder session boundary is the productivity denominator.

    OPEN: performance_end = current ET role end (segment start → now).
    CLOSED: performance_end = actual Folder segment end.
    Last credited completion is recorded and does not end the denominator.
    An open session with no completions still has hours; the rate is zero.
    """
    start = sess.get("_start_dt") or _parse_dt(sess.get("start_time"))
    role_end = sess.get("_end_dt") or _parse_dt(sess.get("end_time"))
    role_status = str(sess.get("role_status") or "").strip().lower()
    is_open = role_status == "open"
    latest = _latest_credited_completion_ts(orders)

    role_session_hours = None
    if start is not None and role_end is not None and role_end >= start:
        role_session_hours = _hours((role_end - start).total_seconds())

    performance_end = None
    performance_hours = None
    performance_basis = None

    if start is not None and role_end is not None and role_end >= start:
        performance_end = role_end
        performance_hours = role_session_hours
        performance_basis = "open_session_now" if is_open else "session_end"
    elif is_open:
        performance_basis = "open_no_end"
    elif role_status == "unresolved":
        performance_basis = "unresolved"

    return {
        "role_session_start": start,
        "role_session_end": role_end,
        "latest_completion": latest,
        "performance_end": performance_end,
        "role_session_hours": role_session_hours,
        "performance_hours": performance_hours,
        "performance_basis": performance_basis,
        "role_status": role_status,
        "recorded_hours": performance_hours,
        "non_folding_deduction_hours": 0.0,
    }


def _interval_seconds(start: datetime | None, end: datetime | None) -> float:
    if start is None or end is None or end <= start:
        return 0.0
    return (end - start).total_seconds()


def _merge_intervals(intervals: Sequence[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    ordered = sorted((start, end) for start, end in intervals if start is not None and end is not None and end > start)
    merged: list[tuple[datetime, datetime]] = []
    for start, end in ordered:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def non_folding_overlap_hours(
    session_start: datetime | None,
    session_end: datetime | None,
    intervals: Sequence[tuple[datetime, datetime]] | None,
) -> float:
    """Union of non-folding intervals that overlap the folder session, counted once."""
    if session_start is None or session_end is None or session_end <= session_start:
        return 0.0
    clipped = []
    for start, end in intervals or []:
        left = max(session_start, start)
        right = min(session_end, end)
        if right > left:
            clipped.append((left, right))
    seconds = sum(_interval_seconds(start, end) for start, end in _merge_intervals(clipped))
    return round(seconds / 3600.0, 4)


def _load_non_folding_intervals(
    cursor,
    organization_id: int,
    user_ids: Sequence[int],
    session_ids: Sequence[int],
    *,
    selected_date_et: date,
    now_et: datetime,
    preloaded_segments: Mapping[int, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[int, list[tuple[datetime, datetime]]]:
    from backend.ta_helpers import table_exists, table_has_column

    by_user: dict[int, list[tuple[datetime, datetime]]] = {int(uid): [] for uid in user_ids}
    try:
        breaks_ready = bool(session_ids) and table_exists(cursor, "shift_breaks")
        tasks_ready = bool(user_ids) and table_exists(cursor, "cleaning_task_activities")
    except Exception:
        breaks_ready = False
        tasks_ready = False
    segs = preloaded_segments
    if segs is None and user_ids:
        segs = load_day_job_segments_by_user(
            cursor,
            organization_id,
            list(user_ids),
            selected_date_et=selected_date_et,
            folder_only=False,
        )
    for uid, rows in (segs or {}).items():
        for seg in rows or []:
            if str(seg.get("role_code") or "").strip().upper() == "FOLDER":
                continue
            start = _parse_dt(seg.get("started_at") or seg.get("start_time"))
            end = _parse_dt(seg.get("ended_at") or seg.get("end_time")) or now_et
            if start is not None and end is not None and end > start:
                by_user.setdefault(int(uid), []).append((start, end))
    if breaks_ready:
        placeholders = ",".join(["%s"] * len(session_ids))
        cursor.execute(
            f"""
            SELECT s.user_id, b.break_start_at, b.break_end_at
            FROM shift_breaks b
            JOIN shift_sessions s ON s.id = b.shift_session_id
            WHERE b.shift_session_id IN ({placeholders})
            """,
            tuple(int(sid) for sid in session_ids),
        )
        for row in cursor.fetchall() or []:
            uid = row.get("user_id")
            start = _parse_dt(row.get("break_start_at"))
            end = _parse_dt(row.get("break_end_at")) or now_et
            if uid is None or start is None or end is None or end <= start:
                continue
            by_user.setdefault(int(uid), []).append((start, end))
    if tasks_ready:
        placeholders = ",".join(["%s"] * len(user_ids))
        kind_clause = ""
        if table_has_column(cursor, "cleaning_task_activities", "activity_kind"):
            kind_clause = " AND (activity_kind IS NULL OR activity_kind <> 'group_item')"
        void_clause = " AND voided_at IS NULL" if table_has_column(cursor, "cleaning_task_activities", "voided_at") else ""
        cursor.execute(
            f"""
            SELECT user_id, started_at, ended_at
            FROM cleaning_task_activities
            WHERE organization_id=%s AND business_date=%s
              AND user_id IN ({placeholders})
              AND started_at IS NOT NULL AND ended_at IS NOT NULL
              AND started_at <> ended_at
              {kind_clause}{void_clause}
            """,
            (int(organization_id), selected_date_et, *[int(uid) for uid in user_ids]),
        )
        for row in cursor.fetchall() or []:
            uid = row.get("user_id")
            start = _parse_dt(row.get("started_at"))
            end = _parse_dt(row.get("ended_at"))
            if uid is None or start is None or end is None or end <= start:
                continue
            by_user.setdefault(int(uid), []).append((start, end))
    return by_user


def _session_timing_labels(
    sess: Mapping[str, Any],
    perf: Mapping[str, Any],
) -> dict[str, str | None]:
    """Human labels. The denominator is the Folder session, not last completion."""
    start = perf.get("role_session_start")
    role_end = perf.get("role_session_end")
    role_status = str(perf.get("role_status") or "")
    role_hours = perf.get("role_session_hours")
    perf_hours = perf.get("performance_hours")

    if role_status == "open":
        time_range_label = f"{_fmt_clock(start) or '—'} – Open"
        duration_label = _fmt_duration_hours(perf_hours) if perf_hours else None
        if duration_label:
            time_range_label = f"{time_range_label} · {duration_label}"
        return {
            "time_range_label": time_range_label,
            "performance_through_label": None,
            "duration_label": duration_label,
        }

    end_clock = _fmt_clock(role_end) if role_end is not None else "—"
    duration_label = _fmt_duration_hours(role_hours) if role_hours else None
    time_range_label = f"{_fmt_clock(start) or '—'} – {end_clock}"
    if duration_label:
        time_range_label = f"{time_range_label} · {duration_label}"
    return {
        "time_range_label": time_range_label,
        "performance_through_label": None,
        "duration_label": duration_label,
    }


def _public_session_card(sess: Mapping[str, Any], orders: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    perf = resolve_folder_performance_window(sess, orders)
    start = perf.get("role_session_start")
    order_count = len(orders)
    pre_lbs = round(sum(_bag_credited_lbs_pre(o) for o in orders), 2)
    recorded_hours = perf.get("performance_hours")
    deduction = non_folding_overlap_hours(
        perf.get("role_session_start"),
        perf.get("role_session_end"),
        sess.get("_non_folding_intervals") or [],
    )
    perf_hours = recorded_hours
    if recorded_hours is not None:
        perf_hours = round(max(0.0, float(recorded_hours) - float(deduction)), 4)
    rates = weighted_aggregate_rates(
        total_orders=order_count,
        total_pre_lbs=pre_lbs,
        total_session_hours=perf_hours,
    )
    labels = _session_timing_labels(sess, perf)
    return {
        "session_id": sess.get("session_id"),
        "session_code": sess.get("session_code"),
        "segment_id": sess.get("segment_id"),
        "shift_session_id": sess.get("shift_session_id"),
        "employee": sess.get("employee"),
        "user_id": sess.get("user_id"),
        "start_time": _iso(start),
        "end_time": _iso(perf.get("role_session_end")),
        "end_display": sess.get("end_display"),
        "time_range_label": labels["time_range_label"],
        "performance_through_label": labels["performance_through_label"],
        "duration_label": labels["duration_label"],
        "role_session_hours": perf.get("role_session_hours"),
        "recorded_hours": recorded_hours,
        "non_folding_deduction_hours": deduction,
        "performance_hours": perf_hours,
        "performance_end": _iso(perf.get("performance_end")),
        "latest_completion": _iso(perf.get("latest_completion")),
        "performance_basis": perf.get("performance_basis"),
        "session_hours": perf_hours,
        "role_status": sess.get("role_status"),
        "include_in_authoritative_aggregate": sess.get("role_status") != "unresolved",
        "orders_completed": order_count,
        "total_pre_lbs": pre_lbs,
        "bags_per_hour": rates["bags_per_hour"],
        "lbs_per_hour": rates["lbs_per_hour"],
        "credited_weight_basis": "EVIDENCE_PRE",
        "selected_date_et": sess.get("selected_date_et"),
    }


def _public_order_row(order: Mapping[str, Any]) -> dict[str, Any]:
    pre = _bag_credited_lbs_pre(order)
    return {
        "bag_id": order.get("bag_id"),
        "customer_name": customer_name_or_unknown(
            order.get("customer_name"),
            order.get("name_clean"),
            order.get("portal_customer_name"),
            order.get("account_name"),
            order.get("customer"),
        ),
        "pre_lbs": pre,
        "pre_weight_lbs": order.get("pre_weight_lbs"),
        "credited_weight_lbs": order.get("credited_weight_lbs"),
        "evidence_pre_weight_lbs": order.get("evidence_pre_weight_lbs"),
        "credited_weight_source": order.get("credited_weight_source"),
        "credited_weight_basis": order.get("credited_weight_basis"),
        "missing_production_credit_weight": bool(order.get("missing_production_credit_weight")),
        "completion_time_et": order.get("completion_time_et")
        or order.get("completion_time")
        or order.get("completion_timestamp"),
        "time_taken_seconds": order.get("time_taken_seconds"),
        "time_taken_label": order.get("time_taken_label"),
        "timing_basis": order.get("timing_basis"),
        "order_sequence": order.get("order_sequence"),
        "credited_employee": order.get("effective_employee")
        or order.get("credited_employee")
        or order.get("employee"),
        "original_scanner": order.get("original_scanner")
        or order.get("original_employee_name"),
        "reassignment_indicator": bool(order.get("reassignment_indicator")),
        "attribution_overridden": bool(order.get("attribution_overridden")),
        "session_id": order.get("session_id"),
        "session_code": order.get("session_code"),
        "session_assignment": order.get("session_assignment"),
        "selected_date_et": order.get("selected_date_et"),
        "unmapped_reason": order.get("unmapped_reason"),
        "exception_class": order.get("exception_class"),
        "order_instance_id": order.get("order_instance_id"),
        "fold_complete_at": order.get("fold_complete_at"),
        "folder_employee_source": order.get("folder_employee_source"),
    }


def _assign_bag_into_folder_sessions(
    bag: Mapping[str, Any],
    sessions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Assign bag to Folder session; honor explicit override session when present.

    Auto-assignment uses Folder sessions only. Manual overrides may target a
    signed-in non-Folder session marked ``manual_destination_only``.
    """
    b = dict(bag)
    override_sid = b.get("override_session_id")
    auto_sessions = [s for s in sessions if not s.get("manual_destination_only")]
    if override_sid:
        assign = assign_bag_to_session(
            b,
            sessions,
            manual_override={
                "session_id": override_sid,
                "segment_id": b.get("override_segment_id"),
            },
        )
        # If override session is not among this employee's eligible sessions, unmapped.
        if assign.get("session_id") and not any(
            str(s.get("session_id")) == str(assign.get("session_id")) for s in sessions
        ):
            assign = {
                "session_id": None,
                "session_code": None,
                "session_assignment": ASSIGNMENT_UNASSIGNED,
                "session_assignment_label": "Unassigned",
                "needs_review": False,
                "unmapped_reason": "OVERRIDE_SESSION_NOT_FOLDER",
            }
        b.update(assign)
        return b

    assign = assign_bag_to_session(b, auto_sessions, manual_override=None)
    b.update(assign)
    if assign.get("session_assignment") in (ASSIGNMENT_UNASSIGNED, ASSIGNMENT_NEEDS_REVIEW):
        b["unmapped_reason"] = (
            "NEEDS_REVIEW"
            if assign.get("session_assignment") == ASSIGNMENT_NEEDS_REVIEW
            else "OUTSIDE_FOLDER_SESSION"
        )
    return b


def _is_completed_folder_production_bag(bag: Mapping[str, Any]) -> bool:
    """Completed, credit-eligible folds only.

    An explicit incomplete or ineligible status drops the bag. Callers that
    already loaded completions often omit ``effective_status``; those rows stay.
    Open bags are never completed production.
    """
    status = str(bag.get("effective_status") or "").strip().lower()
    if status and status not in {"completed", "complete"}:
        return False
    eligible = bag.get("productivity_credit_eligible")
    if eligible is False or eligible == 0:
        return False
    return True


def build_day_folder_performance(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    now_et: datetime | None = None,
    attach_customers: bool = False,
    preloaded_completed_bags: Sequence[Mapping[str, Any]] | None = None,
    read_plan: Any | None = None,
) -> dict[str, Any]:
    """Build Folder Performance for one ET day (canonical unit).

    Employee population is production activity plus Folder work sessions.
    A qualifying completed fold with no work session still appears, marked
    missing-session. Scan-derived fold duration is not working time.
    Leaderboard and TV exclusions are not applied on this management surface.
    """
    from backend.rinse_simple_shift_performance import _load_rinse_user_maps

    org = int(organization_id)
    now = now_et or eastern_now().replace(tzinfo=None)
    if preloaded_completed_bags is None:
        bags = load_completed_productivity_day_bags(
            cursor,
            org,
            selected_date_et=selected_date_et,
            include_hd=False,
            rush_filter="all",
        )
    else:
        bags = preloaded_completed_bags
    # WF completed production only. Open bags stay out of the employee totals.
    bags = [
        dict(b)
        for b in bags
        if str(b.get("service_type") or b.get("service_bucket") or "").upper() == "WF"
        and _is_completed_folder_production_bag(b)
    ]
    from backend.management_wf_folder_fold_attribution import prepare_folder_scan_windows
    from backend.management_wf_lifecycle_bulk import load_shared_bag_timelines

    if read_plan is None:
        windows = prepare_folder_scan_windows(cursor, org, selected_date_et, bags)
        shared_timelines = load_shared_bag_timelines(
            cursor,
            org,
            [normalize_bag_id(b.get("bag_id")) for b in bags],
            not_after_by_bag=windows["ceilings"],
        )
    else:
        # Same two inputs, read through the Supervisor read plan
        # (backend/supervisor_portal/perf_reads.py). The canonical PRE and fold
        # attribution code below is unchanged.
        windows, shared_timelines = read_plan.read_day(cursor, org, selected_date_et, bags)
    bags = apply_canonical_pre_to_folder_performance_bags(
        cursor, org, selected_date_et, bags, preloaded_timelines=shared_timelines
    )
    # Automatic fold / weight-entry attribution, then manager override.
    # Precedence: manual manager attribution > fold or weight-entry user.
    # Recalculation must not replace an active override.
    bags = enrich_folder_performance_bags_with_oi_fold_attribution(
        cursor,
        org,
        selected_date_et,
        bags,
        preloaded_timelines=shared_timelines,
        preloaded_ois=windows["ois_by_bag"],
        preloaded_next_anchors=windows["next_anchors"],
    )
    for b in bags:
        b["selected_date_et"] = selected_date_et.isoformat()
        b["original_scanner"] = b.get("credited_employee") or b.get("employee")
        b["original_employee_name"] = b.get("original_scanner")

    overrides = load_active_attribution_overrides(
        cursor,
        org,
        selected_date_et=selected_date_et,
        bag_ids=[str(b.get("bag_id") or "") for b in bags],
    )
    attributed: list[dict[str, Any]] = []
    for bag in bags:
        bid = str(bag.get("bag_id") or "").strip().upper()
        attributed.append(apply_override_to_bag(bag, overrides.get(bid)))

    if attach_customers and attributed:
        attributed = resolve_customer_names_for_bags(
            cursor, org, attributed, selected_date_et=selected_date_et
        )

    user_maps = _load_rinse_user_maps(cursor, org)
    # Collect user ids for every effective employee that appears.
    emp_names = sorted(
        {
            str(b.get("effective_employee") or b.get("credited_employee") or "").strip()
            for b in attributed
            if is_provable_folder_employee(
                b.get("effective_employee") or b.get("credited_employee") or ""
            )
        }
    )
    # Also include employees who have Folder sessions even with zero bags.
    for name, mapping in (user_maps or {}).items():
        if mapping and mapping.get("user_id") is not None:
            # name keys are casefolded rinse names; keep map for lookup only
            pass

    name_to_uid: dict[str, int] = {}
    for emp in emp_names:
        mapping = (user_maps or {}).get(emp.casefold())
        if mapping and mapping.get("user_id") is not None:
            try:
                name_to_uid[emp] = int(mapping["user_id"])
            except (TypeError, ValueError):
                continue

    # Also load Folder segments for all mapped users (so empty sessions appear).
    all_mapped_uids: list[int] = []
    uid_to_display: dict[int, str] = {}
    for rinse_name, mapping in (user_maps or {}).items():
        if not isinstance(mapping, dict) or mapping.get("user_id") is None:
            continue
        try:
            uid = int(mapping["user_id"])
        except (TypeError, ValueError):
            continue
        all_mapped_uids.append(uid)
        # Prefer a bag's casing when available; else Rinse scan name (attribution key).
        display = next((n for n in emp_names if n.casefold() == rinse_name), None)
        uid_to_display[uid] = display or str(
            mapping.get("rinse_user_name") or mapping.get("display_name") or rinse_name
        )

    user_ids = sorted(set(all_mapped_uids) | set(name_to_uid.values()))
    segs_by_user = _load_operational_folder_segments(
        cursor, org, user_ids, selected_date_et=selected_date_et
    )
    session_ids: list[int] = []
    for segs in segs_by_user.values():
        for seg in segs:
            if seg.get("shift_session_id") is not None:
                try:
                    session_ids.append(int(seg["shift_session_id"]))
                except (TypeError, ValueError):
                    pass
    sessions_by_id = load_shift_sessions_by_id(cursor, org, session_ids)
    non_folding_by_user = _load_non_folding_intervals(
        cursor,
        org,
        user_ids,
        session_ids,
        selected_date_et=selected_date_et,
        now_et=now,
        preloaded_segments=segs_by_user,
    )

    sessions_by_employee: dict[str, list[dict[str, Any]]] = {}
    for uid, segs in segs_by_user.items():
        display = uid_to_display.get(uid)
        if not display:
            # Find any emp name mapped to this uid
            display = next((n for n, u in name_to_uid.items() if u == uid), None)
        if not display:
            continue
        built = _build_folder_sessions_for_user(
            segs,
            selected_date_et=selected_date_et,
            sessions_by_id=sessions_by_id,
            now_et=now,
        )
        for s in built:
            s["employee"] = display
            s["selected_date_et"] = selected_date_et.isoformat()
            s["user_id"] = uid
            s["_non_folding_intervals"] = non_folding_by_user.get(uid) or []
        if built:
            sessions_by_employee[display] = built

    # Ensure employees with bags but no Folder sessions still appear for unmapped routing.
    for emp in emp_names:
        sessions_by_employee.setdefault(emp, sessions_by_employee.get(emp) or [])

    # Inject signed-in (non-Folder) sessions when an active override targets them, so
    # Move into a mapped signed-in Operator/etc. session can leave Unmapped.
    override_targets: dict[str, set[str]] = defaultdict(set)
    for bag in attributed:
        emp = str(bag.get("effective_employee") or "").strip()
        sid = bag.get("override_session_id")
        if emp and sid:
            override_targets[emp].add(str(sid))
    for emp, needed_sids in override_targets.items():
        existing = sessions_by_employee.setdefault(emp, [])
        have = {str(s.get("session_id")) for s in existing}
        missing = needed_sids - have
        if not missing:
            continue
        mapping = (user_maps or {}).get(emp.casefold())
        uid = None
        if mapping and mapping.get("user_id") is not None:
            try:
                uid = int(mapping["user_id"])
            except (TypeError, ValueError):
                uid = None
        if uid is None:
            uid = name_to_uid.get(emp)
        if uid is None:
            continue
        signed_in = _build_sessions_from_segments(
            segs_by_user.get(uid) or [],
            selected_date_et=selected_date_et,
            sessions_by_id=sessions_by_id,
            now_et=now,
            folder_only=False,
            open_only=False,
            manual_destination_only=True,
        )
        for s in signed_in:
            if str(s.get("session_id")) not in missing:
                continue
            if str(s.get("session_id")) in have:
                continue
            s["employee"] = emp
            s["selected_date_et"] = selected_date_et.isoformat()
            s["user_id"] = uid
            existing.append(s)
            have.add(str(s.get("session_id")))

    mapped_orders_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    needs_attribution: list[dict[str, Any]] = []
    outside_folder_session: list[dict[str, Any]] = []
    employee_orders: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for bag in attributed:
        emp = str(bag.get("effective_employee") or bag.get("credited_employee") or "").strip()
        has_emp = is_provable_folder_employee(emp)
        if bag.get("missing_fold_evidence") and has_emp:
            # Named production without a proven fold window stays visible.
            # It is not attached to a session and does not create approved hours.
            pending = dict(bag)
            pending["unmapped_reason"] = "MISSING_FOLD_EVIDENCE"
            pending["exception_class"] = EXCEPTION_OUTSIDE_FOLDER_SESSION
            pending["session_id"] = None
            pending["session_assignment"] = ASSIGNMENT_NEEDS_REVIEW
            outside_folder_session.append(pending)
            continue
        sessions = sessions_by_employee.get(emp) or [] if has_emp else []
        assigned = _assign_bag_into_folder_sessions(bag, sessions)
        sid = assigned.get("session_id")
        if (
            has_emp
            and sid
            and assigned.get("session_assignment")
            not in (
                ASSIGNMENT_UNASSIGNED,
                ASSIGNMENT_NEEDS_REVIEW,
            )
        ):
            # Attach session code
            match = next((s for s in sessions if str(s.get("session_id")) == str(sid)), None)
            if match:
                assigned["session_code"] = match.get("session_code")
            mapped_orders_by_session[str(sid)].append(assigned)
            employee_orders[emp].append(assigned)
        elif has_emp:
            reason = assigned.get("unmapped_reason") or "OUTSIDE_FOLDER_SESSION"
            if not sessions:
                reason = "OUTSIDE_FOLDER_SESSION"
            assigned["unmapped_reason"] = reason
            assigned["exception_class"] = EXCEPTION_OUTSIDE_FOLDER_SESSION
            assigned["session_id"] = None
            outside_folder_session.append(assigned)
        else:
            assigned["unmapped_reason"] = "NEEDS_ATTRIBUTION"
            assigned["exception_class"] = EXCEPTION_NEEDS_ATTRIBUTION
            assigned["session_id"] = None
            assigned["credited_employee"] = None
            assigned["effective_employee"] = None
            needs_attribution.append(assigned)

    unmapped = needs_attribution + outside_folder_session
    outside_by_employee: dict[str, list[dict[str, Any]]] = defaultdict(list)
    outside_by_employee_cf: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in outside_folder_session:
        name = str(row.get("effective_employee") or row.get("credited_employee") or "").strip()
        if not is_provable_folder_employee(name):
            continue
        outside_by_employee[name].append(row)
        outside_by_employee_cf[name.casefold()].append(row)

    # Build session cards + employee cards
    session_cards: list[dict[str, Any]] = []
    employees_out: list[dict[str, Any]] = []

    for emp, sessions in sorted(sessions_by_employee.items(), key=lambda x: x[0].casefold()):
        emp_sessions: list[dict[str, Any]] = []
        emp_orders = 0
        emp_lbs = 0.0
        perf_hours_total = 0.0
        has_perf_hours = False
        for sess in sessions:
            sid = str(sess.get("session_id") or "")
            raw_orders = mapped_orders_by_session.get(sid) or []
            start = sess.get("_start_dt") or _parse_dt(sess.get("start_time"))
            timed = (
                compute_order_completion_timing(raw_orders, session_start=start)
                if start is not None
                else list(raw_orders)
            )
            card = _public_session_card(sess, timed)
            card["employee"] = emp
            if card.get("user_id") is None and sess.get("user_id") is not None:
                card["user_id"] = sess.get("user_id")
            card["orders"] = [_public_order_row(o) for o in timed]
            emp_sessions.append(card)
            session_cards.append(card)
            emp_orders += int(card["orders_completed"])
            emp_lbs += float(card["total_pre_lbs"] or 0)
            if card.get("performance_hours") is not None and card.get(
                "include_in_authoritative_aggregate", True
            ):
                perf_hours_total += float(card["performance_hours"])
                has_perf_hours = True

        review_rows = outside_by_employee.get(emp) or outside_by_employee_cf.get(emp.casefold()) or []
        # Folder sessions stay visible with zero bags. Completed folds with no
        # work session also stay visible. Mapped users with neither do not.
        # Leaderboard/TV exclusion lists are not consulted.
        if not emp_sessions and not review_rows:
            continue

        review_lbs = round(sum(_bag_credited_lbs_pre(o) for o in review_rows), 2)
        review_count = len(review_rows)
        missing_session = not emp_sessions and review_count > 0
        # Approved hours come only from Folder sessions. Fold-scan duration
        # on the bags is not working time and is not copied onto the card.
        rates = weighted_aggregate_rates(
            total_orders=emp_orders,
            total_pre_lbs=emp_lbs,
            total_session_hours=perf_hours_total if has_perf_hours else None,
        )
        # Time range across sessions
        starts = [_parse_dt(s.get("start_time")) for s in emp_sessions]
        starts = [t for t in starts if t]
        ends = [_parse_dt(s.get("end_time")) for s in emp_sessions]
        ends = [t for t in ends if t]
        any_open = any(s.get("role_status") == "open" for s in emp_sessions)
        emp_uid = next(
            (s.get("user_id") for s in emp_sessions if s.get("user_id") is not None),
            name_to_uid.get(emp),
        )
        approved_hours = round(perf_hours_total, 4) if has_perf_hours else None
        if missing_session:
            time_range_label = None
            duration_label = None
        else:
            time_range_label = (
                f"{_fmt_clock(min(starts)) if starts else '—'} – "
                f"{'Open' if any_open else (_fmt_clock(max(ends)) if ends else '—')}"
            )
            duration_label = _fmt_duration_hours(approved_hours)
        employees_out.append(
            {
                "employee": emp,
                "user_id": emp_uid,
                "orders_completed": emp_orders,
                "total_pre_lbs": round(emp_lbs, 2),
                "bags_per_hour": rates["bags_per_hour"],
                "lbs_per_hour": rates["lbs_per_hour"],
                "performance_hours": approved_hours,
                "session_hours": approved_hours,
                "session_count": len(emp_sessions),
                "time_range_label": time_range_label,
                "duration_label": duration_label,
                "sessions": emp_sessions,
                "credited_weight_basis": "EVIDENCE_PRE",
                "missing_session": missing_session,
                "review_required": missing_session,
                "session_status": "missing_session" if missing_session else None,
                "review_orders_completed": review_count,
                "review_total_pre_lbs": review_lbs,
            }
        )

    # Sort employees by lbs/hr desc then orders
    employees_out.sort(
        key=lambda e: (
            -(e.get("lbs_per_hour") or 0),
            -(e.get("orders_completed") or 0),
            str(e.get("employee") or "").casefold(),
        )
    )

    total_orders = sum(int(e.get("orders_completed") or 0) for e in employees_out)
    total_lbs = round(sum(float(e.get("total_pre_lbs") or 0) for e in employees_out), 2)
    total_hours = round(
        sum(
            float(e.get("performance_hours") or e.get("session_hours") or 0)
            for e in employees_out
            if (e.get("performance_hours") is not None or e.get("session_hours") is not None)
        ),
        4,
    )
    totals = weighted_aggregate_rates(
        total_orders=total_orders,
        total_pre_lbs=total_lbs,
        total_session_hours=total_hours if total_hours > 0 else None,
    )

    from backend.order_display_id import stamp_order_display_ids

    needs_public = [_public_order_row(o) for o in needs_attribution]
    outside_public = [_public_order_row(o) for o in outside_folder_session]
    unmapped_public = [_public_order_row(o) for o in unmapped]
    public_orders: list[dict[str, Any]] = []
    for card in session_cards:
        public_orders.extend(card.get("orders") or [])
    public_orders.extend(needs_public)
    public_orders.extend(outside_public)
    public_orders.extend(unmapped_public)
    stamp_order_display_ids(cursor, public_orders)

    return {
        "selected_date_et": selected_date_et.isoformat(),
        "role_filter_key": DEFAULT_ROLE_FILTER_KEY,
        "credited_weight_basis": "EVIDENCE_PRE",
        "employees": employees_out,
        "sessions": session_cards,
        "needs_attribution_orders": needs_public,
        "needs_attribution_count": len(needs_attribution),
        "outside_folder_session_orders": outside_public,
        "outside_folder_session_count": len(outside_folder_session),
        # Backward-compatible union (Needs Attribution first).
        "unmapped_orders": unmapped_public,
        "unmapped_count": len(unmapped),
        "summary": {
            **totals,
            "employee_count": len(employees_out),
            "session_count": len(session_cards),
            "needs_attribution_count": len(needs_attribution),
            "outside_folder_session_count": len(outside_folder_session),
            "unmapped_count": len(unmapped),
        },
        # Internal full bags for reassignment proof / destination helpers
        "_attributed_bags": attributed,
        "_unmapped_raw": unmapped,
        "_needs_attribution_raw": needs_attribution,
        "_outside_folder_session_raw": outside_folder_session,
        "_sessions_by_employee": sessions_by_employee,
    }


def _split_exception_orders(
    orders: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    needs: list[dict[str, Any]] = []
    outside: list[dict[str, Any]] = []
    for u in orders or []:
        if not isinstance(u, Mapping):
            continue
        row = dict(u)
        cls = str(row.get("exception_class") or "").strip().lower()
        reason = str(row.get("unmapped_reason") or "").strip().upper()
        if cls == EXCEPTION_OUTSIDE_FOLDER_SESSION or reason == "OUTSIDE_FOLDER_SESSION":
            row["exception_class"] = EXCEPTION_OUTSIDE_FOLDER_SESSION
            outside.append(row)
        else:
            row["exception_class"] = EXCEPTION_NEEDS_ATTRIBUTION
            needs.append(row)
    return needs, outside


def merge_day_payloads(day_payloads: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Weighted merge across days using Σ orders / Σ hours."""
    employees_acc: dict[str, dict[str, Any]] = {}
    all_sessions: list[dict[str, Any]] = []
    needs_attribution: list[dict[str, Any]] = []
    outside_folder_session: list[dict[str, Any]] = []

    for day in day_payloads:
        if not isinstance(day, Mapping):
            continue
        for emp in day.get("employees") or []:
            if not isinstance(emp, Mapping):
                continue
            name = str(emp.get("employee") or "").strip()
            if not name:
                continue
            slot = employees_acc.setdefault(
                name,
                {
                    "employee": name,
                    "user_id": emp.get("user_id"),
                    "orders_completed": 0,
                    "total_pre_lbs": 0.0,
                    "performance_hours": 0.0,
                    "session_hours": 0.0,
                    "session_count": 0,
                    "sessions": [],
                    "credited_weight_basis": "EVIDENCE_PRE",
                    "review_orders_completed": 0,
                    "review_total_pre_lbs": 0.0,
                    "missing_session": False,
                },
            )
            if slot.get("user_id") is None and emp.get("user_id") is not None:
                slot["user_id"] = emp.get("user_id")
            slot["orders_completed"] += int(emp.get("orders_completed") or 0)
            slot["total_pre_lbs"] = round(
                float(slot["total_pre_lbs"]) + float(emp.get("total_pre_lbs") or 0), 2
            )
            perf_h = emp.get("performance_hours")
            if perf_h is None:
                perf_h = emp.get("session_hours")
            if perf_h is not None:
                slot["performance_hours"] = round(
                    float(slot["performance_hours"]) + float(perf_h), 4
                )
                slot["session_hours"] = slot["performance_hours"]
            slot["session_count"] += int(emp.get("session_count") or 0)
            slot["review_orders_completed"] = int(slot.get("review_orders_completed") or 0) + int(
                emp.get("review_orders_completed") or 0
            )
            slot["review_total_pre_lbs"] = round(
                float(slot.get("review_total_pre_lbs") or 0)
                + float(emp.get("review_total_pre_lbs") or 0),
                2,
            )
            for sess in emp.get("sessions") or []:
                if isinstance(sess, Mapping):
                    slot["sessions"].append(dict(sess))
                    all_sessions.append(dict(sess))
        day_needs = day.get("needs_attribution_orders")
        day_outside = day.get("outside_folder_session_orders")
        if day_needs is None and day_outside is None:
            day_needs, day_outside = _split_exception_orders(day.get("unmapped_orders") or [])
        for u in day_needs or []:
            if isinstance(u, Mapping):
                needs_attribution.append(dict(u))
        for u in day_outside or []:
            if isinstance(u, Mapping):
                outside_folder_session.append(dict(u))

    employees_out: list[dict[str, Any]] = []
    for emp in employees_acc.values():
        rates = weighted_aggregate_rates(
            total_orders=int(emp["orders_completed"]),
            total_pre_lbs=float(emp["total_pre_lbs"]),
            total_session_hours=float(emp["performance_hours"]) if emp["performance_hours"] else None,
        )
        emp["bags_per_hour"] = rates["bags_per_hour"]
        emp["lbs_per_hour"] = rates["lbs_per_hour"]
        missing_session = (
            int(emp.get("session_count") or 0) == 0
            and int(emp.get("review_orders_completed") or 0) > 0
        )
        emp["missing_session"] = missing_session
        emp["review_required"] = missing_session
        emp["session_status"] = "missing_session" if missing_session else None
        if missing_session:
            emp["performance_hours"] = None
            emp["session_hours"] = None
        emp["duration_label"] = _fmt_duration_hours(
            None if missing_session else emp.get("performance_hours")
        )
        emp["session_hours"] = emp.get("performance_hours")
        # Compact card: drop nested order arrays in multi-day merge to keep payload small
        compact_sessions = []
        for s in emp.get("sessions") or []:
            cs = {k: v for k, v in s.items() if k != "orders"}
            compact_sessions.append(cs)
        emp["sessions"] = compact_sessions
        employees_out.append(emp)

    employees_out.sort(
        key=lambda e: (
            -(e.get("lbs_per_hour") or 0),
            -(e.get("orders_completed") or 0),
            str(e.get("employee") or "").casefold(),
        )
    )

    total_orders = sum(int(e.get("orders_completed") or 0) for e in employees_out)
    total_lbs = round(sum(float(e.get("total_pre_lbs") or 0) for e in employees_out), 2)
    total_hours = round(
        sum(float(e.get("performance_hours") or e.get("session_hours") or 0) for e in employees_out),
        4,
    )
    totals = weighted_aggregate_rates(
        total_orders=total_orders,
        total_pre_lbs=total_lbs,
        total_session_hours=total_hours if total_hours > 0 else None,
    )
    unmapped = needs_attribution + outside_folder_session
    return {
        "employees": employees_out,
        "sessions": [{k: v for k, v in s.items() if k != "orders"} for s in all_sessions],
        "needs_attribution_orders": needs_attribution,
        "needs_attribution_count": len(needs_attribution),
        "outside_folder_session_orders": outside_folder_session,
        "outside_folder_session_count": len(outside_folder_session),
        "unmapped_orders": unmapped,
        "unmapped_count": len(unmapped),
        "summary": {
            **totals,
            "employee_count": len(employees_out),
            "session_count": len(all_sessions),
            "needs_attribution_count": len(needs_attribution),
            "outside_folder_session_count": len(outside_folder_session),
            "unmapped_count": len(unmapped),
        },
    }


def _limit_last_n_sessions(merged: Mapping[str, Any], last_n: int) -> dict[str, Any]:
    n = max(1, int(last_n))
    sessions = list(merged.get("sessions") or [])
    sessions.sort(
        key=lambda s: (
            str(s.get("selected_date_et") or ""),
            str(s.get("start_time") or ""),
        ),
        reverse=True,
    )
    keep = sessions[:n]
    keep_ids = {str(s.get("session_id")) for s in keep if s.get("session_id")}
    employees_out = []
    for emp in merged.get("employees") or []:
        if not isinstance(emp, Mapping):
            continue
        sess = [
            s
            for s in (emp.get("sessions") or [])
            if str(s.get("session_id")) in keep_ids
        ]
        if not sess:
            if int(emp.get("review_orders_completed") or 0) <= 0 and not emp.get("missing_session"):
                continue
            employees_out.append(
                {
                    **dict(emp),
                    "sessions": [],
                    "orders_completed": 0,
                    "total_pre_lbs": 0.0,
                    "performance_hours": None,
                    "session_hours": None,
                    "session_count": 0,
                    "bags_per_hour": None,
                    "lbs_per_hour": None,
                    "duration_label": None,
                    "missing_session": True,
                    "review_required": True,
                    "session_status": "missing_session",
                }
            )
            continue
        orders = sum(int(s.get("orders_completed") or 0) for s in sess)
        lbs = round(sum(float(s.get("total_pre_lbs") or 0) for s in sess), 2)
        hours = round(
            sum(
                float(s.get("performance_hours") or s.get("session_hours") or 0)
                for s in sess
                if (s.get("performance_hours") is not None or s.get("session_hours") is not None)
            ),
            4,
        )
        rates = weighted_aggregate_rates(
            total_orders=orders, total_pre_lbs=lbs, total_session_hours=hours or None
        )
        employees_out.append(
            {
                **dict(emp),
                "sessions": sess,
                "orders_completed": orders,
                "total_pre_lbs": lbs,
                "performance_hours": hours or None,
                "session_hours": hours or None,
                "session_count": len(sess),
                "bags_per_hour": rates["bags_per_hour"],
                "lbs_per_hour": rates["lbs_per_hour"],
                "duration_label": _fmt_duration_hours(hours or None),
            }
        )
    employees_out.sort(
        key=lambda e: (
            -(e.get("lbs_per_hour") or 0),
            -(e.get("orders_completed") or 0),
            str(e.get("employee") or "").casefold(),
        )
    )
    total_orders = sum(int(e.get("orders_completed") or 0) for e in employees_out)
    total_lbs = round(sum(float(e.get("total_pre_lbs") or 0) for e in employees_out), 2)
    total_hours = round(
        sum(float(e.get("session_hours") or 0) for e in employees_out if e.get("session_hours")),
        4,
    )
    totals = weighted_aggregate_rates(
        total_orders=total_orders,
        total_pre_lbs=total_lbs,
        total_session_hours=total_hours or None,
    )
    # Exception queues only for days represented in kept sessions
    keep_dates = {str(s.get("selected_date_et")) for s in keep}
    needs = [
        u
        for u in (merged.get("needs_attribution_orders") or [])
        if str(u.get("selected_date_et") or "") in keep_dates
    ]
    outside = [
        u
        for u in (merged.get("outside_folder_session_orders") or [])
        if str(u.get("selected_date_et") or "") in keep_dates
    ]
    if not needs and not outside and merged.get("unmapped_orders"):
        needs, outside = _split_exception_orders(
            [
                u
                for u in (merged.get("unmapped_orders") or [])
                if str(u.get("selected_date_et") or "") in keep_dates
            ]
        )
    unmapped = needs + outside
    return {
        "employees": employees_out,
        "sessions": keep,
        "needs_attribution_orders": needs,
        "needs_attribution_count": len(needs),
        "outside_folder_session_orders": outside,
        "outside_folder_session_count": len(outside),
        "unmapped_orders": unmapped,
        "unmapped_count": len(unmapped),
        "summary": {
            **totals,
            "employee_count": len(employees_out),
            "session_count": len(keep),
            "needs_attribution_count": len(needs),
            "outside_folder_session_count": len(outside),
            "unmapped_count": len(unmapped),
        },
    }


def build_folder_performance_dashboard(
    cursor,
    organization_id: int,
    *,
    date_et: date | None = None,
    compare: str = COMPARE_TODAY,
    last_n: int = DEFAULT_LAST_N_SESSIONS,
    custom_start: date | None = None,
    custom_end: date | None = None,
    include_baseline_delta: bool = True,
) -> dict[str, Any]:
    """Primary Management Performance payload."""
    anchor = date_et or business_today()
    window = resolve_comparison_window(
        anchor_date_et=anchor,
        compare=compare,
        last_n=last_n,
        custom_start=custom_start,
        custom_end=custom_end,
    )
    day_payloads: list[dict[str, Any]] = []
    dates = list(window["dates"] or [])
    if len(dates) <= 1:
        for d in dates:
            day_payloads.append(
                build_day_folder_performance(
                    cursor,
                    organization_id,
                    selected_date_et=d,
                    attach_customers=False,
                )
            )
    else:
        # Multi-day ranges: parallel day builds (pooled connections).
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from backend.db import get_db as _get_db

        def _one(day_et: date) -> dict[str, Any]:
            conn = _get_db()
            cur = conn.cursor(dictionary=True)
            try:
                return build_day_folder_performance(
                    cur,
                    organization_id,
                    selected_date_et=day_et,
                    attach_customers=False,
                )
            finally:
                try:
                    cur.close()
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass

        from backend.db import configured_pool_size

        # Parent request already holds one pooled connection.
        workers = parallel_day_workers(len(dates), configured_pool_size())
        by_date: dict[date, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_one, d): d for d in dates}
            for fut in as_completed(futs):
                d = futs[fut]
                by_date[d] = fut.result()
        day_payloads = [by_date[d] for d in dates]

    if window["mode"] == "last_n_sessions":
        merged = merge_day_payloads(day_payloads)
        primary = _limit_last_n_sessions(merged, int(window.get("last_n") or last_n))
    elif len(day_payloads) == 1:
        primary = {
            k: v
            for k, v in day_payloads[0].items()
            if not str(k).startswith("_")
        }
        # Strip nested orders from list payload (lazy-load on session tap)
        slim_employees = []
        for emp in primary.get("employees") or []:
            e = dict(emp)
            slim_sessions = []
            for s in e.get("sessions") or []:
                slim_sessions.append({k: v for k, v in s.items() if k != "orders"})
            e["sessions"] = slim_sessions
            slim_employees.append(e)
        primary["employees"] = slim_employees
        primary["sessions"] = [
            {k: v for k, v in s.items() if k != "orders"} for s in (primary.get("sessions") or [])
        ]
    else:
        primary = merge_day_payloads(day_payloads)

    deltas = None
    baseline_window = None
    base_day = None
    if include_baseline_delta and window["compare"] == COMPARE_TODAY:
        # Compact delta vs same weekday last week
        baseline_window = resolve_comparison_window(
            anchor_date_et=anchor,
            compare=COMPARE_SAME_WEEKDAY_LAST_WEEK,
        )
        base_day = build_day_folder_performance(
            cursor,
            organization_id,
            selected_date_et=baseline_window["dates"][0],
            attach_customers=False,
        )
        base_summary = base_day.get("summary") or {}
        cur_summary = primary.get("summary") or {}
        deltas = {
            "baseline_compare": COMPARE_SAME_WEEKDAY_LAST_WEEK,
            "baseline_date_et": baseline_window["dates"][0].isoformat(),
            "bags_per_hour_delta_pct": _pct_delta(
                cur_summary.get("bags_per_hour"), base_summary.get("bags_per_hour")
            ),
            "lbs_per_hour_delta_pct": _pct_delta(
                cur_summary.get("lbs_per_hour"), base_summary.get("lbs_per_hour")
            ),
        }

    payload = {
        "compartment": "performance",
        "surface": "wf_folder",
        "anchor_date_et": anchor.isoformat(),
        "compare": window,
        "summary": primary.get("summary"),
        "employees": primary.get("employees") or [],
        "sessions": primary.get("sessions") or [],
        "unmapped_count": int(primary.get("unmapped_count") or 0),
        "unmapped_orders": primary.get("unmapped_orders") or [],
        "needs_attribution_count": int(primary.get("needs_attribution_count") or 0),
        "needs_attribution_orders": primary.get("needs_attribution_orders") or [],
        "outside_folder_session_count": int(
            primary.get("outside_folder_session_count") or 0
        ),
        "outside_folder_session_orders": primary.get("outside_folder_session_orders")
        or [],
        "deltas": deltas,
        "credited_weight_basis": "EVIDENCE_PRE",
        "formulas": {
            "total_hours": "Σ credited Folder performance hours (session durations)",
            "bags_per_hour": "Σ mapped orders / Σ performance hours",
            "lbs_per_hour": "Σ PRE lb / Σ performance hours",
            "open_performance_end": "latest credited completion (never now)",
            "closed_performance_end": "actual Folder role/session end",
            "order_time_first": "first_completion − session_start",
            "order_time_next": "completion − previous_completion",
            "weight_basis": "EVIDENCE_PRE",
            "needs_attribution": "qualifying fold with no provable folder employee",
            "outside_folder_session": (
                "credited fold outside a valid RINSE_WF/FOLDER session"
            ),
            "folder_membership": (
                "OI-window garments-reviewed required; non-fold lifecycle "
                "completion excluded"
            ),
        },
        "ui_presets": [
            {"key": COMPARE_TODAY, "label": "Today"},
            {"key": COMPARE_SAME_WEEKDAY_LAST_WEEK, "label": "Same Day Last Week"},
            {"key": COMPARE_7D, "label": "7 Days"},
            {"key": COMPARE_30D, "label": "30 Days"},
            {"key": COMPARE_LAST_N, "label": "Last N"},
        ],
    }
    if base_day is not None:
        # Annotate recomputes publication-aware deltas from this same day.
        # Keeping it avoids a second full Folder rebuild on the baseline request.
        payload[_BASELINE_DAY_STASH] = base_day
    return payload


def parallel_day_workers(date_count: int, pool_size: int) -> int:
    """How many day builds may run beside the request that already holds a connection."""
    spare = max(1, int(pool_size) - 1)
    return max(1, min(8, int(date_count), spare))


_BASELINE_DAY_STASH = "_baseline_day_payload"


def pop_stashed_baseline_day(payload: dict[str, Any], baseline_date: date) -> dict[str, Any] | None:
    """Remove the private baseline day so it is never serialized to the client."""
    day = payload.pop(_BASELINE_DAY_STASH, None)
    if not isinstance(day, dict):
        return None
    got = str(day.get("selected_date_et") or "")[:10]
    if got != baseline_date.isoformat():
        return None
    return day


def _segment_id_from_session_key(session_id: str) -> int | None:
    tail = str(session_id or "").rsplit("-", 1)[-1]
    if tail.isdigit():
        return int(tail)
    return None


def build_targeted_session_orders(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    session_id: str,
    read_plan: Any | None = None,
) -> dict[str, Any] | None:
    """Orders for one session from that employee's bags, not every mapped user.

    Returns None when the session key cannot be resolved, so the caller can
    fall back to the full day build and keep the same orders.
    """
    from backend.management_wf_lifecycle_bulk import load_shared_bag_timelines
    from backend.rinse_simple_shift_performance import _load_rinse_user_maps
    from backend.rinse_step1_productivity_fast import load_completed_productivity_day_bags

    sid = str(session_id or "").strip()
    seg_id = _segment_id_from_session_key(sid)
    if seg_id is None or not table_exists_shift_segment(cursor):
        return None
    cursor.execute(
        """
        SELECT sjs.user_id
        FROM shift_job_segments sjs
        JOIN shift_sessions ss ON ss.id = sjs.shift_session_id
        WHERE sjs.id=%s AND ss.organization_id=%s
        LIMIT 1
        """,
        (seg_id, int(organization_id)),
    )
    row = cursor.fetchone()
    if not isinstance(row, dict) or row.get("user_id") is None:
        return None
    uid = int(row["user_id"])
    now = eastern_now().replace(tzinfo=None)
    segs_by_user = _load_operational_folder_segments(
        cursor, int(organization_id), [uid], selected_date_et=selected_date_et
    )
    segs = segs_by_user.get(uid) or []
    session_ids = []
    for seg in segs:
        if seg.get("shift_session_id") is not None:
            try:
                session_ids.append(int(seg["shift_session_id"]))
            except (TypeError, ValueError):
                pass
    sessions_by_id = load_shift_sessions_by_id(cursor, int(organization_id), session_ids)
    sessions = _build_folder_sessions_for_user(
        segs,
        selected_date_et=selected_date_et,
        sessions_by_id=sessions_by_id,
        now_et=now,
    )
    if not any(str(s.get("session_id")) == sid for s in sessions):
        signed_in = _build_sessions_from_segments(
            segs,
            selected_date_et=selected_date_et,
            sessions_by_id=sessions_by_id,
            now_et=now,
            folder_only=False,
            open_only=False,
            manual_destination_only=True,
        )
        sessions = list(sessions) + [
            s for s in signed_in if str(s.get("session_id")) == sid
        ]
    match = next((s for s in sessions if str(s.get("session_id")) == sid), None)
    if match is None:
        return None
    owner = str(match.get("employee") or "").strip()
    if not owner:
        for rinse_name, mapping in (_load_rinse_user_maps(cursor, int(organization_id)) or {}).items():
            if not isinstance(mapping, dict):
                continue
            try:
                mapped_uid = int(mapping.get("user_id"))
            except (TypeError, ValueError):
                continue
            if mapped_uid == uid:
                owner = str(mapping.get("rinse_user_name") or rinse_name).strip()
                break
    overrides = load_active_attribution_overrides(
        cursor,
        int(organization_id),
        selected_date_et=selected_date_et,
    )
    override_bag_ids = [
        bid
        for bid, ov in overrides.items()
        if str(ov.get("effective_session_id") or "") == sid
        or (owner and str(ov.get("effective_employee_name") or "").casefold() == owner.casefold())
    ]
    bags = load_completed_productivity_day_bags(
        cursor,
        int(organization_id),
        selected_date_et=selected_date_et,
        include_hd=False,
        rush_filter="all",
        employee_names=[owner] if owner else None,
        bag_ids=override_bag_ids or None,
        include_unprovable_employee=True,
    )
    bags = [
        dict(b)
        for b in bags
        if str(b.get("service_type") or b.get("service_bucket") or "").upper() == "WF"
    ]

    def _keep(bag: Mapping[str, Any]) -> bool:
        bid = normalize_bag_id(bag.get("bag_id"))
        ov = overrides.get(bid) or {}
        if str(ov.get("effective_session_id") or "") == sid:
            return True
        if owner and str(ov.get("effective_employee_name") or "").casefold() == owner.casefold():
            return True
        credited = bag.get("credited_employee") or bag.get("employee")
        if owner and str(credited or "").casefold() == owner.casefold():
            return True
        if not is_provable_folder_employee(credited):
            return True
        return False

    bags = [b for b in bags if _keep(b)]
    from backend.management_wf_folder_fold_attribution import prepare_folder_scan_windows

    if read_plan is None:
        session_windows = prepare_folder_scan_windows(
            cursor, int(organization_id), selected_date_et, bags
        )
        timelines = load_shared_bag_timelines(
            cursor,
            int(organization_id),
            [normalize_bag_id(b.get("bag_id")) for b in bags],
            not_after_by_bag=session_windows["ceilings"],
        )
    else:
        session_windows, timelines = read_plan.read_day(
            cursor, int(organization_id), selected_date_et, bags
        )
    bags = apply_canonical_pre_to_folder_performance_bags(
        cursor,
        int(organization_id),
        selected_date_et,
        bags,
        preloaded_timelines=timelines,
    )
    bags = enrich_folder_performance_bags_with_oi_fold_attribution(
        cursor,
        int(organization_id),
        selected_date_et,
        bags,
        preloaded_timelines=timelines,
        preloaded_ois=session_windows["ois_by_bag"],
        preloaded_next_anchors=session_windows["next_anchors"],
    )
    attributed = [
        apply_override_to_bag(bag, overrides.get(normalize_bag_id(bag.get("bag_id"))))
        for bag in bags
    ]
    if owner:
        for sess in sessions:
            sess["employee"] = owner
    assigned_rows = []
    for bag in attributed:
        assigned = _assign_bag_into_folder_sessions(bag, sessions)
        if str(assigned.get("session_id") or "") != sid:
            continue
        if assigned.get("session_assignment") in (ASSIGNMENT_UNASSIGNED, ASSIGNMENT_NEEDS_REVIEW):
            continue
        assigned_rows.append(assigned)
    start = match.get("_start_dt") or _parse_dt(match.get("start_time"))
    timed = (
        compute_order_completion_timing(assigned_rows, session_start=start)
        if start is not None
        else assigned_rows
    )
    if timed:
        timed = resolve_customer_names_for_bags(
            cursor, int(organization_id), timed, selected_date_et=selected_date_et
        )
    from backend.order_display_id import stamp_order_display_ids

    public = [_public_order_row(o) for o in timed]
    stamp_order_display_ids(cursor, public)
    card = _public_session_card(match, timed)
    card["employee"] = owner or card.get("employee")
    return {
        "selected_date_et": selected_date_et.isoformat(),
        "session": {k: v for k, v in card.items() if k != "orders"},
        "orders": public,
    }


def table_exists_shift_segment(cursor) -> bool:
    from backend.ta_helpers import table_exists

    return table_exists(cursor, "shift_job_segments") and table_exists(cursor, "shift_sessions")


def get_session_orders(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    session_id: str,
) -> dict[str, Any]:
    """Lazy session order drill-down for one employee's candidate bags."""
    targeted = build_targeted_session_orders(
        cursor,
        organization_id,
        selected_date_et=selected_date_et,
        session_id=session_id,
    )
    if targeted is not None:
        return targeted
    day = build_day_folder_performance(
        cursor,
        organization_id,
        selected_date_et=selected_date_et,
        attach_customers=True,
    )
    sid = str(session_id or "").strip()
    for sess in day.get("sessions") or []:
        if str(sess.get("session_id")) == sid:
            return {
                "selected_date_et": selected_date_et.isoformat(),
                "session": {k: v for k, v in sess.items() if k != "orders"},
                "orders": sess.get("orders") or [],
            }
    return {
        "selected_date_et": selected_date_et.isoformat(),
        "session": None,
        "orders": [],
        "error": "session_not_found",
    }


def list_move_destinations(
    cursor,
    organization_id: int,
    *,
    selected_date_et: date,
    now_et: datetime | None = None,
) -> dict[str, Any]:
    """Move picker destinations for the selected ET day only.

    Includes mapped users who have job segments overlapping ``selected_date_et``:
    - Prefer RINSE_WF / FOLDER sessions when present
    - Otherwise offer that day's signed-in role segment(s) (e.g. Operator)

    Never lists mapped users with no activity on the selected day.
    """
    from backend.rinse_simple_shift_performance import _load_rinse_user_maps

    org = int(organization_id)
    now = now_et or eastern_now().replace(tzinfo=None)
    user_maps = _load_rinse_user_maps(cursor, org)

    uid_to_meta: dict[int, dict[str, Any]] = {}
    for rinse_key, mapping in (user_maps or {}).items():
        if not isinstance(mapping, dict) or mapping.get("user_id") is None:
            continue
        try:
            uid = int(mapping["user_id"])
        except (TypeError, ValueError):
            continue
        rinse_name = str(mapping.get("rinse_user_name") or rinse_key).strip()
        if not rinse_name:
            continue
        # Prefer the canonical rinse name; keep first seen mapping.
        uid_to_meta.setdefault(
            uid,
            {
                "rinse_name": rinse_name,
                "mapping": mapping,
                "employee_label": _employee_picker_label(rinse_name, mapping),
            },
        )

    user_ids = sorted(uid_to_meta.keys())
    segs_by_user = _load_operational_folder_segments(
        cursor, org, user_ids, selected_date_et=selected_date_et
    )
    session_ids: list[int] = []
    for segs in segs_by_user.values():
        for seg in segs:
            if seg.get("shift_session_id") is not None:
                try:
                    session_ids.append(int(seg["shift_session_id"]))
                except (TypeError, ValueError):
                    pass
    sessions_by_id = load_shift_sessions_by_id(cursor, org, session_ids)

    destinations: list[dict[str, Any]] = []
    for uid in user_ids:
        meta = uid_to_meta[uid]
        segs = segs_by_user.get(uid) or []
        if not segs:
            # No activity on selected day → exclude (even if mapped).
            continue
        folder = _build_folder_sessions_for_user(
            segs,
            selected_date_et=selected_date_et,
            sessions_by_id=sessions_by_id,
            now_et=now,
        )
        if folder:
            sessions = folder
        else:
            # Same-day non-Folder role segments (Operator, etc.).
            sessions = _build_sessions_from_segments(
                segs,
                selected_date_et=selected_date_et,
                sessions_by_id=sessions_by_id,
                now_et=now,
                folder_only=False,
                open_only=False,
                manual_destination_only=True,
            )
        if not sessions:
            continue
        destinations.append(
            {
                "employee": meta["rinse_name"],
                "employee_label": meta["employee_label"],
                "display_name": str(
                    (meta["mapping"] or {}).get("display_name") or ""
                ).strip()
                or None,
                "sessions": _public_destination_sessions(sessions),
            }
        )

    destinations.sort(
        key=lambda d: str(d.get("employee_label") or d.get("employee") or "").casefold()
    )
    return {
        "selected_date_et": selected_date_et.isoformat(),
        "destinations": destinations,
    }


def find_bag_attribution_context(
    day_payload: Mapping[str, Any],
    bag_id: str,
) -> dict[str, Any] | None:
    bid = str(bag_id or "").strip().upper()
    for bag in day_payload.get("_attributed_bags") or []:
        if str(bag.get("bag_id") or "").strip().upper() == bid:
            return dict(bag)
    for bag in day_payload.get("_unmapped_raw") or []:
        if str(bag.get("bag_id") or "").strip().upper() == bid:
            return dict(bag)
    for sess in day_payload.get("sessions") or []:
        for order in sess.get("orders") or []:
            if str(order.get("bag_id") or "").strip().upper() == bid:
                return dict(order)
    for order in day_payload.get("unmapped_orders") or []:
        if str(order.get("bag_id") or "").strip().upper() == bid:
            return dict(order)
    return None
