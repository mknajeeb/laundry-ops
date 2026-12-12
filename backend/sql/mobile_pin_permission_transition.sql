-- Mobile PIN permission transition for Washpro (organization 1) and VeeWash
-- (organization 3). Do not run until this release is approved.
--
-- The application adds allow_scan_chronology, allow_machines, and
-- allow_report_issue with DEFAULT 0. Run that schema ensure first.
-- These statements do not enable company modules, change roles, or change wages.
-- Task Review is not used as a grant.
--
-- Issues Allow and Scan Chronology Allow, VeeWash only:
--   Francis (16) and Sarah Kamran (33).
-- Singh (28) and Amna (38) already have Issues Allow and are not changed here.
-- veetest (23) and Corazon Gomez Suero (10) are absent on purpose.
-- Washpro Scan stays closed because scoreboard is off. This script does not
-- enable it. Washpro Issues rows that already exist are left as they are.
--
-- Machines Allow, VeeWash Operator segments since 2026-11-01. No Washpro rows.
-- Samiya (69) and Gabriela (56) have one segment each.
--
-- Report Issue Allow preserves who can file a report today: active employees
-- who are not service accounts, except Corazon's existing denial.
-- Service accounts left unchanged: Muhammad (15), veetest (23), Blake Rinse (48),
-- and Altaf Khanani (55).
-- Non-floor accounts included because they can report today, and removable
-- before this script runs: Naseema Najeeb (20), Alliance Business Consultant (37),
-- Jordan Allen (39), and Rinse View (49).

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

UPDATE employee_mobile_pin_access
SET allow_report_issue = 1
WHERE organization_id = 1
  AND user_id IN (1, 2, 5, 8, 12, 13, 43, 44, 45);

INSERT INTO employee_mobile_pin_access
  (organization_id, user_id, allow_switch_role, allow_take_break, allow_report_issue)
SELECT 1, 11, 0, 0, 1
WHERE NOT EXISTS (
  SELECT 1 FROM employee_mobile_pin_access
  WHERE organization_id = 1 AND user_id = 11
);

UPDATE employee_mobile_pin_access
SET allow_report_issue = 1
WHERE organization_id = 3
  AND user_id IN (
    16, 17, 18, 19, 20, 22, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36,
    37, 38, 39, 41, 42, 46, 47, 49, 50, 51, 52, 53, 56, 57, 59, 60, 61, 62, 63,
    64, 65, 66, 67, 68, 69, 70
  );

INSERT INTO employee_mobile_pin_access
  (organization_id, user_id, allow_switch_role, allow_take_break, allow_report_issue)
SELECT 3, 58, 0, 0, 1
WHERE NOT EXISTS (
  SELECT 1 FROM employee_mobile_pin_access
  WHERE organization_id = 3 AND user_id = 58
);
