#!/usr/bin/env python3
"""Production-versus-optimized equivalence for the Supervisor Performance endpoints.

READ ONLY. Both implementations answer the same HTTP request through the real Flask
routes, read through the same cursor, in the same consistent-snapshot transaction.
The reference is the deployed production commit, unmodified (see ``harness_lib``).

Examples
    run_equivalence.py --org 3 --start 2026-11-01 --end 2026-11-30 --periods day
    run_equivalence.py --org 3 --anchors 2026-11-16,2026-11-30 --periods week,month
    run_equivalence.py --org 1 --start 2026-11-01 --end 2026-11-07 --periods day

Exit status 0 only when every compared response is byte-for-byte equal after the
documented normalisation (none today). Any difference prints the first differing paths.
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

OPTIMIZED_ROOT = Path(__file__).resolve().parents[2]
PROD_ENV = Path("/Users/kamisb./laundry_app/.env")
PROD_HELPER = Path("/Users/kamisb./laundry-ops-w8-payroll-payments/docs/w8-payroll-production-evidence.py")


class InlineExecutor:
    """Runs submitted work immediately so every day reads the one shared snapshot."""

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, *args, **kwargs):
        from concurrent.futures import Future

        fut = Future()
        try:
            fut.set_result(fn(*args, **kwargs))
        except BaseException as exc:  # noqa: BLE001
            fut.set_exception(exc)
        return fut


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--org", type=int, required=True)
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--anchors", help="comma list of dates used for week/month requests")
    p.add_argument("--periods", default="day", help="comma list of day,week,month")
    p.add_argument("--endpoints", default="day", help="comma list of day,overview,rinse-summary")
    p.add_argument("--rebuild-reference", action="store_true")
    p.add_argument("--out", help="write JSON results here")
    p.add_argument("--self-check", action="store_true", help="also run the reference twice and compare it with itself")
    p.add_argument("--live-clock", action="store_true", help="do not freeze the ET clock (open sessions then differ by run time)")
    p.add_argument("--force-portal-flag", action="store_true", help="treat supervisor_portal as enabled in both code bases")
    return p.parse_args()


FROZEN_NOW_ET = (2026, 12, 20, 22, 30, 0)


def make_client(pkg: str, org: int, snapshot: H.SharedSnapshot, force_flag: bool, freeze_clock: bool = True):
    import importlib

    from flask import Flask

    routes = importlib.import_module(f"{pkg}.supervisor_portal.routes")
    shift_day = importlib.import_module(f"{pkg}.rinse_veewash_shift_day")
    attribution = importlib.import_module(f"{pkg}.management_wf_folder_attribution")
    # Read-only run: the schema bootstrap helpers must not issue DDL.
    shift_day._SHIFT_MONITOR_TABLES_READY = True
    attribution.ensure_wf_folder_attribution_tables = lambda cursor: None
    routes.get_db = lambda: snapshot.connection()
    if freeze_clock:
        # Open work sessions measure "now". Both code bases must see the same instant.
        et = importlib.import_module(f"{pkg}.rinse_folding_et")
        perf = importlib.import_module(f"{pkg}.management_wf_folder_performance")
        frozen = datetime(*FROZEN_NOW_ET, tzinfo=et.ET)
        perf.eastern_now = lambda: frozen
    if force_flag:
        original = routes.read_flags

        def _flags(cursor, organization_id):
            flags = dict(original(cursor, organization_id))
            flags["supervisor_portal"] = True
            return flags

        routes.read_flags = _flags
    app = Flask(f"{pkg}-harness")
    me = {"id": 1, "name": "equivalence harness", "roles": ["ADMIN"]}
    routes.register_supervisor_portal_routes(
        app,
        require_user=lambda cursor: (me, None, None),
        user_org_id=lambda _me: org,
        parse_date_value=lambda raw: date.fromisoformat(str(raw)[:10]),
    )
    return app.test_client()


def coverage(body) -> dict:
    """What the compared payload exercised: publication, approval and exclusion states."""
    from collections import Counter

    out: Counter = Counter()
    if not isinstance(body, dict):
        return {}
    for emp in body.get("employees") or []:
        out["employees"] += 1
        if emp.get("excluded"):
            out["employees_excluded"] += 1
        for sess in emp.get("sessions") or []:
            out["sessions"] += 1
            out[f"publication={sess.get('publication_status')}"] += 1
            out[f"approval_source={sess.get('approval_source')}"] += 1
            out["counts_toward_approved" if sess.get("counts_toward_approved") else "not_counted_toward_approved"] += 1
            if sess.get("excluded"):
                out["sessions_excluded"] += 1
            if sess.get("is_rate_override"):
                out["rate_overrides"] += 1
            if sess.get("adjustments"):
                out["sessions_with_adjustments"] += 1
    prod = body.get("approved_productivity") or {}
    for key in ("approved_bags", "pending_bags", "excluded_bags"):
        out[key] += int(prod.get(key) or 0)
    out["completed_bags"] += int((body.get("volume") or {}).get("completed_bags") or 0)
    return dict(out)


def _sum_coverage(results) -> dict:
    total: dict = {}
    for r in results:
        for k, v in (r.get("coverage") or {}).items():
            total[k] = total.get(k, 0) + v
    return dict(sorted(total.items()))


def call(client, endpoint: str, day: date, period: str):
    path = {"day": "/api/supervisor/day", "overview": "/api/supervisor/overview", "rinse-summary": "/api/supervisor/rinse-summary"}[endpoint]
    query = {"date": day.isoformat()}
    if endpoint == "day":
        query["period"] = period
    response = client.get(path, query_string=query)
    return response.status_code, response.get_json(silent=True)


def main() -> int:
    args = parse_args()
    if args.rebuild_reference or not (H.DEFAULT_REFERENCE_ROOT / H.REFERENCE_PACKAGE).exists():
        info = H.build_reference(OPTIMIZED_ROOT)
        print("reference:", json.dumps(info))
    H.add_paths(OPTIMIZED_ROOT)
    import concurrent.futures as cf

    cf.ThreadPoolExecutor = InlineExecutor  # type: ignore[assignment]

    helper = run_path(str(PROD_HELPER))
    conn = helper["connect"](PROD_ENV)
    snapshot = H.SharedSnapshot(conn)
    ref_client = make_client(H.REFERENCE_PACKAGE, args.org, snapshot, args.force_portal_flag, not args.live_clock)
    opt_client = make_client("backend", args.org, snapshot, args.force_portal_flag, not args.live_clock)

    jobs: list[tuple[str, date, str]] = []
    endpoints = [e for e in args.endpoints.split(",") if e]
    periods = [p for p in args.periods.split(",") if p]
    if args.start and args.end:
        cur, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
        while cur <= end:
            for ep in endpoints:
                jobs.append((ep, cur, "day"))
            cur += timedelta(days=1)
    if args.anchors:
        for raw in args.anchors.split(","):
            for period in periods:
                if period != "day":
                    jobs.append(("day", date.fromisoformat(raw), period))

    results = []
    failures = 0
    totals = {"ref": {"statements": 0, "rows": 0, "sql_ms": 0.0, "wall_ms": 0.0}, "opt": {"statements": 0, "rows": 0, "sql_ms": 0.0, "wall_ms": 0.0}}
    for endpoint, day, period in jobs:
        snapshot.begin()
        measured = {}
        bodies = {}
        for side, client in (("ref", ref_client), ("opt", opt_client)):
            snapshot.tracer.reset()
            started = time.perf_counter()
            status, body = call(client, endpoint, day, period)
            wall = (time.perf_counter() - started) * 1000.0
            summary = snapshot.tracer.summary()
            measured[side] = {**summary, "wall_ms": round(wall, 1), "status": status}
            bodies[side] = (status, body)
            totals[side]["statements"] += summary["statements"]
            totals[side]["rows"] += summary["rows"]
            totals[side]["sql_ms"] += summary["sql_ms"]
            totals[side]["wall_ms"] += wall
        if args.self_check:
            snapshot.tracer.reset()
            again = call(ref_client, endpoint, day, period)
            same_ref = H.canonical(again) == H.canonical(bodies["ref"])
        else:
            same_ref = None
        text_ref, text_opt = H.canonical(bodies["ref"]), H.canonical(bodies["opt"])
        equal = text_ref == text_opt
        if not equal:
            failures += 1
        row = {
            "endpoint": endpoint,
            "date": day.isoformat(),
            "period": period,
            "equal": equal,
            "reference_stable": same_ref,
            "status": [bodies["ref"][0], bodies["opt"][0]],
            "digest": [H.digest(text_ref), H.digest(text_opt)],
            "coverage": coverage(bodies["ref"][1]),
            "ref": {k: measured["ref"][k] for k in ("statements", "rows", "sql_ms", "wall_ms")},
            "opt": {k: measured["opt"][k] for k in ("statements", "rows", "sql_ms", "wall_ms")},
        }
        if not equal:
            row["differences"] = H.diff_paths(bodies["ref"][1], bodies["opt"][1])
        results.append(row)
        flag = "EQUAL" if equal else "DIFFERENT"
        print(
            f"{flag:9s} {endpoint:14s} {day} {period:5s} status={bodies['ref'][0]}/{bodies['opt'][0]} "
            f"stmts {row['ref']['statements']}->{row['opt']['statements']} rows {row['ref']['rows']}->{row['opt']['rows']} "
            f"wall {row['ref']['wall_ms']:.0f}->{row['opt']['wall_ms']:.0f} ms",
            flush=True,
        )
        if not equal:
            for line in row["differences"][:10]:
                print("    ", line)
    snapshot.end()
    summary = {
        "organization_id": args.org,
        "compared": len(results),
        "equal": sum(1 for r in results if r["equal"]),
        "different": failures,
        "totals": {k: {kk: round(vv, 1) for kk, vv in v.items()} for k, v in totals.items()},
        "reference_unstable": sum(1 for r in results if r["reference_stable"] is False),
        "coverage": _sum_coverage(results),
        "violations": [],
    }
    print(json.dumps(summary), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
