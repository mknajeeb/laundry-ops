-- Inventory schema shape verified on a disposable database.
-- This file is the target shape. Do not replay these CREATE statements on a
-- database that already has inventory tables.
--
-- Deploy procedure (schema only, no catalog data):
--   1. Point the app at the target database.
--   2. From the release commit, run:
--        python3 -c "from backend.scripts.inventory_v2_schema import apply; apply()"
--   3. Confirm the command prints schema_ready and does not print catalog_applied.
-- Catalog rows change only when an administrator uses Settings → Apply catalog.
--
-- Rollback:
--   Application: deploy the previous release commit. Deleting the inventory-v2
--   branch is not a rollback.
--   Schema: new columns and tables are additive. The previous application ignores
--   them. Do not DROP columns or tables after any stock movement, receipt,
--   adjustment, or reimbursement has been written.
--   Catalog: restoring renamed items requires the pre-apply snapshot of
--   inventory_items and inventory_categories. Clearing catalog_v3_applied lets
--   Apply catalog run again; it does not undo a rename or a balance.
--   Stock already received stays in inventory_adjustments. Reverse it with an
--   authorized adjustment, not by deleting rows.


/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_categories` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `name` varchar(100) NOT NULL,
  `sort_order` int NOT NULL DEFAULT '0',
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  `short_label` varchar(40) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_inv_cat_org_name` (`organization_id`,`name`),
  KEY `idx_inv_cat_org_sort` (`organization_id`,`is_active`,`sort_order`)
) ENGINE=InnoDB AUTO_INCREMENT=31 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_vendors` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `name` varchar(150) NOT NULL,
  `phone` varchar(50) DEFAULT NULL,
  `email` varchar(150) DEFAULT NULL,
  `payment_method` varchar(80) DEFAULT NULL,
  `notes` varchar(500) DEFAULT NULL,
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  `website` varchar(255) DEFAULT NULL,
  `default_lead_time_days` int DEFAULT NULL,
  `payment_terms` varchar(120) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_inv_vendor_org_name` (`organization_id`,`name`),
  KEY `idx_inv_vendor_org_active` (`organization_id`,`is_active`)
) ENGINE=InnoDB AUTO_INCREMENT=11 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_items` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `item_name` varchar(150) NOT NULL,
  `category` varchar(20) NOT NULL DEFAULT 'SUPPLY',
  `category_id` int DEFAULT NULL,
  `vendor_name` varchar(150) DEFAULT NULL,
  `default_vendor_id` int DEFAULT NULL,
  `unit_label` varchar(50) NOT NULL DEFAULT 'unit',
  `reorder_threshold` decimal(10,2) NOT NULL DEFAULT '0.00',
  `suggested_order_qty` decimal(10,2) NOT NULL DEFAULT '0.00',
  `default_unit_cost` decimal(12,4) NOT NULL DEFAULT '0.0000',
  `on_hand_qty` decimal(10,2) NOT NULL DEFAULT '0.00',
  `track_weekly_check` tinyint(1) NOT NULL DEFAULT '1',
  `track_retail_sale` tinyint(1) NOT NULL DEFAULT '0',
  `active` tinyint(1) NOT NULL DEFAULT '1',
  `notes` varchar(500) DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime DEFAULT NULL,
  `sku` varchar(80) DEFAULT NULL,
  `barcode` varchar(80) DEFAULT NULL,
  `pack_size` decimal(10,2) NOT NULL DEFAULT '1.00',
  `target_stock` decimal(10,2) NOT NULL DEFAULT '0.00',
  `average_unit_cost` decimal(12,4) NOT NULL DEFAULT '0.0000',
  `last_count_date` date DEFAULT NULL,
  `last_purchase_date` date DEFAULT NULL,
  `tracking_mode` varchar(20) NOT NULL DEFAULT 'QUANTITY',
  `status_level` varchar(20) DEFAULT NULL,
  `needs_recount` tinyint(1) NOT NULL DEFAULT '0',
  `last_counted_by` varchar(150) DEFAULT NULL,
  `last_count_at` datetime DEFAULT NULL,
  `inventory_type` varchar(20) NOT NULL DEFAULT 'CONSUMABLE',
  `purchase_unit` varchar(50) DEFAULT NULL,
  `stock_unit` varchar(50) DEFAULT NULL,
  `include_quick_check` tinyint(1) NOT NULL DEFAULT '0',
  `rinse_eligible` tinyint(1) NOT NULL DEFAULT '0',
  `status_low_qty` decimal(10,2) NOT NULL DEFAULT '0.00',
  `status_out_qty` decimal(10,2) NOT NULL DEFAULT '0.00',
  `allow_partial` tinyint(1) NOT NULL DEFAULT '0',
  `catalog_status` varchar(20) NOT NULL DEFAULT 'ACTIVE',
  `proposed_vendor` varchar(150) DEFAULT NULL,
  `balance_confirmed` tinyint(1) DEFAULT NULL,
  `company_scope` varchar(20) DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=107 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_item_vendors` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL,
  `item_id` int NOT NULL,
  `vendor_id` int NOT NULL,
  `is_default` tinyint(1) NOT NULL DEFAULT '0',
  `purchase_unit` varchar(50) DEFAULT NULL,
  `pack_size` decimal(10,2) DEFAULT NULL,
  `unit_cost` decimal(12,4) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_inv_item_vendor` (`item_id`,`vendor_id`),
  KEY `idx_inv_iv_org` (`organization_id`,`item_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_stock_checks` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `checked_by_user_id` int DEFAULT NULL,
  `checked_by_name` varchar(150) NOT NULL,
  `check_date` date NOT NULL,
  `status` varchar(20) NOT NULL DEFAULT 'DRAFT',
  `notes` varchar(500) DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `submitted_at` datetime DEFAULT NULL,
  `check_type` varchar(10) NOT NULL DEFAULT 'FULL',
  `items_checked` int DEFAULT NULL,
  `items_low` int DEFAULT NULL,
  `items_out` int DEFAULT NULL,
  `items_to_order` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_inv_sc_org_date` (`organization_id`,`check_date` DESC),
  KEY `idx_inv_sc_org_status` (`organization_id`,`status`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_stock_check_lines` (
  `id` int NOT NULL AUTO_INCREMENT,
  `stock_check_id` int NOT NULL,
  `item_id` int NOT NULL,
  `counted_qty` decimal(10,2) DEFAULT NULL,
  `previous_on_hand` decimal(10,2) NOT NULL DEFAULT '0.00',
  `note` varchar(255) DEFAULT NULL,
  `variance_qty` decimal(10,2) DEFAULT NULL,
  `variance_reason` varchar(50) DEFAULT NULL,
  `status_level` varchar(20) DEFAULT NULL,
  `needs_recount` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  KEY `idx_inv_scl_check` (`stock_check_id`),
  KEY `idx_inv_scl_item` (`item_id`),
  CONSTRAINT `fk_inv_scl_check` FOREIGN KEY (`stock_check_id`) REFERENCES `inventory_stock_checks` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_inv_scl_item` FOREIGN KEY (`item_id`) REFERENCES `inventory_items` (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_orders` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `vendor_id` int DEFAULT NULL,
  `vendor_name` varchar(150) DEFAULT NULL,
  `order_date` date DEFAULT NULL,
  `expected_date` date DEFAULT NULL,
  `received_date` date DEFAULT NULL,
  `status` varchar(20) NOT NULL DEFAULT 'DRAFT',
  `subtotal` decimal(12,2) NOT NULL DEFAULT '0.00',
  `tax` decimal(12,2) NOT NULL DEFAULT '0.00',
  `shipping_charge` decimal(12,2) NOT NULL DEFAULT '0.00',
  `additional_charge` decimal(12,2) NOT NULL DEFAULT '0.00',
  `discount` decimal(12,2) NOT NULL DEFAULT '0.00',
  `grand_total` decimal(12,2) NOT NULL DEFAULT '0.00',
  `ordered_by_user_id` int DEFAULT NULL,
  `ordered_by_name` varchar(150) DEFAULT NULL,
  `received_by_user_id` int DEFAULT NULL,
  `received_by_name` varchar(150) DEFAULT NULL,
  `notes` varchar(500) DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  `vendor_invoice_number` varchar(80) DEFAULT NULL,
  `invoice_date` date DEFAULT NULL,
  `purchase_date` date DEFAULT NULL,
  `internal_number` varchar(40) DEFAULT NULL,
  `idempotency_key` varchar(80) DEFAULT NULL,
  `receipt_status` varchar(30) DEFAULT NULL,
  `vendor_payment_status` varchar(30) NOT NULL DEFAULT 'UNPAID',
  `rinse_status` varchar(30) NOT NULL DEFAULT 'NOT_ELIGIBLE',
  `rinse_claim_amount` decimal(12,2) NOT NULL DEFAULT '0.00',
  `rinse_shared` tinyint(1) NOT NULL DEFAULT '0',
  `rinse_shared_at` datetime DEFAULT NULL,
  `rinse_shared_by` varchar(150) DEFAULT NULL,
  `attachment_json` mediumtext,
  `shared_attachment_json` mediumtext,
  `purchased_by_name` varchar(150) DEFAULT NULL,
  `source_type` varchar(30) NOT NULL DEFAULT 'PURCHASE',
  `rounding_adjustment` decimal(12,2) NOT NULL DEFAULT '0.00',
  `rinse_declined` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_inv_order_idem` (`organization_id`,`idempotency_key`),
  KEY `idx_inv_ord_org_status` (`organization_id`,`status`),
  KEY `idx_inv_ord_org_dates` (`organization_id`,`order_date`,`received_date`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_order_lines` (
  `id` int NOT NULL AUTO_INCREMENT,
  `order_id` int NOT NULL,
  `item_id` int NOT NULL,
  `qty_ordered` decimal(10,2) NOT NULL DEFAULT '0.00',
  `qty_received` decimal(10,2) NOT NULL DEFAULT '0.00',
  `unit_cost` decimal(12,4) NOT NULL DEFAULT '0.0000',
  `line_total` decimal(12,2) NOT NULL DEFAULT '0.00',
  `notes` varchar(255) DEFAULT NULL,
  `pack_size` decimal(10,2) NOT NULL DEFAULT '1.00',
  `purchase_unit` varchar(50) DEFAULT NULL,
  `receiving_organization_id` int DEFAULT NULL,
  `rinse_eligible` tinyint(1) NOT NULL DEFAULT '0',
  `claim_amount` decimal(12,2) NOT NULL DEFAULT '0.00',
  `is_non_stock` tinyint(1) NOT NULL DEFAULT '0',
  `expense_label` varchar(150) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_inv_ol_order` (`order_id`),
  KEY `idx_inv_ol_item` (`item_id`),
  CONSTRAINT `fk_inv_ol_item` FOREIGN KEY (`item_id`) REFERENCES `inventory_items` (`id`),
  CONSTRAINT `fk_inv_ol_order` FOREIGN KEY (`order_id`) REFERENCES `inventory_orders` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_adjustments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL DEFAULT '1',
  `item_id` int NOT NULL,
  `adjustment_type` varchar(30) NOT NULL,
  `qty_change` decimal(10,2) NOT NULL,
  `reason` varchar(255) DEFAULT NULL,
  `reference_type` varchar(30) DEFAULT NULL,
  `reference_id` int DEFAULT NULL,
  `created_by_user_id` int DEFAULT NULL,
  `created_by_name` varchar(150) DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `reason_code` varchar(50) DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_inv_adj_org_item` (`organization_id`,`item_id`),
  KEY `fk_inv_adj_item` (`item_id`),
  CONSTRAINT `fk_inv_adj_item` FOREIGN KEY (`item_id`) REFERENCES `inventory_items` (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=10 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_settings` (
  `organization_id` int NOT NULL DEFAULT '1',
  `setting_key` varchar(100) NOT NULL,
  `setting_value` varchar(255) DEFAULT NULL,
  `updated_by` varchar(100) DEFAULT NULL,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`organization_id`,`setting_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_shopping_overrides` (
  `organization_id` int NOT NULL,
  `item_id` int NOT NULL,
  `purchase_qty` decimal(10,2) DEFAULT NULL,
  `updated_by` varchar(150) DEFAULT NULL,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `vendor_id` int DEFAULT NULL,
  PRIMARY KEY (`organization_id`,`item_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_migration_runs` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL,
  `migration_key` varchar(40) NOT NULL,
  `summary_json` mediumtext,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_inv_mig_org` (`organization_id`,`migration_key`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_rinse_submissions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL,
  `submission_number` varchar(40) NOT NULL,
  `submitted_at` datetime NOT NULL,
  `submitted_by_user_id` int DEFAULT NULL,
  `submitted_by_name` varchar(150) NOT NULL,
  `total_claim` decimal(12,2) NOT NULL DEFAULT '0.00',
  `notes` varchar(500) DEFAULT NULL,
  `attachment_json` mediumtext,
  `status` varchar(20) NOT NULL DEFAULT 'SUBMITTED',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_rinse_sub_num` (`organization_id`,`submission_number`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_rinse_submission_invoices` (
  `id` int NOT NULL AUTO_INCREMENT,
  `submission_id` int NOT NULL,
  `order_id` int NOT NULL,
  `claim_amount` decimal(12,2) NOT NULL DEFAULT '0.00',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_rinse_sub_order` (`submission_id`,`order_id`),
  KEY `idx_rinse_sub_order` (`order_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_rinse_payments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `organization_id` int NOT NULL,
  `payment_date` date NOT NULL,
  `reference` varchar(80) DEFAULT NULL,
  `settlement_reference` varchar(80) DEFAULT NULL,
  `method` varchar(40) NOT NULL,
  `amount` decimal(12,2) NOT NULL,
  `notes` varchar(500) DEFAULT NULL,
  `attachment_json` mediumtext,
  `created_by_user_id` int DEFAULT NULL,
  `created_by_name` varchar(150) DEFAULT NULL,
  `created_at` datetime NOT NULL,
  `reversed_at` datetime DEFAULT NULL,
  `reversal_of_id` int DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `inventory_rinse_allocations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `payment_id` int NOT NULL,
  `order_id` int NOT NULL,
  `amount` decimal(12,2) NOT NULL,
  `created_at` datetime NOT NULL,
  `reversed_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_rinse_alloc_order` (`order_id`),
  KEY `idx_rinse_alloc_payment` (`payment_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

