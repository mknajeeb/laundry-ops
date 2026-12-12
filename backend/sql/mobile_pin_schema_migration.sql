-- Additive Mobile PIN columns for Washpro and VeeWash.
-- Do not run until the mapping in mobile_pin_permission_transition.sql is approved.
--
-- Run this file first, while the current production application is still live.
-- Then run the approved permission mapping.
-- Then deploy the new application. Enforcement starts only after the rows exist.
--
-- This file does not grant any permission and does not set Clock-In Required.
-- clock_in_required_json stays NULL. NULL keeps today's behavior: Role and
-- Take a Break require an open shift, and every other mobile feature does not.
-- Take a Break cannot be turned off in the application. Role still appears
-- only when that company's category-role tracking setting is on.
-- Existing allow_hang_dry values are left untouched.
--
-- Rollback does not drop these columns. Redeploy the previous application.
-- That build reads and writes named columns, so the extra columns and any
-- saved permission or clock-in values remain in place.

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'allow_scan_chronology'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_scan_chronology TINYINT(1) NOT NULL DEFAULT 0'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'allow_machines'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_machines TINYINT(1) NOT NULL DEFAULT 0'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'allow_report_issue'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_report_issue TINYINT(1) NOT NULL DEFAULT 0'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'allow_ops_dashboard'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_ops_dashboard TINYINT(1) NOT NULL DEFAULT 0'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'allow_payroll'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_payroll TINYINT(1) NOT NULL DEFAULT 0'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;

SET @ddl := (
  SELECT IF(
    EXISTS (
      SELECT 1 FROM information_schema.COLUMNS
      WHERE TABLE_SCHEMA = DATABASE()
        AND TABLE_NAME = 'employee_mobile_pin_access'
        AND COLUMN_NAME = 'clock_in_required_json'
    ),
    'SELECT 1',
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN clock_in_required_json JSON NULL'
  )
);
PREPARE pin_stmt FROM @ddl;
EXECUTE pin_stmt;
DEALLOCATE PREPARE pin_stmt;
