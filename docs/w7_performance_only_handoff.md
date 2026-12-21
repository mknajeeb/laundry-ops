# W7 Supervisor Performance: performance-only release candidate (handoff to W1)

**Branch:** `perf/w7-supervisor-performance-only-on-48d236b3`, cut from production `48d236b37bbed36222adc9108979584590b0f6a9`.
**Status:** release candidate for W1 review. **Not deployed. W7 remains NO-GO** until W1 reviews this candidate and every mandatory gate passes.

The earlier W7 branch (`release/w7-supervisor-only-on-fec322f2`, HEAD `8b743f10`) is untouched archived history. This branch carries none of its replacement engine, daily-summary cache, proposed indexes, schema or historical-correction logic.

## 1. Result in one table

| | Equivalence with deployed production | Performance target met |
|---|---|---|
| Day | exact, 93 of 93 days | **Yes at WAN**: 1.75 s warm (deployed: 2.38 s) |
| Week | exact, 5 of 5 | **No**: 4.84 s warm (deployed: 7.27 s) |
| Month | exact, 3 of 3 | **No**: 16.0 s warm (deployed: 24.2 s) |

Accuracy equivalence is the gate and it passes. Week and month do not reach their targets with changes that are exact by construction. Section 4 says why, and section 8 lists the choices that need W1.

All timings are **WAN** (this Mac to the production database, about 36 ms round trip). They are not in-region figures. No estimate stands in for a measurement.

## 2. What changed (code diff: `docs/w7_evidence/candidate_vs_production.diff`)

Three backend files change, plus the frontend. Nothing else in `backend/` differs from production.

| File | Change |
|---|---|
| `backend/supervisor_portal/perf_reads.py` (new) | Read plan: how much of `rinse_bag_scan_events` is read and how many round trips. No business rule. |
| `backend/management_wf_folder_performance.py` | `build_day_folder_performance` takes an optional `read_plan`. With none, the code path is the deployed one. |
| `backend/supervisor_portal/routes.py` | `_portal_day` and `_load_period` create the plan and a request-scoped memo. |
| `frontend/src/api.js`, `SupervisorPortalPage.jsx` | Cancel replaced requests, keep the last result visible with a progress bar while the next loads. No payload or calculation change. |

What the read plan does:

1. **Derived next-OI anchors.** Production read `rinse_order_instances` twice for the same bags (`bulk_load_wf_order_instances_for_bags`, then `bulk_load_next_oi_anchors`). The anchors are now derived from the rows already in memory (`derive_next_oi_anchors`, unit-tested equal to the deployed loader).
2. **One timeline statement per 200 bags, 13 columns.** The deployed loader issued two (open bags, capped bags) and read `source_filename`, which none of the day builder's consumers use.
3. **Bounded history, certified.** For each bag the timeline starts at the anchor of the order instance before the owning one, not at the epoch. The canonical resolver reads back only to the previous valid Sent-to-Vendor. After the read, `bounded_rows_are_sufficient` proves the rows contain the cycle anchor and one valid Sent-to-Vendor before it. A bag that fails is read again over the full production range. Rows older than the bound never feed a result.
4. **Request memo** for small repeated configuration reads (`rinse_folding_user_map`, `supervisor_feature_flags`, `supervisor_quality_incidents`, `system_settings`, `supervisor_training_assignments`) across the days of one week or month request. Plain SELECTs only, rows copied out, nothing else forwarded differently.

**Correction to my earlier audit.** I said production read the scan timeline twice per day. That was wrong. Production shares one logical timeline read across PRE and fold attribution, issued as two SQL statements. The saving here is not a "second read". It is the 13 columns, the one statement, the bounded history, and the duplicate order-instance read.

No new table, index, migration, backfill, cache, schema or infrastructure. No write path is touched.

## 3. Equivalence (production versus candidate, same snapshot)

Method. `scripts/w7_perf_equivalence/`:

* The reference is production commit `48d236b3` taken with `git archive`, renamed mechanically to a package `prod_backend`. The rename was proven reversible (reversing it reproduces the original bytes). So the reference **is** the deployed code, not a modified copy.
* The candidate and the reference run in one process, through the real Flask routes, on one read-only `START TRANSACTION WITH CONSISTENT SNAPSHOT` over the production database. A read-only guard rejects anything that is not SELECT, SHOW, WITH or EXPLAIN.
* Both sides see the same frozen ET clock (2026-12-20 22:30 ET) so open sessions cannot differ.
* Responses are compared as canonical JSON, byte for byte. A reference-stability self-check runs the reference twice on every request. Reference unstable: **0**.

Results (`docs/w7_evidence/perf_only/`):

| Check | Scope | Result |
|---|---|---|
| Endpoint `day` | VeeWash 2026-09-18 to 2026-12-19, 93 days | **93 of 93 equal** |
| Endpoint `week` | VeeWash anchors 10-11, 11-08, 11-15, 12-13, 12-19 | **5 of 5 equal** |
| Endpoint `month` | VeeWash anchors 10-31, 11-30, 12-19 | **3 of 3 equal** |
| Washpro | 14 days (2026-11-01 to 11-14), week and month at 11-15 and 11-30 | 18 of 18 equal |
| Component level | VeeWash, 90 days with completed WF folder bags, 14,544 bags | **0 failures** |

The component harness (`run_component_equivalence.py`) is stricter than the endpoint payload. For each day it compares:

* the order-instance windows (`ois_by_bag`, `next_anchors`, `ceilings`);
* the PRE and POST weight map from the canonical resolver, fed once with the production timeline and once with the candidate timeline;
* that every candidate timeline row exists unchanged in the production timeline (it may only omit older rows);
* the entire `build_day_folder_performance` result, including `_attributed_bags` (credited PRE and POST, weight source, employee, order instance, session assignment), exception lists, every employee and every session.

All four checks pass on all 90 days. The bounded read dropped 427,432 timeline rows. 3 of 14,544 bags failed the certificate and were re-read in full.

What the compared days exercised (endpoint `day`, 1,953 sessions): 581 APPROVED, 1,361 UNAPPROVED, 11 EXCLUDED; 493 auto-approved; 9 rate overrides; 6 sessions with adjustments; 14,544 completed bags, 4,240 approved, 8,495 pending, 6 excluded. Approved and unapproved, and published and unpublished, results were all compared.

**The harness can fail.** Negative control: with a deliberately wrong history start and no certificate (`--negative-control`), 2026-11-16 reports DIFFERENT. A bag loses its credited weight, `missing_production_credit_weight` flips, and employee totals change. A weakened certificate is also killed by the randomized unit test.

**Washpro limit.** Production has **no completed WF day bag for Washpro at all**, so Washpro responses are empty on both sides. That proves equality, not isolation under load. Company isolation rests on the unit test (the same bag id under both companies returns only the requesting company's scans) and on every candidate query carrying `organization_id`.

Unit tests: `backend/tests/test_supervisor_perf_reads.py`, 14 tests. They include a 4,000-timeline randomized proof that a certified bounded history gives the same `resolve_current_cycle` and `resolve_current_cycle_weights` as the full history, with more than 300 certified and more than 300 rejected cases.

Existing tests: the related selection (supervisor, folder, lifecycle, cycle, fold, weight, productivity, rinse, management, shift) has 58 failures on the candidate and 60 on the production tree. All 58 also fail on production. The candidate adds none. They need a database or files this machine lacks. Lists are in `docs/w7_evidence/perf_only/related_tests_*`.

## 4. Performance, measured

Setup: real routes, real `ThreadPoolExecutor(3)` for week and month, one pooled production connection per worker, read-only guard on every statement, ET clock frozen. Sides alternate which goes first on each job. "Warm" is the median of repeat runs that alternate sides. Raw runs: `docs/w7_evidence/perf_only/perf_org3.json`, `perf_org1.json`.

### VeeWash (organization 3), WAN, warm (median)

| Period | Deployed | Candidate | Target | Statements (dep → cand) | Rows read (dep → cand) | Python CPU (dep → cand) |
|---|---:|---:|---|---|---|---|
| Day (6 days, 12 runs per side) | 2.38 s (max 3.20) | **1.75 s** (max 1.84) | 2 s | 22 → 20 | 22,538 → 10,425 | 0.42 → 0.27 s |
| Week (2 weeks) | 7.27 s | 4.84 s | 2 s | 144 → 107 | 158,627 → 72,315 | 2.89 → 1.80 s |
| Month (2026-11) | 24.2 s | 16.0 s | 3 s | 594 → 431 | 594,279 → 265,456 | 10.2 → 6.6 s |

### VeeWash first request of the job in this session

| Period | Deployed first | Candidate first | Note |
|---|---:|---:|---|
| Day | 2.37 s (3 jobs) | 1.73 s (3 jobs) | different days per side |
| Week | 7.39 s | 5.21 s | different weeks per side |
| Month | 25.2 s | not measured first | candidate ran second here (16.6 s) |

### Washpro (organization 1), WAN, warm (no completed WF bags, so these are round trips)

| Period | Deployed | Candidate | Statements (dep → cand) |
|---|---:|---:|---|
| Day | 0.49 s | 0.53 s (noise) | 11.5 → 11 |
| Week | 1.51 s | 1.10 s | 74 → 57 |
| Month | 5.01 s | 3.45 s | 309 → 205 |

First request: day 1.05 s deployed (first) against 0.48 s candidate (first). Week and month first requests were measured once each and match their warm figures.

### Cold, and what I could not measure

True cold is not reproducible from a read-only session: the production buffer pool cannot be flushed, and my earlier equivalence runs had already read those days. Every first request above read 0 to 32 physical pages (one week read 520, one month 1,348, both on the deployed side, which ran first). So the "first" figures are **first-in-session, not cold**.

The only truly cold figures are the ones I took before any of those runs, on the **deployed code only**: day 6.6 to 7.5 s, WAN. I have no truly cold candidate figure and I am not estimating one.

Also **not measured**: any in-region or near-database figure. The isolated MySQL at `127.0.0.1:3357` is synthetic and missing tables, so loopback timings from it would not describe production. W1 can have the same harness run read-only from inside the production region (section 8, option 5).

### Slowest statements (VeeWash, warm)

| | Deployed | Candidate |
|---|---|---|
| Day | timeline read, 1,452 ms, 17,389 rows; second timeline read, 245 ms, 3,238 rows; order instances 112 ms | one timeline read, 506 ms, 9,382 rows; order instances 106 ms; day bags 106 ms |
| Month | three timeline reads of 1.07 to 1.31 s, 18.7k to 19.7k rows each | 0.71 to 0.87 s, 8.6k to 9.5k rows each |

### Why week and month miss their targets

Two floors, neither is network alone.

1. **Round trips.** The candidate still runs about 15 statements per day. At WAN that is roughly 0.7 s of pure waiting per day before any data moves. In-region this shrinks a lot, but I have not measured it.
2. **Python compute, which threads cannot share.** Candidate CPU per request is 0.27 s (day), 1.8 s (week), 6.6 s (month). The three worker threads share one GIL, so this does not parallelize. Month cannot reach 3 s from recomputation at request time even with zero network time. Profile: the remaining CPU is in protected resolver code (`rinse_cycle_boundary._norm_purpose` and `_is_cycle_boundary_sent_to_vendor`, `rinse_current_cycle_weight`), plus driver row fetching. None of it is outside the protected modules.

## 5. Optional experiment, not in the candidate

Memoizing the pure string helper `_norm_purpose` in four protected modules (`rinse_cycle_boundary`, `rinse_current_cycle_weight`, `management_wf_folder_fold_attribution`, `rinse_wf_current_workload`) was run in the harness only (`run_perf.py --pure-memo`). Every response digest still equals production.

| | Candidate | Candidate + memo |
|---|---:|---:|
| Day warm wall / CPU | 1.75 s / 0.27 s | 1.57 s / 0.20 s |
| Week warm wall / CPU | 4.84 s / 1.80 s | 4.14 s / 1.18 s |
| Month warm wall / CPU | 16.0 s / 6.6 s | 13.1 s / 4.6 s |

It helps by 15 to 30 percent and still misses week and month. I did not ship it because it edits protected modules. `normalize_scan_purpose` is already cached in production, so my first attempt to memoize it changed nothing.

## 6. Kill switches and rollback

Both are read on every request, so no restart is needed.

* `SUPERVISOR_PERF_READS=off` returns the deployed read path unchanged (no plan, no memo).
* `SUPERVISOR_BOUNDED_TIMELINE_READ=off` keeps the derived anchors, the single statement and the memo, but reads full history.

Code rollback is `git revert` of the three code commits. There is no schema, data or infrastructure change to undo.

## 7. Protected architecture: proof nothing protected changed

`git diff --name-only 48d236b3..HEAD -- backend frontend` lists exactly:

```
backend/management_wf_folder_performance.py
backend/supervisor_portal/perf_reads.py
backend/supervisor_portal/routes.py
backend/tests/test_supervisor_perf_reads.py
frontend/src/api.js
frontend/src/pages/SupervisorPortalPage.jsx
```

So: no change to Rinse scraping or scheduling, scan ingestion, Scan Chronology, timeline replacement, reusable-bag lifecycle, canonical order-instance construction, PRE/POST weight attribution, employee attribution, publication or approval logic, payroll or attendance. `management_wf_folder_performance.py` changes only the lines that obtain the windows and timelines (21 changed lines, shown in the diff). Everything after them is untouched.

The production run used read-only statements only, enforced by the guard. No credentials were printed. No employee or customer names are in any file of this branch.

## 8. Decisions needed from W1

1. **Targets.** Day is met at WAN. Week and month are not, and cannot be by recomputing at request time (CPU floor above). Accept day as met and re-baseline week and month, or choose one of the next options.
2. **Memoize the pure helper** in the four protected modules (section 5). It is deterministic and digest-equal here, but it edits protected files, so it needs W1's approval.
3. **Tighter bound.** My bound spans about three lifecycles (58 rows per capped bag). A two-phase read (read the owning cycle first, extend only if needed) could cut rows further. It is more complex, so I did not build it. It does not remove the CPU floor.
4. **Precompute or cache** for week and month (a bounded per-day summary, or an in-process cache). Both are not authorized here. A per-day cache is the only option I found that reaches the month target, and it has the staleness and correctness cost that sank the earlier engine, so it needs its own approval and its own equivalence gate.
5. **In-region measurement.** Run `run_perf.py` read-only from inside the production region (an ACA job) to replace the WAN numbers with real ones. This is the measurement I could not take.
6. **Thread count.** Raising the 3 worker threads shortens the round-trip wait but not the CPU, and it needs a connection pool check. I left it at 3.

## 9. Separate business-logic findings (not fixed here)

See `docs/w7_known_business_logic_issues.md`. Both reproduce identically on production and the candidate.

* **A4:** 27 order instances completed on an ET day have no day-snapshot row on that day (re-verified read-only now; all 16 affected days are still open).
* **November 18 PRE:** 85 of 133 attributed bags have no production PRE credit because an afternoon Sent-to-Vendor wave moved the cycle anchor past the morning completion.

## 10. How to reproduce

All commands are read-only. Python 3.11, `PYTHON_DOTENV_DISABLED=1`. The production credentials come from the existing `.env` and are never printed. Do not run any admin CLI with its default environment.

```
# endpoint equivalence (real routes, same snapshot); add --self-check for the stability test
python scripts/w7_perf_equivalence/run_equivalence.py --org 3 --start 2026-11-01 --end 2026-11-30 --endpoints day --self-check
python scripts/w7_perf_equivalence/run_equivalence.py --org 3 --anchors 2026-11-15 --periods week
python scripts/w7_perf_equivalence/run_equivalence.py --org 3 --anchors 2026-11-30 --periods month

# component equivalence (windows, weight map, timeline subset, whole day dict)
python scripts/w7_perf_equivalence/run_component_equivalence.py --org 3 --start 2026-09-18 --end 2026-12-19
python scripts/w7_perf_equivalence/run_component_equivalence.py --org 3 --start 2026-11-16 --end 2026-11-18 --negative-control   # must FAIL

# timing, threaded, alternating order
python scripts/w7_perf_equivalence/run_perf.py --org 3 --jobs day:2026-11-16,week:2026-11-15,month:2026-11-30 --repeats 2 --out perf.json

# unit tests
python -m pytest backend/tests/test_supervisor_perf_reads.py
```

The reference tree is built into `/tmp/w7-prodref` on first run (`--rebuild-reference` to redo it) and is checked for reversibility each time.
