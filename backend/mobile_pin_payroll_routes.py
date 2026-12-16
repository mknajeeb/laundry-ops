"""Narrow payroll API for a Payroll PIN session (not a desktop payroll API)."""

from contextlib import closing

from flask import current_app, jsonify, request

from backend.employee_mobile_pin_access import COLUMN_BY_KEY, get_access_row
from backend.mobile_pin_clock import employee_is_clocked_in, load_clock_requirements, pin_clock_error
from backend.mobile_pin_payroll import load_batch_detail, load_batch_list, parse_scope
from backend.ta_routes import get_db, ta_bp
from backend.tenant_entitlements import organization_module_enabled

PREFIX = "/payroll/mobile/batches"
GRANTS = ("payroll", "payroll_details", "payroll_payment")
PAYMENT_FIELDS = frozenset({
    "line_id", "payment_method", "payment_date", "check_number", "reference",
    "expected_outstanding",
})


def _session(cursor):
    from backend.app import current_user_from_token

    return current_user_from_token(cursor)


def _authorize(cursor, level):
    me = _session(cursor)
    if not me:
        return None, (jsonify({"error": "Unauthorized"}), 401)
    if me.get("pin_hub_module") != "payroll":
        return None, (jsonify({"error": "Forbidden"}), 403)
    oid, uid = int(me.get("organization_id") or 0), int(me.get("user_id") or 0)
    if not oid or not uid or not organization_module_enabled(cursor, oid, "payroll"):
        return None, (jsonify({"error": "Forbidden"}), 403)
    row = get_access_row(cursor, oid, uid) or {}
    grants = {key: bool(row.get(COLUMN_BY_KEY[key])) for key in GRANTS}
    if not all(grants.get(key) for key in GRANTS[:level]):
        return None, (jsonify({"error": "Forbidden"}), 403)
    clock_requirements = load_clock_requirements(cursor, oid, uid)
    clocked_in = (
        employee_is_clocked_in(cursor, uid)
        if any(grants.get(key) and clock_requirements.get(key) for key in GRANTS)
        else True
    )
    for key in GRANTS[:level]:
        blocked = pin_clock_error(key, clock_requirements.get(key, False), clocked_in=clocked_in)
        if blocked:
            return None, blocked
    details_allowed = bool(grants.get(GRANTS[1])) and (clocked_in or not clock_requirements.get(GRANTS[1]))
    payment_allowed = (
        details_allowed and bool(grants.get(GRANTS[2]))
        and (clocked_in or not clock_requirements.get(GRANTS[2]))
    )
    return (oid, uid, details_allowed, payment_allowed), None


def _with_access(level, handler):
    with closing(get_db()) as conn, closing(conn.cursor(dictionary=True)) as cursor:
        try:
            access, error = _authorize(cursor, level)
            if error:
                return error
            response = handler(conn, cursor, *access)
        except LookupError:
            return jsonify({"error": "Not found"}), 404
        except ValueError as exc:
            # The core may attach an HTTP status for a stale/concurrent payment.
            status = getattr(exc, "status", 400)
            return jsonify({"error": str(exc)}), status if status in (400, 404, 409) else 400
        except Exception:
            current_app.logger.exception("Mobile PIN payroll request failed")
            return jsonify({"error": "Payroll request failed"}), 500
        response.headers["Cache-Control"] = "no-store"
        return response


@ta_bp.get(PREFIX)
def mobile_pin_payroll_list():
    def handle(conn, cursor, oid, uid, details_allowed, payment_allowed):
        body = load_batch_list(cursor, oid, parse_scope(request.args))
        return jsonify({
            **body, "details_allowed": details_allowed, "payment_actions_allowed": payment_allowed,
        })

    return _with_access(1, handle)


@ta_bp.get(f"{PREFIX}/<int:batch_id>")
def mobile_pin_payroll_detail(batch_id):
    def handle(conn, cursor, oid, uid, details_allowed, payment_allowed):
        batch = load_batch_detail(cursor, oid, batch_id, payment_allowed=payment_allowed)
        if batch is None:
            raise LookupError()
        return jsonify({**batch, "details_allowed": details_allowed, "payment_actions_allowed": payment_allowed})

    return _with_access(2, handle)


def _payment_items(body):
    if not isinstance(body, dict) or set(body) != {"payments"}:
        raise ValueError("Provide a payments list.")
    payments = body["payments"]
    if not isinstance(payments, list) or not payments:
        raise ValueError("Provide at least one payment.")
    if any(not isinstance(item, dict) or item.keys() - PAYMENT_FIELDS for item in payments):
        raise ValueError("Invalid payment fields.")
    return payments


@ta_bp.post(f"{PREFIX}/<int:batch_id>/payments")
def mobile_pin_payroll_payments(batch_id):
    def handle(conn, cursor, oid, uid, details_allowed, payment_allowed):
        from backend.payroll_workflow import record_batch_payments

        payments = _payment_items(request.get_json(silent=True))
        result = record_batch_payments(
            conn, batch_id, oid, actor_user_id=uid, payments=payments,
        )
        return jsonify({"ok": True, "batch_id": batch_id, "count": result["count"]})

    return _with_access(3, handle)
