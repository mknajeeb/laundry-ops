-- Apply only after approval and recording_equipment_v1.sql / v2.sql.
-- Washpro (1) and VeeWash (3) only. No tenant enablement or access grants.
-- Missing rows only: retries preserve mappings, active state and history.
START TRANSACTION;

INSERT INTO recording_equipment_register (organization_id, phone_number, recording_username, serial_number, active)
WITH RECURSIVE phone_numbers (phone_number) AS (
  SELECT 1
  UNION ALL
  SELECT phone_number + 1 FROM phone_numbers WHERE phone_number < 20
),
companies (organization_id) AS (
  SELECT 1
  UNION ALL
  SELECT 3
)
SELECT c.organization_id, p.phone_number, NULL, NULL, 1
FROM companies AS c
CROSS JOIN phone_numbers AS p
WHERE NOT EXISTS (
  SELECT 1 FROM recording_equipment_register AS existing
  WHERE existing.organization_id = c.organization_id AND existing.phone_number = p.phone_number
);

COMMIT;
