#!/usr/bin/env python3
"""Supervisor Performance timing, deployed production code versus the optimized code.

READ ONLY. Every connection is put in ``SET SESSION TRANSACTION READ ONLY`` so the SERVER
rejects writes (verified by reading the setting back), every statement is bounded by
``MAX_EXECUTION_TIME`` (30 s, hard cap 60 s), each request starts after a rollback, repeats
are capped at 3 and new runs stop after ``--max-seconds``. The client-side SELECT/SHOW/WITH/
EXPLAIN guard stays as a second line. Run it only against the intended database: the
connection helper refuses any host that is not ``*.mysql.database.azure.com``, and the
harness sets ``PYTHON_DOTENV_DISABLED=1`` so ``backend/db.py`` cannot fall back to its default.

Both code bases run through the real Flask routes and the real
``ThreadPoolExecutor`` (3 workers per period request), each worker on its own pooled
production connection, exactly as the deployed route does. Every statement goes
through the read-only guard.

What is measured, and what is not
* The wall times are WAN: this machine to the production database, about 36 ms round
  trip. They are not the in-region latency of the deployed app. Do not read them as such.
* "first" is the first request of that job on that side. Production buffer-pool state
  cannot be flushed from a read-only session, so ``Innodb_buffer_pool_reads`` (physical
  page reads, global counter) is recorded around every request as an objective hint.
* Order bias: whichever side runs second on the same job reads pages the first side just
  touched. Jobs therefore alternate which side goes first, and "first" results are
  reported per side from the jobs where that side went first.
* "warm" is the median of the repeat runs, which alternate sides.

Output: a JSON file and a printed summary.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from queue import Queue
from runpy import run_path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness_lib as H  # noqa: E402
from run_equivalence import FROZEN_NOW_ET, OPTIMIZED_ROOT, PROD_ENV, PROD_HELPER  # noqa: E402


class GuardedPool:
    """Pooled production connections, each behind the read-only tracer."""

    def __init__(self, connect, size: int):
        self.queue: Queue = Queue()
        self.tracers: list[H.Tracer] = []
        self.status_cursor = None
        for index in range(size):
            conn = connect(PROD_ENV)
            raw = conn.cursor(dictionary=True, buffered=True)
            # Server-enforced READ ONLY and a bounded statement time, read back and verified.
            self.safeguards = H.apply_session_safeguards(raw)
            tracer = H.Tracer(raw)
            self.tracers.append(tracer)
            self.queue.put((conn, tracer))
            if index == 0:
                self.status_cursor = conn.cursor(dictionary=True, buffered=True)
        self._conns = [c for c, _ in list(self.queue.queue)]

    def get_db(self):
        conn, tracer = self.queue.get()
        pool = self

        class _Conn:
            def cursor(self, *a, **k):
                return tracer

            def close(self):
                pool.queue.put((conn, tracer))

            def commit(self):
                raise H.ReadOnlyViolation("commit attempted on read-only harness")

            def rollback(self):
                return None

        return _Conn()

    def reset(self):
        # End any implicit read view before each request so no connection holds an old snapshot.
        for conn in self._conns:
            conn.rollback()
        for t in self.tracers:
            t.reset()

    def summary(self) -> dict:
        statements = [s for t in self.tracers for s in t.statements]
        slowest = sorted(statements, key=lambda s: -s["ms"])[:5]
        return {
            "statements": len(statements),
            "rows": sum(int(s["rows"] or 0) for s in statements),
            "sql_ms_summed_over_threads": round(sum(s["ms"] for s in statements), 1),
            "slowest": [{"ms": round(s["ms"], 1), "rows": s["rows"], "sql": s["sql"][:120]} for s in slowest],
        }

    def physical_reads(self) -> int:
        self.status_cursor.execute("SHOW GLOBAL STATUS LIKE 'Innodb_buffer_pool_reads'")
        row = self.status_cursor.fetchone()
        return int(list(row.values())[1]) if row else -1


def make_client(pkg: str, org: int, pool: GuardedPool):
    import importlib

    from flask import Flask

    routes = importlib.import_module(f"{pkg}.supervisor_portal.routes")
    shift_day = importlib.import_module(f"{pkg}.rinse_veewash_shift_day")
    attribution = importlib.import_module(f"{pkg}.management_wf_folder_attribution")
    shift_day._SHIFT_MONITOR_TABLES_READY = True
    attribution.ensure_wf_folder_attribution_tables = lambda cursor: None
    routes.get_db = pool.get_db
    et = importlib.import_module(f"{pkg}.rinse_folding_et")
    perf = importlib.import_module(f"{pkg}.management_wf_folder_performance")
    frozen = datetime(*FROZEN_NOW_ET, tzinfo=et.ET)
    perf.eastern_now = lambda: frozen
    original = routes.read_flags

    def _flags(cursor, organization_id):
        flags = dict(original(cursor, organization_id))
        flags["supervisor_portal"] = True
        return flags

    routes.read_flags = _flags
    app = Flask(f"{pkg}-perf")
    me = {"id": 1, "name": "perf harness", "roles": ["ADMIN"]}
    routes.register_supervisor_portal_routes(
        app,
        require_user=lambda cursor: (me, None, None),
        user_org_id=lambda _me: org,
        parse_date_value=lambda raw: date.fromisoformat(str(raw)[:10]),
    )
    return app.test_client()


def apply_pure_memo() -> list[str]:
    """EXPERIMENT ONLY, never shipped: memoize the pure ``_norm_purpose`` helpers in the optimized code.

    ``normalize_scan_purpose`` is already cached in production. The measurable cost is the
    wrapper ``_norm_purpose``, which re-runs a prefix loop for every scan row on every
    resolver pass. Each wrapper is a deterministic string function with no side effects.
    This quantifies the optional change offered to W1. Equality with the reference is
    asserted by digest on every run.
    """
    import functools

    patched = []
    for name in (
        "rinse_cycle_boundary",
        "rinse_current_cycle_weight",
        "management_wf_folder_fold_attribution",
        "rinse_veewash_workload",
        "rinse_wf_current_workload",
    ):
        mod = sys.modules.get(f"backend.{name}")
        fn = getattr(mod, "_norm_purpose", None) if mod else None
        if not callable(fn) or hasattr(fn, "cache_info"):
            continue
        cached = functools.lru_cache(maxsize=8192)(fn)

        def safe(raw, _c=cached, _f=fn):
            try:
                return _c(raw)
            except TypeError:  # unhashable input
                return _f(raw)

        setattr(mod, "_norm_purpose", safe)
        patched.append(name)
    return patched


def one_run(client, pool: GuardedPool, day: date, period: str) -> dict:
    pool.reset()
    reads_before = pool.physical_reads()
    cpu0 = time.process_time()
    started = time.perf_counter()
    response = client.get("/api/supervisor/day", query_string={"date": day.isoformat(), "period": period})
    wall = (time.perf_counter() - started) * 1000.0
    cpu = (time.process_time() - cpu0) * 1000.0
    body = response.get_json(silent=True)
    reads_after = pool.physical_reads()
    digest = H.digest(H.canonical(body))
    return {
        "status": response.status_code,
        "wall_ms": round(wall, 1),
        "python_cpu_ms": round(cpu, 1),
        "physical_page_reads_during": reads_after - reads_before,
        "digest": digest,
        **pool.summary(),
    }


def med(values):
    return round(statistics.median(values), 1) if values else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", type=int, required=True)
    ap.add_argument("--jobs", required=True, help="comma list of period:date, e.g. day:2026-11-16,week:2026-11-15,month:2026-11-30")
    ap.add_argument("--repeats", type=int, default=2, choices=[1, 2, 3], help="warm repeats per side after the first pair (max 3)")
    ap.add_argument("--max-seconds", type=int, default=240, help="stop starting new runs after this many seconds (default 240)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pure-memo", action="store_true", help="experiment: memoize normalize_scan_purpose in the optimized code only")
    args = ap.parse_args()

    H.add_paths(OPTIMIZED_ROOT)
    helper = run_path(str(PROD_HELPER))
    pool = GuardedPool(helper["connect"], size=5)
    clients = {"ref": make_client(H.REFERENCE_PACKAGE, args.org, pool), "opt": make_client("backend", args.org, pool)}

    if args.pure_memo:
        # Import-time bindings differ per module; patch after every module is loaded.
        import importlib

        for name in ("rinse_cycle_boundary", "rinse_current_cycle_weight", "management_wf_folder_fold_attribution", "rinse_veewash_workload", "rinse_wf_current_workload"):
            importlib.import_module(f"backend.{name}")
        print("pure memo patched modules:", apply_pure_memo(), flush=True)
    print("session safeguards enforced by the server:", pool.safeguards, flush=True)
    results = []
    budget_started = time.monotonic()
    for index, job in enumerate(args.jobs.split(",")):
        if time.monotonic() - budget_started > args.max_seconds:
            print(f"time budget of {args.max_seconds}s reached; not starting {job} or later jobs", flush=True)
            break
        period, raw = job.split(":")
        day = date.fromisoformat(raw)
        first, second = ("ref", "opt") if index % 2 == 0 else ("opt", "ref")
        runs = []
        for side in (first, second):
            runs.append({"side": side, "kind": "first" if side == first else "second", **one_run(clients[side], pool, day, period)})
        for _ in range(args.repeats):
            for side in (first, second):
                runs.append({"side": side, "kind": "warm", **one_run(clients[side], pool, day, period)})
        digests = {r["digest"] for r in runs}
        results.append({"job": job, "first_side": first, "digests_equal_across_all_runs": len(digests) == 1, "runs": runs})
        line = " ".join(
            f"{r['side']}:{r['kind']}={r['wall_ms']:.0f}ms/{r['statements']}st/{r['rows']}r/{r['physical_page_reads_during']}pr" for r in runs[:4]
        )
        print(f"org{args.org} {job:18s} first={first} equal={len(digests) == 1} {line}", flush=True)

    summary = {}
    for period in ("day", "week", "month"):
        for side in ("ref", "opt"):
            picked = [(j, r) for j in results if j["job"].startswith(period + ":") for r in j["runs"] if r["side"] == side]
            firsts = [r for j, r in picked if r["kind"] == "first"]
            warms = [r for j, r in picked if r["kind"] == "warm"]
            if not picked:
                continue
            summary[f"{period}/{side}"] = {
                "first_wall_ms_median": med([r["wall_ms"] for r in firsts]),
                "first_runs": len(firsts),
                "warm_wall_ms_median": med([r["wall_ms"] for r in warms]),
                "warm_wall_ms_max": max((r["wall_ms"] for r in warms), default=None),
                "warm_runs": len(warms),
                "statements_median": med([r["statements"] for _, r in picked]),
                "rows_median": med([r["rows"] for _, r in picked]),
                "python_cpu_ms_median_warm": med([r["python_cpu_ms"] for r in warms]),
            }
    print(json.dumps(summary, indent=1), flush=True)
    Path(args.out).write_text(json.dumps({"org": args.org, "summary": summary, "jobs": results, "network": "WAN (about 36 ms RTT)"}, indent=1))
    return 0 if all(j["digests_equal_across_all_runs"] for j in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
