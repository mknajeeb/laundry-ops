# W7 Supervisor usability candidate — handoff to W1

**Branch:** `release/w7-supervisor-usability-on-2a8c9ed9`
**Baseline:** production `2a8c9ed94b1a298e87d81999e81ca0ec49624066`. Live `/health` matched that SHA, and `dd81427f` (performance-only) is an ancestor.
**Status:** review candidate only. Not deployed. No production write was made.

This recovers Supervisor usability that was left out of the performance-only release. It does not repeat that optimization, and it does not merge archived candidate `b9be805c`.

## What changed

Supervisor Performance now has:

- Approve and Exclude beside each folding session, with Return to pending.
- A shorter adjustment path. Eligible hours, eligible percent, role reallocation, and session rate stay under Advanced.
- An employee drawer that loads that day's completed orders on demand: bag ID, order, weight, completion time, session, and status.
- First and last verified folding completion times, including when no session is recorded. A single completion does not invent a reference rate.
- Completed work outside a recorded session, shown separately from session totals.
- An audited internal daily rate for Supervisor reporting. It does not change approved speed, team figures, Rinse, or payroll.
- A sortable employee table, employee search, and a mobile sort control.

Approved bags, pounds, hours, and speed still come from the existing approved-session calculation. The deployed Supervisor read plan is unchanged.

## What was not taken from `b9be805c`

The archive mixed this UI with a replacement folding engine, verified/unverified accounting, a new session-decision writer, a daily-summary cache, and proposed indexes. Those stay out.

Approve, exclude, and return call the existing publication writers: `approve_folder_session`, `exclude_session_publication`, `include_session_publication`, and `unapprove_session`. Approve does not pass the Supervisor session card, so the publisher rebuilds the canonical Folder day the same way Management does when no card is supplied.

## Internal daily rate

New adjustment kind: `internal_day_rate`. The existing column is `VARCHAR(32)`, so no migration is required.

`reported_employee_day` still reads only `day_manual_rate`. The internal rate is stored with actor, reason, and reverse, and is shown beside the calculated rate. Rinse summary continues to strip employee rows and uses the approved team figures.

The older `day_manual_rate` API remains and still changes the reported approved rate. The simplified Supervisor UI no longer offers it as the daily-rate control.

## Files

- `backend/supervisor_portal/adjustments.py` — accept `internal_day_rate` without changing reported-rate precedence
- `backend/supervisor_portal/service.py` — display counts, completion span, internal rate
- `backend/supervisor_portal/period.py` — week/month display counts and first/last completion; rate math unchanged
- `backend/supervisor_portal/employee_detail.py` — on-demand drawer payload from the assembled day
- `backend/supervisor_portal/routes.py` — `GET /api/supervisor/employee`, `POST /api/supervisor/sessions/<id>/decision`
- `frontend/src/api.js`
- `frontend/src/pages/SupervisorPortalPage.jsx`
- `frontend/src/supervisor/SupervisorEmployeeTable.jsx`
- `frontend/src/supervisor/SupervisorEmployeeDrawer.jsx`
- `frontend/src/supervisor/supervisorPerformanceData.js`
- tests listed below

Unchanged: scraping, ingestion, Scan Chronology, reusable-bag lifecycle, order-instance construction, PRE/POST weight attribution, employee attribution, historical calculations, Rinse publication modules, payroll, attendance, and `backend/supervisor_portal/perf_reads.py`.

## Validation

- `backend/tests/test_supervisor_usability.py`, `test_supervisor_portal.py`, `test_supervisor_perf_reads.py`: 64 passed
- Frontend vitest for Supervisor display, format, and stale-request guard: 20 passed
- Frontend production build succeeded
- Browser check used a local fixture preview of the new table and drawer, at desktop and a 390px mobile viewport. Search, sort, Approve reason, session buttons, Eastern completion times, missing-session completions, outside-session orders, and the week-view notice were exercised. Approve/Exclude/internal-rate writes were not submitted.
- A full authenticated Supervisor page against production or a complete local schema was not available in this pass. The disposable local database is a partial snapshot and cannot sign in.

## Rollback

Revert this branch. No schema, index, cache, or infrastructure change is included.

## W1 notes

- Opening an employee drawer rebuilds the existing Supervisor day and returns that employee's already-classified bags. Week and month still omit bag arrays and session decisions.
- Session approve requires a reason in the Supervisor form. The existing publisher records the actor on the approval event; the exclude path stores the reason on the existing exclusion adjustment.
- New session decisions honor the existing WF maintenance gate. The older adjustment POST is unchanged.
