-- Proposal only. Do not apply until Track 1 approves the permission model.
-- This file is not run by startup, deploys, or planner requests.
--
-- A missing operations_planner, tasks, or task_review row keeps the company's
-- current dashboard access. See effective_company_module.
-- After these inserts, each company can be switched independently.
-- The insert copies the current dashboard flag and does not turn a module on
-- for a company whose dashboard is off. It does not change scoreboard,
-- payroll, or any existing permission row.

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
