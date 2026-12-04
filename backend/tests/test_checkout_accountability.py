"""Checkout identity, PIN lanes, and clock-rule equivalence. No production database."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.checkout_accountability import (
    CheckoutDenied,
    authorize_checkout,
    business_today_et,
    checkout_actor,
    clock_blocks_checkout,
    order_is_rush,
)
from backend.checkout_history import history_checkout_copy_sql
from backend.employee_mobile_pin_access import resolve_employee_mobile_pin_access
from backend.tests.test_employee_mobile_pin_access import FakeCursor

ROOT = Path(__file__).resolve().parents[2]


def _me(**extra):
    base = {
        "user_id": 8,
        "display_name": "Luna",
        "username": "luna",
        "organization_id": 1,
        "session_id": 11,
        "roles": ["CHECKOUT"],
    }
    base.update(extra)
    return base


def _order(*, rush=False, org=1, order_id=41):
    return {
        "id": order_id,
        "organization_id": org,
        "rush_type": "RUSH" if rush else "WF",
        "date_clean": "2026-12-03",
    }


def _authorize(orders, *, pin_module, standard, rush, company=True, clock=None):
    grants = {"allow_standard": standard, "allow_rush": rush}

    def _grants(*_args, **_kwargs):
        return dict(grants)

    with patch(
        "backend.checkout_accountability.company_checkout_enabled", return_value=company
    ), patch(
        "backend.checkout_accountability.clock_blocks_checkout", return_value=clock
    ), patch(
        "backend.checkout_accountability.session_pin_hub_module", return_value=pin_module
    ), patch(
        "backend.checkout_accountability.pin_session_lane_grants", side_effect=_grants
    ):
        return authorize_checkout(MagicMock(), MagicMock(), _me(), orders), grants


@pytest.mark.parametrize(
    ("standard", "rush", "order_rush", "allowed"),
    [
        (False, False, False, False),
        (False, False, True, False),
        (True, False, False, True),
        (True, False, True, False),
        (False, True, False, False),
        (False, True, True, True),
        (True, True, False, True),
        (True, True, True, True),
    ],
)
def test_pin_lane_combinations(standard, rush, order_rush, allowed):
    orders = [_order(rush=order_rush)]
    if allowed:
        actor, _grants = _authorize(orders, pin_module="checkout", standard=standard, rush=rush)
        assert actor["employee"] == "Luna"
        assert actor["checked_out_by"] == "8"
    else:
        with pytest.raises(CheckoutDenied) as caught:
            _authorize(orders, pin_module="rush_checkout", standard=standard, rush=rush)
        assert caught.value.status == 403


def test_bulk_fails_when_any_order_is_outside_the_granted_lane():
    with pytest.raises(CheckoutDenied):
        _authorize(
            [_order(rush=False, order_id=1), _order(rush=True, order_id=2)],
            pin_module="checkout",
            standard=True,
            rush=False,
        )


def test_password_session_keeps_both_lanes_when_pin_grants_are_off():
    actor, grants_fn = _authorize(
        [_order(rush=False), _order(rush=True, order_id=2)],
        pin_module=None,
        standard=False,
        rush=False,
    )
    assert actor["checked_out_by"] == "8"
    assert grants_fn == {"allow_standard": False, "allow_rush": False}


def test_revoking_a_pin_grant_blocks_the_next_request_without_deleting_the_session():
    grants = {"allow_standard": True, "allow_rush": False}
    cursor = MagicMock()

    def _grants(*_args, **_kwargs):
        return dict(grants)

    with patch(
        "backend.checkout_accountability.company_checkout_enabled", return_value=True
    ), patch(
        "backend.checkout_accountability.clock_blocks_checkout", return_value=None
    ), patch(
        "backend.checkout_accountability.session_pin_hub_module", return_value="checkout"
    ), patch(
        "backend.checkout_accountability.pin_session_lane_grants", side_effect=_grants
    ):
        first = authorize_checkout(MagicMock(), cursor, _me(), [_order(rush=False)])
        assert first["employee"] == "Luna"
        grants["allow_standard"] = False
        with pytest.raises(CheckoutDenied):
            authorize_checkout(MagicMock(), cursor, _me(), [_order(rush=False)])
    sql = " ".join(str(call.args[0]) for call in cursor.execute.call_args_list if call.args)
    assert "DELETE" not in sql.upper()


def test_disabled_company_module_blocks_password_and_pin():
    for marker in (None, "checkout"):
        with pytest.raises(CheckoutDenied) as caught:
            _authorize([_order()], pin_module=marker, standard=True, rush=True, company=False)
        assert caught.value.status == 403


def test_cross_company_order_is_rejected():
    with pytest.raises(CheckoutDenied) as caught:
        _authorize([_order(org=3)], pin_module=None, standard=True, rush=True)
    assert "company" in caught.value.message.lower()


def test_actor_uses_server_identity_and_payroll_name_only_inside_the_same_company():
    named = checkout_actor(MagicMock(), _me())
    assert named["employee"] == "Luna"
    assert named["checked_out_by"] == "8"

    cursor = MagicMock()
    cursor.fetchone.return_value = {"first_name": "Other", "last_name": "Company"}
    with patch("backend.ta_helpers.table_has_column", return_value=True):
        fallback = checkout_actor(
            cursor,
            _me(display_name="", username="luna"),
        )
    assert fallback["employee"] == "Other Company"
    sql = cursor.execute.call_args.args[0]
    assert "u.organization_id = %s" in sql
    assert cursor.execute.call_args.args[1] == (8, 1)


def test_routes_ignore_client_employee_and_do_not_rewrite_history():
    app_src = (ROOT / "backend" / "app.py").read_text()
    history_src = (ROOT / "backend" / "checkout_history.py").read_text()
    page_src = (ROOT / "frontend" / "src" / "pages" / "CheckoutPage.jsx").read_text()
    assert 'employee = (data.get("employee")' not in app_src
    assert "checked_out_by" in app_src
    assert "UPDATE checkout_history_checkouts" not in history_src
    assert "FrontDesk" not in page_src
    assert app_src.count("tag_pin_unlock_session(") == 1


def test_archive_copies_checked_out_by_for_future_snapshots():
    columns, selected = history_checkout_copy_sql(include_checked_out_by=True)
    assert "checked_out_by" in columns
    assert "c.checked_out_by" in selected
    assert "c.employee" in selected
    plain_columns, plain_selected = history_checkout_copy_sql(include_checked_out_by=False)
    assert "checked_out_by" not in plain_columns
    assert "c.employee" in plain_selected


def test_unmarked_missing_row_keeps_checkout_off():
    """Current pre-marker fallback is Role + Take a Break. Checkout lanes stay off."""
    cur = FakeCursor()
    access = resolve_employee_mobile_pin_access(cur, 1, 8)
    assert access["switch_role"] is True
    assert access["take_break"] is True
    assert access["inventory"] is False
    assert access["checkout"] is False
    assert access["rush_checkout"] is False
    assert cur.access == {}


def test_marked_veewash_missing_row_keeps_checkout_off():
    cur = FakeCursor()
    cur.backfill_orgs[3] = 0
    cur.backfill_modes[3] = "legacy_grant"
    access = resolve_employee_mobile_pin_access(cur, 3, 10)
    assert access["clock"] is False
    assert access["checkout"] is False
    assert access["rush_checkout"] is False


def test_explicit_zero_row_stays_off():
    cur = FakeCursor()
    cur.backfill_orgs[1] = 0
    cur.access[(1, 8)] = {
        "clock": False,
        "switch_role": False,
        "take_break": True,
        "checklist": False,
        "inventory": False,
        "revenue_cost": False,
        "team_status": False,
        "cleaning_tasks": False,
        "cleaning_task_review": False,
        "checkout": False,
        "rush_checkout": False,
    }
    access = resolve_employee_mobile_pin_access(cur, 1, 8)
    assert access["checkout"] is False
    assert access["rush_checkout"] is False


def test_rush_classification_uses_the_supplied_business_date():
    assert order_is_rush({"rush_type": "RUSH"}, today=date(2026, 12, 3)) is True
    assert order_is_rush({"rush_type": "WF"}, today=date(2026, 12, 3)) is False
    assert order_is_rush({"date_clean": "2026-12-02"}, today=date(2026, 12, 3)) is True
    assert order_is_rush({"date_clean": "2026-12-03"}, today=date(2026, 12, 3)) is False
    assert business_today_et().isoformat()


def test_either_exemption_allows_operational_state_and_neither_requires_a_shift():
    from backend.ta_routes import get_operational_state

    conn = MagicMock()
    with patch("backend.ta_routes.user_clock_in_gate_exempt", return_value=True), patch(
        "backend.ta_routes.user_clock_geofence_exempt", return_value=False
    ):
        assert get_operational_state(conn, 8, None)["allowed"] is True
    with patch("backend.ta_routes.user_clock_in_gate_exempt", return_value=False), patch(
        "backend.ta_routes.user_clock_geofence_exempt", return_value=True
    ):
        assert get_operational_state(conn, 8, None)["allowed"] is True
    with patch("backend.ta_routes.user_clock_in_gate_exempt", return_value=False), patch(
        "backend.ta_routes.user_clock_geofence_exempt", return_value=False
    ):
        state = get_operational_state(conn, 8, None)
    assert state["allowed"] is False
    assert state["reasons"] == ["not_clocked_in"]


def test_users_without_ta_clock_are_not_given_a_new_clock_requirement():
    with patch("backend.checkout_accountability._has_ta_clock", return_value=False), patch(
        "backend.ta_routes.get_operational_state"
    ) as operational:
        assert clock_blocks_checkout(MagicMock(), MagicMock(), _me()) is None
    operational.assert_not_called()


def test_geofence_exemption_does_not_skip_the_clock_in_gate():
    with patch("backend.checkout_accountability._has_ta_clock", return_value=True), patch(
        "backend.checkout_accountability._clock_in_gate_requires_shift", return_value=True
    ), patch(
        "backend.checkout_accountability._active_shift_id", return_value=None
    ), patch(
        "backend.ta_routes.get_operational_state"
    ) as operational:
        message = clock_blocks_checkout(MagicMock(), MagicMock(), _me())
    assert message == "Clock in before checkout."
    operational.assert_not_called()


def test_clock_in_gate_exempt_still_uses_operational_state():
    with patch("backend.checkout_accountability._has_ta_clock", return_value=True), patch(
        "backend.checkout_accountability._clock_in_gate_requires_shift", return_value=False
    ), patch(
        "backend.checkout_accountability._active_shift_id", return_value=None
    ), patch(
        "backend.ta_routes.get_operational_state", return_value={"allowed": True, "reasons": []}
    ) as operational:
        assert clock_blocks_checkout(MagicMock(), MagicMock(), _me()) is None
    operational.assert_called_once()
    assert operational.call_args.kwargs["geofence_inside"] is None


def test_password_and_pin_sessions_share_the_clock_helper():
    calls = []

    def _clock(_conn, _cursor, me):
        calls.append(me.get("session_id"))
        return None

    with patch("backend.checkout_accountability.company_checkout_enabled", return_value=True), patch(
        "backend.checkout_accountability.clock_blocks_checkout", side_effect=_clock
    ), patch(
        "backend.checkout_accountability.session_pin_hub_module", side_effect=[None, "checkout"]
    ), patch(
        "backend.checkout_accountability.pin_session_lane_grants",
        return_value={"allow_standard": True, "allow_rush": True},
    ):
        authorize_checkout(MagicMock(), MagicMock(), _me(session_id=1), [_order()])
        authorize_checkout(MagicMock(), MagicMock(), _me(session_id=2), [_order()])
    assert calls == [1, 2]


class _DuplicateColumn(Exception):
    errno = 1060


def test_identity_schema_ignores_a_concurrent_duplicate_column():
    from backend.checkout_accountability import ensure_checkout_identity_schema

    cursor = MagicMock()
    cursor.execute.side_effect = _DuplicateColumn("Duplicate column name 'checked_out_by'")
    with patch("backend.ta_helpers.table_exists", return_value=True), patch(
        "backend.ta_helpers.table_has_column", return_value=False
    ), patch("backend.ta_helpers.invalidate_schema_cache") as invalidate:
        ensure_checkout_identity_schema(cursor)
    assert cursor.execute.call_count == 3
    assert invalidate.call_count == 3


def test_identity_schema_does_not_alter_columns_that_exist():
    from backend.checkout_accountability import ensure_checkout_identity_schema

    cursor = MagicMock()
    with patch("backend.ta_helpers.table_exists", return_value=True), patch(
        "backend.ta_helpers.table_has_column", return_value=True
    ):
        ensure_checkout_identity_schema(cursor)
    cursor.execute.assert_not_called()


def test_lane_permission_columns_ignore_a_concurrent_duplicate():
    from backend.employee_mobile_pin_access import ensure_checkout_lane_permission_columns

    cursor = MagicMock()
    cursor.execute.side_effect = _DuplicateColumn("Duplicate column name 'allow_checkout'")
    with patch("backend.employee_mobile_pin_access.table_exists", return_value=True), patch(
        "backend.employee_mobile_pin_access.table_has_column", return_value=False
    ), patch("backend.employee_mobile_pin_access.invalidate_schema_cache"):
        ensure_checkout_lane_permission_columns(cursor)
    assert cursor.execute.call_count == 2
