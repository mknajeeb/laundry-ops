# W1 handoff: Planner recurring shift save

Base: production `879e00e2a114fa14d2d6de49041ea90f7279df8a`. Candidate: the commit containing this handoff, on `fix/planner-recurring-save-conflicts`. This branch is confined to Planner. No production writes, schedule changes, push, or deployment. No schema migration or permission/entitlement changes.

## Production finding (all clocks ET)

For Washpro employee 10, Monday Dec 14, 2026, the 5:00 AM open-ended Wash-Dry shift had saved as row `7511`. Its active weekly rule `409` had also saved, starting Dec 14. The Sunday storage key for the Monday row was Dec 13. Prior rules `407` and `408` closed at the Dec 14 boundary.

The Dec 14 source shift was the conflicting record. The scoped save hadn't recorded that its source week was already satisfied, so the subsequent reload used the whole-schedule copy path and treated row `7511` as a conflict with its own rule `409`. The editor showed “No unsaved changes” because the save itself had committed; the warning came from the separate reload.

At inspection, Dec 21 had a consumption marker without a matching persisted Monday shift, and no matching later persisted Monday shifts were found. Audit `266` shows that a Dec 21 shift had previously materialized Dec 17 at 15:48:54 ET (20:48:54 UTC). The legacy scoped audit wasn't granular enough to identify which later operation produced the missing-row state. Rule `409` remained active; this was not evidence that the requested future weeks were all updated. Findings were obtained with a read-only transaction and rolled back. No live Planner week endpoint was used because viewing a week can materialize it.

## Candidate behavior

- Commit the reviewed source shift, recurring rule and source-week completion together. Lazy recurrence fills compatible empty weeks, treats identical rows as satisfied and never overwrites an unreviewed existing shift.
- Show concrete future conflicts by week with existing/proposed shifts, role times and breaks. A manager can update or skip each eligible destination. Ambiguous changes and independent whole-schedule copies remain protected. A later independent pattern keeps its boundary; updating a materialized week can create a one-week exception without replacing that pattern. Published weeks explicitly updated become drafts requiring approval again; the previous published revision stays intact.
- A stale preview or incomplete conflict choices saves nothing. Report the current week, rule, actual future updates, identical skips, conflict skips, and republishing separately. Keep the editor draft when nothing saves. Unopened weeks still use lazy recurrence; they are not reported as already updated.
- Release review added whole-week Skip for multi-employee drafts. Compatible cells in a skipped week are not written, and cells governed by the new rule are marked so opening the same week does not apply the skipped changes later.

## Verification

- 86 backend checks (scoped save, repeating/whole schedule copy, flexible shifts, Planner lifecycle and open-week recurrence). 149 Planner frontend checks and the frontend production build passed.
- Used authenticated Washpro and VeeWash managers with disposable localhost MySQL data. Both save buttons passed all three scopes with fixed/open-ended clocks, initial role inheritance, multiple roles, timed and untimed breaks, and reload.
- Reproduced the 5:00 AM open-ended self-conflict on the production baseline with a synthetic employee. On the candidate, verified an existing rule edit, an identical occurrence, a previously marked but missing future shift, explicit Update and Skip, a fully skipped save retaining the draft, a stale token rejecting writes, published-week protection, and reload. Verified persisted IDs, unrelated shifts/breaks/tasks, historical schedules, and on-demand creation without duplicates.

## W1 release and rollback

The local candidate needs neither a data backfill nor a production migration. Follow normal W1 approval and deployment. Use isolated synthetic data for smoke testing recurring edits, conflict choices and reload; leave Corazon's production schedule untouched. If rollback is needed, restore the previous app revision. Keep all existing shifts, rules, exceptions, completion links and audit data; do not reverse manager edits with SQL. Current-week-only editing and existing Planner permissions remain unchanged.
