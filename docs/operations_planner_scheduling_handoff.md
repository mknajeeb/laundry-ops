# Operations Planner scheduling corrections — W1 handoff

Base: `4b711f06bd37492c2c45fc54c51f2870d343e55a`. The local branch is `work/planner-scheduling-corrections`. W1 owns production release. This candidate does not enable Washpro Role Selection or change attendance, pay, PIN grants, entitlements, or company defaults.

## Scheduling and recurrence

- The shift and its individual role assignments store separate end choices. An open role resolves at the next role start or the shift end when known; otherwise it stays open. Effective ends are derived, not written as fixed clocks. A start-only shift does not add confirmed shift hours.
- Timed and untimed breaks can coexist on any shift. The shift editor, schedule copies, existing repeat workflow, published snapshots and employee sharing retain both.
- Washpro built-in Planner choices are derived from active Category & Role Maintenance links using the existing Planner role codes. Historical roles remain visible on their saved assignments. VeeWash keeps its active timed weekly-schedule catalog. This reads the Maintenance tree independently of the clock-in Role Selection toggle.
- **More → Copy Schedule** uses the saved source week. Next week and selected Mondays write one draft per destination. All future uses open-ended Planner patterns and materializes an individual week on demand. A task-only employee-day is included. Weekly-frequency and ongoing task series keep their own recurrence; they are not cloned into dated tasks. The preview checks for conflicts again under the write lock. Existing schedules are never replaced by this action. Employee Copy Text and Español remain separate.
- Task Library entries can be assigned again to new employees. A stopped recurring series only restarts on explicit request; restarting retains historical cancellations and completed work.

## Status and access

- An unapproved working schedule can stay at working revision 1 across multiple saves. An untouched week with no lifecycle row also defaults to draft revision 1. Saving changes to an approved or published shift set reopens the working week as a draft and increments its working revision, while keeping the prior published snapshot.
- Approval marks the saved state ready for publication; it is not employee-visible. Publication takes a snapshot. The published revision changes when the published schedule content changes. Approval and publication actor/timestamp fields use the existing audit columns. The header shows Draft or Published; **Review** shows the saved status and revision details. Unsaved edits are shown separately.
- **Planner Settings → Employee schedule and hours access** retains the existing controls: per-employee PIN access to their own published schedule and/or recorded hours, subject to existing company eligibility. It does not publish a draft or grant payroll, task or clock-in access.

## Validation and release handling

- Tested on isolated MySQL with authenticated manager and employee PIN sessions for both organizations. The end-to-end pass created, reloaded, copied into next and selected weeks, rejected a duplicate copy, repeated a future week on demand, inspected the persisted approval and publisher fields, edited a published week, republished, and verified employee visibility of both revisions. The fixture used a daily task on a day without a shift, mixed timed/duration breaks and both fixed and open role clocks.
- A separate authenticated pass for both organizations confirmed that a stopped task does not regenerate, an explicit restart assigns to the replacement employee, and a retried restart leaves the same definition and cancellation records in place. The recurrence regression suite also covers completed work.
- Targeted checks passed: 121 Planner frontend tests, 79 Planner backend tests, and 27 isolated MySQL tests. The browser check confirmed Washpro’s configured role choices and VeeWash’s independent fixed role edits; the VeeWash editor saved a changed role end while preserving its shift end.
- Existing Planner schema and audit migrations from the baseline remain prerequisites. This correction introduces no schema migration, rewrite or backfill. Future schedule copies use Planner pattern JSON, and individual weeks use the existing shift/task storage.
- For rollback, retain all shift rows, tasks, history, publication snapshots, audit rows and pattern data. If a rollback after use is needed, review the new `schedule_copy` Planner patterns and open roles on fixed shifts before resuming Planner edits: the baseline cannot materialize the new pattern payload into unopened weeks or faithfully display that role combination. Already materialized weeks must not be deleted to undo the application release. Keep a database snapshot of the affected Planner tables for W1’s comparison; do not restore a full snapshot over newer work.
# Operations Planner scheduling corrections — W1 handoff

Base: production commit `4b711f06bd37492c2c45fc54c51f2870d343e55a`. Candidate: `work/planner-scheduling-corrections`. W1 owns release coordination. This work does not change attendance configuration, enable Washpro Role Selection, or change either company's Planner access or defaults.

## Scheduling and sharing

- Every Planner role has its own start and fixed or open end. An open role's effective end is the next role start or the fixed shift end, whichever bounds it. The saved role remains open. An unbounded role or shift does not supply confirmed hours. Existing fixed and overnight shifts still use their entered clocks.
- Either shift type supports timed slots and duration-only breaks together. Copies use the saved schedule, not current defaults; end modes and break records survive copies and employee schedule sharing.
- Washpro's built-in Planner choices are a projection of active attendance assignments, mapped to existing schedule codes. No new Sort option is offered. Historical assignments remain visible. VeeWash retains its own staffing catalog and configured names. No attendance role IDs or payroll records are rewritten.
- **More → Copy Schedule** checks the destination before writing. Next week and selected Mondays copy shifts and dated task assignments, including days with no shift. All future weeks saves Planner recurrence patterns and seeds a week on demand; it does not prefill an unlimited number of rows. Already-covered tasks, occupied cells, and approved/published destinations are reported as conflicts. A stale preview cannot authorize a write. Weekly-frequency and ongoing Task Library assignments stay on their existing recurrence. Completed activity and payroll records are not copied.
- **Share → Employee schedule** and its Copy Text/Español actions remain separate. **Planner Settings** holds the existing employee Schedule and Hours access alongside the default for new shifts. Those access preferences govern the employee's own published schedule or hours in PIN self-service, subject to the existing company and employee gates. They do not change clock-in, payroll visibility, or task permissions.
- Reassign or explicitly restart an existing Task Library definition rather than duplicating it. A stopped series does not restart automatically. Its cancelled and completed occurrence records remain as history.

## Draft, approval and publication

The header reflects the loaded week, not a local edit. A working schedule is **Draft** until published, including the approved-but-not-yet-published state. Unsaved edits are identified separately. Review shows the actual saved status and revisions.

An unreviewed week defaults to `draft`, working revision `1`, and no publication. Saving more edits to that draft does not advance its revision. Approval records the approving actor and time and does not change the employee snapshot. Publication creates the first employee-visible snapshot; the published revision advances when a different snapshot is published. A confirmed shift edit to an approved or published week returns it to Draft and increments the working revision. Employee access stays on the last published snapshot until the new draft is approved and published. Working and published revisions are independent counters.

## Release and rollback

No new schema migration is required. This candidate uses existing Planner tables, approval/publication audit columns, shift JSON, and task occurrence storage. No existing records are rewritten as part of release.

If W1 rolls back, revert the application release and keep database records and audit history. Do not drop columns or delete copied shifts, published snapshots, or task activities. An older build cannot create new weeks from this release's Copy Schedule patterns and does not understand all new role-end semantics; keep the pattern and role JSON intact for a roll-forward. If rollback is needed after managers have used the new actions, preserve the affected organization/week IDs and verify Planner and PIN reads before resuming edits.

## Validation evidence

Authenticated loopback checks with a disposable MySQL fixture used Washpro organization 1 and VeeWash organization 3. For each, the checks verified saving and reloading independent role ends and mixed breaks, next/selected-week copies, conflict rejection, a copied task on a day without a shift, lazy and idempotent future materialization, published edits, employee-only PIN sharing, and persisted approval/publication actors and timestamps. No production service or database was used.
