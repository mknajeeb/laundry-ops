"""Read-only mobile payroll projections over persisted batches and payment facts."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from backend.payroll_operations import _money
from backend.business_time import business_today
from backend.payroll_payment_facts import (
    PAYMENT_STATUS_LABELS, active_projected_events, latest_payment_day, payment_event_day as _day,
    payment_facts, payment_status_from_summary, projected_payment_events, public_settlement,
    summarize_payment_facts,
)
from backend.payroll_status_display import (
    compute_display_status, display_status_label, effective_payment_status_fields, recorded_status_label,
)
from backend.payroll_worker_categories import CATEGORY_LABELS


@dataclass(frozen=True)
class Scope:
    basis: str
    start: date | None
    end: date | None

    def includes(self, day):
        return day is not None and (not self.start or self.start <= day) and (not self.end or day <= self.end)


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


# The list does not read worker names, rates, banking, or profiles.
# Settlement and approval audit JSON are evaluated privately; neither is serialized.
BATCH_FIELDS = """
    b.id, b.batch_name, b.worker_category, b.pay_period_start, b.pay_period_end,
    b.status, b.payout_details_finalized_at, b.official_pay_date, b.send_to_accountant,
    b.accountant_payment_confirmed_at, b.accountant_payment_confirmed_by,
    b.correction_reopened_at, b.payout_details_audit_json,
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
) AND b.status NOT IN ('cancelled', 'canceled', 'void', 'voided', 'replaced', 'deleted', 'abandoned')"""


def _selected_batches(cursor, oid, scope=None, *, batch_id=None, detail=False, cutoff):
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
            group[1].append(_line_facts(row, group[0], cutoff=cutoff))
    return grouped.values()


def _line_facts(row, batch, *, cutoff):
    fact = payment_facts(row, batch, cutoff=cutoff)
    return {
        **fact,
        "id": row["line_id"],
        "worker_key": ("user", row["user_id"]) if row.get("user_id") else ("line", row["line_id"]),
        "worker_name": row.get("worker_name_snapshot"),
        "approved_hours": row.get("approved_hours"),
        "obligation": fact["net"],
        "fully_paid": fact["status"] == "paid",
        "events": projected_payment_events(fact),
    }


def _cents(value):
    return float(_money(value))


def _scoped_events(lines, *, cutoff, scope=None):
    events = [
        event for line in lines for event in line["events"]
        if scope is None or scope.includes(event["payment_date"])
    ]
    return (
        [e for e in events if e["payment_date"] is not None and e["payment_date"] <= cutoff],
        [e for e in events if e["payment_date"] is not None and e["payment_date"] > cutoff],
    )


def _tally(entries, scope, *, cutoff):
    """Paid scope counts only effective in-range events in its cash headline."""
    tally = defaultdict(Decimal)
    effective_net_by_worker = defaultdict(Decimal)
    workers, paid_workers, unpaid_workers, future_workers = set(), set(), set(), set()
    payments_only = scope.basis == "paid"
    for batch, lines in entries:
        if not payments_only:
            tally["adjustments"] += _money(batch.get("total_adjustments"))
        for line in lines:
            if line["status"] == "excluded":
                continue
            worker = line["worker_key"]
            effective, future = _scoped_events([line], cutoff=cutoff, scope=scope if payments_only else None)
            active_future = active_projected_events(future)
            tally["effective_payment_count"] += len(effective)
            tally["future_payment_count"] += len(active_future)
            if active_future:
                future_workers.add(worker)
                tally["future_payroll_entry_count"] += 1
            if payments_only:
                if effective:
                    tally["payroll_entry_count"] += 1
                    workers.add(worker)
                    effective_amount = sum(_money(event["amount"]) for event in effective)
                    effective_net_by_worker[worker] += effective_amount
                    tally["effective_paid"] += effective_amount
                tally["future_recorded"] += sum(_money(event["amount"]) for event in future)
                continue
            tally["payment_count"] += len(line["events"])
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
            for field in ("effective_paid", "future_recorded", "unknown_date_recorded"):
                tally[field] += line[field]

    if payments_only:
        paid_workers = {worker for worker, total in effective_net_by_worker.items() if total > 0}
    return {
        "batch_count": len(entries),
        "worker_count": len(workers),
        "payroll_entry_count": int(tally["payroll_entry_count"]),
        "paid_worker_count": len(paid_workers - unpaid_workers),
        "unpaid_worker_count": None if payments_only else len(unpaid_workers),
        "payment_count": int(tally["effective_payment_count"] if payments_only else tally["payment_count"]),
        "effective_payment_count": int(tally["effective_payment_count"]),
        "future_payment_count": int(tally["future_payment_count"]),
        "future_payroll_entry_count": int(tally["future_payroll_entry_count"]),
        "future_worker_count": len(future_workers),
        "paid_amount": _cents(tally["effective_paid"] if payments_only else tally["paid_amount"]),
        "effective_paid": _cents(tally["effective_paid"]),
        "future_recorded": _cents(tally["future_recorded"]),
        "recorded_paid": None if payments_only else _cents(tally["paid_amount"]),
        "unknown_date_recorded": None if payments_only else _cents(tally["unknown_date_recorded"]),
        "remaining_to_record": None if payments_only else _cents(tally["outstanding_amount"]),
        "recorded_in_range": _cents(tally["effective_paid"] + tally["future_recorded"]) if payments_only else None,
        **{
            key: None if payments_only else _cents(tally[key])
            for key in ("approved_hours", "gross_amount", "total_deductions", "adjustments",
                        "outstanding_amount", "obligation_amount", "overpayment_amount")
        },
    }


def _batch_projection(batch, summary, lines, *, cutoff, paid_scope=None):
    settlement = summarize_payment_facts(lines)
    settlement["future_payment_entry_count"] = summary["future_payroll_entry_count"]
    batch = dict(batch, payment_summary=settlement, payment_status=payment_status_from_summary(settlement))
    status = compute_display_status(batch)
    effective, future = _scoped_events(lines, cutoff=cutoff, scope=paid_scope)
    return {
        "id": batch["id"],
        "batch_name": batch.get("batch_name"),
        "worker_category": batch.get("worker_category"),
        "worker_category_label": CATEGORY_LABELS.get(batch.get("worker_category")),
        "pay_period_start": _day(batch.get("pay_period_start")),
        "pay_period_end": _day(batch.get("pay_period_end")),
        "official_pay_date": _day(batch.get("official_pay_date")),
        "payment_cutoff_et": cutoff,
        "last_payment_date": latest_payment_day(effective),
        "last_recorded_payment_date": latest_payment_day([*effective, *future]),
        "last_future_recorded_date": latest_payment_day(future),
        "payment_status": batch["payment_status"],
        "worker_count": summary["worker_count"],
        "total_approved_hours": summary["approved_hours"],
        "total_gross_amount": summary["gross_amount"],
        "total_payout_amount": summary["obligation_amount"],
        "total_adjustments": summary["adjustments"],
        "payroll_display": {
            "display_status": status,
            "display_status_label": display_status_label(batch, status=status),
            **effective_payment_status_fields(settlement["effective_payment_status"]),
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
    cutoff = business_today()
    entries = []
    items = []
    for batch, lines in _selected_batches(cursor, oid, scope, cutoff=cutoff):
        entry = (batch, lines)
        summary = _tally([entry], scope, cutoff=cutoff)
        if scope.basis == "paid" and not (summary["payment_count"] or summary["future_payment_count"]):
            continue
        entries.append(entry)
        items.append(_batch_projection(batch, summary, lines, cutoff=cutoff,
                                       paid_scope=scope if scope.basis == "paid" else None))
    return _iso_dates({
        "items": items,
        "summary": _tally(entries, scope, cutoff=cutoff),
        "payment_cutoff_et": cutoff,
        "periods": _list_periods(cursor, oid) if scope.basis == "period" else [],
    })


def _public_line(line, payment_allowed, cutoff):
    events = line["events"]
    latest = events[-1] if events else {}
    effective, future = _scoped_events([line], cutoff=cutoff)
    active_future = active_projected_events(future)
    return {
        "id": line["id"],
        "worker_name": line["worker_name"],
        "worker_name_snapshot": line["worker_name"],
        "approved_hours": line["approved_hours"],
        "gross_amount": _cents(line["gross"]),
        "total_deductions": _cents(line["deductions"]),
        "payment_status": "partial" if line["status"] == "partially_paid" else line["status"],
        "payment_status_label": recorded_status_label(
            PAYMENT_STATUS_LABELS[line["status"]],
            has_future=bool(active_future) and line["future_recorded"] > 0,
        ),
        **effective_payment_status_fields(line["effective_payment_status"]),
        "paid_amount": _cents(line["paid"]),
        "recorded_paid": _cents(line["paid"]),
        "effective_paid": _cents(line["effective_paid"]),
        "future_recorded": _cents(line["future_recorded"]),
        "unknown_date_recorded": _cents(line["unknown_date_recorded"]),
        "remaining_to_record": _cents(line["outstanding"]),
        "outstanding_amount": _cents(line["outstanding"]),
        "obligation_amount": _cents(line["obligation"]),
        "overpayment_amount": _cents(line["overpayment"]),
        "payment_date": latest.get("payment_date"),
        "last_payment_date": latest_payment_day(effective),
        "last_recorded_payment_date": latest_payment_day(events),
        "last_future_recorded_date": latest_payment_day(future),
        "payment_method": latest.get("payment_method"),
        "payments": events,
        "payout_settlement": public_settlement(line),
        "can_record_payment": payment_allowed and line["eligible"],
        **({"payout_details": {"payment": {key: line["payment"].get(key)
             for key in ("method", "date", "check_number", "reference")}}}
           if payment_allowed and line["eligible"] and not line["paid"] else {}),
    }


def load_batch_detail(cursor, oid, batch_id, *, payment_allowed=False):
    cutoff = business_today()
    entries = list(_selected_batches(cursor, oid, batch_id=batch_id, detail=True, cutoff=cutoff))
    if not entries:
        return None
    batch, lines = entries[0]
    summary = _tally(entries, Scope("period", None, None), cutoff=cutoff)
    return _iso_dates({
        **_batch_projection(batch, summary, lines, cutoff=cutoff),
        "available_actions": ["mark_paid", "mark_line_paid"] if payment_allowed and any(line["eligible"] for line in lines) else [],
        "lines": [_public_line(line, payment_allowed, cutoff) for line in lines if line["status"] != "excluded"],
    })
