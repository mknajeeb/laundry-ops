import json
import sqlite3
from datetime import date
from itertools import product
from types import SimpleNamespace

import pytest
from flask import Flask

from backend import (
    mobile_pin_payroll_routes as routes,
    payroll_operations,
    payroll_payment_recording,
    payroll_payout_details,
    payroll_workflow,
)
from backend import payroll_workflow
from backend.ta_routes import register_ta_routes


URL = "/api/ta/payroll/mobile/batches"


class Cursor:
    def __init__(self, db):
        self.raw = db.cursor()

    def execute(self, query, params=()):
        self.raw.execute(query.replace("%s", "?"), params)

    def __iter__(self):
        return (dict(row) for row in self.raw)

    def fetchall(self):
        return list(self)

    def fetchone(self):
        return next(iter(self), None)

    def close(self):
        self.raw.close()


@pytest.fixture
def api(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE payout_batches (
            id INT, organization_id INT, batch_name TEXT, worker_category TEXT,
            pay_period_start DATE, pay_period_end DATE, status TEXT,
            payout_details_finalized_at TEXT, official_pay_date DATE, paid_at TEXT,
            sent_to_accountant_at TEXT, total_approved_hours NUMERIC, total_gross_amount NUMERIC,
            total_payout_amount NUMERIC, total_adjustments NUMERIC
        );
        CREATE TABLE payout_batch_lines (
            id INT, batch_id INT, organization_id INT, user_id INT, worker_name_snapshot TEXT,
            gross_amount NUMERIC, total_amount NUMERIC, payment_status TEXT,
            payment_date DATE, payment_method TEXT, payout_details_json TEXT, rate NUMERIC
        );
    """)
    db.executescript("""
        ALTER TABLE payout_batches ADD COLUMN send_to_accountant INT DEFAULT 0;
        ALTER TABLE payout_batch_lines ADD COLUMN line_status TEXT DEFAULT 'approved';
        ALTER TABLE payout_batch_lines ADD COLUMN approved_hours NUMERIC DEFAULT 5;
        ALTER TABLE payout_batch_lines ADD COLUMN payment_reference TEXT;
    """)
    for oid in (1, 3):
        for batch_no, status, start, end in (
            (1, "approved_for_payment", "2026-10-25", "2026-11-07"),
            (2, "paid", "2026-11-08", "2026-11-21"),
            (3, "draft", "2026-11-22", "2026-12-05"),
            (4, "sent_to_accountant", "2026-11-08", "2026-11-21"),
        ):
            bid = oid * 100 + batch_no
            db.execute(
                "INSERT INTO payout_batches VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                (bid, oid, f"Company {oid} Batch {batch_no}", "w2" if batch_no == 4 else "temp",
                 start, end, status, None, "2026-11-30", "2026-11-09 00:01:00",
                 "2026-11-09 00:02:00", 10, 200, 190, -10),
            )
            extra = {}
            line_status = "unpaid"
            actual_date = None
            if batch_no == 1:
                # Existing payment(s) from outside the period, a partial correction,
                # and a fresh payment in an approved (not fully-paid) batch.
                extra = {
                    "settlement": {
                        "correction_accounting": True,
                        "cumulative_amount_paid": 55,
                        "corrected_net": 100,
                        "remaining_due": 45,
                        "payment_history": [
                            {"amount": 30, "payment_date": "2026-11-01", "method": "cash"},
                            {"amount": 25, "payment_date": "2026-11-09", "method": "zelle",
                             "reference": "PRIVATE"},
                        ],
                    }
                }
            elif batch_no == 2:
                line_status, actual_date = "paid", "2026-11-09"
                extra = {"settlement": {"amount_paid": 71.47}}
            extra["payment"] = {"reference": "SECRET", "check_number": "123", "employee_signature": "PRIVATE"}
            extra["employee_deductions"] = {"ss": 11}
            bidents = 2 if batch_no == 1 else 1
            for idx in range(bidents):
                db.execute(
                    "INSERT INTO payout_batch_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'approved',5,NULL)",
                    (bid * 10 + idx, bid, oid, oid * 1000 + idx, f"Worker {oid}-{idx}", 100, 95,
                     line_status, actual_date, "check", json.dumps(extra if idx == 0 else {}), 18),
                )
        # A stray line with the selected batch ID but another organization.
        db.execute(
            "INSERT INTO payout_batch_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'approved',5,NULL)",
            (oid * 10000, oid * 100 + 1, 900, 999, "Foreign worker", 999, 999,
             "paid", "2026-11-09", "cash", "{}", 99),
        )
    db.executescript("""
        ALTER TABLE payout_batches ADD COLUMN accountant_payment_confirmed_at TEXT;
        ALTER TABLE payout_batches ADD COLUMN accountant_payment_confirmed_by INT;
        ALTER TABLE payout_batches ADD COLUMN correction_reopened_at TEXT;
        ALTER TABLE payout_batches ADD COLUMN payout_details_audit_json TEXT;
    """)
    db.commit()
    state = SimpleNamespace(
        me={"organization_id": 1, "user_id": 11, "pin_hub_module": "payroll"},
        grants={key: True for key in routes.GRANTS}, clocks={}, clocked=True,
        enabled={1, 3}, calls=[], db=db,
    )
    monkeypatch.setattr(routes, "get_db", lambda: SimpleNamespace(cursor=lambda **_: Cursor(db), close=lambda: None))
    monkeypatch.setattr("backend.mobile_pin_payroll.business_today", lambda: date(2026, 12, 17))
    monkeypatch.setattr(routes, "_session", lambda _cursor: state.me)
    monkeypatch.setattr(routes, "organization_module_enabled",
                        lambda _cursor, oid, module: module == "payroll" and oid in state.enabled)
    monkeypatch.setattr(routes, "get_access_row", lambda _cursor, oid, uid: {
        f"allow_{key}": val for key, val in state.grants.items()
    } if (oid, uid) in {(1, 11), (3, 33)} else None)
    monkeypatch.setattr(routes, "load_clock_requirements", lambda *_: state.clocks)
    monkeypatch.setattr(routes, "employee_is_clocked_in", lambda *_: state.clocked)

    def record(conn, batch_id, organization_id, *, actor_user_id, payments, request_id, bulk):
        state.calls.append((batch_id, organization_id, actor_user_id, payments, request_id, bulk))
        if batch_id // 100 != organization_id:
            raise LookupError("Not found")
        return {"count": len(payments), "private": "do not leak core payload"}

    monkeypatch.setattr(payroll_payment_recording, "record_batch_payments", record)
    app = Flask(__name__)
    register_ta_routes(app)
    yield app.test_client(), state
    db.close()


def payment(line_id=1010):
    return {"payments": [{"line_id": line_id, "payment_method": "check", "payment_date": "2026-11-09",
                          "check_number": "123", "expected_outstanding": 45}]}


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_period_overlap_detail_and_tenant_scope(api, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    response = client.get(URL, query_string={"basis": "period", "from_date": "2026-11-07", "to_date": "2026-11-07"})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.json
    assert [(item["id"], item["pay_period_end"]) for item in payload["items"]] == [(oid * 100 + 1, "2026-11-07")]
    assert payload["periods"] == [{"start": "2026-11-08", "end": "2026-11-21"},
                                  {"start": "2026-10-25", "end": "2026-11-07"}]
    assert payload["summary"] == {
        "batch_count": 1, "worker_count": 2, "payroll_entry_count": 2, "paid_worker_count": 0, "unpaid_worker_count": 2,
        "payment_count": 2, "approved_hours": 10, "gross_amount": 200, "total_deductions": 0,
        "adjustments": -10, "paid_amount": 55, "outstanding_amount": 140,
        "obligation_amount": 195, "overpayment_amount": 0,
        "effective_payment_count": 2, "future_payment_count": 0,
        "future_payroll_entry_count": 0, "future_worker_count": 0,
        "effective_paid": 55, "future_recorded": 0, "recorded_paid": 55,
        "unknown_date_recorded": 0, "remaining_to_record": 140, "recorded_in_range": None,
    }
    data = response.get_data(as_text=True)
    assert not any(key in data for key in ("lines", "Worker ", "SECRET", "PRIVATE", "check_number", "rate"))
    detail = client.get(f"{URL}/{oid * 100 + 1}")
    assert detail.status_code == 200
    assert [(line["worker_name"], line["payment_status"], line["outstanding_amount"])
            for line in detail.json["lines"]] == [(f"Worker {oid}-0", "partial", 45), (f"Worker {oid}-1", "unpaid", 95)]
    assert not any(key in detail.get_data(as_text=True) for key in ("user_id", "PRIVATE", "SECRET", "check_number", "rate", "payout_details"))
    assert client.get(f"{URL}/{(4 - oid) * 100 + 1}").status_code == 404
    assert client.get(f"{URL}/{oid * 100 + 3}").status_code == 404


def test_paid_range_counts_actual_events_only_and_deduplicates_workers(api):
    client, _ = api
    result = client.get(URL, query_string={"basis": "paid", "from_date": "2026-11-09", "to_date": "2026-11-09"}).json
    assert {item["id"]: item["payment_summary"]["paid_amount"] for item in result["items"]} == {101: 25, 102: 71.47}
    assert result["summary"]["paid_amount"] == 96.47
    assert result["summary"]["payment_count"] == 2
    assert result["summary"]["paid_worker_count"] == 1
    assert result["summary"]["worker_count"] == 1
    assert result["summary"]["gross_amount"] is None
    assert result["summary"]["outstanding_amount"] is None
    assert not client.get(URL, query_string={"basis": "paid", "from_date": "2026-11-30"}).json["items"]


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_future_record_does_not_count_as_effective_or_create_payable_balance(api, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    bid = oid * 100 + 2
    state.db.execute("UPDATE payout_batches SET official_pay_date='2026-12-19',"
                     " payout_details_finalized_at='2026-12-17 01:00:00' WHERE id=?", (bid,))
    state.db.execute("UPDATE payout_batch_lines SET payment_date='2026-12-19', payout_details_json=? WHERE batch_id=?",
                     (json.dumps({"settlement": {"amount_paid": 95, "payment_recorded": "paid"}}), bid))

    before = client.get(URL, query_string={"basis": "paid", "from_date": "2026-12-01",
                                           "to_date": "2026-12-17"}).json
    assert not before["items"]
    future = client.get(URL, query_string={"basis": "paid", "from_date": "2026-12-19",
                                           "to_date": "2026-12-19"}).json
    assert future["payment_cutoff_et"] == "2026-12-17"
    [batch] = future["items"]
    assert batch["id"] == bid
    assert batch["last_payment_date"] is None
    assert batch["last_recorded_payment_date"] == batch["last_future_recorded_date"] == "2026-12-19"
    assert batch["payment_status"] == batch["payroll_display"]["display_status"] == "paid"
    assert batch["payroll_display"]["display_status_label"] == "Paid (future-dated record)"
    assert future["summary"]["payment_count"] == future["summary"]["worker_count"] == 0
    assert future["summary"]["future_payment_count"] == future["summary"]["future_worker_count"] == 1
    assert future["summary"]["recorded_in_range"] == future["summary"]["future_recorded"] == 95
    assert future["summary"]["paid_amount"] == future["summary"]["effective_paid"] == 0
    assert future["summary"]["remaining_to_record"] is None  # Date mode does not imply a balance.

    detail = client.get(f"{URL}/{bid}").json
    [line] = detail["lines"]
    assert line["payment_status"] == "paid"
    assert line["effective_payment_status"] == "recorded_future"
    assert line["recorded_paid"] == line["future_recorded"] == 95
    assert line["effective_paid"] == line["remaining_to_record"] == 0
    assert not line["can_record_payment"]
    assert detail["available_actions"] == []


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_mobile_payment_actions_require_persisted_accountant_approval(api, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    bid = oid * 100 + 4
    state.db.execute("UPDATE payout_batches SET status='approved_for_payment', send_to_accountant=1,"
                     " payout_details_finalized_at='2026-12-17 01:00:00' WHERE id=?", (bid,))
    assert client.get(f"{URL}/{bid}").json["available_actions"] == []

    state.db.execute("UPDATE payout_batches SET accountant_payment_confirmed_at='2026-12-16 20:00:00',"
                     " accountant_payment_confirmed_by=33 WHERE id=?", (bid,))
    response = client.get(f"{URL}/{bid}")
    assert response.json["available_actions"] == ["mark_paid", "mark_line_paid"]
    assert response.json["lines"][0]["can_record_payment"]
    assert "accountant_payment_confirmed_by" not in response.json


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_desktop_and_pin_read_the_same_settlement_and_actual_dates(api, monkeypatch, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    bid = oid * 100 + 1
    db = state.db
    db.execute("UPDATE payout_batches SET payout_details_finalized_at='2026-11-30 01:00:00' WHERE id IN (?,?,?)",
               (bid, bid + 2, bid + 3))
    db.execute("UPDATE payout_batches SET send_to_accountant=1 WHERE id=?", (bid + 3,))
    db.execute("UPDATE payout_batches SET status='canceled' WHERE id=?", (bid + 2,))
    db.execute("UPDATE payout_batches SET status='closed' WHERE id=?", (bid + 1,))
    raw = json.loads(db.execute("SELECT payout_details_json FROM payout_batch_lines WHERE id=?", (bid * 10,)).fetchone()[0])
    raw["settlement"]["payment_history"][1]["payment_date"] = "2026-11-10"
    raw["payment"]["date"] = "2026-11-30"  # Preparation date, not the correction payment's date.
    db.execute("UPDATE payout_batch_lines SET payout_details_json=? WHERE id=?", (json.dumps(raw), bid * 10))
    db.execute("UPDATE payout_batch_lines SET payment_date='2026-11-30' WHERE batch_id=?", (bid + 3,))

    conn = SimpleNamespace(cursor=lambda **_: Cursor(db))
    monkeypatch.setattr(payroll_operations, "ensure_payout_batches_tables", lambda *_: None)
    monkeypatch.setattr(payroll_workflow, "ensure_payout_batch_line_extensions", lambda *_: None)
    monkeypatch.setattr(payroll_payout_details, "ensure_payout_details_columns", lambda *_: None)
    monkeypatch.setattr(payroll_payout_details, "_user_display_meta", lambda *_: {"employee_id": ""})
    monkeypatch.setattr(payroll_workflow, "resolve_worker_hourly_rate", lambda *_: {
        "worker_category_label": "Temp", "rate_missing": False, "hourly_rate": 18,
    })
    monkeypatch.setattr("backend.payroll_vendors.resolve_line_vendor", lambda *_: None)

    desktop = {row["id"]: row for row in payroll_operations.list_payout_batches(conn, oid)}
    pin = {row["id"]: row for row in client.get(URL, query_string={
        "basis": "period", "from_date": "2026-10-25", "to_date": "2026-12-05",
    }).json["items"]}
    assert set(desktop) == {bid, bid + 1, bid + 2, bid + 3}
    assert set(pin) == {bid, bid + 1, bid + 3}
    assert desktop[bid]["total_payout_amount"] == pin[bid]["total_payout_amount"] == 195
    assert desktop[bid]["payment_summary"]["actual_paid"] == pin[bid]["payment_summary"]["paid_amount"] == 55
    assert desktop[bid]["payment_summary"]["outstanding"] == pin[bid]["payment_summary"]["outstanding_amount"] == 140
    assert desktop[bid]["payment_status"] == pin[bid]["payment_status"] == "partially_paid"
    assert desktop[bid]["last_payment_date"] == pin[bid]["last_payment_date"] == "2026-11-10"
    assert pin[bid]["official_pay_date"] == "2026-11-30"
    assert desktop[bid + 3]["payment_status"] == pin[bid + 3]["payment_status"] == "unpaid"
    assert desktop[bid + 3]["last_payment_date"] is None
    assert "mark_paid" not in desktop[bid + 3]["available_actions"]
    # A Closed header does not erase the remaining balance or prove full settlement.
    assert desktop[bid + 1]["payment_status"] == pin[bid + 1]["payment_status"] == "partially_paid"
    assert desktop[bid + 1]["last_payment_date"] == "2026-11-09"
    queue = {row["id"]: row for row in payroll_payout_details.list_accountant_payment_queue(conn, oid)}
    assert queue[bid + 1]["payroll_display"]["display_status"] == "partially_paid"

    core = payroll_operations._fetch_payout_batch_core(conn, oid, bid)
    details = payroll_payout_details.enrich_batch_payout_details(conn, oid, core, bulk=False)
    desktop_line = details["lines"][0]
    pin_line = client.get(f"{URL}/{bid}").json["lines"][0]
    assert desktop_line["payment_recorded"] == "partially_paid"
    assert desktop_line["payment_status_label"] == pin_line["payment_status_label"] == "Partially Paid"
    assert desktop_line["payment_status"] == "unpaid"  # Compatibility field, not the projection.
    assert desktop_line["net_paid"] == pin_line["paid_amount"] == 55
    assert desktop_line["payout_settlement"] == pin_line["payout_settlement"]
    assert desktop_line["payments"] == pin_line["payments"]
    assert desktop_line["last_payment_date"] == pin_line["last_payment_date"] == pin_line["payment_date"] == "2026-11-10"
    assert desktop_line["payment_date"] == "2026-11-30"  # Original/document input remains intact.
    assert details["lines"][1]["net_paid"] == 0
    early = client.get(URL, query_string={"basis": "paid", "to_date": "2026-11-01"}).json
    assert [(row["id"], row["last_payment_date"], row["payment_summary"]["paid_amount"])
            for row in early["items"]] == [(bid, "2026-11-01", 30)]
    assert not client.get(URL, query_string={"basis": "paid", "from_date": "2026-11-30"}).json["items"]

    def unchanged_ytd(_conn, org, *, year):
        assert org == oid
        return [{"user_id": oid * 1000, "worker_category": cat, "total_paid_ytd": 987,
                 "last_payment_date": "2026-11-30"} for cat in ("temp", "w2")]

    monkeypatch.setattr(payroll_operations, "accountant_ytd_summary", unchanged_ytd)
    overview = payroll_workflow.worker_payment_overview(conn, oid, year=2026)
    temp, w2 = overview
    assert temp["open_unpaid_amount"] == 68.53
    assert temp["last_payment_date"] == "2026-11-10"
    assert w2["open_unpaid_amount"] == desktop[bid + 3]["payment_summary"]["outstanding"] == 84
    assert w2["last_payment_date"] is None
    assert temp["total_paid_ytd"] == w2["total_paid_ytd"] == 987


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_stale_header_keeps_undated_legacy_money_in_period_only(api, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    bid = oid * 100 + 2
    state.db.execute("UPDATE payout_batches SET status='hours_reviewed' WHERE id=?", (bid,))
    state.db.execute("""
        UPDATE payout_batch_lines SET payment_date=NULL, payout_details_json=?
        WHERE batch_id=?
        """, (json.dumps({"settlement": {"payment_recorded": "paid", "amount_paid": 95}}), bid))

    period = client.get(URL, query_string={"basis": "period", "from_date": "2026-11-08"}).json
    batch = next(item for item in period["items"] if item["id"] == bid)
    assert batch["payroll_display"]["display_status"] == "paid"
    assert batch["payment_summary"]["paid_amount"] == 95
    assert batch["last_payment_date"] is None
    paid = client.get(URL, query_string={"basis": "paid", "from_date": "2026-11-01"}).json
    assert bid not in {item["id"] for item in paid["items"]}


@pytest.mark.parametrize("summary,details,record", list(product((False, True), repeat=3)))
def test_three_independent_grants(api, summary, details, record):
    client, state = api
    state.grants.update(payroll=summary, payroll_details=details, payroll_payment=record)
    assert client.get(URL).status_code == (200 if summary else 403)
    assert client.get(f"{URL}/101").status_code == (200 if summary and details else 403)
    assert client.post(f"{URL}/101/payments", json=payment()).status_code == (200 if summary and details and record else 403)
    assert len(state.calls) == int(summary and details and record)


@pytest.mark.parametrize("grant,expected", [("payroll", (403, 403, 403)), ("payroll_details", (200, 403, 403)),
                                            ("payroll_payment", (200, 200, 403))])
def test_clock_settings_are_enforced_at_each_level(api, grant, expected):
    client, state = api
    state.clocks[grant] = True
    state.clocked = False
    responses = (
        client.get(URL), client.get(f"{URL}/101"),
        client.post(f"{URL}/101/payments", json=payment()),
    )
    assert tuple(response.status_code for response in responses) == expected
    assert all(response.json["code"] == "clock_in_required" for response in responses if response.status_code == 403)
    assert not state.calls
    state.clocked = True
    assert client.post(f"{URL}/101/payments", json=payment()).status_code == 200


def test_payment_only_delegates_scoped_input_to_core(api):
    client, state = api
    state.me.update(organization_id=3, user_id=33)
    result = client.post(f"{URL}/301/payments", json=payment(3010))
    assert result.json == {"ok": True, "batch_id": 301, "count": 1}
    assert state.calls == [(301, 3, 33, payment(3010)["payments"], None, False)]
    assert client.post(f"{URL}/101/payments", json=payment()).status_code == 404
    assert client.post(f"{URL}/301/payments", json={**payment(), "organization_id": 1}).status_code == 400
    assert client.post(f"{URL}/301/payments", json={"payments": [dict(payment()["payments"][0], amount=1)]}).status_code == 400
    assert len(state.calls) == 2


@pytest.mark.parametrize("oid,uid", [(1, 11), (3, 33)])
def test_pin_accepts_individual_amount_only_with_retry_key(api, oid, uid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    batch_id = oid * 100 + 1
    endpoint = f"{URL}/{batch_id}/payments"
    item = dict(payment(batch_id * 10)["payments"][0], amount="10.25")
    body = {"payments": [item], "request_id": "partial-001"}
    assert client.post(endpoint, json={**body, "mode": "bulk"}).status_code == 400
    assert client.post(endpoint, json={"payments": [item], "mode": "individual"}).status_code == 400
    assert client.post(endpoint, json={**body, "mode": "individual"}).status_code == 200
    assert state.calls == [(batch_id, oid, uid, [item], "partial-001", False)]


def test_auth_entitlement_and_filter_validation(api):
    client, state = api
    for params in ({"basis": "payment"}, {"from_date": "2026-02-31"}, {"from_date": "2026-12-01", "to_date": "2026-11-30"}):
        assert client.get(URL, query_string=params).status_code == 400
    state.enabled.remove(1)
    assert client.get(URL).status_code == 403
    state.enabled.add(1)
    state.me["pin_hub_module"] = "inventory"
    assert client.get(URL).status_code == 403
    state.me["pin_hub_module"] = None
    assert client.get(URL).status_code == 403
    state.me = None
    assert client.get(URL).status_code == 401


def test_pin_session_cannot_fallback_to_desktop_payroll_or_admin_grants(api, monkeypatch):
    client, state = api
    monkeypatch.setattr("backend.ta_routes.resolve_user_from_token", lambda: {**state.me, "id": 11})
    for method, url in (
        ("GET", "/api/ta/payroll/payout-batches"),
        ("GET", "/api/ta/payroll/payout-batches/101"),
        ("PATCH", "/api/ta/payroll/payout-batches/101"),
        ("GET", "/api/ta/payroll/payout-batches/101/details"),
        ("PUT", "/api/ta/users/11/mobile-pin-access"),
    ):
        assert client.open(url, method=method).status_code == 403


@pytest.mark.parametrize("oid,uid,bid", [(1, 11, 101), (3, 33, 301)])
@pytest.mark.parametrize("role", ["ADMIN", "MANAGER", "SUPERVISOR", "OPERATIONS"])
def test_management_roles_inherit_summary_only_never_details_or_payment(api, oid, uid, bid, role):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid, roles=[role])
    state.grants.update(payroll=False, payroll_details=False, payroll_payment=False)

    summary = client.get(URL)
    assert summary.status_code == 200
    assert summary.json["details_allowed"] is False
    assert summary.json["payment_actions_allowed"] is False
    assert client.get(f"{URL}/{bid}").status_code == 403
    assert client.post(f"{URL}/{bid}/payments", json=payment(bid * 10)).status_code == 403

    # Explicit Details grant unlocks Details only; Payment still requires explicit grant.
    state.grants.update(payroll_details=True, payroll_payment=False)
    summary2 = client.get(URL)
    assert summary2.status_code == 200
    assert summary2.json["details_allowed"] is True
    assert summary2.json["payment_actions_allowed"] is False
    detail = client.get(f"{URL}/{bid}")
    assert detail.status_code == 200
    assert detail.json["details_allowed"] is True
    assert detail.json["payment_actions_allowed"] is False
    assert client.post(f"{URL}/{bid}/payments", json=payment(bid * 10)).status_code == 403

    # Explicit Payment grant without Details still cannot bypass Details.
    state.grants.update(payroll_details=False, payroll_payment=True)
    assert client.get(f"{URL}/{bid}").status_code == 403
    assert client.post(f"{URL}/{bid}/payments", json=payment(bid * 10)).status_code == 403

    # Both explicit grants unlock payment recording.
    state.grants.update(payroll_details=True, payroll_payment=True)
    assert client.post(f"{URL}/{bid}/payments", json=payment(bid * 10)).status_code == 200


@pytest.mark.parametrize("oid,uid,bid", [(1, 11, 101), (3, 33, 301)])
def test_reversed_future_dated_payment_clears_future_badges_and_dates(api, oid, uid, bid):
    client, state = api
    state.me.update(organization_id=oid, user_id=uid)
    history = [
        {"event_id": "fut-1", "kind": "original", "amount": 95, "payment_date": "2026-12-19", "method": "check"},
        {"event_id": "rev-1", "kind": "reversal", "amount": -95, "payment_date": "2026-12-19",
         "reverses_event_id": "fut-1", "method": "check"},
    ]
    state.db.execute(
        "UPDATE payout_batch_lines SET payment_status='unpaid', payment_date=NULL, payout_details_json=? WHERE batch_id=?",
        (json.dumps({"settlement": {"payment_ledger_version": 1, "payment_history": history}}), bid),
    )
    listing = client.get(URL, query_string={"basis": "period", "from_date": "2026-11-01"}).json
    batch = next(item for item in listing["items"] if item["id"] == bid)
    assert batch["last_future_recorded_date"] is None
    assert batch["payment_summary"]["future_recorded"] == 0
    assert batch["payment_summary"]["future_payroll_entry_count"] == 0
    assert "future-dated record" not in batch["payroll_display"]["display_status_label"]

    detail = client.get(f"{URL}/{bid}").json
    line = detail["lines"][0]
    assert line["future_recorded"] == 0
    assert line["last_future_recorded_date"] is None
    assert "future-dated record" not in line["payment_status_label"]
    assert len(line["payments"]) == 2  # Original + reversal history preserved.
