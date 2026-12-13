-- Attendance role customers v1.
-- Apply this file yourself. Clock-in, the selection tree, and the settings
-- save do not create or alter these tables.
--
-- Additive and repeatable. It does not change shift_job_segments, payroll
-- classifications, historical attendance, or any organization setting.
-- Category & Role Tracking stays off until
-- system_settings.category_role_tracking_enabled is set for that organization.
-- A missing setting stays off.
--
-- category_id on the link is optional. NULL means the customer is offered
-- for that role under every work type. A value limits it to one work type.
--
-- Rollback does not drop these tables. They hold customer names and the
-- historical choice recorded beside a segment. To turn the feature off,
-- leave category_role_tracking_enabled unset or set it to 0 for that
-- organization. Removing the application code does not require a schema
-- change. Do not drop attendance_role_customers,
-- attendance_role_customer_roles, or shift_role_customer_choices.

SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS attendance_role_customers (
  id INT NOT NULL AUTO_INCREMENT,
  organization_id INT NOT NULL,
  code VARCHAR(40) NOT NULL,
  name VARCHAR(80) NOT NULL,
  logo_url VARCHAR(255) NULL,
  active TINYINT NOT NULL DEFAULT 1,
  display_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_att_customer_org_code (organization_id, code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS attendance_role_customer_roles (
  id INT NOT NULL AUTO_INCREMENT,
  organization_id INT NOT NULL,
  customer_id INT NOT NULL,
  role_id INT NOT NULL,
  category_id INT NULL,
  active TINYINT NOT NULL DEFAULT 1,
  display_order INT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uq_att_customer_role_category (organization_id, customer_id, role_id, category_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS shift_role_customer_choices (
  id INT NOT NULL AUTO_INCREMENT,
  organization_id INT NOT NULL,
  segment_id INT NOT NULL,
  customer_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_att_choice_segment (organization_id, segment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

SET @has_links := (
  SELECT COUNT(*) FROM information_schema.TABLES
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'attendance_role_customer_roles'
);
SET @has_category := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'attendance_role_customer_roles'
    AND COLUMN_NAME = 'category_id'
);
SET @add_category := IF(
  @has_links = 1 AND @has_category = 0,
  'ALTER TABLE attendance_role_customer_roles ADD COLUMN category_id INT NULL AFTER role_id',
  'SELECT 1'
);
PREPARE stmt FROM @add_category;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @has_old_key := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'attendance_role_customer_roles'
    AND INDEX_NAME = 'uq_att_customer_role'
);
SET @drop_old_key := IF(
  @has_old_key > 0,
  'ALTER TABLE attendance_role_customer_roles DROP INDEX uq_att_customer_role',
  'SELECT 1'
);
PREPARE stmt FROM @drop_old_key;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @has_new_key := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'attendance_role_customer_roles'
    AND INDEX_NAME = 'uq_att_customer_role_category'
);
SET @add_new_key := IF(
  @has_new_key = 0,
  'ALTER TABLE attendance_role_customer_roles ADD UNIQUE KEY uq_att_customer_role_category (organization_id, customer_id, role_id, category_id)',
  'SELECT 1'
);
PREPARE stmt FROM @add_new_key;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
