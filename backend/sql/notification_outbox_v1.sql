-- Durable notification events and the in-app inbox.
-- Superseded by backend/sql/notification_infra_v2.sql for new installs.
-- Datetime values written by the application are naive UTC.
-- Creating these tables does not start the worker and does not send a broadcast.
-- Do not drop these tables to roll back. Turn NOTIFICATION_OUTBOX_DISPATCH off.

CREATE TABLE IF NOT EXISTS notification_outbox (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  module_key VARCHAR(64) NOT NULL,
  event_key VARCHAR(64) NOT NULL,
  idempotency_key VARCHAR(128) NOT NULL,
  title VARCHAR(255) NOT NULL,
  body VARCHAR(2000) NOT NULL,
  payload_json JSON NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'pending',
  attempt_count INT NOT NULL DEFAULT 0,
  next_attempt_at DATETIME NOT NULL,
  last_error VARCHAR(500) NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_notification_outbox_idem (organization_id, idempotency_key),
  KEY idx_notification_outbox_due (status, next_attempt_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notification_inbox (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  user_id INT NOT NULL,
  outbox_id BIGINT NOT NULL,
  title VARCHAR(255) NOT NULL,
  body VARCHAR(2000) NOT NULL,
  deep_link VARCHAR(500) NULL,
  read_at DATETIME NULL,
  opened_at DATETIME NULL,
  created_at DATETIME NOT NULL,
  UNIQUE KEY uq_notification_inbox_user (outbox_id, user_id),
  KEY idx_notification_inbox_user (organization_id, user_id, read_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Run once. Ignore duplicate-column errors on a second run.
-- ALTER TABLE push_device_registrations
--   ADD COLUMN device_class VARCHAR(32) NULL AFTER installation_id;
