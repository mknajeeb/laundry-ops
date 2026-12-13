# Recording Equipment: production release review

Production baseline: `62e4dedcbd975519b7c6661739789d6de4775af5`. Recording Equipment has one implementation for Washpro (organization 1) and VeeWash (organization 3). The application diff contains no unfinished Planner changes. The test-database safeguard is a separate branch, not part of this application release.

## Permission proposal — do not apply without approval

Create these three **non-system, tenant-scoped** roles independently in organizations **1 and 3**. Each role gets exactly the listed permission. These are additions to approved users' existing App Roles, not replacements.

- `RECORDING_EQUIPMENT_VIEW` → `recording_equipment.status.view` (Management status and assignment history).
- `RECORDING_EQUIPMENT_RETURN` → `recording_equipment.returns.record` (exceptional return with a required reason and stored actor, time, and reason). Give approved return operators the View role as well if they use the Management UI.
- `RECORDING_EQUIPMENT_MAINTAIN` → `recording_equipment.register.manage` (Maintenance register, usernames, serial numbers, and active status). Does not grant employee history or exceptional returns.

No grants to built-in `ADMIN`, platform roles, generic supervisor roles or existing custom roles. Start with **zero user memberships** in these new roles until the initial account list is approved per company. No employee Allow Access grants or Clock-In Required changes. Employee PIN access remains independently configured in People. The entitlement is independent of every role grant and remains off while staging.

## Backup, migration and rollout

1. Recheck API `/health` and `origin/main`, both tenant IDs/slugs, schema prerequisites, and the absence of unexpected equipment configuration before the window. Confirm a current provider backup/PITR recovery point and record its ET timestamp. Take a consistent, access-restricted backup of the affected PIN, entitlement, permission, role, role-membership and role-permission tables and any existing equipment tables. Save row counts and checksums for comparison; do not check backup contents into Git. Snapshot protected attendance/payroll and existing operator settings read-only. Rehearse restore to an isolated environment, not over live data.
2. With the module off, run `backend/sql/recording_equipment_v1.sql` then `backend/sql/recording_equipment_v2.sql`. V1 adds the default-off employee access column and assignment ledger; V2 adds the register and nullable snapshot/audit fields, then inserts only the three permission definitions. Do not execute legacy bulk grants. DDL can commit separately: if interrupted, keep the module off, inspect installed definitions, and rerun the missing steps. Check that the permission/role membership rows, old mobile settings, and attendance/payroll data did not change.
3. Run `backend/sql/recording_equipment_register_seed_v1.sql` only after authorization. Confirm the full 1–20 register per tenant, 40 rows total for the initial rollout, with no additional tenants. On a fresh install all are active and unmapped. The seed does not touch existing mappings, disabled phones, assignments, history, employee settings, entitlements, or grants. Have authorized maintainers enter verified real mappings and mark unavailable equipment inactive before employee access.
4. Deploy the approved API revision, verify matching live stamps and healthy background services, then verify both company bundles. Confirm the existing mobile launcher and Management/Planner compartment boundaries with the feature off. Do not move the separate test safeguard onto the application branch to do this.
5. Apply only the approved tenant-role grants and account assignments. Enable the single `tenant_entitlements.recording_equipment` row for each approved company independently. Verify that unnamed accounts, admins without an explicit grant, and unrelated tenants cannot access any equipment surface. Confirm employee access and the recording-specific clock requirement remain off until approved employee-by-employee. Do not create real test assignments without operator coordination; use prior isolated rehearsal for destructive or concurrent cases.

## Non-destructive rollback

Before disabling a tenant, stop new issues operationally and reconcile outstanding assignments while return is still accessible. Use normal or audited exceptional returns only for phones actually returned. If immediate disablement is necessary, keep assignments open and preserve the list for later reconciliation. Disable only the affected equipment entitlement where possible. If reverting the app, restore API and frontend assets built from the verified baseline; keep schema, mappings, assignment and audit history. Do not drop tables, rewrite historical rows, or restore a whole production database over concurrent work.
