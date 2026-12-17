# Operations Planner initial role and save — W1 handoff

Local-only branch: `fix/planner-initial-role-save`, based on live revision `d31d464bcad08ee0d67039f08483e4dcd86fd99b` (matching production revision stamps). W1 owns release. Do not change production schedules or enable Washpro attendance Role Selection as part of this fix.

## What changed

- Selecting the initial scheduling role now adds it to the shift draft immediately. The role follows shift start and fixed/flexible timing until the manager edits the role’s own timing. Existing saved roles retain their separate timing behavior. Later role changes still use Add role. Adding a change within a new, inherited fixed role ends that role at the change time. An open role keeps its open-end flag; its effective end comes from the next role or the fixed shift boundary, if known.
- Both save buttons validate changed shifts and task timing before showing the week scope picker. Missing shift or role fields, invalid role/break timings, and unadded role changes, timed breaks and selected tasks are called out without clearing the draft or sending a write. Server validation, preview tokens, and recurrence/conflict checks are unchanged.
- Plain Save Draft keeps the editor on its saved shift after the draft ID is replaced. Save Draft and Close closes on success. A new shift saved only to other weeks has no row to open in the current week.

## Release and rollback

No schema, data migration, configuration, attendance, payroll, or permissions changes. If W1 needs to roll back, revert this frontend change and redeploy the previous app revision. Leave stored shifts, tasks and recurrence records intact; both builds use the same storage format.

## Validation

- 149 Planner frontend tests, the production build, and 91 backend regressions passed. The focused checks cover draft validation and selection after save, independent role timings, organization-specific role catalogs, guarded scoped saves, copying, entitlement isolation and recurring-task cancellation.
- Authenticated Chrome sessions for Washpro and VeeWash passed both save buttons with **This week only**, **Specific selected weeks** (two Mondays), and **This week and all future weeks**. The matrix covered fixed and flexible shifts, multiple roles, timed and untimed breaks, and a task. Loaded rows confirmed selected-week saves left the source unchanged, the future pattern worked in a distant week, and no open shift gained confirmed hours. Browser reload and week navigation confirmed persistence. Validation failures sent no write, retained the draft, and showed the error even with the editor scrolled.
- Browser evidence is in `/tmp/ops-planner-scheduling-qa.LlE4Pn/initial-role-washpro-automatic-initial-role.png` and `/tmp/ops-planner-scheduling-qa.LlE4Pn/initial-role-washpro-validation.png`. This is synthetic fixture data.

Use synthetic accounts and a disposable loopback database. Do not use the reported employee’s production shift as a write test. W1’s approval smoke check is a 5:00 AM, no-fixed-end Washpro shift with Wash-Dry selected: the role is already in the draft and no role end or confirmed shift hours are invented. Confirm that a genuinely missing role blocks the dialog and leaves the entered hours, breaks and tasks in place.
