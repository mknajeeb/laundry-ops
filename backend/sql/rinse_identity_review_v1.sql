-- Management review of unmatched Rinse scan names.
-- This is not an employee registry. Confirmed employee links stay in rinse_folding_user_map.

CREATE TABLE IF NOT EXISTS rinse_identity_reviews (
  id INT AUTO_INCREMENT PRIMARY KEY,
  organization_id INT NOT NULL,
  rinse_user_name VARCHAR(255) NOT NULL,
  classification VARCHAR(32) NOT NULL DEFAULT 'unresolved',
  notes VARCHAR(500) NULL,
  reviewed_by INT NULL,
  reviewed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_rinse_identity_review (organization_id, rinse_user_name),
  KEY idx_rinse_identity_review_org (organization_id, classification)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
