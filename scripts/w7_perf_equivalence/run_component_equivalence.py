#!/usr/bin/env python3
"""Component-level production-versus-optimized equivalence. READ ONLY.

Stricter than the endpoint harness. For each day it compares, between the deployed
production code (``prod_backend``) and the optimized code (``backend``), on one
snapshot:

* the order-instance windows (``ois_by_bag``, ``next_anchors``, ``ceilings``);
* the whole ``build_day_folder_performance`` result, including the internal
  ``_attributed_bags`` rows (credited PRE/POST, weight source, employee, order
  instance, session assignment), the exception lists, and every employee and session;
* the per-bag PRE/POST weight map from the canonical resolver, for every bag, fed
  with the production timeline and with the optimized timeline;
* that each optimized timeline is a subset of the production timeline for the bag
  (it may only drop older rows, never add or change one).

Exit status 0 only if every check passes on every day.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from runpy import run_path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness_lib as H  # noqa: E402
from run_equivalence import PROD_ENV, PROD_HELPER, OPTIMIZED_ROOT, FROZEN_NOW_ET  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", type=int, required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--bounded", choices=["on", "off"], default="on")
    ap.add_argument("--out")
    ap.add_argument(
        "--negative-control",
        action="store_true",
        help="optimized side uses a deliberately too-tight history start and no certificate; the harness MUST then report differences",
    )
    args = ap.parse_args()

    if not (H.DEFAULT_REFERENCE_ROOT / H.REFERENCE_PACKAGE).exists():
        print("reference:", json.dumps(H.build_reference(OPTIMIZED_ROOT)))
    H.add_paths(OPTIMIZED_ROOT)
    import importlib

    helper = run_path(str(PROD_HELPER))
    snapshot = H.SharedSnapshot(helper["connect"](PROD_ENV))
    cur = snapshot.tracer

    mods = {}
    for pkg in (H.REFERENCE_PACKAGE, "backend"):
        shift_day = importlib.import_module(f"{pkg}.rinse_veewash_shift_day")
        attribution = importlib.import_module(f"{pkg}.management_wf_folder_attribution")
        shift_day._SHIFT_MONITOR_TABLES_READY = True
        attribution.ensure_wf_folder_attribution_tables = lambda cursor: None
        mods[pkg] = {
            "perf": importlib.import_module(f"{pkg}.management_wf_folder_performance"),
            "fold": importlib.import_module(f"{pkg}.management_wf_folder_fold_attribution"),
            "bulk": importlib.import_module(f"{pkg}.management_wf_lifecycle_bulk"),
            "fast": importlib.import_module(f"{pkg}.rinse_step1_productivity_fast"),
            "weights": importlib.import_module(f"{pkg}.rinse_veewash_review"),
        }
    import backend.supervisor_portal.perf_reads as perf_reads
    from backend.supervisor_portal.perf_reads import SupervisorDayReadPlan

    if args.negative_control:
        from backend.rinse_folding_et import naive_et_day_start

        perf_reads.bounded_rows_are_sufficient = lambda rows, day: True
        _orig_windows = SupervisorDayReadPlan._windows

        def _too_tight(self, cursor, org, selected, bags):
            windows, floors = _orig_windows(self, cursor, org, selected, bags)
            # Deliberately wrong: every bag's history starts at the selected day.
            return windows, {k: naive_et_day_start(selected) for k in floors}

        SupervisorDayReadPlan._windows = _too_tight

    frozen = datetime(*FROZEN_NOW_ET)
    ref, opt = mods[H.REFERENCE_PACKAGE], mods["backend"]

    cur_day, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    rows = []
    failures = 0
    while cur_day <= end:
        snapshot.begin()
        checks: dict[str, bool] = {}
        # Same day-snapshot read for both sides (that code is not changed).
        completed = ref["fast"].load_completed_productivity_day_bags(cur, args.org, cur_day, include_hd=False, rush_filter="all")
        completed = [r for r in completed if str(r.get("service_type") or r.get("service_bucket") or "").upper() == "WF"]
        bags = [dict(b) for b in completed if ref["perf"]._is_completed_folder_production_bag(b)]
        if not bags:
            print(f"SKIP {cur_day} no completed WF folder bags", flush=True)
            rows.append({"date": cur_day.isoformat(), "bags": 0, "checks": {}, "timeline_rows_dropped": 0, "bounded_bags": 0, "certificate_fallback_bags": 0})
            cur_day += timedelta(days=1)
            continue

        w_ref = ref["fold"].prepare_folder_scan_windows(cur, args.org, cur_day, bags)
        plan = SupervisorDayReadPlan(bounded_history=args.bounded == "on")
        w_opt, floors = plan._windows(cur, args.org, cur_day, bags)
        checks["windows"] = H.canonical(w_ref) == H.canonical(w_opt)

        ids = [str(b.get("bag_id") or "").strip().upper() for b in bags]
        t_ref = ref["bulk"].load_shared_bag_timelines(cur, args.org, ids, not_after_by_bag=w_ref["ceilings"])
        t_opt = plan._timelines(
            cur, args.org, cur_day, ids, ceilings=w_opt["ceilings"], lower_bounds=floors if plan.bounded_history else {}
        )
        subset = True
        dropped = 0
        for bid, old_rows in t_ref.items():
            old = {r["id"]: r for r in old_rows}
            new = t_opt.get(bid) or []
            for r in new:
                base = old.get(r["id"])
                if base is None or any(base.get(k) != v for k, v in r.items()):
                    subset = False
            dropped += len(old) - len(new)
        checks["timeline_subset"] = subset

        pre_ref = ref["weights"].load_bag_weight_map(cur, args.org, ids, selected_date_et=cur_day, include_settled_bulk_post=False, preloaded_timelines=t_ref)
        pre_opt = opt["weights"].load_bag_weight_map(cur, args.org, ids, selected_date_et=cur_day, include_settled_bulk_post=False, preloaded_timelines=t_opt)
        checks["weight_map"] = H.canonical(pre_ref) == H.canonical(pre_opt)

        day_ref = ref["perf"].build_day_folder_performance(
            cur, args.org, selected_date_et=cur_day, now_et=frozen, attach_customers=False, preloaded_completed_bags=completed
        )
        plan2 = SupervisorDayReadPlan(bounded_history=args.bounded == "on")
        day_opt = opt["perf"].build_day_folder_performance(
            cur, args.org, selected_date_et=cur_day, now_et=frozen, attach_customers=False, preloaded_completed_bags=completed, read_plan=plan2
        )
        checks["day_result"] = H.canonical(day_ref) == H.canonical(day_opt)
        ok = all(checks.values())
        if not ok:
            failures += 1
        row = {
            "date": cur_day.isoformat(),
            "bags": len(bags),
            "checks": checks,
            "timeline_rows_dropped": dropped,
            "bounded_bags": plan2.stats["bounded_bags"],
            "certificate_fallback_bags": plan2.stats["certificate_fallback_bags"],
        }
        if not checks["day_result"]:
            row["differences"] = H.diff_paths(day_ref, day_opt)
        rows.append(row)
        print(
            f"{'OK  ' if ok else 'FAIL'} {cur_day} bags={len(bags):4d} bounded={plan2.stats['bounded_bags']:4d} "
            f"fallback={plan2.stats['certificate_fallback_bags']:2d} rows_dropped={dropped:6d} "
            + " ".join(f"{k}={'ok' if v else 'DIFF'}" for k, v in checks.items()),
            flush=True,
        )
        if not ok:
            for line in row.get("differences", [])[:8]:
                print("     ", line, flush=True)
        cur_day += timedelta(days=1)
    snapshot.end()
    summary = {
        "organization_id": args.org,
        "days": len(rows),
        "failed_days": failures,
        "bags": sum(r["bags"] for r in rows),
        "fallback_bags": sum(r["certificate_fallback_bags"] for r in rows),
        "rows_dropped": sum(r["timeline_rows_dropped"] for r in rows),
        "bounded_mode": args.bounded,
    }
    print(json.dumps(summary), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "days": rows}, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
