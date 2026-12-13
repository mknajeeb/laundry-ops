-- Apply explicitly before enabling Recording Equipment for any company.
-- Schema only: no employee grants, company entitlements, or timeclock writes.
SET @recording_equipment_grant_ddl = (
  SELECT IF(COUNT(*) = 0,
    'ALTER TABLE employee_mobile_pin_access ADD COLUMN allow_recording_equipment TINYINT(1) NOT NULL DEFAULT 0',
    'SELECT 1')
  FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'employee_mobile_pin_access'
    AND COLUMN_NAME = 'allow_recording_equipment'
);
PREPARE recording_equipment_grant_stmt FROM @recording_equipment_grant_ddl;
EXECUTE recording_equipment_grant_stmt;
DEALLOCATE PREPARE recording_equipment_grant_stmt;

CREATE TABLE IF NOT EXISTS recording_equipment_assignments (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  organization_id INT NOT NULL,
  employee_id INT NOT NULL,
  employee_name VARCHAR(255) NOT NULL,
  phone_number TINYINT UNSIGNED NOT NULL,
  request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  collected_at DATETIME(6) NOT NULL COMMENT 'UTC',
  returned_at DATETIME(6) NULL COMMENT 'UTC',
  active_phone TINYINT UNSIGNED GENERATED ALWAYS AS (
    CASE WHEN returned_at IS NULL THEN phone_number END
  ) STORED,
  active_employee INT GENERATED ALWAYS AS (
    CASE WHEN returned_at IS NULL THEN employee_id END
  ) STORED,
  PRIMARY KEY (id),
  CONSTRAINT chk_recording_equipment_phone CHECK (phone_number BETWEEN 1 AND 20),
  UNIQUE KEY uq_recording_equipment_active_phone (organization_id, active_phone),
  UNIQUE KEY uq_recording_equipment_active_employee (organization_id, active_employee),
  UNIQUE KEY uq_recording_equipment_request (organization_id, employee_id, request_id),
  KEY ix_recording_equipment_history (organization_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
