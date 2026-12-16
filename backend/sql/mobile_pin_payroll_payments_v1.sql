-- W8. Schema only: no employee grants, clock requirements, or entitlements change.
-- Apply after mobile_pin_schema_migration.sql. Safe to rerun after partial DDL.
SET @ddl := IF(
  EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'employee_mobile_pin_access'
      AND COLUMN_NAME = 'allow_payroll_details'
  ),
  'SELECT 1',
  'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_payroll_details TINYINT(1) NOT NULL DEFAULT 0'
);
PREPARE pin_payroll_stmt FROM @ddl;
EXECUTE pin_payroll_stmt;
DEALLOCATE PREPARE pin_payroll_stmt;

SET @ddl := IF(
  EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'employee_mobile_pin_access'
      AND COLUMN_NAME = 'allow_payroll_payment'
  ),
  'SELECT 1',
  'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_payroll_payment TINYINT(1) NOT NULL DEFAULT 0'
);
PREPARE pin_payroll_stmt FROM @ddl;
EXECUTE pin_payroll_stmt;
DEALLOCATE PREPARE pin_payroll_stmt;
