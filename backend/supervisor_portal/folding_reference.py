"""Reference-only folding duration from existing start and completion scans.

This does not calculate approved productivity, payroll hours, or Rinse reporting.
Missing start times are left missing. Scan timestamps are not rewritten.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Mapping

from backend.rinse_folder_chronology import (
    extract_folder_session_for_bag,
    is_folder_end_event,
    is_folder_start_event,
)
from backend.rinse_folding_exception_rules import get_folding_exception_rules_typed
from backend.supervisor_portal.employee_identity import (
    load_identity_maps,
    rinse_names_for_user,
    user_id_for_rinse_name,
)
from backend.ta_helpers import json_safe, table_exists

REFERENCE_NOTE = (
    "Reference only. These durations use recorded folding start and completion scans. "
    "They do not change approved productivity, payroll, or Rinse reporting."
)


def _stamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip().replace("T", " ")
    if len(text) < 16:
        return None
    try:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(text[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            return None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat(sep=" ")


def pair_bag_duration(
    events: list[Mapping[str, Any]],
    *,
    min_seconds: int,
    max_seconds: int | None,
    selected_date: date | None = None,
    bag_id: str = "",
) -> dict[str, Any]:
    session = None
    if selected_date is not None:
        session = extract_folder_session_for_bag(bag_id or "bag", events, selected_date_et=selected_date)
    ordered = sorted(events, key=lambda row: (_stamp(row.get("scanned_at_parsed") or row.get("time_et")) or datetime.min, str(row.get("id") or "")))
    if session:
        anchor = _stamp(session.get("cycle_anchor_et"))
        if anchor is not None:
            ordered = [row for row in ordered if (_stamp(row.get("scanned_at_parsed") or row.get("time_et")) or datetime.min) >= anchor]
    starts = [row for row in ordered if is_folder_start_event(row)]
    ends = [row for row in ordered if is_folder_end_event(row)]
    flags: list[str] = []
    start_purposes = [str(row.get("purpose") or "") for row in starts]
    end_purposes = [str(row.get("purpose") or "") for row in ends]
    if len(start_purposes) != len(set(start_purposes)):
        flags.append("duplicate_start")
    if len(end_purposes) != len(set(end_purposes)):
        flags.append("duplicate_completion")
    start_at = _stamp(session.get("folder_start_et")) if session else None
    end_at = _stamp(session.get("folder_end_et")) if session else None
    if session is None:
        start = starts[0] if starts else None
        start_at = _stamp((start or {}).get("scanned_at_parsed") or (start or {}).get("time_et")) if start else None
        if start_at is not None:
            for row in ends:
                candidate = _stamp(row.get("scanned_at_parsed") or row.get("time_et"))
                if candidate is not None and candidate > start_at:
                    end_at = candidate
                    break
    if start_at is not None and ends and end_at is None:
        flags.append("reversed")
    if start_at is None:
        flags.append("missing_start")
    if end_at is None and "reversed" not in flags:
        flags.append("missing_completion")
    duration_seconds = None
    threshold_violation = None
    if start_at is not None and end_at is not None and end_at > start_at:
        duration_seconds = int((end_at - start_at).total_seconds())
        if duration_seconds < min_seconds:
            flags.append("implausible")
            threshold_violation = {
                "bound": "minimum",
                "threshold_seconds": int(min_seconds),
                "threshold_minutes": round(min_seconds / 60, 2),
                "actual_seconds": duration_seconds,
                "basis": "absolute_duration",
            }
        elif max_seconds is not None and duration_seconds > max_seconds:
            flags.append("implausible")
            threshold_violation = {
                "bound": "maximum",
                "threshold_seconds": int(max_seconds),
                "threshold_minutes": round(max_seconds / 60, 2),
                "actual_seconds": duration_seconds,
                "basis": "absolute_duration",
            }
    valid = duration_seconds is not None and "implausible" not in flags and "reversed" not in flags
    verified_completion = end_at is not None
    return {
        "start_at": _iso(start_at),
        "completion_at": _iso(end_at),
        "verified_completion": verified_completion,
        "start_purpose": (session or {}).get("start_event_purpose"),
        "completion_purpose": (session or {}).get("end_event_purpose"),
        "duration_seconds": duration_seconds,
        "valid": valid,
        "flags": flags,
        "threshold_violation": threshold_violation,
        "overlap_with": [],
    }


def _union_seconds(rows: list[Mapping[str, Any]]) -> int:
    grouped: dict[str, list[tuple[datetime, datetime]]] = {}
    for row in rows:
        start = _stamp(row.get("start_at"))
        end = _stamp(row.get("completion_at"))
        if start is None or end is None or end <= start:
            continue
        key = str(row.get("employee") or "").strip().casefold()
        grouped.setdefault(key, []).append((start, end))
    total = 0
    for intervals in grouped.values():
        ordered = sorted(intervals)
        merged: list[list[datetime]] = []
        for start, end in ordered:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)
        total += sum(int((end - start).total_seconds()) for start, end in merged)
    return total


def reference_metrics(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    valid = [row for row in rows if row.get("valid") and float(row.get("pounds") or 0) > 0]
    pounds = round(sum(float(row.get("pounds") or 0) for row in valid), 4)
    seconds = sum(int(row.get("duration_seconds") or 0) for row in valid)
    net_seconds = sum(int(row.get("net_duration_seconds") or row.get("duration_seconds") or 0) for row in valid)
    labor_seconds = _union_seconds(valid)
    minutes = seconds / 60
    bags = len(valid)
    bag_rates = []
    starts = [row.get("start_at") for row in rows if row.get("start_at")]
    completions = [row.get("completion_at") for row in rows if row.get("completion_at")]
    for row in valid:
        duration_seconds = int(row.get("duration_seconds") or 0)
        bag_pounds = float(row.get("pounds") or 0)
        if duration_seconds > 0 and bag_pounds > 0:
            bag_rates.append(bag_pounds / (duration_seconds / 3600))
    bag_duration_speed = round(pounds / (seconds / 3600), 2) if seconds else None
    labor_speed = round(pounds / (labor_seconds / 3600), 2) if labor_seconds else None
    return {
        "reference_only": True,
        "valid_bags": bags,
        "excluded_bags": max(0, len(rows) - bags),
        "valid_pounds": pounds,
        "elapsed_minutes": round(minutes, 2),
        "raw_elapsed_minutes": round(minutes, 2),
        "net_elapsed_minutes": round(net_seconds / 60, 2),
        "labor_minutes": round(labor_seconds / 60, 2),
        "average_minutes_per_bag": round(minutes / bags, 2) if bags else None,
        "average_minutes_per_pound": round(minutes / pounds, 4) if pounds else None,
        "weighted_minutes_per_pound": round(minutes / pounds, 4) if pounds else None,
        "reference_lbs_per_hour": bag_duration_speed,
        "aggregate_scan_speed": bag_duration_speed,
        "aggregate_bag_duration_speed": bag_duration_speed,
        "labor_scan_speed": labor_speed,
        "average_bag_speed": round(sum(bag_rates) / len(bag_rates), 2) if bag_rates else None,
        "first_start_at": min(starts) if starts else None,
        "last_start_at": max(starts) if starts else None,
        "first_completion_at": min(completions) if completions else None,
        "last_completion_at": max(completions) if completions else None,
        "flagged_bags": sum(1 for row in rows if row.get("flags")),
        "note": REFERENCE_NOTE,
        "labor_note": (
            "Average Bag Speed uses each valid bag's own raw duration. "
            "Aggregate bag-duration speed divides pounds by the sum of those bag durations. "
            "Labor scan speed divides pounds by the union of the same employee's bag intervals, "
            "so overlapping cycles are counted once. Approved productivity remains eligible pounds "
            "divided by eligible folding hours."
        ),
    }


def _load_completed_bags(cursor, organization_id: int, selected_date: date, user_id: int | None) -> list[dict[str, Any]]:
    if not table_exists(cursor, "rinse_shift_monitor_day_bags"):
        return []
    cursor.execute(
        """
        SELECT bag_id, productivity_employee_name, productivity_weight_lbs, pre_weight_lbs,
               productivity_completed_at
        FROM rinse_shift_monitor_day_bags
        WHERE organization_id=%s
          AND shift_date_et=%s
          AND UPPER(COALESCE(service_type, ''))='WF'
          AND (
            productivity_credit_eligible = 1
            OR (productivity_credit_eligible IS NULL AND effective_status = 'completed')
          )
          AND productivity_completed_at >= %s
          AND productivity_completed_at < %s
        """,
        (
            int(organization_id),
            selected_date.isoformat(),
            f"{selected_date.isoformat()} 00:00:00",
            f"{(selected_date + timedelta(days=1)).isoformat()} 00:00:00",
        ),
    )
    rows = list(cursor.fetchall() or [])
    if user_id is None:
        return rows
    maps = load_identity_maps(cursor, organization_id)
    names = {name.casefold() for name in rinse_names_for_user(maps, int(user_id))}
    if not names:
        return []
    return [row for row in rows if str(row.get("productivity_employee_name") or "").strip().casefold() in names]


def _load_bag_scans(
    cursor,
    organization_id: int,
    bag_ids: list[str],
    *,
    selected_date: date | None = None,
) -> dict[str, list[dict[str, Any]]]:
    if not bag_ids or not table_exists(cursor, "rinse_bag_scan_events"):
        return {}
    found: dict[str, list[dict[str, Any]]] = {bag_id: [] for bag_id in bag_ids}
    window_start = None
    window_end = None
    if selected_date is not None:
        window_start = f"{(selected_date - timedelta(days=2)).isoformat()} 00:00:00"
        window_end = f"{(selected_date + timedelta(days=2)).isoformat()} 00:00:00"
    for offset in range(0, len(bag_ids), 200):
        chunk = bag_ids[offset:offset + 200]
        placeholders = ",".join(["%s"] * len(chunk))
        if window_start and window_end:
            sql = f"""
                SELECT id, bag_id, purpose, rack, scanned_at_parsed, user_name
                FROM rinse_bag_scan_events{{hint}}
                WHERE organization_id=%s AND bag_id IN ({placeholders})
                  AND scanned_at_parsed >= %s AND scanned_at_parsed < %s
                ORDER BY scanned_at_parsed ASC, id ASC
                """
            params = (int(organization_id), *chunk, window_start, window_end)
            try:
                cursor.execute(sql.format(hint=" FORCE INDEX (idx_rbse_org_bag_time)"), params)
            except Exception as exc:
                if "idx_rbse_org_bag_time" not in str(exc):
                    raise
                cursor.execute(sql.format(hint=""), params)
        else:
            cursor.execute(
                f"""
                SELECT id, bag_id, purpose, rack, scanned_at_parsed, user_name
                FROM rinse_bag_scan_events
                WHERE organization_id=%s AND bag_id IN ({placeholders})
                ORDER BY scanned_at_parsed ASC, id ASC
                """,
                (int(organization_id), *chunk),
            )
        for row in cursor.fetchall() or []:
            found.setdefault(str(row.get("bag_id")), []).append(dict(row))
    return found


def _overlap_seconds(start, end, other_start, other_end) -> int:
    left = max(start, other_start)
    right = min(end, other_end)
    if right <= left:
        return 0
    return int((right - left).total_seconds())


def _mark_overlaps(rows: list[dict[str, Any]]) -> None:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if not (row.get("valid") and row.get("start_at") and row.get("completion_at")):
            continue
        key = str(row.get("employee") or "").strip().casefold()
        grouped.setdefault(key, []).append(row)
    for timed in grouped.values():
        timed.sort(key=lambda row: str(row.get("start_at")))
        for index, row in enumerate(timed):
            start = _stamp(row.get("start_at"))
            end = _stamp(row.get("completion_at"))
            if start is None or end is None:
                continue
            for other in timed[index + 1:]:
                if str(other.get("bag_id") or "") == str(row.get("bag_id") or ""):
                    continue
                other_start = _stamp(other.get("start_at"))
                other_end = _stamp(other.get("completion_at"))
                if other_start is None or other_end is None or other_start >= end:
                    break
                seconds = _overlap_seconds(start, end, other_start, other_end)
                if seconds <= 0:
                    continue
                if "overlapping" not in row["flags"]:
                    row["flags"].append("overlapping")
                if "overlapping" not in other["flags"]:
                    other["flags"].append("overlapping")
                row.setdefault("overlap_with", []).append({
                    "bag_id": other.get("bag_id"),
                    "start_at": other.get("start_at"),
                    "completion_at": other.get("completion_at"),
                    "overlap_seconds": seconds,
                })
                other.setdefault("overlap_with", []).append({
                    "bag_id": row.get("bag_id"),
                    "start_at": row.get("start_at"),
                    "completion_at": row.get("completion_at"),
                    "overlap_seconds": seconds,
                })


def _apply_minutes_per_pound(row: dict[str, Any], rules) -> None:
    pounds = float(row.get("pounds") or 0)
    seconds = row.get("duration_seconds")
    if not row.get("valid") or pounds <= 0 or seconds is None:
        row["minutes_per_pound"] = None
        return
    minutes_per_pound = (int(seconds) / 60) / pounds
    row["minutes_per_pound"] = round(minutes_per_pound, 4)
    violation = None
    if rules.rule_min_minutes_per_pound_enabled and minutes_per_pound < float(rules.min_minutes_per_pound):
        violation = {
            "bound": "minimum",
            "threshold_minutes_per_pound": float(rules.min_minutes_per_pound),
            "actual_minutes_per_pound": round(minutes_per_pound, 4),
            "basis": "minutes_per_pound",
        }
    elif rules.rule_max_minutes_per_pound_enabled and float(rules.max_minutes_per_pound) > 0 and minutes_per_pound > float(rules.max_minutes_per_pound):
        violation = {
            "bound": "maximum",
            "threshold_minutes_per_pound": float(rules.max_minutes_per_pound),
            "actual_minutes_per_pound": round(minutes_per_pound, 4),
            "basis": "minutes_per_pound",
        }
    if violation is None:
        return
    if "implausible" not in row["flags"]:
        row["flags"].append("implausible")
    row["threshold_violation"] = violation
    row["valid"] = False


def _apply_net_durations(cursor, organization_id: int, selected_date: date, rows: list[dict[str, Any]]) -> None:
    from backend.management_wf_folder_performance import (
        _load_non_folding_intervals,
        load_day_job_segments_by_user,
        non_folding_overlap_hours,
    )

    maps = load_identity_maps(cursor, organization_id)
    user_ids = sorted({
        uid
        for row in rows
        if (uid := user_id_for_rinse_name(maps, row.get("employee"))) is not None
    })
    intervals_by_user: dict[int, list] = {}
    if user_ids:
        segs = load_day_job_segments_by_user(
            cursor,
            organization_id,
            user_ids,
            selected_date_et=selected_date,
            folder_only=False,
        )
        session_ids = []
        for user_rows in (segs or {}).values():
            for seg in user_rows or []:
                if seg.get("shift_session_id") is not None:
                    try:
                        session_ids.append(int(seg["shift_session_id"]))
                    except (TypeError, ValueError):
                        pass
        intervals_by_user = _load_non_folding_intervals(
            cursor,
            organization_id,
            user_ids,
            session_ids,
            selected_date_et=selected_date,
            now_et=datetime.now(),
            preloaded_segments=segs,
        )
    for row in rows:
        raw = row.get("duration_seconds")
        row["raw_duration_seconds"] = raw
        row["net_duration_seconds"] = raw
        row["non_folding_deduction_seconds"] = 0
        if raw is None:
            continue
        start = _stamp(row.get("start_at"))
        end = _stamp(row.get("completion_at"))
        uid = user_id_for_rinse_name(maps, row.get("employee"))
        if start is None or end is None or uid is None:
            continue
        deducted = int(round(non_folding_overlap_hours(start, end, intervals_by_user.get(uid) or []) * 3600))
        row["non_folding_deduction_seconds"] = deducted
        row["net_duration_seconds"] = max(0, int(raw) - deducted)


def folding_reference(cursor, organization_id: int, *, selected_date: date, user_id: int | None = None) -> dict[str, Any]:
    rules = get_folding_exception_rules_typed(cursor, int(organization_id))
    min_seconds = rules.min_duration_seconds if rules.rule_min_duration_enabled else 0
    max_seconds = rules.max_duration_seconds
    # Reference flags still use the stored bounds when the productivity rules are off.
    if not rules.rule_min_duration_enabled:
        min_seconds = max(0, int(rules.min_duration_minutes)) * 60
    if max_seconds is None:
        max_seconds = max(0, int(rules.max_duration_minutes)) * 60 or None
    bags = _load_completed_bags(cursor, organization_id, selected_date, user_id)
    scans = _load_bag_scans(
        cursor,
        organization_id,
        [str(row.get("bag_id")) for row in bags if row.get("bag_id")],
        selected_date=selected_date,
    )
    rows = []
    for bag in bags:
        bag_id = str(bag.get("bag_id") or "")
        paired = pair_bag_duration(
            scans.get(bag_id) or [],
            min_seconds=min_seconds,
            max_seconds=max_seconds,
            selected_date=selected_date,
            bag_id=bag_id,
        )
        pounds = bag.get("productivity_weight_lbs")
        if pounds is None:
            pounds = bag.get("pre_weight_lbs")
        row = {
            "bag_id": bag_id,
            "employee": bag.get("productivity_employee_name"),
            "pounds": float(pounds) if pounds is not None else None,
            "order_completed_at": _iso(_stamp(bag.get("productivity_completed_at"))),
            "production_completed_at": _iso(_stamp(bag.get("productivity_completed_at"))),
            **paired,
        }
        _apply_minutes_per_pound(row, rules)
        rows.append(row)
    _apply_net_durations(cursor, organization_id, selected_date, rows)
    _mark_overlaps(rows)
    return json_safe({
        "date_et": selected_date.isoformat(),
        "user_id": user_id,
        "reference_only": True,
        "note": REFERENCE_NOTE,
        "thresholds": {
            "basis": "absolute_duration",
            "min_seconds": min_seconds,
            "max_seconds": max_seconds,
            "min_minutes": round(min_seconds / 60, 2) if min_seconds else 0,
            "max_minutes": round(max_seconds / 60, 2) if max_seconds else None,
            "uses_bag_weight": bool(rules.rule_min_minutes_per_pound_enabled or rules.rule_max_minutes_per_pound_enabled),
            "uses_minutes_per_pound": bool(rules.rule_min_minutes_per_pound_enabled or rules.rule_max_minutes_per_pound_enabled),
            "minutes_per_pound_enabled": bool(rules.rule_min_minutes_per_pound_enabled or rules.rule_max_minutes_per_pound_enabled),
            "proposed_min_minutes_per_pound": float(rules.min_minutes_per_pound),
            "proposed_max_minutes_per_pound": float(rules.max_minutes_per_pound),
            "settings_key": "rinse_folding_exception_rules_json",
        },
        "metrics": reference_metrics(rows),
        "bags": rows,
    })
