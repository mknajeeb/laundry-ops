"""Supervisor performance read plan: exactness tests.

The read plan reads less of ``rinse_bag_scan_events`` and makes fewer round trips. It
must never change a result. These tests pin the three exactness claims:

* the bounded-history certificate only passes when the canonical resolver returns the
  same answer for the bounded rows as for the full history (randomized, many timelines);
* the fold window ignores rows before the order-instance anchor;
* the derived next-anchor map equals the one the deployed loader builds.
"""

from __future__ import annotations

import random
import re
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

from backend.management_wf_folder_fold_attribution import extract_oi_window_folder_fold_evidence
from backend.rinse_current_cycle_weight import resolve_current_cycle_weights
from backend.rinse_cycle_boundary import resolve_current_cycle
from backend.supervisor_portal import perf_reads
from backend.supervisor_portal.perf_reads import (
    MemoCursor,
    RequestMemo,
    SupervisorDayReadPlan,
    bounded_rows_are_sufficient,
    derive_next_oi_anchors,
    make_read_plan,
)

PURPOSES = [
    "Sent-To-Vendor",
    "Sent-To-Vendor",
    "Move Bag",
    "Weight Entry",
    "Weight Entry",
    "Garments Reviewed",
    "Received From Vendor",
    "Processed By Vendor",
    "Start Cleaning",
]
RACKS = ["VeeWash Dirty", "Rinse Zipvan", "D10-50-VW", "W45-60-VW", "FOLDING 1", "", "Truck 1", "Clean 4"]
SOURCES = [None, None, "rinse_preclean_info", "rinse_postclean_info", "rinse_workitem_wf_lbs"]
ROLES = [None, None, "PRE", "POST"]
USERS = ["Ana", "Bo", "Cy", ""]


def _random_timeline(rng: random.Random) -> list[dict]:
    rows = []
    clock = datetime(2026, 11, 1, 6, 0) + timedelta(minutes=rng.randint(0, 600))
    next_id = rng.randint(1, 1000)
    for _ in range(rng.randint(4, 60)):
        clock += timedelta(minutes=rng.choice([0, 0, 1, 3, 17, 90, 400, 1500]))
        purpose = rng.choice(PURPOSES)
        rows.append(
            {
                "id": next_id,
                "bag_id": "BAG1",
                "purpose": purpose,
                "rack": rng.choice(RACKS),
                "user_name": rng.choice(USERS),
                "scanned_at_parsed": clock + timedelta(seconds=rng.choice([0, 0, 15, 45])),
                "weight_lbs": round(rng.uniform(5, 40), 1) if purpose == "Weight Entry" and rng.random() < 0.85 else None,
                "weight_role": rng.choice(ROLES),
                "weight_source": rng.choice(SOURCES),
                "weight_observed_at": None,
                "weight_attach_reason": None,
                "weight_presence_run_id": None,
                "weight_presence_run_row_id": None,
            }
        )
        next_id += rng.randint(1, 3)
    rows.sort(key=lambda r: (r["scanned_at_parsed"], r["id"]))
    return rows


def _resolver_view(rows, day):
    cycle = resolve_current_cycle(rows, selected_date_et=day)
    weights = resolve_current_cycle_weights(
        rows, selected_date_et=day, observations=[], allow_portal_weight_fallback=False
    )
    return cycle.as_dict(), weights.as_dict()


def test_certificate_implies_resolver_equivalence_on_random_timelines():
    rng = random.Random(20261220)
    certified = 0
    rejected = 0
    for _ in range(4000):
        full = _random_timeline(rng)
        days = sorted({r["scanned_at_parsed"].date() for r in full})
        day = rng.choice(days)
        start = rng.choice([r["scanned_at_parsed"] for r in full]) - timedelta(seconds=rng.choice([0, 0, 1, 40]))
        window = [r for r in full if r["scanned_at_parsed"] >= start]
        if bounded_rows_are_sufficient(window, day):
            certified += 1
            assert _resolver_view(window, day) == _resolver_view(full, day), (day, start)
        else:
            rejected += 1
    # The test must exercise both outcomes, or it proves nothing.
    assert certified > 300
    assert rejected > 300


def test_certificate_with_upper_bound_matches_the_deployed_ceiling():
    """Production also trims rows after the next order-instance anchor. Bounding adds only a start."""
    rng = random.Random(7)
    checked = 0
    for _ in range(2000):
        full = _random_timeline(rng)
        day = rng.choice(sorted({r["scanned_at_parsed"].date() for r in full}))
        ceiling = rng.choice([r["scanned_at_parsed"] for r in full])
        capped = [r for r in full if r["scanned_at_parsed"] <= ceiling]
        start = rng.choice([r["scanned_at_parsed"] for r in capped]) if capped else None
        if start is None:
            continue
        window = [r for r in capped if r["scanned_at_parsed"] >= start]
        if bounded_rows_are_sufficient(window, day):
            checked += 1
            assert _resolver_view(window, day) == _resolver_view(capped, day)
    assert checked > 200


def test_certificate_rejects_a_window_without_an_earlier_sent_to_vendor():
    day = date(2026, 11, 3)
    rows = [
        {"id": 1, "purpose": "Sent-To-Vendor", "rack": "VeeWash Dirty", "scanned_at_parsed": datetime(2026, 11, 3, 8, 0)},
        {"id": 2, "purpose": "Weight Entry", "rack": "", "scanned_at_parsed": datetime(2026, 11, 3, 9, 0), "weight_lbs": 12.0},
    ]
    assert bounded_rows_are_sufficient(rows, day) is False
    assert bounded_rows_are_sufficient([], day) is False
    earlier = {"id": 0, "purpose": "Sent-To-Vendor", "rack": "VeeWash Dirty", "scanned_at_parsed": datetime(2026, 11, 2, 8, 0)}
    assert bounded_rows_are_sufficient([earlier, *rows], day) is True


def test_machine_rack_sent_to_vendor_is_not_a_boundary_for_the_certificate():
    day = date(2026, 11, 3)
    rows = [
        {"id": 0, "purpose": "Sent-To-Vendor", "rack": "D10-50-VW", "scanned_at_parsed": datetime(2026, 11, 2, 8, 0)},
        {"id": 1, "purpose": "Sent-To-Vendor", "rack": "VeeWash Dirty", "scanned_at_parsed": datetime(2026, 11, 3, 8, 0)},
    ]
    assert bounded_rows_are_sufficient(rows, day) is False


def test_fold_window_ignores_rows_before_the_order_instance_anchor():
    rng = random.Random(11)
    compared = 0
    for _ in range(1500):
        full = _random_timeline(rng)
        anchor = rng.choice([r["scanned_at_parsed"] for r in full])
        end = rng.choice([None, anchor + timedelta(hours=rng.randint(1, 60))])
        floor = anchor - timedelta(minutes=rng.choice([0, 5, 600, 4000]))
        window = [r for r in full if r["scanned_at_parsed"] >= floor]
        assert extract_oi_window_folder_fold_evidence(
            window, cycle_anchor_at=anchor, lifecycle_end_exclusive=end
        ) == extract_oi_window_folder_fold_evidence(full, cycle_anchor_at=anchor, lifecycle_end_exclusive=end)
        compared += 1
    assert compared == 1500


# ---------------------------------------------------------------------------
# Next anchors
# ---------------------------------------------------------------------------


class _OiCursor:
    """Serves the two order-instance statements from an in-memory table."""

    def __init__(self, rows):
        self.rows = rows
        self._result = []
        self.statements = []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.statements.append(text)
        org, *bags = params
        bags = set(bags)
        selected = [r for r in self.rows if r["organization_id"] == org and r["bag_id"] in bags and r["service_type"] == "WF"]
        if text.startswith("SELECT bag_id, cycle_anchor_at"):
            selected.sort(key=lambda r: (r["bag_id"], r["cycle_anchor_at"] is None, r["cycle_anchor_at"] or datetime.min))
            self._result = [{"bag_id": r["bag_id"], "cycle_anchor_at": r["cycle_anchor_at"]} for r in selected]
        else:
            selected.sort(key=lambda r: (r["bag_id"], r["order_instance_id"]))
            self._result = [
                {k: r[k] for k in ("order_instance_id", "bag_id", "cycle_anchor_at", "completed_at", "completion_source")}
                for r in selected
            ]

    def fetchall(self):
        return list(self._result)


def test_derived_next_anchors_equal_the_deployed_loader():
    from backend.management_wf_lifecycle_bulk import (
        bulk_load_next_oi_anchors,
        bulk_load_wf_order_instances_for_bags,
    )

    rng = random.Random(3)
    rows = []
    oi_id = 1
    for bag in ("AAA", "BBB", "CCC", "DDD"):
        for _ in range(rng.randint(0, 6)):
            anchor = datetime(2026, 10, 1) + timedelta(hours=rng.randint(0, 900))
            rows.append(
                {
                    "organization_id": 3,
                    "bag_id": bag,
                    "service_type": rng.choice(["WF", "WF", "HD"]),
                    "order_instance_id": oi_id,
                    "cycle_anchor_at": rng.choice([anchor, anchor, None]),
                    "completed_at": None,
                    "completion_source": None,
                }
            )
            oi_id += 1
    cursor = _OiCursor(rows)
    with patch("backend.management_wf_lifecycle_bulk.table_exists", return_value=True):
        ois = bulk_load_wf_order_instances_for_bags(cursor, 3, ["AAA", "BBB", "CCC", "DDD", "EEE"])
        keys = [
            (r["bag_id"], r["cycle_anchor_at"])
            for r in rows
            if r["service_type"] == "WF" and r["cycle_anchor_at"] is not None
        ]
        keys += [("EEE", datetime(2026, 10, 2)), ("", datetime(2026, 10, 2)), ("AAA", None)]
        deployed = bulk_load_next_oi_anchors(cursor, 3, keys)
    assert derive_next_oi_anchors(keys, ois) == deployed


def test_prior_anchor_is_the_latest_earlier_order_instance():
    ois = [
        {"cycle_anchor_at": datetime(2026, 11, 1, 8)},
        {"cycle_anchor_at": datetime(2026, 11, 5, 8)},
        {"cycle_anchor_at": None},
        {"cycle_anchor_at": datetime(2026, 11, 9, 8)},
    ]
    prior = SupervisorDayReadPlan._prior_anchor
    assert prior(ois, datetime(2026, 11, 9, 8)) == datetime(2026, 11, 5, 8)
    assert prior(ois, datetime(2026, 11, 5, 8)) == datetime(2026, 11, 1, 8)
    assert prior(ois, datetime(2026, 11, 1, 8)) is None


# ---------------------------------------------------------------------------
# Timeline read
# ---------------------------------------------------------------------------


class _ScanCursor:
    """Interprets the plan's one timeline statement over an in-memory event table."""

    _CLAUSE = re.compile(r"\(bag_id = %s((?: AND scanned_at_parsed [<>]= %s)*)\)")

    def __init__(self, events):
        self.events = events
        self._result = []
        self.statements = []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.statements.append(text)
        params = list(params)
        org = params.pop(0)
        wanted: list[tuple[str, datetime | None, datetime | None]] = []
        shared_lower = shared_upper = None
        if "bag_id IN (" in text:
            inside = text.split("bag_id IN (", 1)[1].split(")", 1)[0]
            count = inside.count("%s")
            bags = [params.pop(0) for _ in range(count)]
            if "scanned_at_parsed >= %s" in text:
                shared_lower = params.pop(0)
            if "scanned_at_parsed <= %s" in text:
                shared_upper = params.pop(0)
            wanted = [(bag, shared_lower, shared_upper) for bag in bags]
        else:
            for match in self._CLAUSE.finditer(text):
                bag = params.pop(0)
                lower = upper = None
                for op in re.findall(r"scanned_at_parsed ([<>])= %s", match.group(1)):
                    value = params.pop(0)
                    if op == ">":
                        lower = value
                    else:
                        upper = value
                wanted.append((bag, lower, upper))
        assert not params
        rows = []
        for bag, lower, upper in wanted:
            for ev in self.events:
                if ev["organization_id"] != org or ev["bag_id"] != bag:
                    continue
                ts = ev["scanned_at_parsed"]
                if lower is not None and ts < lower:
                    continue
                if upper is not None and ts > upper:
                    continue
                rows.append({k: v for k, v in ev.items() if k != "organization_id"})
        rows.sort(key=lambda r: (r["bag_id"], r["scanned_at_parsed"], r["id"]))
        self._result = rows

    def fetchall(self):
        return list(self._result)


def _events_for(bag: str, org: int = 3):
    return [{**r, "bag_id": bag, "organization_id": org} for r in _random_timeline(random.Random(sum(map(ord, bag))))]


def _plan_read(events, bag, day, *, lower, ceiling=None, org=3):
    plan = SupervisorDayReadPlan(bounded_history=True)
    cursor = _ScanCursor(events)
    with patch("backend.ta_helpers.table_exists", return_value=True), patch(
        "backend.wf_ops_reset_epoch.epoch_sql_predicate", return_value=("", ())
    ):
        out = plan._timelines(
            cursor,
            org,
            day,
            [bag],
            ceilings={bag: ceiling} if ceiling else {},
            lower_bounds={bag: lower} if lower else {},
        )
    return plan, cursor, out


def test_timeline_read_is_one_statement_and_drops_source_filename():
    events = _events_for("AAAA")
    day = events[-1]["scanned_at_parsed"].date()
    plan, cursor, out = _plan_read(events, "AAAA", day, lower=None)
    assert len(cursor.statements) == 1
    assert "source_filename" not in cursor.statements[0]
    assert "scan_index" in cursor.statements[0]
    assert len(out["AAAA"]) == len(events)
    assert plan.stats["timeline_statements"] == 1


def test_bounded_timeline_chunks_follow_floor_order():
    events = []
    floors = {}
    bags = []
    base = datetime(2026, 12, 1, 8, 0, 0)
    for index in range(61):
        bag = f"C{index:03d}"
        bags.append(bag)
        start = base + timedelta(days=index)
        floors[bag] = start
        events.append({
            "id": index + 1,
            "organization_id": 3,
            "bag_id": bag,
            "purpose": "sent-to-vendor",
            "rack": "VeeWash Dirty",
            "user_name": "Driver",
            "scanned_at_parsed": start,
            "scan_index": 1,
            "weight_lbs": None,
            "weight_role": None,
            "weight_source": None,
            "weight_observed_at": None,
            "weight_attach_reason": None,
            "weight_presence_run_id": None,
            "weight_presence_run_row_id": None,
        })
        events.append({
            "id": 1000 + index,
            "organization_id": 3,
            "bag_id": bag,
            "purpose": "weight-entry",
            "rack": "W1",
            "user_name": "Ana",
            "scanned_at_parsed": start + timedelta(hours=2),
            "scan_index": 2,
            "weight_lbs": 20,
            "weight_role": "PRE",
            "weight_source": "rinse_preclean_info",
            "weight_observed_at": None,
            "weight_attach_reason": None,
            "weight_presence_run_id": None,
            "weight_presence_run_row_id": None,
        })
    plan = SupervisorDayReadPlan(bounded_history=True)
    cursor = _ScanCursor(events)
    out = {bag: [] for bag in bags}
    plan._read(cursor, 3, bags, out, {}, floors, "", ())
    assert len(cursor.statements) == 2
    assert all(len(out[bag]) == 2 for bag in bags)
    assert plan.stats["timeline_statements"] == 2


def test_bounded_read_equals_full_read_when_certified_and_falls_back_otherwise():
    rng = random.Random(99)
    saw_bounded = saw_fallback = 0
    for index in range(400):
        bag = f"B{index:04d}"
        events = _events_for(bag + "X")
        bag = bag + "X"
        day = rng.choice(sorted({e["scanned_at_parsed"].date() for e in events}))
        lower = rng.choice([e["scanned_at_parsed"] for e in events])
        plan, _cursor, out = _plan_read(events, bag, day, lower=lower)
        full = [e for e in events]
        expected_full = _resolver_view(full, day)
        assert _resolver_view(out[bag], day) == expected_full
        if plan.stats["certificate_fallback_bags"]:
            saw_fallback += 1
            assert len(out[bag]) == len(full)
        else:
            saw_bounded += 1
            assert all(r["scanned_at_parsed"] >= lower for r in out[bag])
    assert saw_bounded > 30 and saw_fallback > 30


def test_ceiling_is_applied_per_bag():
    events = _events_for("CEIL")
    ceiling = events[len(events) // 2]["scanned_at_parsed"]
    day = ceiling.date()
    _plan, _cursor, out = _plan_read(events, "CEIL", day, lower=None, ceiling=ceiling)
    assert out["CEIL"] and all(r["scanned_at_parsed"] <= ceiling for r in out["CEIL"])
    assert len(out["CEIL"]) == sum(1 for e in events if e["scanned_at_parsed"] <= ceiling)


# ---------------------------------------------------------------------------
# Kill switches and the request memo
# ---------------------------------------------------------------------------


def test_kill_switches(monkeypatch):
    monkeypatch.delenv(perf_reads.PERF_READS_ENV, raising=False)
    monkeypatch.delenv(perf_reads.BOUNDED_HISTORY_ENV, raising=False)
    plan = make_read_plan()
    assert plan is not None and plan.bounded_history is True
    monkeypatch.setenv(perf_reads.BOUNDED_HISTORY_ENV, "off")
    assert make_read_plan().bounded_history is False
    monkeypatch.setenv(perf_reads.PERF_READS_ENV, "off")
    assert make_read_plan() is None


class _CountingCursor:
    def __init__(self):
        self.calls = []
        self._rows = []
        self.description = (("flag_key",),)
        self.rowcount = 0

    def execute(self, sql, params=None, *a, **k):
        self.calls.append((" ".join(sql.split()), params))
        self._rows = [{"flag_key": "x", "n": len(self.calls)}]
        self.rowcount = 1

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_memo_serves_repeats_of_allow_listed_reads_and_copies_rows():
    memo = RequestMemo()
    base = _CountingCursor()
    cursor = MemoCursor(base, memo)
    sql = "SELECT flag_key FROM supervisor_feature_flags WHERE organization_id=%s"
    cursor.execute(sql, (3,))
    first = cursor.fetchall()
    first[0]["flag_key"] = "mutated"
    cursor.execute(sql, (3,))
    second = cursor.fetchall()
    assert len(base.calls) == 1
    assert second[0]["flag_key"] == "x"
    cursor.execute(sql, (1,))
    assert len(base.calls) == 2  # different parameters
    assert memo.hits == 1


def test_memo_passes_everything_else_through():
    memo = RequestMemo()
    base = _CountingCursor()
    cursor = MemoCursor(base, memo)
    cursor.execute("SELECT * FROM rinse_bag_scan_events WHERE organization_id=%s", (3,))
    cursor.execute("SELECT * FROM rinse_bag_scan_events WHERE organization_id=%s", (3,))
    cursor.execute("UPDATE supervisor_feature_flags SET enabled=1", None)
    cursor.execute("SELECT flag_key FROM supervisor_feature_flags FOR UPDATE", None)
    cursor.execute("SELECT flag_key FROM supervisor_feature_flags FOR UPDATE", None)
    assert len(base.calls) == 5
    assert memo.hits == 0


def test_timeline_read_stays_inside_the_requesting_company():
    """Washpro (1) and VeeWash (3) can hold the same bag id; neither may see the other's scans."""
    washpro = _events_for("SAME", org=1)
    veewash = [dict(e, id=e["id"] + 10_000) for e in _events_for("SAME", org=3)[:-2]]
    events = washpro + veewash
    day = max(e["scanned_at_parsed"] for e in events).date()
    for org, mine in ((1, washpro), (3, veewash)):
        _plan, cursor, out = _plan_read(events, "SAME", day, lower=None, org=org)
        assert {r["id"] for r in out["SAME"]} == {e["id"] for e in mine}
        assert len(out["SAME"]) == len(mine)
        assert len(cursor.statements) == 1
