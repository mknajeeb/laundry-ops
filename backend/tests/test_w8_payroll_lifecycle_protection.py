"""Exercise lifecycle writes against persisted, organization-scoped rows."""

import json
import sqlite3
from unittest.mock import patch

import pytest

from backend import payroll_operations as operations
from backend import payroll_payout_details as details
from backend import payroll_workflow as workflow
from backend.payroll_payment_facts import payment_facts
from backend.payroll_payment_protection import has_required_accountant_approval


class Cursor:
    def __init__(self, conn, dictionary):
        self.conn = conn
        self.raw = conn.db.cursor()
        self.dictionary = dictionary

    def execute(self, sql, args=()):
        self.conn.queries.append((sql, args))
        if self.conn.fail and self.conn.fail in sql:
            raise RuntimeError("simulated write failure")
        sql = sql.replace("%s", "?").replace(" FOR UPDATE", "")
        self.raw.execute(sql.replace("UTC_TIMESTAMP()", "'2026-12-17 11:00:00'"), args)

    def fetchone(self):
        row = self.raw.fetchone()
        return dict(row) if row is not None and self.dictionary else row

    def fetchall(self):
        rows = self.raw.fetchall()
        return [dict(row) for row in rows] if self.dictionary else rows

    def close(self):
        self.raw.close()


class Database:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.fail = None
        self.queries = []
        self.db.executescript("""
            CREATE TABLE payout_batches (
                id INTEGER PRIMARY KEY, organization_id INTEGER, status TEXT, worker_category TEXT,
                send_to_accountant INTEGER, paid_at TEXT, official_pay_date TEXT,
                payout_details_finalized_at TEXT, payout_details_finalized_by INTEGER,
                correction_reopened_at TEXT, payout_details_audit_json TEXT, sent_to_accountant_at TEXT,
                accountant_payment_confirmed_at TEXT, accountant_payment_confirmed_by INTEGER,
                updated_at TEXT, batch_note TEXT
            );
            CREATE TABLE payout_batch_lines (
                id INTEGER PRIMARY KEY, batch_id INTEGER, organization_id INTEGER, payment_status TEXT,
                worker_category TEXT, gross_amount REAL, total_amount REAL, payout_details_json TEXT,
                payment_date TEXT, payment_method TEXT, payment_reference TEXT, line_status TEXT,
                updated_at TEXT
            );
        """)

    def cursor(self, dictionary=False):
        return Cursor(self, dictionary)

    def commit(self):
        self.db.commit()

    def rollback(self):
        self.db.rollback()

    def batch(self, oid, bid=None):
        bid = oid if bid is None else bid
        row = self.db.execute(
            "SELECT * FROM payout_batches WHERE organization_id=? AND id=?", (oid, bid)
        ).fetchone()
        if row is None:
            return None
        lines = self.db.execute(
            "SELECT * FROM payout_batch_lines WHERE organization_id=? AND batch_id=?", (oid, bid)
        ).fetchall()
        return {**dict(row), "lines": [dict(line) for line in lines]}


@pytest.fixture
def db(monkeypatch):
    conn = Database()
    monkeypatch.setattr(details, "ensure_payout_details_columns", lambda *_: None)
    monkeypatch.setattr(workflow, "ensure_payout_batch_line_extensions", lambda *_: None)
    monkeypatch.setattr(operations, "_prepare_clock_sync_schema", lambda *_: None)
    monkeypatch.setattr("backend.payroll_accrual.ensure_payroll_accrual_ledger", lambda *_: None)
    monkeypatch.setattr(details, "get_payout_batch_details", lambda _, oid, bid: conn.batch(oid, bid))
    monkeypatch.setattr(workflow, "get_payout_batch", lambda _, oid, bid: conn.batch(oid, bid))
    monkeypatch.setattr(workflow, "enrich_payout_batch", lambda _, oid, row: row)
    for oid in (1, 3):
        cat = "w2" if oid == 1 else "temp"
        audit = {"events": [{"event": "accountant_approved", "at": "2026-12-09T15:00:00Z", "actor_id": 78}]}
        conn.db.execute(
            """INSERT INTO payout_batches
               (id, organization_id, status, worker_category, send_to_accountant, paid_at, official_pay_date,
                payout_details_finalized_at, payout_details_finalized_by, payout_details_audit_json)
               VALUES(?,?, 'approved_for_payment', ?, 1, NULL, '2026-12-10', '2026-12-09 14:00:00', 78, ?)""",
            (oid, oid, cat, json.dumps(audit)),
        )
        event = {
            "event_id": "original-event", "amount": 80, "payment_date": "2026-12-10",
            "reference": "wire #1", "method": "direct_deposit", "kind": "original",
            "actor_user_id": 88, "recorded_at_utc": "2026-12-10T18:00:00Z",
        }
        raw = {
            "payment": {"method": "direct_deposit", "date": "2026-12-10", "reference": "wire #1"},
            "settlement": {"payment_recorded": "paid", "amount_paid": 80, "payment_ledger_version": 1,
                           "payment_history": [event]},
        }
        conn.db.execute(
            """INSERT INTO payout_batch_lines
               (id, batch_id, organization_id, payment_status, worker_category, gross_amount, total_amount,
                payout_details_json, payment_date, payment_method, payment_reference, line_status)
               VALUES (?, ?, ?, 'paid', ?, 100, 100, ?, '2026-12-10', 'direct_deposit', 'wire #1', 'approved')""",
            (oid, oid, oid, cat, json.dumps(raw)),
        )
    conn.commit()
    return conn


@pytest.mark.parametrize("oid", [1, 3])
def test_paid_or_partially_paid_lifecycle_writes_refuse_without_mutations(db, oid):
    before = db.batch(oid)
    other = db.batch(3 if oid == 1 else 1)
    for operation in (
        lambda: operations.delete_payout_batch(db, oid, oid),
        lambda: operations.delete_payout_batch(db, oid, oid, unlock_finalized=True),
        lambda: operations.delete_payout_batch_line(db, oid, oid, batch_id=oid),
        lambda: operations.build_batch_from_time_records(db, oid, oid, from_date="", to_date=""),
        lambda: details.unfinalize_payout_details(db, oid, oid, actor_id=70),
        lambda: workflow.apply_batch_workflow_action(db, oid, oid, "revert_to_draft", actor_id=70),
    ):
        with pytest.raises(ValueError, match="payment|correction"):
            operation()
        assert db.batch(oid) == before
    assert db.batch(3 if oid == 1 else 1) == other
    assert operations.delete_payout_batch_line(db, oid, other["id"], batch_id=oid) is False


@pytest.mark.parametrize("oid", [1, 3])
def test_corrected_withholding_exposes_overpayment_without_changing_original_cash(db, oid):
    before = db.batch(oid)
    details.reopen_paid_status_for_correction(db, oid, oid, actor_id=70, reason="Review actual withholding")
    reopened = db.batch(oid)
    assert not has_required_accountant_approval(reopened)
    assert reopened["payout_details_finalized_at"] is None
    assert reopened["official_pay_date"] == before["official_pay_date"]
    if oid == 1:
        assert details.paystub_line_counts_toward_ytd({**reopened, **reopened["lines"][0]})
    details.update_payout_batch_details(
        db, oid, oid, {"lines": [{
            "line_id": oid, "employee_deductions": {"fit": 40},
            "payment": {"date": "2026-12-16", "reference": "overwrite"},
            "settlement": {"payment_recorded": "unpaid", "amount_paid": 0,
                           "paid_full_gross_without_withholding": False},
        }]}, actor_id=70,
    )
    corrected = db.batch(oid)
    line = corrected["lines"][0]
    original = before["lines"][0]
    assert (line["payment_date"], line["payment_reference"], line["payment_status"]) == (
        original["payment_date"], original["payment_reference"], original["payment_status"],
    )
    raw = json.loads(line["payout_details_json"])
    assert raw["payment"] == json.loads(original["payout_details_json"])["payment"]
    assert raw["settlement"]["payment_history"] == json.loads(original["payout_details_json"])["settlement"]["payment_history"]
    fact = payment_facts(line, corrected)
    assert fact["paid"] == 80
    assert fact["outstanding"] == 0
    assert fact["overpayment"] == 20
    assert not fact["eligible"]
    events = json.loads(corrected["payout_details_audit_json"])["events"]
    assert [event["event"] for event in events] == [
        "accountant_approved", "payroll_reopened_for_correction", "details_updated",
    ]


@pytest.mark.parametrize("oid", [1, 3])
def test_correction_rolls_back_if_batch_audit_cannot_be_saved(db, oid):
    before = db.batch(oid)
    db.fail = "status='approved_for_payment'"
    with pytest.raises(RuntimeError, match="simulated write failure"):
        details.reopen_paid_status_for_correction(db, oid, oid, actor_id=70, reason="Check rollback")
    assert db.batch(oid) == before


@pytest.mark.parametrize("oid", [1, 3])
def test_only_accountant_can_supply_evidence_to_a_legacy_handoff(db, oid):
    db.db.execute(
        """UPDATE payout_batches SET status='sent_to_accountant', payout_details_audit_json=NULL,
              sent_to_accountant_at='2026-12-09 11:00:00' WHERE id=?""", (oid,),
    )
    db.commit()
    batch = db.batch(oid)
    assert details.batch_ready_for_payout_details(batch)
    assert not has_required_accountant_approval(batch)
    assert "Accountant approval" in details.finalize_blockers(
        {**batch, "status": "approved_for_payment", "payout_details_finalized_at": None}, []
    )[0]
    assert payment_facts(batch["lines"][0], batch)["paid"] == 80
    with patch.object(details, "can_process_accountant_batch", return_value=False):
        with pytest.raises(ValueError, match="Only accountant"):
            workflow.apply_batch_workflow_action(db, oid, oid, "process_batch", actor_id=70)
    with patch.object(details, "can_process_accountant_batch", return_value=True):
        updated = workflow.apply_batch_workflow_action(db, oid, oid, "process_batch", actor_id=71)
    assert has_required_accountant_approval(updated)
    assert payment_facts(updated["lines"][0], updated)["eligible"]
    assert json.loads(updated["payout_details_audit_json"])["events"][-1]["actor_id"] == 71


@pytest.mark.parametrize("category", ["w2", "contractor_1099", "temp", "tryout"])
def test_approval_follows_persisted_routing_and_requires_attributed_evidence(category):
    batch = {"worker_category": category, "send_to_accountant": 1, "status": "approved_for_payment",
             "approved_by": 70, "accountant_payment_confirmed_at": "2026-12-09 11:00:00"}
    assert has_required_accountant_approval({**batch, "send_to_accountant": 0})
    assert not has_required_accountant_approval(batch)
    stamped = {**batch, "accountant_payment_confirmed_by": 71}
    assert has_required_accountant_approval(stamped)
    assert not has_required_accountant_approval({
        **stamped, "payout_details_audit_json": {"events": [{"event": "payout_details_unfinalized"}]},
    })
    for reset_event in ("correction_wages_updated", "correction_line_added", "correction_line_deleted"):
        assert not has_required_accountant_approval({
            **stamped, "payout_details_audit_json": {"events": [
                {"event": "accountant_approved", "actor_id": 71, "at": "2026-12-09T15:00:00Z"},
                {"event": reset_event, "actor_id": 70, "at": "2026-12-09T16:00:00Z"},
            ]},
        })


@pytest.mark.parametrize("oid", [1, 3])
def test_authenticated_actor_required_on_correction_mutations(db, oid):
    details.reopen_paid_status_for_correction(db, oid, oid, actor_id=70, reason="Check actor validation")
    for bad_actor in (None, 0, -1, "0"):
        with pytest.raises(ValueError, match="authenticated user"):
            details.update_payout_batch_details(
                db, oid, oid, {"lines": [{"line_id": oid, "employee_deductions": {"fit": 15}}]}, actor_id=bad_actor
            )
        with pytest.raises(ValueError, match="authenticated user"):
            details.finalize_payout_details(
                db, oid, oid, actor_id=bad_actor, official_pay_date="2026-12-10", confirm_pay_date=True
            )
        with pytest.raises(ValueError, match="authenticated user"):
            details.reopen_paid_status_for_correction(db, oid, oid, actor_id=bad_actor, reason="Bad actor")
