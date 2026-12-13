"""Employee PIN collection/return, Management history and Maintenance register."""

from contextlib import contextmanager
from datetime import date
from uuid import UUID

from flask import jsonify, request
from mysql.connector import IntegrityError, errorcode

from backend import external_partner_access as partner_access
from backend import external_partner_equipment as partner_equipment
from backend import recording_equipment as equipment
from backend import recording_equipment_permissions as permissions
from backend.db import get_db
from backend.employee_mobile_pin_access import get_access_row
from backend.employee_pin_hub import verify_hub_session_token
from backend.mobile_pin_clock import employee_is_clocked_in, load_clock_requirements, pin_clock_error
from backend.ta_helpers import table_exists, table_has_column
from backend.tenant_entitlements import organization_module_enabled
from backend.washpro_roles import role_codes_from_rows

EMPLOYEE_PATH = "/api/employee-pin/recording-equipment"
MANAGEMENT_PATH = "/api/management/recording-equipment"
MAINTENANCE_PATH = "/api/maintenance/recording-equipment"


def _private_json(body):
    response = jsonify(body)
    response.cache_control.no_store = True
    return response


def _error(code, message, status):
    return _private_json({"code": code, "error": message}), status


def _positive_id(value):
    return type(value) is int and 0 < value <= 2**64 - 1


def _pin_identity():
    token = request.headers.get("X-Pin-Hub-Token", "").strip()
    if not token:
        return None, _error("pin_required", "Enter your PIN to continue.", 401)
    try:
        return verify_hub_session_token(token), None
    except ValueError:
        return None, _error("session_expired", "Enter your PIN again.", 401)


def _company_gate(cursor, organization_id):
    if not organization_module_enabled(cursor, organization_id, equipment.MODULE, explicit_only=True):
        return _error("module_disabled", "Recording Equipment is not enabled for this company.", 403)
    return None


def _schema_gate(cursor):
    if not all(table_exists(cursor, table) for table in (equipment.TABLE, equipment.REGISTER, equipment.RESERVATION_AUDIT)):
        return _error("equipment_unavailable", "Recording Equipment is unavailable.", 503)
    if not all(table_has_column(cursor, equipment.TABLE, field) for field in (
        "recording_username", "serial_number", "returned_by_user_id", "returned_by_name", "return_reason",
    )):
        return _error("equipment_unavailable", "Recording Equipment is unavailable.", 503)
    if not all(table_has_column(cursor, equipment.REGISTER, field) for field in (
        "assigned_employee_id", "fixed_assignment",
    )):
        return _error("equipment_unavailable", "Recording Equipment is unavailable.", 503)
    return None


def _partner_schema_gate(cursor):
    if not all(table_exists(cursor, table) for table in (
        equipment.TABLE, equipment.REGISTER, partner_equipment.COLLECTION_SCOPE,
    )) or not all(table_has_column(cursor, table, "recording_username") for table in (
        equipment.TABLE, equipment.REGISTER,
    )):
        return _error("equipment_unavailable", "Recording Equipment is unavailable.", 503)
    return None


def _equipment_partner(me):
    if me.get("organization_id") != partner_access.COMPANY_ID:
        return None
    return partner_access.partner_for_user(me)


def _pin_grant(cursor, organization_id, employee_id):
    cursor.execute(
        """SELECT COALESCE(NULLIF(TRIM(display_name), ''), username) AS employee_name
           FROM users WHERE organization_id=%s AND id=%s AND active=1""",
        (organization_id, employee_id),
    )
    employee = cursor.fetchone()
    grant = get_access_row(cursor, organization_id, employee_id) if employee else None
    if not grant or not grant.get("allow_recording_equipment"):
        return None
    # A signed employee PIN token carries ids, not roles. Classify that
    # employee independently of the bearer session, even on a mixed account.
    if organization_id == partner_access.COMPANY_ID:
        cursor.execute(
            "SELECT r.code FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=%s",
            (employee_id,),
        )
        identity = {"organization_id": organization_id, "roles": role_codes_from_rows(cursor.fetchall())}
        if _equipment_partner(identity) is not None:
            return None
    return employee


def _can_collect(cursor, organization_id, employee_id):
    required = load_clock_requirements(cursor, organization_id, employee_id)
    return not required[equipment.MODULE] or employee_is_clocked_in(cursor, employee_id)


def _check_in(conn, cursor, organization_id, employee_id, employee_name, data, can_collect):
    phone = data.get("phone_number")
    if type(phone) is not int or not 1 <= phone <= 20:
        return _error("invalid_phone", "Select a phone number from 1 to 20.", 400)
    try:
        request_id = str(UUID(data.get("request_id", "")))
    except (AttributeError, TypeError, ValueError):
        return _error("invalid_request_id", "A request ID is required.", 400)
    prior = equipment.request_phone(cursor, organization_id, employee_id, request_id)
    if prior is not None:
        if prior != phone:
            return _error("request_conflict", "This request was already used for a different phone.", 409)
        return None
    if not can_collect:
        return pin_clock_error(equipment.MODULE, True, clocked_in=False)
    try:
        equipment.collect(cursor, organization_id, employee_id, employee_name, phone, request_id)
        # Both base and W5 end a newly created checkout with a single INSERT.
        # Their racing-idempotent early return ends with a SELECT, which cannot
        # supply a new lastrowid. Read the result before any other SQL runs.
        assignment_id = cursor.lastrowid if cursor.rowcount == 1 else None
    except equipment.InactivePhone:
        conn.rollback()
        return _error("phone_inactive", "That phone is inactive.", 409)
    except equipment.ReservedPhone:
        conn.rollback()
        return _error("phone_reserved", "That phone is reserved for another employee.", 409)
    except IntegrityError as exc:
        if exc.errno != errorcode.ER_DUP_ENTRY:
            raise
        # Release the old read snapshot before inspecting the winning transaction.
        conn.rollback()
        prior = equipment.request_phone(cursor, organization_id, employee_id, request_id)
        if prior == phone:
            return None
        if prior is not None:
            return _error("request_conflict", "This request was already used for a different phone.", 409)
        if equipment.has_active_assignment(cursor, organization_id, employee_id):
            return _error("already_assigned", "Return your current phone first.", 409)
        return _error("phone_unavailable", "That phone is already assigned.", 409)
    try:
        if assignment_id:
            customer = partner_access.equipment_capture_customer(cursor, organization_id, phone)
            if customer is not None and partner_equipment.is_customer_employee(
                cursor, organization_id, employee_id, customer,
            ):
                if not table_exists(cursor, partner_equipment.COLLECTION_SCOPE):
                    conn.rollback()
                    return _error("equipment_unavailable", "Recording Equipment is unavailable.", 503)
                partner_equipment.record_collection(cursor, organization_id, assignment_id, customer)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return None


def _check_out(conn, cursor, organization_id, employee_id, data):
    assignment_id = data.get("assignment_id")
    if not _positive_id(assignment_id):
        return None, _error("invalid_assignment", "An assignment ID is required.", 400)
    receipt = equipment.return_assignment(cursor, organization_id, employee_id, assignment_id)
    if not receipt:
        return None, _error("assignment_not_found", "Assignment not found.", 404)
    conn.commit()
    return receipt, None


@contextmanager
def _connection():
    conn = get_db()
    try:
        cursor = conn.cursor(dictionary=True)
        try:
            yield conn, cursor
        finally:
            cursor.close()
    finally:
        conn.close()


def _staff_identity(cursor, require_user, key):
    me, error, status = require_user(cursor)
    if error is not None:
        return None, (error, status)
    return _staff_access(cursor, me, key)


def _staff_access(cursor, me, key):
    if _equipment_partner(me) is not None:
        return None, _error("access_denied", "Staff Recording Equipment access required.", 403)
    oid = int(me.get("organization_id") or 0)
    uid = int(me.get("user_id") or 0)
    if oid <= 0 or uid <= 0:
        return None, _error("access_denied", "Recording Equipment access required.", 403)
    denied = _company_gate(cursor, oid)
    if denied:
        return None, denied
    if key not in permissions.explicit_permission_keys(cursor, oid, uid):
        return None, _error("access_denied", "Recording Equipment permission required.", 403)
    denied = _schema_gate(cursor)
    return (oid, uid, me), denied


def _history_filters(args, *, partner=False):
    filters = {}
    if "summary_only" in args:
        if args["summary_only"] not in ("0", "1"):
            raise ValueError()
        filters["summary_only"] = args["summary_only"] == "1"
    if "before_id" in args:
        if partner:
            filters["before_id"] = args["before_id"]
        else:
            before_id = int(args["before_id"])
            if not _positive_id(before_id):
                raise ValueError()
            filters["before_id"] = before_id
    if "date" in args:
        day = date.fromisoformat(args["date"])
        if day.isoformat() != args["date"] or day == date.max or day.year < 1000:
            raise ValueError()
        filters["day"] = day
    if "phone_number" in args:
        phone_number = int(args["phone_number"])
        if not 1 <= phone_number <= 20:
            raise ValueError()
        filters["phone_number"] = phone_number
    if "employee" in args:
        employee = args["employee"].strip()
        if len(employee) > 255:
            raise ValueError()
        filters["employee"] = employee
    if "status" in args:
        statuses = ("in_use", "overdue", "returned", "inactive", "available")
        if args["status"] not in statuses and not (partner and args["status"] == "unavailable"):
            raise ValueError()
        filters["status"] = args["status"]
    return filters


def _actor_name(me, uid):
    return (me.get("display_name") or "").strip() or me.get("username") or str(uid)


def _mapping_input(data):
    if not isinstance(data, dict) or type(data.get("active")) is not bool:
        raise ValueError()
    mapping = {"active": data["active"]}
    for field in ("recording_username", "serial_number"):
        if field not in data:
            raise ValueError()
        value = data[field]
        if value is not None and (not isinstance(value, str) or len(value.strip()) > 191):
            raise ValueError()
        mapping[field] = (value.strip() or None) if value is not None else None
    if "fixed_assignment" in data or "assigned_employee_id" in data:
        fixed, assignee = data.get("fixed_assignment"), data.get("assigned_employee_id")
        if type(fixed) is not bool or "assigned_employee_id" not in data:
            raise ValueError()
        if assignee is not None and not (type(assignee) is int and 0 < assignee <= 2**31 - 1):
            raise ValueError()
        mapping.update(assigned_employee_id=assignee, fixed_assignment=fixed)
    return mapping


def register_recording_equipment_routes(app, *, require_user):
    @app.get(EMPLOYEE_PATH, defaults={"action": None})
    @app.post(f"{EMPLOYEE_PATH}/check-in", defaults={"action": "check-in"})
    @app.post(f"{EMPLOYEE_PATH}/check-out", defaults={"action": "check-out"})
    def recording_equipment_pin(action):
        claims, denied = _pin_identity()
        if denied:
            return denied
        oid, uid = claims["organization_id"], claims["employee_id"]
        with _connection() as (conn, cursor):
            if request.headers.get("Authorization"):
                me, _, _ = require_user(cursor)
                if me and _equipment_partner(me) is not None:
                    return _error("access_denied", "Staff Recording Equipment access required.", 403)
            denied = _company_gate(cursor, oid)
            if denied:
                return denied
            employee = _pin_grant(cursor, oid, uid)
            if not employee:
                return _error("access_denied", "Recording Equipment is not available for this employee.", 403)
            denied = _schema_gate(cursor)
            if denied:
                return denied
            data = request.get_json(silent=True) if action else None
            if action and not isinstance(data, dict):
                return _error("invalid_request", "Expected a JSON object.", 400)

            receipt = None
            if action == "check-out":
                # The return is never conditional on attendance.
                receipt, denied = _check_out(conn, cursor, oid, uid, data)
                if denied:
                    return denied
            can_collect = _can_collect(cursor, oid, uid)
            if action == "check-in":
                denied = _check_in(conn, cursor, oid, uid, employee["employee_name"], data, can_collect)
                if denied:
                    return denied
            state = equipment.employee_status(cursor, oid, uid, can_check_in=can_collect)
            if receipt is not None:
                state["returned_assignment"] = receipt
            return _private_json(state)

    @app.get(MANAGEMENT_PATH)
    def recording_equipment_management():
        with _connection() as (_, cursor):
            me, error, status = require_user(cursor)
            if error is not None:
                return error, status
            partner = _equipment_partner(me)
            if partner is not None:
                if partner != partner_access.PARTNER_KEY:
                    return _error("access_denied", "Recording Equipment access required.", 403)
                scope = partner_access.equipment_scope(cursor, me)
                oid = int(me.get("organization_id") or 0)
                if not scope or oid <= 0:
                    return _error("access_denied", "Recording Equipment access required.", 403)
                denied = _company_gate(cursor, oid) or _partner_schema_gate(cursor)
                if denied:
                    return denied
                try:
                    filters = _history_filters(request.args, partner=True)
                    result = partner_equipment.management_status(cursor, oid, scope, **filters)
                except ValueError:
                    return _error("invalid_history_filter", "Invalid history filter.", 400)
                return _private_json(result)
            identity, denied = _staff_access(cursor, me, permissions.VIEW)
            if denied:
                return denied
            oid, _, _ = identity
            try:
                filters = _history_filters(request.args)
            except ValueError:
                return _error("invalid_history_filter", "Invalid history filter.", 400)
            return _private_json(equipment.management_status(cursor, oid, **filters))

    @app.post(f"{MANAGEMENT_PATH}/exceptional-return")
    def recording_equipment_exceptional_return():
        with _connection() as (conn, cursor):
            identity, denied = _staff_identity(cursor, require_user, permissions.RETURNS)
            if denied:
                return denied
            oid, uid, me = identity
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or not _positive_id(data.get("assignment_id")):
                return _error("invalid_assignment", "An assignment ID is required.", 400)
            reason = data.get("reason")
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
                return _error("invalid_reason", "Enter a return reason (1–500 characters).", 400)
            result = equipment.exceptional_return(cursor, oid, data["assignment_id"], uid, _actor_name(me, uid), reason.strip())
            if result == "missing":
                return _error("assignment_not_found", "Assignment not found.", 404)
            if result == "already_returned":
                return _error("already_returned", "This assignment was already returned.", 409)
            conn.commit()
            return _private_json({"ok": True})

    @app.get(f"{MANAGEMENT_PATH}/<int:phone>/reservation-history")
    def recording_equipment_reservations(phone):
        with _connection() as (_, cursor):
            identity, denied = _staff_identity(cursor, require_user, permissions.VIEW)
            if denied:
                return denied
            if not 1 <= phone <= 20:
                return _error("invalid_phone", "Select a phone number from 1 to 20.", 400)
            raw_before_id = request.args.get("before_id")
            try:
                before_id = int(raw_before_id) if raw_before_id is not None else None
                if before_id is not None and not _positive_id(before_id):
                    raise ValueError()
            except ValueError:
                return _error("invalid_history_filter", "Invalid history filter.", 400)
            return _private_json(equipment.reservation_history(cursor, identity[0], phone, before_id))

    @app.get(f"{MAINTENANCE_PATH}/employees")
    def recording_equipment_employees():
        with _connection() as (_, cursor):
            identity, denied = _staff_identity(cursor, require_user, permissions.MANAGE)
            if denied:
                return denied
            search = request.args.get("q", "").strip()
            if len(search) > 255:
                return _error("invalid_employee_search", "Employee search is too long.", 400)
            return _private_json({"employees": equipment.employee_options(cursor, identity[0], search)})

    @app.get(MAINTENANCE_PATH)
    @app.put(f"{MAINTENANCE_PATH}/<int:phone>")
    def recording_equipment_register(phone=None):
        with _connection() as (conn, cursor):
            identity, denied = _staff_identity(cursor, require_user, permissions.MANAGE)
            if denied:
                return denied
            oid, uid, me = identity
            if phone is None:
                return _private_json({"phones": equipment.phone_status(cursor, oid, include_assignment=False)})
            if not 1 <= phone <= 20:
                return _error("invalid_phone", "Select a phone number from 1 to 20.", 400)
            try:
                mapping = _mapping_input(request.get_json(silent=True))
            except ValueError:
                return _error("invalid_mapping", "Provide active status and valid mapping fields.", 400)
            try:
                equipment.save_mapping(cursor, oid, phone, manager_id=uid, manager_name=_actor_name(me, uid), **mapping)
                conn.commit()
            except equipment.PhoneInUse:
                conn.rollback()
                return _error("phone_in_use", "Return this phone before changing its configuration.", 409)
            except equipment.InvalidAssignee:
                conn.rollback()
                return _error("invalid_assignee", "Select an active employee from this company.", 400)
            except IntegrityError as exc:
                conn.rollback()
                if exc.errno != errorcode.ER_DUP_ENTRY:
                    raise
                return _error("mapping_conflict", "This username or serial number is already assigned.", 409)
            rows = equipment.phone_status(cursor, oid, include_assignment=False, phone_number=phone)
            return _private_json({"phone": rows[0]})
