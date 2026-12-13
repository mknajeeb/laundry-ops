-- Additive, repeatable. Does not write tenant configuration or attendance history.
-- Leave these nullable columns in place if application code is rolled back.
SET @ddl = IF(EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
  AND table_name='ta_task_categories' AND column_name='picker_group'),
  'SELECT 1', 'ALTER TABLE ta_task_categories ADD COLUMN picker_group VARCHAR(128) NULL');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @ddl = IF(EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
  AND table_name='ta_task_categories' AND column_name='picker_logo_url'),
  'SELECT 1', 'ALTER TABLE ta_task_categories ADD COLUMN picker_logo_url VARCHAR(255) NULL');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @ddl = IF(EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
  AND table_name='ta_task_roles' AND column_name='picker_label'),
  'SELECT 1', 'ALTER TABLE ta_task_roles ADD COLUMN picker_label VARCHAR(128) NULL');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
