-- Persistent push devices. One row per OneSignal subscription.
-- Timestamps are America/New_York wall time.
-- Does not store credentials, push tokens, or device names.
-- Run before relying on the device registry. Safe to re-run.

CREATE TABLE IF NOT EXISTS push_device_registrations (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  user_id INT NOT NULL,
  external_id VARCHAR(64) NOT NULL,
  subscription_id VARCHAR(64) NOT NULL,
  installation_id VARCHAR(64) NULL,
  platform VARCHAR(16) NOT NULL,
  permission_state VARCHAR(16) NULL,
  opted_in TINYINT(1) NOT NULL DEFAULT 0,
  provider_sync VARCHAR(16) NOT NULL DEFAULT 'unconfirmed',
  status VARCHAR(16) NOT NULL DEFAULT 'active',
  relink_blocked TINYINT(1) NOT NULL DEFAULT 0,
  registered_at DATETIME NOT NULL,
  last_verified_at DATETIME NOT NULL,
  revoked_at DATETIME NULL,
  revocation_reason VARCHAR(64) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_push_device_subscription (subscription_id),
  KEY idx_push_device_user (organization_id, user_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS push_device_registration_events (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  user_id INT NULL,
  subscription_id VARCHAR(64) NOT NULL,
  action VARCHAR(32) NOT NULL,
  reason VARCHAR(64) NULL,
  actor_user_id INT NULL,
  created_at DATETIME NOT NULL,
  KEY idx_push_device_evt (organization_id, user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
