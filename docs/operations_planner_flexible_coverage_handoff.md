# Operations Planner — Flexible Shift Coverage Correction (W1 Candidate)

- **Branch:** `fix/planner-flexible-coverage`
- **Base commit (live production baseline):** `c91b2e1b0c365a5145a5ddab1eff2d7657880f52`
- **Status:** Local isolated candidate only (not pushed or deployed; production schedules untouched).

## Root Cause

1. **Frontend coverage aggregation (primary cause of `—` dashes):**
   - `coverageTimelines()` in `frontend/src/operationsPlanner/plannerModel.js` filtered shifts through `shiftWindow(entry)`, which returned `null` for any shift with `flexible_end: true` (or missing `end_time`).
   - That dropped all flexible shifts from `assignedRoles`, `roleDayCoverage()`, `productiveRoleHours()`, `roleCoverage()`, and `staffingHours()`, making `cell.people === 0` so `CoverageBoard` rendered `—` for every day.
   - `roleStaff()` in `frontend/src/operationsPlanner/PlannerBoards.jsx` only kept `role_assignments` with both `start_time` and `end_time`, dropping open-ended role segments, and `CoverageBoard` did not receive org-configured `roleChoices`.
2. **Backend hourly helper:**
   - `build_week_payload()` in `backend/planned_weekly_schedule.py` already returned all flexible shifts (`flexible_end: true`, `end_time: None`, `role`, `role_assignments`, `break_slots`) and counted flexible employees in `day_totals`.
   - `hour_coverage()` in `backend/operations_planner_v2.py` previously skipped `flexible_end` shifts entirely; it now preserves confirmed `scheduled`/`available` counts while exposing separate flexible/undetermined-end tracking (`flexible`, `flexible_starting`, `flexible_on_break`, `flexible_count`, `total_scheduled_count`).

## Summary of Changes

- `backend/operations_planner_v2.py`: Track flexible/undetermined-end shifts separately from confirmed fixed-end staffing in `hour_coverage()` without fabricating end times.
- `frontend/src/operationsPlanner/plannerModel.js`:
  - Export `resolvedShiftRoles()` and `rolesMatch()`.
  - Include flexible shifts and open-ended role segments in `coverageTimelines()` while preserving confirmed fixed-end role segments (including fixed initial segments on a flexible shift).
  - Return separate `fixedPeople`, `flexiblePeople`, `undeterminedPeople`, `hasConfirmedHours`, `hasUndeterminedHours`, and `null` (never `0`) for undetermined gross/net/productive hours in `roleDayCoverage()` and `productiveRoleHours()`.
  - Compute confirmed productive hours per confirmed employee so duration-only tasks on flexible shifts never subtract from fixed coworkers' confirmed productive hours.
  - Distinguish confirmed staffing from flexible staffing with undetermined end times in `hourCoverage()`, `roleCoverage()`, and `staffingHours()` while keeping targets strictly compared against confirmed availability.
- `frontend/src/operationsPlanner/PlannerBoards.jsx`, `PlannerWorkspace.jsx`, `OperationsPlannerV2Page.jsx`, `plannerSurface.css`:
  - Pass org-configured `roleChoices` to `CoverageBoard` and support both Daily (`is-day`) and Weekly grid layouts.
  - Show scheduled headcount, fixed vs. flexible counts, confirmed gross/net/productive hours separately from undetermined hours (`Hours undetermined` / `+ N flexible · hours undetermined`), and never show `0.0h` for undetermined hours.
  - Clicked coverage cells show employee names, configured role labels, scheduled start times (`Starts at 5:00 AM` for flexible ends), fixed/flexible end-time status badges, timed breaks, and hourly tiles distinguishing confirmed vs. flexible staffing.
  - Include roleless flexible shifts in the `Unallocated staffing` row.
- Tests:
  - `backend/tests/test_operations_planner_v2.py`
  - `frontend/src/operationsPlanner/plannerModel.test.js`
  - `frontend/src/operationsPlanner/PlannerBoards.test.jsx`

## Verification

- **Backend pytest (isolated disposable MySQL):** `62 passed` (`test_operations_planner_v2.py`, `test_open_week_recurrence_isolated.py`, `test_planner_readiness_isolated.py`).
- **Frontend Vitest (`src/operationsPlanner/`):** `19 test files, 155 passed`.
- **Frontend Node tests (`npm run test:node`):** `38 passed`.
- **Frontend build (`npm run build`):** Clean Vite production build.
- **Authenticated Chrome E2E (isolated local API + Vite + disposable MySQL):** Verified both **Washpro** (`Washpro Test`, org 1) and **VeeWash** (`VeeWash Test`, org 3) across Weekly and Daily Coverage views (flexible-only, mixed fixed + flexible, multi-role flexible with confirmed initial segment, timed & untimed breaks, and cell click detail panels).
