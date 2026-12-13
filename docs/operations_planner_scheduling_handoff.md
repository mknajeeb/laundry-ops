# Operations Planner scheduling corrections — W1 handoff

Base: production commit `4b711f06bd37492c2c45fc54c51f2870d343e55a`. Candidate: the tip of `work/planner-scheduling-corrections`, including the browser follow-up on top of `da704111`. W1 owns release coordination. This work does not change attendance configuration, enable Washpro Role Selection, or change either company's Planner access or defaults.

## Scheduling and sharing

- Every Planner role has its own start and fixed or open end. An open role's effective end is the next role start or the fixed shift end, whichever bounds it. The saved role remains open. An unbounded role or shift does not supply confirmed hours. Existing fixed and overnight shifts still use their entered clocks.
- Either shift type supports timed slots and duration-only breaks together. Copies use the saved schedule, not current defaults; end modes and break records survive copies and employee schedule sharing.
- Washpro's built-in Planner choices are a projection of active attendance assignments, mapped to existing schedule codes. No new Sort option is offered. Historical assignments remain visible. VeeWash retains its own staffing catalog and configured names. Schedule cards and manager-generated previews, print, PDF, images and English Copy Text use the same per-company names as the role picker. Español retains the established translations. No attendance role IDs, saved schedule codes or payroll records are rewritten.
- **More → Copy Schedule** checks the destination before writing. Next week and selected Mondays copy shifts and dated task assignments, including days with no shift. All future weeks saves Planner recurrence patterns and seeds a week on demand; it does not prefill an unlimited number of rows. Already-covered tasks, occupied cells, and approved/published destinations are reported as conflicts. A stale preview cannot authorize a write. Weekly-frequency and ongoing Task Library assignments stay on their existing recurrence. Completed activity and payroll records are not copied.
- **Share → Employee schedule** and its Copy Text/Español actions remain separate. **Planner Settings** holds the existing employee Schedule and Hours access alongside the default for new shifts. Those access preferences govern the employee's own published schedule or hours in PIN self-service, subject to the existing company and employee gates. They do not change clock-in, payroll visibility, or task permissions.
- Reassign or explicitly restart an existing Task Library definition rather than duplicating it. A stopped series does not restart automatically. Its cancelled and completed occurrence records remain as history.

## Draft, approval and publication

The header reflects the loaded week, not a local edit. A working schedule is **Draft** until published, including the approved-but-not-yet-published state. Unsaved edits are identified separately. Review shows the actual saved status and revisions.

When a manager switches weeks, an older request cannot replace the selected schedule or show an error for the wrong week.

An unreviewed week defaults to `draft`, working revision `1`, and no publication. Saving more edits to that draft does not advance its revision. Approval records the approving actor and time and does not change the employee snapshot. Publication creates the first employee-visible snapshot; the published revision advances when a different snapshot is published. A confirmed shift edit to an approved or published week returns it to Draft and increments the working revision. Employee access stays on the last published snapshot until the new draft is approved and published. Working and published revisions are independent counters.

## Release and rollback

No new schema migration is required. The baseline Planner schema and audit migrations remain prerequisites. This candidate uses existing Planner tables, approval/publication audit columns, shift JSON, and task occurrence storage. No existing records are rewritten as part of release.

If W1 rolls back, revert the application release and keep database records and audit history. Do not drop columns or delete copied shifts, published snapshots, or task activities. An older build cannot create new weeks from this release's Copy Schedule patterns and does not understand all new role-end semantics; keep the pattern and role JSON intact for a roll-forward. If rollback is needed after managers have used the new actions, preserve the affected organization/week IDs and verify Planner and PIN reads before resuming edits.

## Validation evidence

Authenticated loopback checks with a disposable MySQL fixture used Washpro organization 1 and VeeWash organization 3. For each, the checks verified saving and reloading independent role ends and mixed breaks, next/selected-week copies, conflict rejection, a copied task on a day without a shift, lazy and idempotent future materialization, published edits, employee-only PIN sharing, and persisted approval/publication actors and timestamps. No production service or database was used.

An authenticated task pass for both organizations confirmed that a stopped task does not regenerate, an explicit restart assigns the replacement employee, and a retried restart leaves the same definition and cancellation records in place. Automated regressions also cover completed work. The original candidate passed 79 Planner backend tests and 27 isolated MySQL tests.

The browser follow-up passed 126 Planner frontend tests and the production frontend build. Authenticated checks confirmed Washpro's **Wash-Dry** and VeeWash's **Wash** on their respective schedule cards and share previews. Regression tests resolve week responses out of order and verify the selected week is preserved; they also cover the export formats and both clipboard languages.
