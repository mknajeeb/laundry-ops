# W7 Supervisor Performance: performance-only release (runbook)

**Baseline (production before this release):** `48d236b37bbed36222adc9108979584590b0f6a9`
**Scope:** the six W7 performance-only commits reviewed by W1, plus W1 release-gate corrections
(frontend stale-result labelling, benchmark safeguards). Nothing else.

Not changed, by construction and by diff review: scraping and its frequency, Scan Chronology,
raw scan records, timeline replacement, reusable-bag logic, order-instance and service-cycle
construction, PRE/POST attribution, employee productivity rules, Rinse publication and
approvals, payroll, attendance, Planner. No migration, index, summary table, cache table or
infrastructure. The archived replacement engine is excluded.

## Optimization switches

Both are read from the environment on **every request** by the code (no code reload needed).

| Setting | Value at release | Effect when `off` |
|---|---|---|
| `SUPERVISOR_PERF_READS` | `on` | Deployed read path, unchanged (same SQL statements and rows as `48d236b3`; proven against production). |
| `SUPERVISOR_BOUNDED_TIMELINE_READ` | `on` | Keeps derived anchors, one timeline statement and the request memo; reads full scan history. Same responses. |

Unset means `on`. They are set explicitly as App Service settings so the state is visible.

## App Service restart implications

- **Changing any App Service application setting restarts the app**, including these two. The
  code reads the variables per request, but Azure restarts the site when the setting changes.
- `laundryops-api` is a **single-instance B1** plan. A restart drops in-flight requests (a long
  month request is lost), loses in-process caches, and the API is unavailable or slow until
  `startup.sh` finishes and `/health` answers. Expect roughly a minute.
- **Every deployment already restarts the app**: the workflow rewrites `GITHUB_SHA`, `BUILD_SHA`
  and related settings and deploys with `restart: true`. This release therefore sets the two
  switches **immediately before** the deploy push, so the final configuration is reached with no
  restart beyond those the deployment performs plus one short restart of the old code.
- **Rollback options, fastest first**
  1. Set `SUPERVISOR_PERF_READS=off` (one restart, about a minute, no build). Restores the
     deployed read path exactly.
  2. Set `SUPERVISOR_BOUNDED_TIMELINE_READ=off` only (one restart) to keep derived anchors and
     single-statement reads but read full history.
  3. Revert the commits on `main` and push (full deploy, several minutes). The frontend
     changes (cancel stale requests, labelling) only roll back this way.
- Do not flip a switch during business-critical windows (peak folding and the :00/:15 scrape
  minutes) unless it is a rollback.

## Benchmark safety

`scripts/w7_perf_equivalence/` now puts every connection in `SET SESSION TRANSACTION READ ONLY`
(read back from the server; the run aborts if it is not in force), bounds every statement to 30 s
(hard cap 60 s, `W7_MAX_STATEMENT_MS`), rolls back before each request, caps `--repeats` at 3 and
stops starting new runs after `--max-seconds` (default 240). The client SELECT/SHOW/WITH/EXPLAIN
guard remains. Tests: `backend/tests/test_w7_perf_harness_safeguards.py`. Do not run any benchmark
heavier than one month per side without a reason.

## Frontend behaviour (Supervisor, Performance)

- The label above the results comes from the response itself: `Day 2026-12-17`,
  `Week 2026-12-13 to 2026-12-19`, `Month 2026-11-01 to 2026-11-30`.
- When the controls point at a different date or period than the result on screen, the result is
  dimmed, locked (not clickable, not focusable) and a notice reads
  `Showing <result>. Loading <requested>…`.
- A newer request cancels the older one; an older answer, or older error, can never replace a newer
  result. An employee drawer opened from one result closes when the result changes, and the drawer
  and target form always use the date of the data on screen.
- Note: cancelling in the browser does not stop work already started on the server.
