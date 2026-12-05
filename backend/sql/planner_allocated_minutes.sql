-- Planner completion: persist allocated minutes.
-- NULL means the assignment never stored a duration. Do not backfill historical rows.
-- The planner also adds this column when ensure_responsibilities_table runs.
-- Apply on the application database only after this branch is approved for release.

ALTER TABLE planned_weekly_schedule_responsibilities
  ADD COLUMN estimated_minutes INT NULL DEFAULT NULL;
