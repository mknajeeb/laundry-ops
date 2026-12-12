-- Proposal only. Do not apply until the Operations Planner release is approved.
-- This file is not run by startup, deploys, or planner requests.
--
-- Companies that already have entitlement rows get an explicit Planner, Tasks,
-- and Task Review flag copied from dashboard. Washpro and VeeWash dashboard
-- are on, so these three become on and can later be switched independently.
-- The insert does not change scoreboard, payroll, permissions, or any
-- existing row.
--
-- Do not insert these keys for Washmate (organization 2) or platform
-- (organization 4). Those companies have no entitlement rows. A partial
-- insert would turn their other modules off. The release keeps Planner,
-- Tasks, and Task Review off while a company has no rows.

INSERT INTO tenant_entitlements (organization_id, module_key, enabled)
SELECT source.organization_id, proposed.module_key, source.enabled
FROM tenant_entitlements AS source
JOIN (
  SELECT 'operations_planner' AS module_key
  UNION ALL SELECT 'tasks'
  UNION ALL SELECT 'task_review'
) AS proposed
WHERE source.module_key = 'dashboard'
  AND NOT EXISTS (
    SELECT 1
    FROM tenant_entitlements AS existing
    WHERE existing.organization_id = source.organization_id
      AND existing.module_key = proposed.module_key
  );

-- Washpro has no pilot row. Insert this before the new code serves traffic.
-- Manager week on, employee schedules off, paystubs off. VeeWash already has
-- this combination and is not updated. This does not change a person, a role,
-- a payroll category, or a schedule entry.
INSERT INTO ops_planner_org_flags (
  organization_id, manager_pilot, employee_pilot, paystub_access, updated_at
)
SELECT 1, 1, 0, 0, UTC_TIMESTAMP()
WHERE NOT EXISTS (
  SELECT 1 FROM ops_planner_org_flags WHERE organization_id = 1
);
