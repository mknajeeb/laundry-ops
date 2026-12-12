-- Mobile PIN attendance columns. Do not run until this release is approved.
--
-- Backward compatible: new grant columns default to 0, so nobody gains
-- Dashboard, Payroll, or any other permission from this statement.
-- clock_in_required_json stays NULL. NULL means the production defaults:
-- Role and Take a Break require an open shift, and every other mobile
-- feature does not. Take a Break cannot be turned off in the application.
-- An open break remains an open shift.
--
-- Rollback:
--   ALTER TABLE employee_mobile_pin_access
--     DROP COLUMN allow_ops_dashboard,
--     DROP COLUMN allow_payroll,
--     DROP COLUMN clock_in_required_json;

ALTER TABLE employee_mobile_pin_access
  ADD COLUMN allow_ops_dashboard TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN allow_payroll TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN clock_in_required_json JSON NULL;
