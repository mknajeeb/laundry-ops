-- Apply after v2 and before deploying reservation-aware application code.
-- Existing register rows remain unassigned/shared. No changes to the ledger.
SET @recording_equipment_v3_additions = (
  SELECT GROUP_CONCAT(CONCAT('ADD COLUMN ', wanted.name, ' ', wanted.definition)
                     ORDER BY wanted.name SEPARATOR ', ')
  FROM (
    SELECT 'assigned_employee_id' AS name, 'INT NULL' AS definition
    UNION ALL SELECT 'fixed_assignment', 'TINYINT(1) NOT NULL DEFAULT 0'
  ) wanted
  WHERE NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'recording_equipment_register'
      AND COLUMN_NAME = wanted.name
  )
);
SET @recording_equipment_v3_ddl = IF(
  @recording_equipment_v3_additions IS NULL, 'SELECT 1',
  CONCAT('ALTER TABLE recording_equipment_register ', @recording_equipment_v3_additions)
);
PREPARE recording_equipment_v3_stmt FROM @recording_equipment_v3_ddl;
EXECUTE recording_equipment_v3_stmt;
DEALLOCATE PREPARE recording_equipment_v3_stmt;

-- Deliberately keep historical IDs and names even if a People account is
-- deactivated or removed. No cascading changes from the employee directory.
CREATE TABLE IF NOT EXISTS recording_equipment_reservation_audit (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  organization_id INT NOT NULL,
  phone_number TINYINT UNSIGNED NOT NULL,
  changed_at DATETIME(6) NOT NULL COMMENT 'UTC',
  changed_by_user_id INT NOT NULL,
  changed_by_name VARCHAR(255) NOT NULL,
  previous_employee_id INT NULL,
  previous_employee_name VARCHAR(255) NULL,
  previous_fixed_assignment TINYINT(1) NOT NULL,
  assigned_employee_id INT NULL,
  assigned_employee_name VARCHAR(255) NULL,
  fixed_assignment TINYINT(1) NOT NULL,
  PRIMARY KEY (id),
  KEY ix_recording_reservation_audit_phone (organization_id, phone_number, id),
  CONSTRAINT chk_recording_reservation_phone CHECK (phone_number BETWEEN 1 AND 20)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
