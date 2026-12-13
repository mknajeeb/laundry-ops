-- Additive, idempotent Planner role metadata. Apply explicitly before using
-- Scheduling Role Maintenance. No data backfill or attendance/access changes.
-- Existing schedule codes remain in the weekly-schedule registry.
CREATE TABLE IF NOT EXISTS ops_planner_scheduling_roles (
  organization_id INT NOT NULL,
  code VARCHAR(40) NOT NULL,
  name VARCHAR(64) NULL,
  short_code CHAR(3) NULL,
  color CHAR(7) NULL,
  display_order INT NULL,
  active TINYINT(1) NULL,
  PRIMARY KEY (organization_id, code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
