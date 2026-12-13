-- External Partner Access schema and permission catalog only.
-- No configuration, role assignments, role grants, or tenant entitlements are seeded.
CREATE TABLE IF NOT EXISTS external_partner_access_configs (
  organization_id INT NOT NULL,
  partner_key VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  config_json JSON NOT NULL,
  version BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (organization_id, partner_key),
  CONSTRAINT chk_external_partner_access_version CHECK (version > 0),
  CONSTRAINT fk_external_partner_access_company FOREIGN KEY (organization_id)
    REFERENCES organizations (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS external_partner_access_audit (
  organization_id INT NOT NULL,
  partner_key VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  version BIGINT UNSIGNED NOT NULL,
  actor_user_id BIGINT UNSIGNED NOT NULL,
  actor_name VARCHAR(255) NOT NULL,
  changed_at DATETIME(6) NOT NULL COMMENT 'UTC',
  previous_json JSON NOT NULL,
  current_json JSON NOT NULL,
  PRIMARY KEY (organization_id, partner_key, version),
  CONSTRAINT fk_external_partner_access_audit_config FOREIGN KEY (organization_id, partner_key)
    REFERENCES external_partner_access_configs (organization_id, partner_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT IGNORE INTO permissions (perm_key, description) VALUES
  ('recording_equipment.partner.status.view', 'View only external-partner scoped recording equipment');
