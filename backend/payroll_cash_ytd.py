"""Contractor cash YTD, separate from W-2 payroll tax statement YTD."""

from contextlib import closing
from decimal import Decimal

from backend.business_time import business_today
from backend.payroll_operations import _money
from backend.payroll_payment_facts import payment_event_day, payment_facts, projected_payment_events


def contractor_cash_ytd_prior(conn, organization_id, user_id, *, year, pay_date,
                              current_batch_id=None, exclude_line_id=None):
    """Include actual signed cash events through the ET cutoff, never payroll estimates."""
    today = business_today()
    cutoff = min(payment_event_day(pay_date) or today, today)
    params = [int(organization_id), int(user_id)]
    exclude_sql = ""
    if exclude_line_id is not None:
        exclude_sql = " AND pbl.id <> %s"
        params.append(int(exclude_line_id))
    with closing(conn.cursor(dictionary=True)) as cursor:
        cursor.execute(
            f"""
            SELECT pbl.id, pbl.batch_id, pbl.gross_amount, pbl.total_amount, pbl.payout_details_json,
                   pbl.payment_status, pbl.line_status, pbl.payment_date, pbl.payment_method,
                   pb.status, pb.worker_category, pb.payout_details_finalized_at
            FROM payout_batch_lines pbl
            JOIN payout_batches pb ON pb.id = pbl.batch_id AND pb.organization_id = pbl.organization_id
            WHERE pb.organization_id = %s AND pbl.user_id = %s
              AND pb.worker_category IN ('temp', 'contractor_1099', 'tryout')
              {exclude_sql}
            """,
            tuple(params),
        )
        prior = Decimal("0.00")
        for item in cursor.fetchall() or []:
            facts = payment_facts(item, {**item, "id": item["batch_id"]}, cutoff=cutoff)
            for event in projected_payment_events(facts):
                day = event["payment_date"]
                if day and day.year == int(year) and day <= cutoff:
                    prior += _money(event["amount"])
        return float(prior)
