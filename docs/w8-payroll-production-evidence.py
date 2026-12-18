"""Reproduce the W8 production payroll reconciliation (aggregate output only)."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import ssl
import sys
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
import mysql.connector as mysql


HEALTH = "https://laundryops-api-dscucxa8c6dbghd9.centralus-01.azurewebsites.net/health"
REVISION = "d31d464bcad08ee0d67039f08483e4dcd86fd99b"
ORG = {1: "washpro", 3: "veewash"}
ET = ZoneInfo("America/New_York")
CA = "/etc/ssl/cert.pem"
PAID = {"paid", "closed"}
APPROVED = {"hours_reviewed", "sent_to_accountant", "accountant_reviewed", "approved_for_payment"}
PAYABLE = {"contractor_1099", "temp", "tryout"}
TARGET = ("2026-11-16", "2026-11-22")
OBSERVED = (91, 469, Decimal("269037.23"))

BATCH_SQL = """
SELECT id, organization_id, worker_category, pay_period_start, pay_period_end, status,
       worker_count, total_gross_amount, total_adjustments, total_payout_amount,
       paid_at, sent_to_accountant_at, payout_details_finalized_at, official_pay_date,
       accountant_payment_confirmed_at, updated_at, total_approved_hours,
       supplemental_for_user_id IS NOT NULL AS supplemental
FROM payout_batches
WHERE organization_id IN (1, 3)
ORDER BY organization_id, pay_period_start DESC, id DESC
"""

LINE_SQL = """
SELECT l.batch_id, l.worker_category, l.line_status, l.payment_status,
       l.gross_amount, l.total_amount, l.adjustments, l.health_credit_amount,
       l.bonus_tip_amount, l.reimbursement_amount, l.sick_pay_amount, l.net_pay,
       l.payment_date, l.updated_at, l.approved_hours, l.ot_hours, l.source_type, l.line_type,
       ROUND(l.approved_hours * l.rate, 2) AS rounded_regular_wages,
       ROUND(COALESCE(l.ot_hours, 0) * COALESCE(l.ot_rate, 0), 2) AS rounded_ot_wages,
       ROUND((l.approved_hours + COALESCE(l.ot_hours, 0)) * l.rate, 2)
         AS rounded_straight_time_wages,
       NULLIF(TRIM(l.payment_reference), '') IS NOT NULL OR
         COALESCE(NULLIF(TRIM(JSON_UNQUOTE(JSON_EXTRACT(
           l.payout_details_json, '$.payment.reference'))), '') NOT IN ('null'), 0)
         AS reference_present,
       NULLIF(JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.payment.date')), 'null')
         AS json_payment_date,
       NULLIF(JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.payment_recorded')), 'null')
         AS recorded,
       NULLIF(JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.amount_paid')), 'null')
         AS amount_paid,
       NULLIF(JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.amount_withheld')), 'null')
         AS amount_withheld,
       NULLIF(JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.catch_up_withholding')), 'null')
         AS catch_up_withholding,
       JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.paid_full_gross_without_withholding'))
         AS paid_full_gross,
       JSON_UNQUOTE(JSON_EXTRACT(l.payout_details_json, '$.settlement.correction_accounting'))
         AS correction,
       COALESCE(JSON_LENGTH(JSON_EXTRACT(l.payout_details_json, '$.settlement.payment_history')), 0)
         AS history_count
FROM payout_batch_lines l
JOIN payout_batches b ON b.id = l.batch_id AND b.organization_id = l.organization_id
WHERE b.organization_id IN (1, 3)
"""

MOBILE_WORKER_COUNT_SQL = """
SELECT b.organization_id, b.worker_category, COUNT(*) AS line_entries,
       COUNT(DISTINCT b.organization_id, l.user_id) AS distinct_worker_ids,
       COUNT(CASE WHEN l.user_id IS NULL THEN 1 END) AS null_worker_entries,
       COUNT(CASE WHEN l.user_id IS NOT NULL AND u.id IS NULL THEN 1 END) AS unlinked_worker_entries
FROM payout_batch_lines l
JOIN payout_batches b ON b.id = l.batch_id AND b.organization_id = l.organization_id
LEFT JOIN users u ON u.id = l.user_id AND u.organization_id = b.organization_id
WHERE b.organization_id IN (1, 3) AND b.id IN ({placeholders})
GROUP BY b.organization_id, b.worker_category WITH ROLLUP
"""

AUDIT_SQL = """
SELECT b.id AS batch_id, j.event, j.at_utc,
       CASE WHEN j.event = 'payment_recorded_set' AND j.payment_recorded IN ('paid', 'unpaid')
            THEN j.payment_recorded ELSE NULL END AS payment_recorded
FROM payout_batches b
JOIN JSON_TABLE(b.payout_details_audit_json, '$.events[*]'
    COLUMNS(sequence_no FOR ORDINALITY, event VARCHAR(64) PATH '$.event',
            at_utc VARCHAR(32) PATH '$.at',
            payment_recorded VARCHAR(16) PATH '$.new_value' NULL ON ERROR)) j
WHERE b.organization_id IN (1, 3) AND b.worker_category = 'contractor_1099'
  AND b.pay_period_start = %s AND b.pay_period_end = %s
ORDER BY b.id, j.sequence_no
"""

SOURCE_SQL = """
SELECT TABLE_NAME AS table_name
FROM information_schema.TABLES
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME REGEXP '(zelle|bank|transfer|receipt|payment|settlement)'
ORDER BY TABLE_NAME
"""

INTEGRITY_SQL = """
SELECT l.organization_id AS line_org, b.organization_id AS batch_org, COUNT(*) AS line_count
FROM payout_batch_lines l LEFT JOIN payout_batches b ON b.id = l.batch_id
WHERE (l.organization_id IN (1, 3) OR b.organization_id IN (1, 3))
  AND (b.id IS NULL OR NOT (l.organization_id <=> b.organization_id))
GROUP BY l.organization_id, b.organization_id
"""

LEGACY_SQL = """
SELECT u.organization_id, COUNT(*) AS rows_in_legacy_payroll_payments
FROM payroll_payments p
JOIN users u ON u.id = p.user_id
WHERE u.organization_id IN (1, 3)
GROUP BY u.organization_id
"""

TARGET_LEGACY_SQL = """
SELECT b.organization_id, b.id AS batch_id, COUNT(DISTINCT p.id) AS legacy_rows_for_batch_workers,
       COUNT(DISTINCT CASE WHEN p.paid_date = b.official_pay_date THEN p.id END)
         AS legacy_rows_matching_official_pay_date
FROM payout_batches b
JOIN payout_batch_lines l ON l.batch_id = b.id AND l.organization_id = b.organization_id
JOIN users u ON u.id = l.user_id AND u.organization_id = b.organization_id
LEFT JOIN payroll_payments p ON p.user_id = u.id
WHERE b.organization_id IN (1, 3) AND b.worker_category = 'contractor_1099'
  AND b.pay_period_start = %s AND b.pay_period_end = %s
GROUP BY b.organization_id, b.id
"""

CONTRACTOR_SUMMARY_SQL = """
SELECT organization_id, COUNT(*) AS summary_rows,
       COUNT(CASE WHEN source_clock_batch_id IS NOT NULL THEN 1 END) AS batch_linked,
       COUNT(CASE WHEN NULLIF(TRIM(payment_reference), '') IS NOT NULL THEN 1 END) AS reference_present,
       COUNT(CASE WHEN pay_period_start = %s AND pay_period_end = %s THEN 1 END) AS target_period_rows,
       COUNT(CASE WHEN source_clock_batch_id = b.id THEN 1 END) AS target_batch_linked
FROM contractor_payment_summaries s
LEFT JOIN (
    SELECT id, organization_id AS batch_org FROM payout_batches
    WHERE organization_id IN (1, 3) AND worker_category = 'contractor_1099'
      AND pay_period_start = %s AND pay_period_end = %s
) b ON b.batch_org = s.organization_id AND b.id = s.source_clock_batch_id
WHERE s.organization_id IN (1, 3)
GROUP BY organization_id
"""


def emit(label, result):
    print(label, json.dumps(result, default=str, sort_keys=True))


def utc_to_et(stamp):
    if not stamp:
        return None
    if isinstance(stamp, str):
        stamp = datetime.fromisoformat(stamp)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S ET")


def health(expected):
    request = Request(HEALTH, headers={"Cache-Control": "no-cache"})
    with urlopen(request, timeout=20, context=ssl.create_default_context(cafile=CA)) as response:
        result = json.load(response)
    keys = ("artifact_revision", "build_revision", "runtime_revision", "source_revision", "expected_revision")
    if (result.get("status") != "ok" or result.get("revision_stamp_agreement") is not True
            or any(result.get(key) != expected for key in keys)):
        raise RuntimeError("Live production API revision attestation did not match")
    emit("api", {"revision": expected, "observed_et": utc_to_et(datetime.now(timezone.utc))})


def connect(config):
    # Same Azure MySQL route and TLS settings as the W1 production release helper.
    cfg = dotenv_values(config, interpolate=False)
    host = cfg["MYSQL_HOST"]
    if not host or not host.lower().rstrip(".").endswith(".mysql.database.azure.com"):
        raise RuntimeError("The W1 production Azure MySQL route is required")
    return mysql.connect(
        host=host, port=int(cfg.get("MYSQL_PORT") or 3306),
        user=cfg["MYSQL_USER"], password=cfg["MYSQL_PASSWORD"], database=cfg["MYSQL_DATABASE"],
        autocommit=False, connection_timeout=10, time_zone="+00:00",
        ssl_verify_cert=True, ssl_verify_identity=True, ssl_ca=CA,
    )


def rows(conn, sql, args=()):
    if not sql.lstrip().startswith("SELECT ") or ";" in sql:
        raise RuntimeError("Only one fixed SELECT statement is allowed")
    with conn.cursor(dictionary=True, buffered=True) as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def money(value):
    return Decimal(str(value)) if value is not None else Decimal(0)


def display_status(batch):
    # c83d57e4: backend/payroll_status_display.py
    status = batch["status"]
    cat = batch["worker_category"]
    if status in PAID:
        return "paid"
    if status == "draft":
        return "draft"
    if status in APPROVED or batch["payout_details_finalized_at"]:
        return ("ready_to_pay" if cat in PAYABLE or (cat != "w2" and batch["payout_details_finalized_at"])
                else "ready_for_payroll")
    return "draft"


def line_metrics(batch, lines):
    out = Counter()
    matrix = Counter()
    for line in lines:
        rs = (line["recorded"] or "").strip().lower()
        ps = (line["payment_status"] or "").strip().lower()
        evidence = rs if rs in {"paid", "unpaid"} else ps if ps in {"paid", "unpaid"} else "neither"
        fallback = evidence == "neither" and batch["status"] in PAID
        gross = money(line["gross_amount"])
        total = money(line["total_amount"])
        stored = money(line["amount_paid"])
        recorded_date = bool(line["payment_date"] or line["json_payment_date"])
        out["lines"] += 1
        out["line_gross"] += gross
        out["line_total"] += total
        out["line_category_mismatch"] += line["worker_category"] != batch["worker_category"]
        for key in ("adjustments", "health_credit_amount", "bonus_tip_amount", "reimbursement_amount", "sick_pay_amount"):
            out[key] += money(line[key])
        out["relational_net_sum"] += money(line["net_pay"])
        out["relational_net_present"] += line["net_pay"] is not None
        out["stored_positive_amount"] += stored if stored > 0 else 0
        out["stored_positive_amount_lines"] += stored > 0
        out["stored_positive_above_line_gross"] += stored > gross and stored > 0
        out["stored_positive_above_line_gross_delta"] += stored - gross if stored > gross and stored > 0 else 0
        out["stored_amount_withheld"] += money(line["amount_withheld"])
        out["stored_catch_up_withholding"] += money(line["catch_up_withholding"])
        out["paid_full_gross_flag_lines"] += line["paid_full_gross"] in ("true", "1")
        out["line_ot_hours"] += money(line["ot_hours"])
        out["line_regular_hours"] += money(line["approved_hours"])
        out["rounded_regular_wages"] += money(line["rounded_regular_wages"])
        out["rounded_ot_wages"] += money(line["rounded_ot_wages"])
        out["rounded_straight_time_wages"] += money(line["rounded_straight_time_wages"])
        out["paid_by_batch_fallback_only"] += fallback
        out["api_paid_total_before_corrections"] += total if (evidence == "paid" or fallback) else 0
        out["line_history_present"] += line["history_count"] > 0
        out["correction_lines"] += line["correction"] in ("true", "1")
        out["line_date_present"] += recorded_date
        out["line_reference_present"] += bool(line["reference_present"])
        out["settlement_relational_conflicts"] += rs in {"paid", "unpaid"} and ps in {"paid", "unpaid"} and rs != ps
        out[f"line_{evidence}"] += 1
        if evidence == "paid":
            out["explicit_paid_line_total"] += total
            out["explicit_paid_stored_amount"] += stored
            out["explicit_paid_positive_amount_lines"] += stored > 0
            out["explicit_paid_with_date"] += recorded_date
            out["explicit_paid_with_reference"] += bool(line["reference_present"])
        matrix[(rs or "(absent)", ps or "(absent)", line["line_status"] or "(absent)")] += 1
    return out, matrix


def record(batch, lines):
    rows_total, matrix = line_metrics(batch, lines)
    gross = money(batch["total_gross_amount"])
    payout = money(batch["total_payout_amount"])
    batch_metrics = Counter(
        batches=1, employees=batch["worker_count"], gross=gross, payout=payout, delta=payout - gross,
        batch_adjustments=money(batch["total_adjustments"]),
        batch_gross_minus_lines=gross - rows_total["line_gross"],
        batch_payout_minus_lines=payout - rows_total["line_total"],
        # Sick pay is already included in W-2 gross; do not subtract it again.
        component_residual=rows_total["line_total"] - rows_total["line_gross"]
        - sum(rows_total[k] for k in ("adjustments", "health_credit_amount", "bonus_tip_amount", "reimbursement_amount")),
        batch_count_mismatch=int(batch["worker_count"] != rows_total["lines"]),
        batch_gross_mismatch=int(gross != rows_total["line_gross"]),
        batch_payout_mismatch=int(payout != rows_total["line_total"]),
        batch_adjustments_mismatch=int(money(batch["total_adjustments"]) != rows_total["adjustments"]),
        paid_stamp=int(bool(batch["paid_at"])),
        sent_only_stamp=int(not batch["paid_at"] and bool(batch["sent_to_accountant_at"])),
        paid_header=int(batch["status"] in PAID),
        finalized=int(bool(batch["payout_details_finalized_at"])),
        supplemental=int(bool(batch["supplemental"])),
        all_lines_explicitly_paid=int(bool(lines) and rows_total["line_paid"] == len(lines)),
    )
    batch_metrics.update(rows_total)
    batch_metrics["all_lines_paid_nonpaid_header"] = int(batch["status"] not in PAID and
                                                        batch_metrics["all_lines_explicitly_paid"])
    batch_metrics["paid_header_without_all_line_paid"] = int(batch["status"] in PAID and
                                                            not batch_metrics["all_lines_explicitly_paid"])
    return batch_metrics, matrix


def inspect(conn):
    identity = rows(conn, "SELECT DATABASE() AS db, @@session.transaction_isolation AS isolation")
    if identity != [{"db": "laundryapp", "isolation": "REPEATABLE-READ"}] or rows(
            conn, "SELECT id, slug FROM organizations WHERE id IN (1, 3) ORDER BY id"
    ) != [{"id": oid, "slug": slug} for oid, slug in ORG.items()]:
        raise RuntimeError("Database or tenant attestation did not match")
    emit("snapshot", {"observed_et": utc_to_et(datetime.now(timezone.utc)), **identity[0]})
    batches = rows(conn, BATCH_SQL)
    emit("tables_with_payment_related_names", [r["table_name"] for r in rows(conn, SOURCE_SQL)])
    emit("line_org_integrity", rows(conn, INTEGRITY_SQL))
    legacy = {row["organization_id"]: row["rows_in_legacy_payroll_payments"] for row in rows(conn, LEGACY_SQL)}
    emit("legacy_payroll_payment_rows_by_company", {slug: legacy.get(oid, 0) for oid, slug in ORG.items()})
    emit("target_legacy_payment_lookup", rows(conn, TARGET_LEGACY_SQL, TARGET))
    emit("contractor_summary_lookup", rows(conn, CONTRACTOR_SUMMARY_SQL, TARGET + TARGET))
    lines_by_batch = defaultdict(list)
    for line in rows(conn, LINE_SQL):
        lines_by_batch[line["batch_id"]].append(line)
    # Reproduce the unrestricted *tenant-scoped* list API cap, applied before UI filters.
    tenant_ranks = Counter()
    summaries = defaultdict(Counter)
    statuses = defaultdict(Counter)
    excluded = defaultdict(Counter)
    affected = defaultdict(list)
    mobile_batch_ids = []
    exceptions = []
    for scope in ("all", "mobile_paid_sent", "mobile_paid_stamp", "mobile_sent_only"):
        for slug in ORG.values():
            for category in ("*", "w2", "contractor_1099", "temp", "tryout"):
                summaries[(scope, slug, category)]["batches"] = 0
    for batch in batches:
        oid, cat, bid = (batch[k] for k in ("organization_id", "worker_category", "id"))
        tenant_ranks[oid] += 1
        lines = lines_by_batch[bid]
        metrics, matrix = record(batch, lines)
        view = display_status(batch)
        mobile = tenant_ranks[oid] <= 100 and view != "draft" and bool(batch["paid_at"] or batch["sent_to_accountant_at"])
        if mobile:
            mobile_batch_ids.append(bid)
        if not mobile:
            if tenant_ranks[oid] > 100:
                reason = "outside_api_list_cap"
            elif view == "draft":
                reason = "draft"
            else:
                reason = "neither_paid_nor_sent_stamp"
            excluded[(ORG[oid], cat, reason)].update(metrics)
        scopes = ["all"] + (["mobile_paid_sent", "mobile_paid_stamp" if batch["paid_at"] else "mobile_sent_only"]
                            if mobile else [])
        for scope in scopes:
            summaries[(scope, ORG[oid], cat)].update(metrics)
            summaries[(scope, ORG[oid], "*")].update(metrics)
            summaries[(scope, "*", "*")].update(metrics)
            statuses[(scope, ORG[oid], cat)][(batch["status"], view)] += 1
        if metrics["all_lines_paid_nonpaid_header"]:
            affected[(oid, cat, "all_lines_paid_nonpaid_header")].append(bid)
        if metrics["batch_gross_mismatch"] or metrics["batch_payout_mismatch"]:
            affected[(oid, cat, "header_amount_drift")].append(bid)
        if (metrics["all_lines_paid_nonpaid_header"] or metrics["paid_header_without_all_line_paid"] or
                metrics["component_residual"] or metrics["batch_count_mismatch"] or
                metrics["batch_gross_mismatch"] or metrics["batch_payout_mismatch"] or
                metrics["batch_adjustments_mismatch"] or metrics["settlement_relational_conflicts"]):
            exceptions.append({"org": oid, "category": cat, "batch": bid, "status": batch["status"],
                               "display": view, "in_mobile_scope": mobile,
                               **{k: metrics[k] for k in ("line_paid", "line_unpaid", "line_neither",
                                  "paid_by_batch_fallback_only", "settlement_relational_conflicts",
                                  "component_residual", "batch_count_mismatch", "batch_gross_minus_lines",
                                  "batch_payout_minus_lines", "batch_adjustments_mismatch")}})
        if metrics["batch_gross_mismatch"] or metrics["batch_payout_mismatch"]:
            emit("header_drift", {
                "batch": bid, "org": oid, "category": cat, "period_end": batch["pay_period_end"],
                "gross": metrics["gross"], "payout": metrics["payout"],
                "line_gross": metrics["line_gross"], "line_total": metrics["line_total"],
                "settlement_paid": metrics["explicit_paid_stored_amount"],
                "gross_delta": metrics["line_gross"] - metrics["gross"],
                "payout_delta": metrics["line_total"] - metrics["payout"],
                "batch_approved_hours": batch["total_approved_hours"],
                "regular_hours": metrics["line_regular_hours"], "ot_hours": metrics["line_ot_hours"],
                "rounded_regular_wages": metrics["rounded_regular_wages"],
                "rounded_ot_wages": metrics["rounded_ot_wages"],
                "rounded_straight_time_wages": metrics["rounded_straight_time_wages"],
                "batch_updated_at_et": utc_to_et(batch["updated_at"]),
                "last_line_updated_at_et": utc_to_et(max(l["updated_at"] for l in lines)),
                "sources": [(*k, n) for k, n in sorted(Counter(
                    (l["source_type"] or "", l["line_type"] or "") for l in lines
                ).items())],
            })
        if cat == "contractor_1099" and tuple(str(batch[k]) for k in ("pay_period_start", "pay_period_end")) == TARGET:
            dates = {key + "_et": utc_to_et(batch[key]) for key in (
                "paid_at", "sent_to_accountant_at", "payout_details_finalized_at", "accountant_payment_confirmed_at")}
            emit("target", {"org": oid, "batch": bid, "status": batch["status"], "display": view,
                            "official_pay_date": batch["official_pay_date"], **dates, **dict(metrics)})
            emit("target_line_status_matrix", [(*k, count) for k, count in sorted(matrix.items())])
            date_counts = Counter((str(l["payment_date"] or ""), l["json_payment_date"] or "") for l in lines)
            emit("target_line_dates", [(*k, count) for k, count in sorted(date_counts.items())])
    for event in rows(conn, AUDIT_SQL, TARGET):
        emit("target_audit", {"batch": event["batch_id"], "event": event["event"],
                              "at_et": utc_to_et(event["at_utc"]),
                              "payment_recorded": event["payment_recorded"]
                              if event["event"] == "payment_recorded_set" else None})
    for (oid, category, issue), batch_ids in sorted(affected.items()):
        emit("affected_batch_ids", {"org": oid, "category": category, "issue": issue,
                                    "batch_ids": sorted(batch_ids)})
    if mobile_batch_ids:
        # Use precisely the already-selected mobile batches and keep worker IDs inside MySQL.
        placeholders = ", ".join(["%s"] * len(mobile_batch_ids))
        counts = rows(conn, MOBILE_WORKER_COUNT_SQL.format(placeholders=placeholders), tuple(mobile_batch_ids))
        emit("mobile_worker_counts", counts)
    else:
        emit("mobile_worker_counts", [])
    for key, metrics in sorted(summaries.items()):
        emit("summary", [*key, dict(metrics)])
    for key, metrics in sorted(excluded.items()):
        emit("mobile_excluded", [*key, {k: metrics[k] for k in ("batches", "employees", "gross", "payout")}])
    for exc in exceptions:
        emit("exception", exc)
    for key, status in sorted(statuses.items()):
        emit("statuses", [*key, [(*k, count) for k, count in sorted(status.items())]])
    for org in (*ORG.values(), "*"):
        vals = summaries[("mobile_paid_sent", org, "*")]
        emit("reported_mobile_match", {"scope": org, "matches": tuple(vals[k] for k in
             ("batches", "employees", "gross")) == OBSERVED})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="Local W1 Azure MySQL dotenv file")
    parser.add_argument("--expected-revision", default=REVISION)
    parser.add_argument("--report-replay", action="store_true", help="Replay candidate reports instead of the baseline audit")
    parser.add_argument("--cutoff-et", type=date.fromisoformat, default=date(2026, 12, 17),
                        help="ET payment cutoff for the reconciliation; defaults to the incident date")
    args = parser.parse_args()
    health(args.expected_revision)
    conn = connect(args.config)
    try:
        # Connector sends SET TRANSACTION ISOLATION LEVEL and START TRANSACTION
        # WITH CONSISTENT SNAPSHOT, READ ONLY. Never call app GETs that can write.
        conn.start_transaction(isolation_level="REPEATABLE READ", readonly=True, consistent_snapshot=True)
        if args.report_replay:
            replay_reports(conn, cutoff=args.cutoff_et)
        else:
            inspect(conn)
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()
    health(args.expected_revision)
    emit("complete", {"transaction": "rolled_back"})


def replay_reports(conn, *, cutoff):
    """Run the candidate read model, and emit only counts and aggregate amounts."""
    import csv
    import io
    from unittest.mock import patch

    from backend.payroll_report import (
        build_payroll_report_csv, build_payroll_report_html, list_report_periods, query_payroll_report,
    )
    from backend.payroll_report_analytics import build_report_analytics

    # No app request, lazy schema migration, open-period estimates or SQL writes.
    # The outer transaction is server-enforced READ ONLY.
    all_batches = rows(conn, BATCH_SQL)
    original_lines = defaultdict(list)
    for line in rows(conn, LINE_SQL):
        original_lines[line["batch_id"]].append(line)
    affected = {
        batch["id"]: batch for batch in all_batches
        if batch["organization_id"] == 3 and batch["status"] not in PAID
        and original_lines[batch["id"]]
        and all((line["recorded"] or line["payment_status"]) == "paid"
                for line in original_lines[batch["id"]])
    }

    def matching(report):
        return [row for row in report["rows"] if row["batch_id"] in affected]

    def ids(lines):
        return {line["line_id"] for line in lines}

    def make(oid=3, **kwargs):
        return query_payroll_report(conn, oid, include_analytics=False,
                                    estimate_open_burden=False, cutoff=cutoff, **kwargs)

    with (
        patch("backend.payroll_operations.ensure_payout_batches_tables", lambda cursor: None),
        patch("backend.payroll_analysis_week_availability.ensure_payroll_analysis_week_availability_schema",
              lambda cursor: None),
        patch("backend.payroll_tax_settings.fetch_payroll_tax_settings", return_value={}),
        patch("backend.payroll_report_analytics.build_period_completeness_map", return_value={}),
    ):
        history = make(report_type="all_history")
        expected = matching(history)
        for bid in affected:
            actual_rows = [line for line in expected if line["batch_id"] == bid]
            source = original_lines[bid]
            assert len(actual_rows) == len(source), f"Line count mismatch in batch {bid}"
            assert all(line["payroll_status_key"] == line["payment_status_key"] == "paid"
                       and not line["outstanding_balance"] for line in actual_rows), f"Status mismatch in batch {bid}"
            assert sum(money(line["amount_paid"]) for line in actual_rows) == sum(
                money(line["amount_paid"]) for line in source
            ), f"Recorded amount mismatch in batch {bid}"
        batch_paid = make(report_type="all_history", payroll_status="paid")
        worker_paid = make(report_type="all_history", payment_status="paid")
        both_paid = make(report_type="all_history", payroll_status="paid", payment_status="paid")
        assert ids(matching(batch_paid)) == ids(matching(worker_paid)) == ids(matching(both_paid)) == ids(expected)
        for status in ("partially_paid", "unpaid"):
            assert not matching(make(report_type="all_history", payment_status=status))
        periods = sorted({(b["pay_period_start"], b["pay_period_end"]) for b in affected.values()})
        period = make(report_type="payroll_period", period_starts=[a for a, _ in periods],
                      period_ends=[b for _, b in periods], payroll_status="paid", payment_status="paid")
        assert ids(matching(period)) == ids(expected)
        picker_periods = {(p["pay_period_start"], p["pay_period_end"]) for p in list_report_periods(conn, 3)}
        assert {(r["pay_period_start"], r["pay_period_end"]) for r in expected} <= picker_periods
        period_analysis = build_report_analytics(conn, 3, detail_rows=matching(period),
                                                report_type="payroll_period", filters=period["filters"])
        assert money(period_analysis["summary"]["amount_paid"]) == sum(
            money(line["amount_paid"]) for line in expected
        )
        months = sorted({(p.year, p.month) for b in affected.values() if (p := b["official_pay_date"])})
        official_rows = []
        for year, month in months:
            official_rows.extend(matching(make(report_type="monthly_paid", year=year, month=month,
                                               payroll_status="paid", payment_status="paid")))
        assert ids(official_rows) == ids([row for row in expected if row["official_pay_date"]])
        days = {day for row in expected for day in row["recorded_payment_dates"]}
        effective_days = {day for row in expected for day in row["individual_payment_dates"]}
        actual = make(report_type="custom_range", date_basis="actual_paid_date", date_from=min(days),
                      date_to=max(days), payroll_status="paid", payment_status="paid")
        actual_rows = matching(actual)
        assert ids(actual_rows) == ids([row for row in expected if row["recorded_payment_dates"]])
        analysis = build_report_analytics(conn, 3, detail_rows=actual_rows, report_type="custom_range",
                                          filters=actual["filters"])
        effective_paid = sum(money(row["effective_paid"]) for row in expected)
        future_recorded = sum(money(row["future_recorded"]) for row in expected)
        assert money(analysis["summary"]["amount_paid"]) == effective_paid
        assert money(analysis["summary"]["future_recorded"]) == future_recorded
        assert analysis["summary"]["actual_payment_date_count"] == len(effective_days)
        if cutoff == date(2026, 12, 17):
            batch_188 = [row for row in expected if row["batch_id"] == 188]
            assert len(batch_188) == 11 and all(
                not row["effective_paid"] and not row["remaining_to_record"]
                and row["future_payment_dates"] == ["2026-12-19"] for row in batch_188
            )
            assert effective_paid == money("50220.60") and future_recorded == money("7211.76")
            assert len(expected) - len(official_rows) == 26 and len(days) == 12
        # Use the same formatters as the authorized export routes. Do not retain output with wage PII.
        export = {**both_paid, "rows": expected, "groups": []}
        csv_rows = list(csv.DictReader(io.StringIO(build_payroll_report_csv(export).decode("utf-8-sig"))))
        assert len(csv_rows) == len(expected)
        assert sum(money(row["Recorded paid (all dates)"]) for row in csv_rows) == effective_paid + future_recorded
        assert sum(money(row["Future recorded"]) for row in csv_rows) == future_recorded
        assert build_payroll_report_html(export).count("class='data-row'") == len(expected)
        washpro = make(1, report_type="all_history")
    emit("candidate_report_replay", {
        "batches": sorted(affected), "paid_entries": len(expected), "pay_period_paid_entries": len(matching(period)),
        "official_date_entries": len(official_rows), "recorded_date_entries": len(actual_rows),
        "payment_cutoff_et": cutoff, "recorded_date_from_et": min(days), "recorded_date_to_et": max(days),
        "distinct_recorded_payment_dates": len(days),
        "distinct_actual_payment_dates": analysis["summary"]["actual_payment_date_count"],
        "effective_paid": effective_paid, "future_recorded": future_recorded,
        "pay_period_analysis_paid": period_analysis["summary"]["amount_paid"],
        "pay_period_weeks_not_published_for_trends": period_analysis["summary"]["unpublished_focus_period_count"],
        "recorded_paid": sum(money(line["amount_paid"]) for line in expected),
        "outstanding": sum(money(line["outstanding_balance"]) for line in expected),
        "csv_entries": len(csv_rows), "pdf_html_detail_entries": len(expected), "washpro_report_entries": washpro["count"],
    })


if __name__ == "__main__":
    try:
        main()
    except mysql.Error as error:
        # Do not expose MySQL endpoint, user, query text or credentials in failures.
        print(f"MySQL error {error.errno} (SQLSTATE {error.sqlstate})", file=sys.stderr)
        sys.exit(1)
