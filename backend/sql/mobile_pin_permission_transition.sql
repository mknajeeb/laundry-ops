-- Proposed Mobile PIN grants for Washpro (organization 1) and VeeWash
-- (organization 3). Do not run until this mapping is approved.
--
-- Order, after approval:
--   1. backend/sql/mobile_pin_schema_migration.sql
--   2. this file
--   3. deploy the new application
-- The current application ignores the new columns, so steps 1 and 2 do not
-- change the live menu. Enforcement starts at step 3, after these rows exist.
--
-- This file does not set Clock-In Required. Those boxes stay at today's
-- behavior until someone changes them in People. It does not enable company
-- modules, change App Roles, change employment categories, or change wages.
--
-- Issues Allow and Scan Chronology Allow, VeeWash only:
--   Francis (16) and Sarah Kamran (33).
-- Singh (28) and Amna (38) already have Issues Allow and are not changed here.
-- veetest (23) is unchanged.
-- Corazon Gomez Suero (10) keeps Issues Deny.
-- Washpro Scan stays closed because scoreboard is off. This script does not
-- enable it.
--
-- Machines Allow. The checkbox is the only grant. Status updates use it.
-- Exclusions still require a management role as well. There are no stored
-- machine events to copy, so the management rows below are the plant
-- administrators who oversee the register.
--   Washpro: Sarah (1), Muhammad Najeeb (5).
--   VeeWash operators, segments since 2026-11-01:
--     Lily Chen (61), Amna (38), Varun Kumar Mongia (26), Singh (28),
--     Maria Rodriguez (59), Evelin (30), Rocio (57), Umar (66),
--     Jennifer Farfan (19), Maria Perez (31), Guiying Lin (27), Francis (16),
--     Norma (51), Tahira Yousuf (62), Mithila (35), Yesenia (36),
--     Valeria Garcia (68), Aselisa (63), Jassi (60), Samiya Samiya (69),
--     Gabriela (56).
--     Samiya and Gabriela have one segment each.
--   VeeWash management: Muhammad (15).
-- Finance, Payroll, and Task Review are not used as a Machines grant.
-- Najeeb Abaumer (41) is not included.
--
-- Report Issue Allow is independent of Issues management and of employment
-- category. Corazon keeps Issues Deny and receives Report Issue. Muhammad (15)
-- is an administrator with a System employment category and receives Report
-- Issue for that reason.
-- Left without Report Issue because they cannot file one today and are not
-- administrators: veetest (23), Jordan Allen (39), Blake Rinse (48), and
-- Altaf Khanani (55).

UPDATE employee_mobile_pin_access
SET allow_issues = 1,
    allow_scan_chronology = 1
WHERE organization_id = 3
  AND user_id IN (16, 33);

UPDATE employee_mobile_pin_access
SET allow_machines = 1
WHERE organization_id = 1
  AND user_id IN (1, 5);

UPDATE employee_mobile_pin_access
SET allow_machines = 1
WHERE organization_id = 3
  AND user_id IN (
    15, 16, 19, 26, 27, 28, 30, 31, 35, 36, 38,
    51, 56, 57, 59, 60, 61, 62, 63, 66, 68, 69
  );

UPDATE employee_mobile_pin_access
SET allow_report_issue = 1
WHERE organization_id = 1
  AND user_id IN (1, 2, 5, 8, 10, 12, 13, 43, 44, 45);

-- Naseema Najeeb (11) has no row. Washpro has no backfill marker, so a missing
-- row is Role and Take a Break on, and every other enforced module off.
-- This insert keeps that effective access and adds Report Issue only.
INSERT INTO employee_mobile_pin_access
  (organization_id, user_id, allow_switch_role, allow_take_break, allow_report_issue)
SELECT 1, 11, 1, 1, 1
WHERE NOT EXISTS (
  SELECT 1 FROM employee_mobile_pin_access
  WHERE organization_id = 1 AND user_id = 11
);

UPDATE employee_mobile_pin_access
SET allow_report_issue = 1
WHERE organization_id = 3
  AND user_id IN (
    15, 16, 17, 18, 19, 20, 22, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35,
    36, 37, 38, 41, 42, 46, 47, 49, 50, 51, 52, 53, 56, 57, 59, 60, 61, 62, 63,
    64, 65, 66, 67, 68, 69, 70
  );

-- Martha (58) has no row. VeeWash is backfilled, so a missing row is all off.
-- This insert keeps that and adds Report Issue only.
INSERT INTO employee_mobile_pin_access
  (organization_id, user_id, allow_switch_role, allow_take_break, allow_report_issue)
SELECT 3, 58, 0, 0, 1
WHERE NOT EXISTS (
  SELECT 1 FROM employee_mobile_pin_access
  WHERE organization_id = 3 AND user_id = 58
);
