-- Internal Rinse reporting adjustments and publication state.
-- These rows do not change approved productivity, internal rates, or payroll.
-- External Rinse access stays disabled until management confirms the reporting agreement.

CREATE TABLE IF NOT EXISTS rinse_reporting_adjustments (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  business_date_et DATE NOT NULL,
  employee_user_id INT NULL,
  percent DECIMAL(8,4) NOT NULL,
  reason VARCHAR(255) NOT NULL,
  actor_user_id INT NULL,
  actor_name VARCHAR(120) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reversed_at DATETIME NULL,
  reversed_by INT NULL,
  reversal_reason VARCHAR(255) NULL,
  KEY idx_rinse_reporting_adj (organization_id, business_date_et, reversed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS rinse_reporting_publications (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  business_date_et DATE NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'draft',
  preview_json JSON NULL,
  exception_count INT NOT NULL DEFAULT 0,
  reason VARCHAR(255) NULL,
  actor_user_id INT NULL,
  actor_name VARCHAR(120) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_rinse_reporting_pub (organization_id, business_date_et)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS rinse_reporting_publication_events (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  business_date_et DATE NOT NULL,
  publication_id BIGINT NOT NULL,
  action VARCHAR(32) NOT NULL,
  previous_status VARCHAR(20) NULL,
  new_status VARCHAR(20) NOT NULL,
  reason VARCHAR(255) NULL,
  actor_user_id INT NULL,
  actor_name VARCHAR(120) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_rinse_reporting_pub_events (organization_id, business_date_et)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
