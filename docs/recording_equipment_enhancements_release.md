# Recording Equipment enhancements: W1 release procedure

The production starting point is `ca3422fc2a9861f2d6ccd9609f2afe6acdef22fc`, confirmed from W1's completed release and live software revision. The already deployed v1/v2 schema, seeded slots, and current tenant and permission configuration are prerequisites. Do not copy grants, mappings, or people between the tenants. No unreleased Operations Planner work is included.

## Migration and rollout

1. W1 should verify the intended schema and back up the tenant register and assignment ledger before applying `backend/sql/recording_equipment_v3.sql`. This migration only adds `assigned_employee_id` (NULL), `fixed_assignment` (off), and a separate reservation audit table. It does not update ledger rows, existing register metadata, entitlements, roles, PIN grants, or attendance and payroll data. Do not rerun register seed or permission scripts for this release.
2. Verify that existing numbers, mappings, active states and open assignments remain intact and that the new fields default to unassigned/shared. W1 should deploy the API after the migration, then the two portals, and check the API and frontend revision. Users can return equipment without changing the related attendance session; the PIN summary only starts its timer after successful checkout.
3. Keep the existing tenant entitlement and explicit permissions. Staff with register management permission can search active employees from the existing People/payroll directory in their own tenant and optionally fix a phone to one employee. This does not grant PIN access and does not create an equipment assignment. A reserved slot stays reserved after return. Viewers can inspect the permanent assignment separately from the holder and open its reservation audit.

## Rollback

Leave v3 columns and the audit table intact. Before any fixed reservations have been configured, application rollback to `ca3422fc` preserves data. Once a fixed reservation exists, do not roll the API back to v2 with new collections still open: v2 cannot enforce the reservations. Pause new collections, reconcile existing open assignments through the reservation-aware version where possible, and either roll forward with a fix or have W1 disable the affected tenant's equipment entitlement before rolling back. Do not silently release any reservations or delete history.
