-- Notification infrastructure v2.
-- Additive and safe to re-run. Does not drop notification_outbox or notification_inbox.
-- Datetime columns are naive UTC. The application converts them to America/New_York for display.
-- Applying this file does not start the worker and does not send a broadcast.
-- Dispatch stays off until NOTIFICATION_OUTBOX_DISPATCH=1.
-- The worker stays off until NOTIFICATION_OUTBOX_WORKER=1.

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

CREATE TABLE IF NOT EXISTS notification_deliveries (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  outbox_id BIGINT NOT NULL,
  user_id INT NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'pending',
  attempt_count INT NOT NULL DEFAULT 0,
  provider_notification_id VARCHAR(64) NULL,
  idempotency_key VARCHAR(128) NULL,
  claim_owner VARCHAR(64) NULL,
  claimed_at DATETIME NULL,
  last_error VARCHAR(500) NULL,
  next_attempt_at DATETIME NOT NULL,
  accepted_at DATETIME NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_notification_delivery_recipient (outbox_id, user_id),
  KEY idx_notification_delivery_due (status, next_attempt_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS notification_worker_heartbeats (
  worker_id VARCHAR(64) NOT NULL PRIMARY KEY,
  hostname VARCHAR(128) NULL,
  pid INT NULL,
  status VARCHAR(16) NOT NULL,
  started_at DATETIME NOT NULL,
  last_heartbeat_at DATETIME NOT NULL,
  last_error VARCHAR(500) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- device_class and detail_suppressed are added by backend/notification_schema.py
-- when push_device_registrations already exists. A second run does not add them again.
-- A NULL device_class stays with its current owner until that owner or an
-- administrator classifies it. It is not treated as a shared phone.
