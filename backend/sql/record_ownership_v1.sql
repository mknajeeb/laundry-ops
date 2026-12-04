-- Organization ownership for checkout_log and attendance_events.
--
-- Apply only through backend/scripts/apply_record_ownership.py after that
-- script has written and verified a backup. The application accepts both the
-- old and new shapes, so this runs after the code deploy.
--
-- Backfill sources:
--   checkout_log.organization_id  <- orders_staging, then orders_final
--   attendance_events.organization_id <- users.organization_id
-- Rows that do not match stay NULL. That preserves checkout rows whose order
-- is gone and attendance rows for a deleted employee. Do not guess, delete,
-- or rewrite payroll from those rows.
--
-- Rollback (drops only the new column; other columns are untouched):
--   ALTER TABLE checkout_log DROP FOREIGN KEY fk_checkout_log_organization;
--   ALTER TABLE checkout_log DROP INDEX idx_checkout_log_organization;
--   ALTER TABLE checkout_log DROP COLUMN organization_id;
--   ALTER TABLE attendance_events DROP FOREIGN KEY fk_attendance_events_organization;
--   ALTER TABLE attendance_events DROP INDEX idx_attendance_events_organization;
--   ALTER TABLE attendance_events DROP COLUMN organization_id;

ALTER TABLE checkout_log
  ADD COLUMN organization_id INT NULL,
  ADD INDEX idx_checkout_log_organization (organization_id);

ALTER TABLE attendance_events
  ADD COLUMN organization_id INT NULL,
  ADD INDEX idx_attendance_events_organization (organization_id);

UPDATE checkout_log c
INNER JOIN orders_staging o ON o.id = c.order_id
SET c.organization_id = o.organization_id
WHERE c.organization_id IS NULL
  AND o.organization_id IS NOT NULL;

UPDATE checkout_log c
INNER JOIN orders_final f ON f.id = c.order_id
SET c.organization_id = f.organization_id
WHERE c.organization_id IS NULL
  AND f.organization_id IS NOT NULL;

UPDATE attendance_events a
INNER JOIN users u ON u.id = a.employee_id
SET a.organization_id = u.organization_id
WHERE a.organization_id IS NULL
  AND u.organization_id IS NOT NULL;

ALTER TABLE checkout_log
  ADD CONSTRAINT fk_checkout_log_organization
  FOREIGN KEY (organization_id) REFERENCES organizations(id);

ALTER TABLE attendance_events
  ADD CONSTRAINT fk_attendance_events_organization
  FOREIGN KEY (organization_id) REFERENCES organizations(id);
