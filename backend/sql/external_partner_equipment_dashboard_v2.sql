-- View-only authorization windows. No role, entitlement, configuration or
-- Recording Equipment register/ledger rows are changed by this migration.
CREATE TABLE IF NOT EXISTS external_partner_equipment_dashboard_windows (
  organization_id INT NOT NULL,
  partner_key VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  viewer_user_id BIGINT UNSIGNED NOT NULL,
  phone_number TINYINT UNSIGNED NOT NULL,
  shared_at DATETIME(6) NOT NULL COMMENT 'UTC; opening of this uninterrupted viewer/phone grant',
  PRIMARY KEY (organization_id, partner_key, viewer_user_id, phone_number),
  CONSTRAINT chk_partner_dashboard_phone CHECK (phone_number BETWEEN 1 AND 20)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
