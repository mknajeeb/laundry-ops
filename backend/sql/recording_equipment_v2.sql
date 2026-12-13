-- Apply after recording_equipment_v1.sql. Catalog definitions only: never
-- populate role_permissions or use the legacy bulk ADMIN grant script.
CREATE TABLE IF NOT EXISTS recording_equipment_register (
  organization_id INT NOT NULL,
  phone_number TINYINT UNSIGNED NOT NULL,
  recording_username VARCHAR(191) NULL,
  serial_number VARCHAR(191) NULL,
  active TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (organization_id, phone_number),
  CONSTRAINT chk_recording_register_phone CHECK (phone_number BETWEEN 1 AND 20),
  UNIQUE KEY uq_recording_register_username (organization_id, recording_username),
  UNIQUE KEY uq_recording_register_serial (organization_id, serial_number)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_as_ci;

-- A NULL snapshot means that value was not recorded at collection. Never
-- backfill old assignments from the current register: that would invent history.
SET @recording_equipment_v2_additions = (
  SELECT GROUP_CONCAT(CONCAT('ADD COLUMN ', wanted.name, ' ', wanted.definition)
                     ORDER BY wanted.name SEPARATOR ', ')
  FROM (
    SELECT 'recording_username' AS name, 'VARCHAR(191) NULL' AS definition
    UNION ALL SELECT 'serial_number', 'VARCHAR(191) NULL'
    UNION ALL SELECT 'returned_by_user_id', 'INT NULL'
    UNION ALL SELECT 'returned_by_name', 'VARCHAR(255) NULL'
    UNION ALL SELECT 'return_reason', 'VARCHAR(500) NULL'
  ) wanted
  WHERE NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'recording_equipment_assignments'
      AND COLUMN_NAME = wanted.name
  )
);
SET @recording_equipment_v2_ddl = IF(
  @recording_equipment_v2_additions IS NULL, 'SELECT 1',
  CONCAT('ALTER TABLE recording_equipment_assignments ', @recording_equipment_v2_additions)
);
PREPARE recording_equipment_v2_stmt FROM @recording_equipment_v2_ddl;
EXECUTE recording_equipment_v2_stmt;
DEALLOCATE PREPARE recording_equipment_v2_stmt;

INSERT IGNORE INTO permissions (perm_key, description) VALUES
  ('recording_equipment.status.view', 'View recording equipment status and assignment history'),
  ('recording_equipment.returns.record', 'Record exceptional recording equipment returns'),
  ('recording_equipment.register.manage', 'Maintain the recording equipment register');
