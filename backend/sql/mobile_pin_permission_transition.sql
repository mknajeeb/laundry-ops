-- Mobile PIN permission transition. Do not run until the release is approved.
--
-- The application adds allow_scan_chronology and allow_machines with DEFAULT 0.
-- Run that schema ensure before these updates. These statements do not change
-- wages, roles, or any employee who is not listed.
--
-- Issues Allow and Scan Chronology Allow:
--   Francis (user 16) and Sarah Kamran (user 33), VeeWash.
-- Singh (28), Amna (38), veetest (23), and Corazon Gomez Suero (10) are absent
-- on purpose. Their Issues choices stay as they are. Nobody receives Payroll,
-- Dashboard, or an administrator role.
--
-- Machines Allow, VeeWash only, for employees with an Operator shift segment
-- since 2026-11-01. Washpro has no wash-job record in that period, so this
-- script does not grant Machines to any Washpro employee.

UPDATE employee_mobile_pin_access
SET allow_issues = 1,
    allow_scan_chronology = 1
WHERE organization_id = 3
  AND user_id IN (16, 33);

UPDATE employee_mobile_pin_access
SET allow_machines = 1
WHERE organization_id = 3
  AND user_id IN (
    16, 19, 26, 27, 28, 30, 31, 35, 36, 38,
    51, 56, 57, 59, 60, 61, 62, 63, 66, 68, 69
  );
