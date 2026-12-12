-- Planner attendance-task storage v1.
-- Apply this file yourself. It is additive, repeatable, and changes no rows.
--
-- Weekly frequency and ongoing tasks are values inside the existing
-- recurrence JSON on weekly_schedule_roles. There is no new column and no
-- maximum weekly completion count.
--
-- A shift without a fixed end uses the existing end_time and break_slots
-- columns. end_time stays equal to start_time and is not a duration.
-- break_slots includes {"flexible_end": true}. Confirmed hours skip that
-- shift. Attendance and payroll pay math are not changed by this file.
--
-- planner_shift_end_default is a key inside the existing
-- weekly_schedule_display_settings JSON. A missing key means fixed for every
-- company. This file does not set that key and does not rewrite schedules.
--
-- Applying this file twice is a no-op.
-- Rollback: there is no schema object to drop. Leave saved JSON as it is.
-- A later release can ignore cadence and flexible_end and still read the
-- older weekday rules and fixed shifts.

SET NAMES utf8mb4;

SELECT 1;
