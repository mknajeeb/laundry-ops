-- Planner completion: persist allocated minutes.
-- NULL means the assignment never stored a duration. Do not backfill historical rows.
-- Planner page load does not add this column. Run this statement, or
-- backend/scripts/apply_planner_allocated_minutes_migration.py --apply,
-- before starting a Planner revision that reads or writes the column.
-- A second run is a no-op. Existing row values are not updated.
--
-- Rollback, before any duration-only minutes have been saved:
--   ALTER TABLE planned_weekly_schedule_responsibilities DROP COLUMN estimated_minutes;
-- That drop removes only this column. Assignment rows stay.

SET @planner_minutes_exists := (
  SELECT COUNT(*)
  FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'planned_weekly_schedule_responsibilities'
    AND COLUMN_NAME = 'estimated_minutes'
);
SET @planner_minutes_sql := IF(
  @planner_minutes_exists = 0,
  'ALTER TABLE planned_weekly_schedule_responsibilities ADD COLUMN estimated_minutes INT NULL DEFAULT NULL',
  'SELECT 1'
);
PREPARE planner_minutes_stmt FROM @planner_minutes_sql;
EXECUTE planner_minutes_stmt;
DEALLOCATE PREPARE planner_minutes_stmt;
