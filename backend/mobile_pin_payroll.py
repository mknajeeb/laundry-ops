"""Read-only mobile payroll projections over persisted batches and payment facts."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from backend.payroll_operations import _money
from backend.business_time import business_today
from backend.payroll_payment_facts import (
    payment_facts, payment_status_from_summary, public_settlement, summarize_payment_facts,
)
from backend.payroll_status_display import DISPLAY_STATUS_LABELS, compute_display_status
from backend.payroll_worker_categories import CATEGORY_LABELS


@dataclass(frozen=True)
class Scope:
    basis: str
    start: date | None
    end: date | None

    def includes(self, day):
        return day is not None and (not self.start or self.start <= day) and (not self.end or day <= self.end)


def _day(value):
    """Payment/pay-period DATE fields are ET business dates, not system timestamps."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) == 10:
        try:
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
        except ValueError:
            pass
    return None


def parse_scope(args):
    basis = args.get("basis", "period")
    if basis not in ("period", "paid"):
        raise ValueError("basis must be period or paid.")

    def field(name):
        value = args.get(name)
        if value in ("", None):
            return None
        day = _day(value)
        if day is None:
            raise ValueError(f"{name} must be YYYY-MM-DD.")
        return day

    start, end = field("from_date"), field("to_date")
    if start is None and end is None:
        today = business_today()
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)
    if start and end and start > end:
        raise ValueError("from_date must not be after to_date.")
    return Scope(basis, start, end)


# The list does not read worker names, rates, banking, profile, or audit columns.
# Payout JSON is used privately to calculate settlement facts; never serialized wholesale.
BATCH_FIELDS = """
    b.id, b.batch_name, b.worker_category, b.pay_period_start, b.pay_period_end,
    b.status, b.payout_details_finalized_at, b.official_pay_date, b.send_to_accountant,
    b.total_approved_hours, b.total_gross_amount, b.total_payout_amount, b.total_adjustments
"""
LINE_FIELDS = """
    l.id AS line_id, l.user_id, l.gross_amount, l.total_amount, l.payment_status,
    l.payment_date, l.payment_method, l.payment_reference, l.payout_details_json,
    l.line_status, l.approved_hours
"""
APPROVED_SQL = """(
    b.status IN ('hours_reviewed', 'sent_to_accountant', 'accountant_reviewed',
                 'approved_for_payment', 'paid', 'closed')
    OR (b.payout_details_finalized_at IS NOT NULL AND b.status <> 'draft')
) AND b.status NOT IN ('cancelled', 'void', 'voided', 'replaced', 'deleted', 'abandoned')"""


def _selected_batches(cursor, oid, scope=None, *, batch_id=None, detail=False):
    where, params = [f"b.organization_id = %s AND {APPROVED_SQL}"], [oid]
    if batch_id is not None:
        where.append("b.id = %s")
        params.append(batch_id)
    if scope and scope.basis == "period":
        if scope.start:
            where.append("b.pay_period_end >= %s")
            params.append(scope.start)
        if scope.end:
            where.append("b.pay_period_start <= %s")
            params.append(scope.end)
    detail_fields = ", l.worker_name_snapshot" if detail else ""
    cursor.execute(
        f"""
        SELECT {BATCH_FIELDS}, {LINE_FIELDS}{detail_fields}
        FROM payout_batches b
        LEFT JOIN payout_batch_lines l
          ON l.batch_id = b.id AND l.organization_id = b.organization_id
        WHERE {' AND '.join(where)}
        ORDER BY b.pay_period_start DESC, b.id DESC, l.id
        """,
        tuple(params),
    )
    grouped = {}
    for row in cursor:
        group = grouped.setdefault(row["id"], (row, []))
        if row.get("line_id") is not None:
            group[1].append(_line_facts(row, group[0]))
    return grouped.values()


def _line_facts(row, batch):
    fact = payment_facts(row, batch)
    return {
        **fact,
        "id": row["line_id"],
        "worker_key": ("user", row["user_id"]) if row.get("user_id") else ("line", row["line_id"]),
        "worker_name": row.get("worker_name_snapshot"),
        "approved_hours": row.get("approved_hours"),
        "obligation": fact["net"],
        "fully_paid": fact["status"] == "paid",
        "events": [(_day(event.get("payment_date")), _money(event["amount"]), event.get("method"))
                   for event in fact["events"]],
    }


def _cents(value):
    return float(_money(value))


def _tally(entries, scope):
    """Scope Paid money and people to payment events, not whole selected batches."""
    tally = defaultdict(Decimal)
    workers, paid_workers, unpaid_workers = set(), set(), set()
    for batch, lines in entries:
        if scope.basis == "period":
            tally["adjustments"] += _money(batch.get("total_adjustments"))
        for line in lines:
            if line["status"] == "excluded":
                continue
            worker = line["worker_key"]
            matching = [
                event for event in line["events"]
                if scope.basis == "period" or scope.includes(event[0])
            ]
            tally["payment_count"] += len(matching)
            if scope.basis == "paid":
                if matching:
                    tally["payroll_entry_count"] += 1
                    tally["paid_amount"] += sum(event[1] for event in matching)
                    workers.add(worker)
                    paid_workers.add(worker)
                continue
            workers.add(worker)
            tally["payroll_entry_count"] += 1
            tally["approved_hours"] += _money(line["approved_hours"])
            tally["gross_amount"] += line["gross"]
            tally["total_deductions"] += line["deductions"]
            if line["fully_paid"]:
                paid_workers.add(worker)
            elif line["outstanding"]:
                unpaid_workers.add(worker)
            for field in ("paid", "outstanding", "obligation", "overpayment"):
                tally[f"{field}_amount"] += line[field]

    payments_only = scope.basis == "paid"
    return {
        "batch_count": len(entries),
        "worker_count": len(workers),
        "payroll_entry_count": int(tally["payroll_entry_count"]),
        "paid_worker_count": len(paid_workers - unpaid_workers),
        "unpaid_worker_count": None if payments_only else len(unpaid_workers),
        "payment_count": int(tally["payment_count"]),
        "paid_amount": _cents(tally["paid_amount"]),
        **{
            key: None if payments_only else _cents(tally[key])
            for key in ("approved_hours", "gross_amount", "total_deductions", "adjustments",
                        "outstanding_amount", "obligation_amount", "overpayment_amount")
        },
    }


def _batch_projection(batch, summary, lines):
    settlement = summarize_payment_facts(lines)
    batch = dict(batch, payment_summary=settlement, payment_status=payment_status_from_summary(settlement))
    status = compute_display_status(batch)
    return {
        "id": batch["id"],
        "batch_name": batch.get("batch_name"),
        "worker_category": batch.get("worker_category"),
        "worker_category_label": CATEGORY_LABELS.get(batch.get("worker_category")),
        "pay_period_start": _day(batch.get("pay_period_start")),
        "pay_period_end": _day(batch.get("pay_period_end")),
        "worker_count": summary["worker_count"],
        "total_approved_hours": summary["approved_hours"],
        "total_gross_amount": summary["gross_amount"],
        "total_payout_amount": summary["obligation_amount"],
        "total_adjustments": summary["adjustments"],
        "payroll_display": {
            "display_status": status,
            "display_status_label": DISPLAY_STATUS_LABELS[status],
        },
        "payment_summary": summary,
    }


def _list_periods(cursor, oid):
    cursor.execute(
        f"""
        SELECT DISTINCT b.pay_period_start, b.pay_period_end
        FROM payout_batches b
        WHERE b.organization_id = %s AND {APPROVED_SQL}
        ORDER BY b.pay_period_start DESC, b.pay_period_end DESC
        """,
        (oid,),
    )
    return [
        {"start": _day(row["pay_period_start"]), "end": _day(row["pay_period_end"])}
        for row in cursor
    ]


def _iso_dates(body):
    # Flask formats Python date objects as HTTP dates; these are ET ISO day labels.
    from backend.ta_helpers import json_safe

    return json_safe(body)


def load_batch_list(cursor, oid, scope):
    entries = []
    items = []
    for batch, lines in _selected_batches(cursor, oid, scope):
        entry = (batch, lines)
        summary = _tally([entry], scope)
        if scope.basis == "paid" and not summary["payment_count"]:
            continue
        entries.append(entry)
        items.append(_batch_projection(batch, summary, lines))
    return _iso_dates({
        "items": items,
        "summary": _tally(entries, scope),
        "periods": _list_periods(cursor, oid) if scope.basis == "period" else [],
    })


def _public_line(line, payment_allowed):
    events = sorted(line["events"], key=lambda event: event[0] or date.min)
    return {
        "id": line["id"],
        "worker_name": line["worker_name"],
        "worker_name_snapshot": line["worker_name"],
        "approved_hours": line["approved_hours"],
        "gross_amount": _cents(line["gross"]),
        "total_deductions": _cents(line["deductions"]),
        "payment_status": "partial" if line["status"] == "partially_paid" else line["status"],
        "paid_amount": _cents(line["paid"]),
        "outstanding_amount": _cents(line["outstanding"]),
        "obligation_amount": _cents(line["obligation"]),
        "overpayment_amount": _cents(line["overpayment"]),
        "payment_date": events[-1][0] if events else None,
        "payment_method": events[-1][2] if events else None,
        "payments": [{"payment_date": day, "amount": _cents(amount), "payment_method": method}
                     for day, amount, method in events],
        "payout_settlement": public_settlement(line),
        "can_record_payment": payment_allowed and line["eligible"],
        **({"payout_details": {"payment": {key: line["payment"].get(key)
             for key in ("method", "date", "check_number", "reference")}}}
           if payment_allowed and line["eligible"] and not line["paid"] else {}),
    }


def load_batch_detail(cursor, oid, batch_id, *, payment_allowed=False):
    entries = list(_selected_batches(cursor, oid, batch_id=batch_id, detail=True))
    if not entries:
        return None
    batch, lines = entries[0]
    summary = _tally(entries, Scope("period", None, None))
    return _iso_dates({
        **_batch_projection(batch, summary, lines),
        "available_actions": ["mark_paid", "mark_line_paid"] if payment_allowed and any(line["eligible"] for line in lines) else [],
        "lines": [_public_line(line, payment_allowed) for line in lines if line["status"] != "excluded"],
    })
