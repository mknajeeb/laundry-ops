-- Apply after Recording Equipment v2 and before configuring a dedicated partner pool.
-- No seed, history backfill, account grants, or pool changes.
CREATE TABLE IF NOT EXISTS external_partner_equipment_collections (
  assignment_id BIGINT UNSIGNED NOT NULL,
  organization_id INT NOT NULL,
  customer_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  public_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (assignment_id),
  UNIQUE KEY uq_partner_equipment_public_id (public_id),
  KEY ix_partner_equipment_history (organization_id, customer_key, assignment_id),
  CONSTRAINT fk_partner_equipment_assignment FOREIGN KEY (assignment_id)
    REFERENCES recording_equipment_assignments (id)
) ENGINE=InnoDB;
