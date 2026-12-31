"""Read-path speedups for the Supervisor Performance module.

Performance only. Every business rule stays where it was: day membership comes from
the persisted day snapshot, PRE and POST come from the canonical current-cycle
resolver, and the folder employee comes from the order-instance fold window. This
module changes how much of ``rinse_bag_scan_events`` is read for those unchanged
functions, and how many round trips it takes. It never decides who or what is
credited, and it writes nothing.

Three changes, each exact by construction:

1. Next order-instance anchors are derived from the order instances that were
   already read for the same bags. Production ran a second SELECT on the same table
   with the same filters.
2. The scan timeline read selects the columns the consumers read and skips
   ``source_filename``, which no consumer reads. Unbounded bags stay in chunks of
   200. Bounded bags are ordered by their own history floor and read in smaller
   chunks, so one old prior-cycle bag does not pull the whole day back to the
   WF epoch and then discard those rows in Python.
3. Bounded history. For each bag the timeline starts at the anchor of the order
   instance before the one that owns the day, instead of the start of the WF epoch.
   The canonical resolver only looks back as far as the previous sent-to-vendor
   scan. After the read, a certificate proves the bounded rows contain that scan.
   Any bag that fails the certificate is read again over its full production range.
   Rows older than the bound are therefore never inputs to a result.

Kill switches (read on every request, no restart):

* ``SUPERVISOR_PERF_READS=off``           use the deployed read path unchanged.
* ``SUPERVISOR_BOUNDED_TIMELINE_READ=off`` keep 1 and 2, read full history.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import date, datetime
from typing import Any, Mapping, Sequence

LOGGER = logging.getLogger(__name__)

PERF_READS_ENV = "SUPERVISOR_PERF_READS"
BOUNDED_HISTORY_ENV = "SUPERVISOR_BOUNDED_TIMELINE_READ"
_OFF = {"0", "off", "false", "no", "disabled"}

# Same chunk size the deployed loader uses for unbounded bags.
_CHUNK = 200
# Bounded bags share one SQL floor per chunk. A 200-bag chunk made that floor the
# oldest prior-cycle anchor in the day, so most fetched rows were discarded.
_BOUNDED_CHUNK = 60

# Columns the timeline consumers read. ``source_filename`` is deliberately absent.
TIMELINE_COLUMNS = (
    "id, bag_id, purpose, rack, user_name, scanned_at_parsed, scan_index, "
    "weight_lbs, weight_role, weight_source, weight_observed_at, "
    "weight_attach_reason, weight_presence_run_id, weight_presence_run_row_id"
)


def perf_reads_enabled() -> bool:
    return str(os.environ.get(PERF_READS_ENV, "on")).strip().lower() not in _OFF


def bounded_history_enabled() -> bool:
    return str(os.environ.get(BOUNDED_HISTORY_ENV, "on")).strip().lower() not in _OFF


def make_read_plan() -> "SupervisorDayReadPlan | None":
    """A fresh plan for one request, or ``None`` to use the deployed read path."""
    if not perf_reads_enabled():
        return None
    return SupervisorDayReadPlan(bounded_history=bounded_history_enabled())


def _naive(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo else raw
    return None


def derive_next_oi_anchors(
    oi_keys: Sequence[tuple[str, datetime]],
    ois_by_bag: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[tuple[str, datetime], datetime | None]:
    """Same answer as ``bulk_load_next_oi_anchors`` without a second SELECT.

    That loader reads ``(bag_id, cycle_anchor_at)`` from the order-instance table
    for the same organization, bags and ``service_type = 'WF'`` that
    ``bulk_load_wf_order_instances_for_bags`` already read, then returns the first
    anchor greater than the key's anchor in ascending order.
    """
    from backend.rinse_bag_completion import normalize_bag_id

    out: dict[tuple[str, datetime], datetime | None] = {}
    keys: list[tuple[str, datetime]] = []
    for bid_raw, anchor in oi_keys:
        bid = normalize_bag_id(bid_raw)
        anc = _naive(anchor)
        if not bid or anc is None:
            continue
        keys.append((bid, anc))
        out[(bid, anc)] = None
    if not keys:
        return out
    anchors_by_bag: dict[str, list[datetime]] = {}
    for bid in {b for b, _ in keys}:
        found: list[datetime] = []
        for row in ois_by_bag.get(bid) or []:
            if not isinstance(row, Mapping):
                continue
            anc = _naive(row.get("cycle_anchor_at"))
            if anc is not None:
                found.append(anc)
        found.sort()
        anchors_by_bag[bid] = found
    for bid, anc in keys:
        nxt = None
        for cand in anchors_by_bag.get(bid) or []:
            if cand > anc:
                nxt = cand
                break
        out[(bid, anc)] = nxt
    return out


class SupervisorDayReadPlan:
    """Reads the two shared inputs of ``build_day_folder_performance`` for one day.

    One plan serves one request. ``stats`` counts what was read so the numbers can
    be logged and tested. It holds no employee data.
    """

    def __init__(self, *, bounded_history: bool = True):
        self.bounded_history = bool(bounded_history)
        self._lock = threading.Lock()
        self.stats: dict[str, int] = {
            "days": 0,
            "bags": 0,
            "bounded_bags": 0,
            "certificate_fallback_bags": 0,
            "timeline_rows": 0,
            "timeline_statements": 0,
        }

    # -- public entry point used by the day builder --------------------------
    def read_day(
        self,
        cursor,
        organization_id: int,
        selected_date_et: date,
        bags: Sequence[Mapping[str, Any]],
    ) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
        windows, lower_bounds = self._windows(cursor, organization_id, selected_date_et, bags)
        timelines = self._timelines(
            cursor,
            organization_id,
            selected_date_et,
            [self._bag_id(b) for b in bags],
            ceilings=windows["ceilings"],
            lower_bounds=lower_bounds if self.bounded_history else {},
        )
        return windows, timelines

    @staticmethod
    def _bag_id(bag: Mapping[str, Any]) -> str:
        from backend.rinse_bag_completion import normalize_bag_id

        return normalize_bag_id(bag.get("bag_id"))

    # -- order-instance windows ----------------------------------------------
    def _windows(self, cursor, organization_id, selected_date_et, bags):
        """Equivalent of ``prepare_folder_scan_windows`` (see its docstring).

        Differences: the next-anchor map is derived from the order instances already
        in memory, and the anchor of the order instance before the owning one is
        returned per bag as the bounded-history start.
        """
        from backend.management_wf_folder_fold_attribution import (
            _parse_dt,
            resolve_day_bag_folder_oi,
        )
        from backend.management_wf_lifecycle_bulk import bulk_load_wf_order_instances_for_bags
        from backend.rinse_bag_completion import normalize_bag_id

        bag_ids = [
            normalize_bag_id(b.get("bag_id"))
            for b in (bags or [])
            if normalize_bag_id((b or {}).get("bag_id"))
        ]
        ois_by_bag = bulk_load_wf_order_instances_for_bags(cursor, organization_id, bag_ids)
        oi_keys: list[tuple[str, datetime]] = []
        lower_bounds: dict[str, datetime] = {}
        unbounded: set[str] = set()
        for raw in bags or []:
            bid = normalize_bag_id(raw.get("bag_id"))
            if not bid:
                continue
            hint = _parse_dt(
                raw.get("completion_time")
                or raw.get("completion_timestamp")
                or raw.get("productivity_completed_at")
                or raw.get("canonical_completion_timestamp")
            )
            oi = resolve_day_bag_folder_oi(
                cursor,
                organization_id,
                bag_id=bid,
                selected_date_et=selected_date_et,
                completion_hint=hint,
                preloaded_ois=ois_by_bag.get(bid) or [],
            )
            anchor = (oi or {}).get("cycle_anchor_at")
            if isinstance(anchor, datetime):
                oi_keys.append((bid, anchor))
                prior = self._prior_anchor(ois_by_bag.get(bid) or [], anchor)
                if prior is None:
                    unbounded.add(bid)
                else:
                    current = lower_bounds.get(bid)
                    lower_bounds[bid] = prior if current is None else min(current, prior)
            else:
                unbounded.add(bid)
        for bid in unbounded:
            lower_bounds.pop(bid, None)
        next_anchors = derive_next_oi_anchors(oi_keys, ois_by_bag)
        ceilings: dict[str, datetime | None] = {}
        for (bid, _anchor), end in next_anchors.items():
            if isinstance(end, datetime):
                ceilings[bid] = end
        return (
            {"ois_by_bag": ois_by_bag, "next_anchors": next_anchors, "ceilings": ceilings},
            lower_bounds,
        )

    @staticmethod
    def _prior_anchor(ois: Sequence[Mapping[str, Any]], anchor: datetime) -> datetime | None:
        """Anchor of the latest order instance that starts before ``anchor``."""
        best = None
        target = _naive(anchor)
        for row in ois:
            if not isinstance(row, Mapping):
                continue
            cand = _naive(row.get("cycle_anchor_at"))
            if cand is None or target is None or cand >= target:
                continue
            if best is None or cand > best:
                best = cand
        return best

    # -- scan timelines --------------------------------------------------------
    def _timelines(
        self,
        cursor,
        organization_id: int,
        selected_date_et: date,
        bag_ids: Sequence[str],
        *,
        ceilings: Mapping[str, datetime | None],
        lower_bounds: Mapping[str, datetime],
    ) -> dict[str, list[dict[str, Any]]]:
        """Equivalent of ``load_shared_bag_timelines`` with the unneeded history left out."""
        from backend.rinse_bag_completion import normalize_bag_id
        from backend.ta_helpers import table_exists
        from backend.wf_ops_reset_epoch import epoch_sql_predicate

        bags = sorted({normalize_bag_id(b) for b in bag_ids if normalize_bag_id(b)})
        out: dict[str, list[dict[str, Any]]] = {b: [] for b in bags}
        with self._lock:
            self.stats["days"] += 1
            self.stats["bags"] += len(bags)
        if not bags or not table_exists(cursor, "rinse_bag_scan_events"):
            return out
        org = int(organization_id)
        epoch_sql, epoch_params = epoch_sql_predicate(cursor, org)
        bounds: dict[str, datetime] = {}
        for key, raw in (ceilings or {}).items():
            bid = normalize_bag_id(key)
            end = _naive(raw)
            if bid and end is not None:
                bounds[bid] = end
        floors = {normalize_bag_id(k): v for k, v in (lower_bounds or {}).items() if _naive(v) is not None}

        self._read(cursor, org, bags, out, bounds, floors, epoch_sql, epoch_params)
        if floors:
            self._certify(cursor, org, selected_date_et, bags, out, bounds, floors, epoch_sql, epoch_params)
        return out

    def _read(self, cursor, org, bags, out, bounds, floors, epoch_sql, epoch_params):
        from backend.rinse_bag_completion import normalize_bag_id

        rows_read = 0
        statements = 0
        # Keep bounded bags together. One unbounded bag used to drop the floor
        # for the whole chunk and re-read history the certificate does not need.
        # Bounded bags are ordered by floor so a shared chunk floor stays close
        # to each bag's own bound.
        bounded = sorted((bid for bid in bags if bid in floors), key=lambda bid: floors[bid])
        unbounded = [bid for bid in bags if bid not in floors]
        groups = (
            (bounded, _BOUNDED_CHUNK),
            (unbounded, _CHUNK),
        )
        for group, chunk in groups:
            for i in range(0, len(group), chunk):
                part = group[i : i + chunk]
                if not part:
                    continue
                placeholders = ", ".join(["%s"] * len(part))
                params: list[Any] = [org, *epoch_params, *part]
                # A shared floor or ceiling is safe only when every bag in the chunk
                # has that bound. Per-bag floors and ceilings are applied after the read.
                range_sql = ""
                if part and all(bid in floors for bid in part):
                    range_sql += " AND scanned_at_parsed >= %s"
                    params.append(min(floors[bid] for bid in part))
                if part and all(bid in bounds for bid in part):
                    range_sql += " AND scanned_at_parsed <= %s"
                    params.append(max(bounds[bid] for bid in part))
                sql = f"""
                    SELECT {TIMELINE_COLUMNS}
                    FROM rinse_bag_scan_events{{hint}}
                    WHERE organization_id = %s
                      AND scanned_at_parsed IS NOT NULL{epoch_sql}
                      AND bag_id IN ({placeholders}){range_sql}
                    ORDER BY bag_id ASC, scanned_at_parsed ASC, scan_index ASC
                    """
                try:
                    cursor.execute(sql.format(hint=" FORCE INDEX (idx_rbse_org_bag_time)"), tuple(params))
                except Exception as exc:
                    if "idx_rbse_org_bag_time" not in str(exc):
                        raise
                    cursor.execute(sql.format(hint=""), tuple(params))
                statements += 1
                for row in cursor.fetchall() or []:
                    if not isinstance(row, dict):
                        continue
                    bid = normalize_bag_id(row.get("bag_id"))
                    if not bid or bid not in out:
                        continue
                    ts = row.get("scanned_at_parsed")
                    floor = floors.get(bid)
                    limit = bounds.get(bid)
                    if floor is not None and isinstance(ts, datetime) and ts < floor:
                        continue
                    if limit is not None and isinstance(ts, datetime) and ts > limit:
                        continue
                    out[bid].append(dict(row))
                    rows_read += 1
        for bid, rows in out.items():
            rows.sort(
                key=lambda row: (
                    row.get("scanned_at_parsed") or datetime.min,
                    int(row.get("scan_index") or 0),
                    int(row.get("id") or 0),
                )
            )
        with self._lock:
            self.stats["timeline_rows"] += rows_read
            self.stats["timeline_statements"] += statements

    def _certify(self, cursor, org, selected_date_et, bags, out, bounds, floors, epoch_sql, epoch_params):
        """Re-read, over the full production range, every bounded bag that fails the certificate."""
        fallback: list[str] = []
        bounded = 0
        for bid in bags:
            if bid not in floors:
                continue
            bounded += 1
            if not bounded_rows_are_sufficient(out.get(bid) or [], selected_date_et):
                fallback.append(bid)
        with self._lock:
            self.stats["bounded_bags"] += bounded
            self.stats["certificate_fallback_bags"] += len(fallback)
        if not fallback:
            return
        for bid in fallback:
            out[bid] = []
        self._read(cursor, org, fallback, out, bounds, {}, epoch_sql, epoch_params)


def bounded_rows_are_sufficient(rows: Sequence[Mapping[str, Any]], selected_date_et: date) -> bool:
    """True when ``rows`` hold every scan the canonical resolver can read for this day.

    ``resolve_current_cycle`` anchors on the latest valid sent-to-vendor on or before
    the selected ET day, and reads back only as far as the valid sent-to-vendor
    before that anchor (``prev_stv``). Entry candidates must come after ``prev_stv``,
    the cycle-boundary check for a candidate only looks between the candidate and the
    anchor, and every other rule looks forward from the anchor. So a start-bounded
    list of the bag's rows gives the same answer as the full history when it holds the
    anchor and one valid sent-to-vendor strictly before it.
    """
    from backend.rinse_cycle_boundary import (
        _entry_rack_keys,
        _event_ts,
        _is_cycle_boundary_sent_to_vendor,
        resolve_cycle_anchor,
    )

    anchor = resolve_cycle_anchor(rows, selected_date_et=selected_date_et)
    if anchor is None:
        return False
    rack_keys = _entry_rack_keys(None)
    for ev in rows:
        if not _is_cycle_boundary_sent_to_vendor(ev, rack_keys):
            continue
        ts = _event_ts(ev)
        if ts is not None and ts < anchor:
            return True
    return False


# ---------------------------------------------------------------------------
# Request memo for statements whose answer cannot change between the days of one
# period request.
# ---------------------------------------------------------------------------

_MEMO_TABLES = (
    "FROM rinse_folding_user_map",
    "FROM supervisor_feature_flags",
    "FROM supervisor_quality_incidents",
    "FROM system_settings",
    "FROM supervisor_training_assignments",
)


class RequestMemo:
    """Shared by every cursor of one period request. Holds small read results only."""

    def __init__(self, max_rows: int = 2000):
        self._lock = threading.Lock()
        self._store: dict[tuple[str, str], tuple[list[dict[str, Any]], Any]] = {}
        self._max_rows = max_rows
        self.hits = 0
        self.misses = 0

    def get(self, key):
        with self._lock:
            found = self._store.get(key)
            if found is not None:
                self.hits += 1
            return found

    def put(self, key, rows, description):
        with self._lock:
            self.misses += 1
            if len(rows) <= self._max_rows:
                self._store[key] = (rows, description)


class MemoCursor:
    """Cursor wrapper that answers repeated allow-listed reads from ``RequestMemo``.

    Only plain SELECTs on the tables in ``_MEMO_TABLES`` are memoized. Everything else
    goes to the real cursor untouched. Rows are copied on the way out so callers cannot
    change the memo.
    """

    def __init__(self, cursor, memo: RequestMemo):
        self._cursor = cursor
        self._memo = memo
        self._rows: list[Any] | None = None
        self._pos = 0
        self._description = None

    @staticmethod
    def _memoizable(text: str) -> bool:
        upper = text.upper()
        if not upper.startswith("SELECT") or "FOR UPDATE" in upper or "GET_LOCK" in upper:
            return False
        return any(table.upper() in upper for table in _MEMO_TABLES)

    def execute(self, sql, params=None, *args, **kwargs):
        text = " ".join(str(sql).split())
        if args or kwargs or not self._memoizable(text):
            self._rows = None
            if params is not None:
                return self._cursor.execute(sql, params, *args, **kwargs)
            return self._cursor.execute(sql, *args, **kwargs)
        key = (text, repr(params))
        found = self._memo.get(key)
        if found is None:
            if params is not None:
                self._cursor.execute(sql, params)
            else:
                self._cursor.execute(sql)
            rows = [dict(r) if isinstance(r, dict) else r for r in (self._cursor.fetchall() or [])]
            description = getattr(self._cursor, "description", None)
            self._memo.put(key, rows, description)
        else:
            rows, description = found
        self._rows = [dict(r) if isinstance(r, dict) else r for r in rows]
        self._pos = 0
        self._description = description
        return None

    def fetchall(self):
        if self._rows is None:
            return self._cursor.fetchall()
        rows = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rows

    def fetchone(self):
        if self._rows is None:
            return self._cursor.fetchone()
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size=1):
        if self._rows is None:
            return self._cursor.fetchmany(size)
        rows = self._rows[self._pos : self._pos + size]
        self._pos += len(rows)
        return rows

    def __iter__(self):
        if self._rows is None:
            return iter(self._cursor)
        return iter(self.fetchall())

    @property
    def description(self):
        return self._description if self._rows is not None else self._cursor.description

    @property
    def rowcount(self):
        return len(self._rows) if self._rows is not None else self._cursor.rowcount

    def __getattr__(self, name):
        return getattr(self._cursor, name)
