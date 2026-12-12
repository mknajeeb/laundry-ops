"""Shift Analysis Dashboard API routes."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from flask import jsonify, request

from backend.db import get_db
from backend.rinse_folding_period import parse_range_from_request
from backend.rinse_shift_operational_exceptions import filter_operational_records
from backend.rinse_shift_analysis import (
    build_operational_dashboard_data,
    build_shift_analysis_summary,
    enrich_record_scoring_fields,
    filter_lifecycle_pending_rows,
    get_pending_bag_status,
    _parse_evaluation_time,
)
from backend.rinse_scan_time import json_safe_rinse
from backend.shift_capacity_planner import simulate_shift_capacity

logger = logging.getLogger(__name__)


def _public_server_error(user_message: str, exc: BaseException):
    """Log full traceback; never expose raw exception text to clients."""
    logger.exception("%s", user_message, exc_info=exc)
    return jsonify({"error": user_message}), 500


def roles_from_user(me) -> set[str]:
    """Normalize ``me.roles`` / ``me.role`` to an uppercased string set.

    ``roles`` may arrive as a list (portal users) or a comma-separated string.
    Never put a list into a set literal — that raises ``unhashable type: 'list'``.
    """
    if not isinstance(me, dict):
        return set()
    raw = me.get("roles")
    if raw is None or raw == "":
        raw = me.get("role") or []
    if isinstance(raw, str):
        return {part.strip().upper() for part in raw.split(",") if part.strip()}
    if isinstance(raw, (list, tuple, set)):
        return {str(r).upper() for r in raw if r is not None and str(r).strip()}
    return {str(raw).upper()} if raw else set()


def _sync_schedule_template(conn, cursor, organization_id: int, week_start) -> dict | None:
    """Re-sync later weeks when ``week_start`` is the active template week (call before commit)."""
    from backend.weekly_schedule_template import propagate_template_if_source

    return propagate_template_if_source(conn, cursor, organization_id, week_start)


def _responsibility_assignment_payload(cursor, organization_id: int, week_start, before_rows, **extra) -> dict:
    """Assignment rows that changed. Does not rebuild workers, shifts, or hour totals."""
    from backend.planned_weekly_schedule_responsibilities import responsibility_change_patch

    payload = {
        "week_start": week_start.isoformat() if isinstance(week_start, date) else str(week_start)[:10],
        "responsibility_update": responsibility_change_patch(cursor, organization_id, week_start, before_rows),
    }
    payload.update(extra)
    return payload


def _sync_entry_day_tasks(cursor, organization_id: int, week_start, entry, body) -> str | None:
    """Shift dialog ``tasks`` replace that employee's tasks for the shift's day (no-op when absent)."""
    if not entry or "tasks" not in (body or {}):
        return None
    from backend.planned_weekly_schedule_responsibilities import sync_day_tasks

    _, err = sync_day_tasks(
        cursor,
        organization_id,
        week_start=week_start,
        user_id=int(entry["user_id"]),
        day_of_week=int(entry["day_of_week"]),
        tasks=body.get("tasks"),
    )
    return err


def _entry_storage(entry) -> date:
    from backend.weekly_schedule_week import parse_schedule_date

    storage = parse_schedule_date(entry.get("week_start"))
    if storage is None:
        raise ValueError("schedule week_start is missing")
    return storage


def _entry_display_monday(entry) -> date:
    from backend.weekly_schedule_week import display_monday_for_storage

    return display_monday_for_storage(_entry_storage(entry), int(entry.get("day_of_week") or 0))


def _display_week_payload(conn, cursor, organization_id: int, monday: date, user_roles):
    from backend.planned_weekly_schedule import build_week_payload

    return build_week_payload(
        conn,
        cursor,
        organization_id,
        week_start=monday,
        user_roles=user_roles,
        display_week=True,
    )


def _merged_responsibility_payload(cursor, organization_id: int, before_by_week: dict, display_monday: date, **extra):
    from backend.planned_weekly_schedule_responsibilities import responsibility_change_patch

    removed: list[int] = []
    rows: list[dict] = []
    seen: set[int] = set()
    for week, before in before_by_week.items():
        patch = responsibility_change_patch(cursor, organization_id, week, before)
        removed.extend(int(rid) for rid in patch.get("removed_ids") or [])
        for row in patch.get("responsibilities") or []:
            rid = int(row.get("id") or 0)
            if rid in seen:
                continue
            seen.add(rid)
            rows.append(row)
    payload = {
        "week_start": display_monday.isoformat(),
        "responsibility_update": {"removed_ids": removed, "responsibilities": rows},
    }
    payload.update(extra)
    return payload


def register_rinse_shift_analysis_routes(
    app,
    *,
    require_user,
    require_admin,
    require_admin_or_ops=None,
    user_org_id,
    parse_date_value,
):
    @app.route("/rinse/shift-analysis/summary", methods=["GET"])
    def rinse_shift_analysis_summary():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            period_start, period_end, _period_label, date_field = parse_range_from_request(
                request.args, parse_date_value
            )
            if not isinstance(period_start, date) or not isinstance(period_end, date):
                return jsonify({"error": "date_start and date_end required"}), 400
            raw_acts = request.args.get("processing_activities") or ""
            acts = [a.strip().lower() for a in raw_acts.split(",") if a.strip()] or None
            eval_at = _parse_evaluation_time(request.args.get("evaluation_time"))
            payload = build_shift_analysis_summary(
                cursor,
                tenant_oid,
                period_start=period_start,
                period_end=period_end,
                date_field=date_field,
                processing_activities=acts,
                evaluation_time=eval_at,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/pending", methods=["GET"])
    def rinse_shift_analysis_pending():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            target_raw = request.args.get("date") or request.args.get("date_end") or request.args.get("date_start")
            target = parse_date_value(target_raw) if target_raw else None
            if not isinstance(target, date):
                return jsonify({"error": "date required"}), 400
            eval_at = _parse_evaluation_time(request.args.get("evaluation_time"))
            payload = get_pending_bag_status(
                cursor,
                tenant_oid,
                target_date=target,
                evaluation_time=eval_at,
            )
            return jsonify(json_safe_rinse(payload))
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/records", methods=["GET"])
    def rinse_shift_analysis_records():
        from backend.rinse_folding_registry import list_folding_performance_rows

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            period_start, period_end, _period_label, date_field = parse_range_from_request(
                request.args, parse_date_value
            )
            try:
                limit = min(500, max(1, int(request.args.get("limit", 200))))
            except (TypeError, ValueError):
                limit = 200
            scoring_filter = (request.args.get("scoring_filter") or "").strip().lower()
            included = None
            if scoring_filter == "scoring":
                included = True
            elif scoring_filter in ("not_scoring", "not-scoring", "excluded"):
                included = False
            payload = list_folding_performance_rows(
                cursor,
                tenant_oid,
                period_start=period_start if isinstance(period_start, date) else None,
                period_end=period_end if isinstance(period_end, date) else None,
                date_field=date_field,
                user_name=(request.args.get("user_name") or "").strip() or None,
                bag_id=(request.args.get("bag_id") or "").strip() or None,
                customer=(request.args.get("customer") or "").strip() or None,
                status=(request.args.get("status") or "").strip().upper() or None,
                exception_code=(request.args.get("exception_code") or "").strip() or None,
                included_in_scoring=included,
                limit=limit,
                offset=0,
                include_total=True,
            )
            raw_rows = payload.get("rows") if isinstance(payload, dict) else payload
            rows = [enrich_record_scoring_fields(r) for r in (raw_rows or [])]
            out = payload if isinstance(payload, dict) else {"rows": rows, "total": len(rows), "limit": limit, "offset": 0}

            operational_filter = (request.args.get("operational_filter") or "").strip()
            lifecycle_group = (request.args.get("lifecycle_group") or "").strip() or None
            lifecycle_filter = (request.args.get("lifecycle_filter") or "").strip().lower() or None
            lifecycle_status = (request.args.get("lifecycle_status") or "").strip().upper() or None
            rush_group = (request.args.get("rush_group") or "").strip().lower() or None
            if lifecycle_group or lifecycle_filter or lifecycle_status or rush_group:
                target = period_end if isinstance(period_end, date) else None
                if target:
                    eval_at = _parse_evaluation_time(request.args.get("evaluation_time"))
                    pending_payload = get_pending_bag_status(
                        cursor,
                        tenant_oid,
                        target_date=target,
                        evaluation_time=eval_at,
                    )
                    life_rows = filter_lifecycle_pending_rows(
                        pending_payload.get("rows") or [],
                        rush_group=rush_group,
                        lifecycle_group=lifecycle_group,
                        lifecycle_status=lifecycle_status,
                        filter_kind=lifecycle_filter,
                    )
                    return jsonify(
                        json_safe_rinse(
                            {
                                **out,
                                "rows": life_rows,
                                "total": len(life_rows),
                                "activity": "lifecycle",
                                "status_model": pending_payload.get("status_model"),
                            }
                        )
                    )

            if operational_filter:
                target = period_end if isinstance(period_end, date) else None
                if target:
                    from backend.rinse_processing_settings import get_processing_settings

                    pending_payload = get_pending_bag_status(cursor, tenant_oid, target_date=target)
                    proc_settings = get_processing_settings(cursor, tenant_oid)
                    reject_limit = int(proc_settings.get("reject_no_start_cleaning_minutes") or 30)
                    operational = build_operational_dashboard_data(
                        cursor,
                        tenant_oid,
                        pending_payload=pending_payload,
                        reject_no_start_cleaning_minutes=reject_limit,
                    )
                    op_rows = filter_operational_records(
                        operational.get("records") or [],
                        drill_filter=operational_filter,
                    )
                    return jsonify(json_safe_rinse({**out, "rows": op_rows, "total": len(op_rows), "activity": "operational"}))

            return jsonify(json_safe_rinse({**out, "rows": rows, "activity": "folding"}))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/simple", methods=["GET"])
    def rinse_shift_analysis_simple():
        """Simplified Scope A / Scope B performance payload (backend-first)."""
        from backend.rinse_simple_shift_performance import build_simple_shift_performance_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            period_start, period_end, _period_label, _date_field = parse_range_from_request(
                request.args, parse_date_value
            )
            if not isinstance(period_start, date) or not isinstance(period_end, date):
                return jsonify({"error": "date_start and date_end required"}), 400
            eval_at = _parse_evaluation_time(request.args.get("evaluation_time"))
            include_debug = str(
                request.args.get("include_debug") or request.args.get("debug") or ""
            ).strip().lower() in (
                "1",
                "true",
                "yes",
            )
            summary_only = str(request.args.get("summary_only") or "1").strip().lower() not in (
                "0",
                "false",
                "no",
            )
            if include_debug:
                summary_only = False
            payload = build_simple_shift_performance_payload(
                cursor,
                tenant_oid,
                period_start=period_start,
                period_end=period_end,
                evaluation_time=eval_at,
                include_debug=include_debug,
                slim_records=True,
                summary_only=summary_only,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/completion-review", methods=["GET"])
    def rinse_completion_review_list():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            raw_day = request.args.get("date") or request.args.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else date.today()
            if not isinstance(day, date):
                day = date.today()
            sync = str(request.args.get("sync") or "1").lower() not in ("0", "false", "no")
            from backend.rinse_completion_review import build_completion_review_dashboard_block

            confirmed = request.args.get("confirmed_completed_count")
            confirmed_n = int(confirmed) if confirmed not in (None, "") else None
            block = build_completion_review_dashboard_block(
                cursor,
                org,
                selected_date_et=day,
                confirmed_completed_count=confirmed_n,
                sync=sync,
            )
            return jsonify(json_safe_rinse(block))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/completion-review/<bag_id>/confirm",
        methods=["POST"],
    )
    def rinse_completion_review_confirm(bag_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from datetime import datetime as dt

            from backend.rinse_completion_review import confirm_completion_review

            emp = str(body.get("employee") or "").strip()
            completion_raw = body.get("completion_at") or body.get("completion_end_time")
            completion_at = None
            if isinstance(completion_raw, str) and completion_raw.strip():
                try:
                    completion_at = dt.fromisoformat(completion_raw.replace("Z", ""))
                except ValueError:
                    completion_at = None
            day_raw = body.get("selected_date_et") or body.get("completion_date") or body.get("date")
            day = parse_date_value(day_raw) if day_raw else date.today()
            if not isinstance(day, date):
                day = date.today()
            weight = body.get("weight_lbs")
            if weight is not None and weight != "":
                try:
                    weight = float(weight)
                except (TypeError, ValueError):
                    return jsonify({"error": "weight_lbs must be a number"}), 400
            else:
                weight = None
            out = confirm_completion_review(
                cursor,
                org,
                bag_id,
                employee=emp,
                completion_at=completion_at,
                selected_date_et=day,
                weight_lbs=weight,
                review_note=body.get("review_note") or body.get("note"),
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(out), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/completion-review/<bag_id>/resolve",
        methods=["POST"],
    )
    def rinse_completion_review_resolve(bag_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from backend.rinse_completion_review import resolve_completion_review

            resolution = str(body.get("resolution") or "").strip().upper()
            out = resolve_completion_review(
                cursor,
                org,
                bag_id,
                resolution=resolution,
                review_note=body.get("review_note") or body.get("note"),
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(out), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/completion-review/batch-confirm", methods=["POST"])
    def rinse_completion_review_batch_confirm():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from backend.rinse_completion_review import batch_confirm_completion_reviews

            day_raw = body.get("selected_date_et") or body.get("date")
            day = parse_date_value(day_raw) if day_raw else date.today()
            if not isinstance(day, date):
                day = date.today()
            items = body.get("items") or body.get("bags") or []
            out = batch_confirm_completion_reviews(
                cursor,
                org,
                items,
                selected_date_et=day,
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(out), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/drilldown", methods=["GET"])
    def rinse_veewash_step1_drilldown():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            raw_day = request.args.get("date") or request.args.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else date.today()
            if not isinstance(day, date):
                day = date.today()
            from backend.rinse_veewash_step1_api import (
                build_drilldown,
                normalize_step1_queue_metric,
            )

            # Prefer explicit queue=; fall back to metric= for compatibility.
            raw_queue = request.args.get("queue") or request.args.get("metric") or "review_required"
            metric = normalize_step1_queue_metric(raw_queue)
            out = build_drilldown(
                cursor,
                org,
                selected_date_et=day,
                metric=metric,
                service=str(request.args.get("service") or "all"),
                rush=str(request.args.get("rush") or "all"),
                include_details=str(request.args.get("include_details") or "").lower()
                in ("1", "true", "yes"),
                bag_id=request.args.get("bag_id"),
                page=int(request.args.get("page") or 1),
                page_size=int(request.args.get("page_size") or 25),
                reason_code=request.args.get("reason_code") or request.args.get("reason"),
                q=request.args.get("q") or request.args.get("search"),
            )
            if isinstance(out, dict):
                out["queue"] = metric
                out["service"] = str(request.args.get("service") or "all")
                out["rush"] = str(request.args.get("rush") or "all")
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            metric = str(request.args.get("queue") or request.args.get("metric") or "")
            if metric in ("review_required", "review"):
                return _public_server_error("Unable to load WF Review right now.", exc)
            return _public_server_error("Unable to load workload details.", exc)
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/correct", methods=["POST"])
    def rinse_veewash_step1_correct():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from backend.rinse_veewash_step1_api import apply_step1_correction

            out = apply_step1_correction(
                cursor,
                org,
                bag_id=str(body.get("bag_id") or ""),
                action=str(body.get("action") or ""),
                body=body,
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
                actor_display_name=(
                    (me.get("display_name") or me.get("username"))
                    if isinstance(me, dict)
                    else None
                ),
            )
            if not out.get("ok"):
                conn.rollback()
                status = int(out.get("status") or 400)
                if status not in (400, 409, 422):
                    status = 400
                return jsonify(out), status
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return _public_server_error("Unable to save WF Review right now.", exc)
        finally:
            cursor.close()
            conn.close()

    def _require_manager_or_admin(me) -> tuple[bool, Any, int | None]:
        roles = roles_from_user(me)
        if roles.intersection({"ADMIN", "OPS", "SUPER_ADMIN", "PLATFORM_ADMIN", "MANAGER"}):
            return True, None, None
        role_blob = " ".join(sorted(roles))
        if "ADMIN" in role_blob or "OPS" in role_blob or "MANAGER" in role_blob:
            return True, None, None
        return False, jsonify({"error": "manager_or_admin_required"}), 403

    @app.route("/rinse/bulk-workitems", methods=["GET"])
    def rinse_bulk_workitems_list():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            from backend.rinse_bulk_workitems import list_workitems

            include_inactive = str(request.args.get("include_inactive") or "1").lower() in (
                "1",
                "true",
                "yes",
            )
            rows = list_workitems(cursor, org, include_inactive=include_inactive)
            conn.commit()
            return jsonify({"ok": True, "workitems": json_safe_rinse(rows)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/bulk-workitems", methods=["POST"])
    def rinse_bulk_workitems_create():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            ok, err_j, err_c = _require_manager_or_admin(me)
            if not ok:
                return err_j, err_c
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from backend.rinse_bulk_workitems import create_workitem

            row = create_workitem(
                cursor,
                org,
                name=str(body.get("name") or ""),
                current_unit_price=body.get("current_unit_price") or body.get("unit_price") or 0,
                display_order=int(body.get("display_order") or 100),
                active=bool(body.get("active", True)),
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
                actor_display_name=(
                    (me.get("display_name") or me.get("username"))
                    if isinstance(me, dict)
                    else None
                ),
            )
            conn.commit()
            return jsonify({"ok": True, "workitem": json_safe_rinse(row)})
        except ValueError as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/bulk-workitems/<int:workitem_id>", methods=["PUT", "PATCH"])
    def rinse_bulk_workitems_update(workitem_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            ok, err_j, err_c = _require_manager_or_admin(me)
            if not ok:
                return err_j, err_c
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            from backend.rinse_bulk_workitems import update_workitem

            row = update_workitem(
                cursor,
                org,
                workitem_id,
                name=body.get("name"),
                current_unit_price=body.get("current_unit_price", body.get("unit_price")),
                display_order=body.get("display_order"),
                active=body.get("active"),
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
                actor_display_name=(
                    (me.get("display_name") or me.get("username"))
                    if isinstance(me, dict)
                    else None
                ),
            )
            conn.commit()
            return jsonify({"ok": True, "workitem": json_safe_rinse(row)})
        except ValueError as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/bulk-workitems/<int:workitem_id>", methods=["DELETE"])
    def rinse_bulk_workitems_delete(workitem_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            ok, err_j, err_c = _require_manager_or_admin(me)
            if not ok:
                return err_j, err_c
            org = user_org_id(me)
            from backend.rinse_bulk_workitems import delete_workitem

            out = delete_workitem(cursor, org, workitem_id)
            conn.commit()
            return jsonify(out)
        except ValueError as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/bulk-workitems/revenue", methods=["GET"])
    def rinse_bulk_workitems_revenue():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            from backend.rinse_bulk_workitems import build_bulk_revenue_rows

            raw_day = request.args.get("date") or request.args.get("shift_date_et")
            start_raw = request.args.get("start_date")
            end_raw = request.args.get("end_date")
            day = parse_date_value(raw_day) if raw_day else None
            start_d = parse_date_value(start_raw) if start_raw else None
            end_d = parse_date_value(end_raw) if end_raw else None
            rows = build_bulk_revenue_rows(
                cursor,
                org,
                shift_date_et=day if isinstance(day, date) else None,
                start_date=start_d if isinstance(start_d, date) else None,
                end_date=end_d if isinstance(end_d, date) else None,
            )
            return jsonify({"ok": True, "rows": json_safe_rinse(rows), "count": len(rows)})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/day-status", methods=["GET"])
    def rinse_veewash_step1_day_status():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            raw_day = request.args.get("date") or request.args.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else date.today()
            if not isinstance(day, date):
                day = date.today()
            from backend.rinse_veewash_shift_day import (
                get_day_record,
                list_close_audit,
                validate_close,
                build_or_load_step1_for_date,
                load_day_bags,
            )
            from backend.rinse_shift_day_close_archive import (
                build_close_confirmation_summary,
            )

            # May archive yesterday on ET rollover (Release B); commit that freeze.
            _wl, summary, day_rec = build_or_load_step1_for_date(
                cursor, org, day, persist_live=False, include_bag_rows=False
            )
            try:
                conn.commit()
            except Exception:
                pass
            day_bags = load_day_bags(cursor, org, day)
            validation = validate_close(
                summary or {},
                cursor=cursor,
                organization_id=org,
                shift_date_et=day,
                day_bags=day_bags,
            )
            confirmation = build_close_confirmation_summary(day_bags)
            # Release B close gate: archive close is always allowed when started.
            archive_ok = True
            day_status = str((day_rec or {}).get("status") or "").upper()
            if day_status in ("", "NOT_STARTED"):
                archive_ok = False
            validation = dict(validation or {})
            validation["close_archive"] = {
                "ok": archive_ok,
                "model": "fresh_day_close_archive",
                "confirmation": confirmation,
                "can_close": archive_ok and day_status != "CLOSED",
            }
            return jsonify(
                json_safe_rinse(
                    {
                        "day": day_rec or get_day_record(cursor, org, day),
                        "shift_day": (summary or {}).get("shift_day"),
                        "validation": validation,
                        "close_confirmation": confirmation,
                        "audit": list_close_audit(cursor, org, day),
                    }
                )
            )
        except Exception as exc:
            return _public_server_error("Unable to load day status.", exc)
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/close", methods=["POST"])
    def rinse_veewash_step1_close():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            ok_roles, role_err, role_code = _require_manager_or_admin(me)
            if not ok_roles:
                return role_err, role_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_day = body.get("date") or body.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else date.today()
            if not isinstance(day, date):
                return jsonify({"error": "invalid_date"}), 400
            from backend.rinse_veewash_shift_day import close_shift_day

            expected_completed = body.get("expected_completed")
            expected_unfinished = body.get("expected_unfinished")
            try:
                expected_completed = (
                    int(expected_completed) if expected_completed is not None else None
                )
            except (TypeError, ValueError):
                expected_completed = None
            try:
                expected_unfinished = (
                    int(expected_unfinished) if expected_unfinished is not None else None
                )
            except (TypeError, ValueError):
                expected_unfinished = None

            out = close_shift_day(
                cursor,
                org,
                day,
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
                actor_display_name=(
                    (me.get("display_name") or me.get("username"))
                    if isinstance(me, dict)
                    else None
                ),
                reason=body.get("reason"),
                checklist=body.get("checklist"),
                expected_completed=expected_completed,
                expected_unfinished=expected_unfinished,
            )
            if not out.get("ok"):
                conn.rollback()
                err = out.get("error")
                status = (
                    409
                    if err
                    in (
                        "shift_not_ready_to_close",
                        "close_confirmation_stale",
                    )
                    else 400
                )
                return jsonify(json_safe_rinse(out)), status
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/reopen", methods=["POST"])
    def rinse_veewash_step1_reopen():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_day = body.get("date") or body.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else date.today()
            if not isinstance(day, date):
                return jsonify({"error": "invalid_date"}), 400
            from backend.rinse_veewash_shift_day import reopen_shift_day

            out = reopen_shift_day(
                cursor,
                org,
                day,
                actor_user_id=me.get("id") if isinstance(me, dict) else None,
                actor_display_name=(
                    (me.get("display_name") or me.get("username"))
                    if isinstance(me, dict)
                    else None
                ),
                reason=str(body.get("reason") or ""),
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(json_safe_rinse(out)), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/backfill-day", methods=["POST"])
    def rinse_veewash_step1_backfill_day():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_day = body.get("date") or body.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else None
            if not isinstance(day, date):
                return jsonify({"error": "invalid_date"}), 400
            from backend.rinse_veewash_shift_day import backfill_day_from_live

            out = backfill_day_from_live(
                cursor,
                org,
                day,
                import_batch_id=body.get("import_batch_id") or body.get("batch_id"),
                scrape_run_id=body.get("scrape_run_id"),
            )
            if out.get("deferred") or out.get("rebuild_deferred"):
                return jsonify(json_safe_rinse({"ok": True, **out})), 200
            if not out.get("ok"):
                conn.rollback()
                return jsonify(json_safe_rinse(out)), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/veewash-step1/retry-refresh", methods=["POST"])
    def rinse_veewash_step1_retry_refresh():
        """Manager Stage-B only: rebuild OPEN/REOPENED day without portal scrape."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_day = body.get("date") or body.get("selected_date_et")
            day = parse_date_value(raw_day) if raw_day else None
            if not isinstance(day, date):
                from backend.rinse_veewash_workload import today_et

                day = today_et()
            from backend.rinse_step1_scrape_refresh import refresh_step1_after_scrape

            out = refresh_step1_after_scrape(
                conn,
                cursor,
                organization_id=org,
                operations_date_et=day,
                scrape_run_id=body.get("scrape_run_id"),
                import_batch_id=body.get("import_batch_id") or body.get("batch_id"),
            )
            if not out.get("ok"):
                return jsonify(json_safe_rinse({"ok": False, **out})), 400
            return jsonify(json_safe_rinse({"ok": True, **out}))
        except Exception as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/debug", methods=["GET"])
    def rinse_shift_analysis_debug():
        """Admin-only audit payload for /performance data reconciliation."""
        from backend.rinse_shift_analysis_debug import build_shift_analysis_debug_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            _, err_a, code_a = require_admin(cursor)
            if err_a is not None:
                return err_a, code_a
            tenant_oid = user_org_id(me)
            period_start, period_end, _period_label, date_field = parse_range_from_request(
                request.args, parse_date_value
            )
            if not isinstance(period_start, date) or not isinstance(period_end, date):
                return jsonify({"error": "date_start and date_end required"}), 400
            eval_at = _parse_evaluation_time(request.args.get("evaluation_time"))
            payload = build_shift_analysis_debug_payload(
                cursor,
                tenant_oid,
                period_start=period_start,
                period_end=period_end,
                date_field=date_field,
                evaluation_time=eval_at,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/operations-timeline", methods=["GET"])
    def rinse_shift_analysis_operations_timeline():
        """Read-only shift operations timeline for a single ET calendar day."""
        from backend.rinse_operations_timeline import build_operations_timeline_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            view = (request.args.get("view") or "").strip() or None
            bag_id = (request.args.get("bag_id") or "").strip() or None
            payload = build_operations_timeline_payload(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                view_filter=view,
                bag_id_filter=bag_id,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/scan-chronology", methods=["GET"])
    def rinse_shift_analysis_scan_chronology():
        """Read-only scan session timeline for a single ET calendar day."""
        from backend.rinse_scan_chronology import build_scan_chronology_payload
        from backend.scan_chronology_service_filter import parse_service_types

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.management_pin_access import scan_chronology_allowed

            if not scan_chronology_allowed(
                cursor,
                user_org_id(me),
                int(me.get("user_id") or me.get("id") or 0),
                me.get("roles") or [],
            ):
                return jsonify({"error": "Forbidden"}), 403
            from backend.mobile_pin_clock import pin_request_clock_block

            clock_block = pin_request_clock_block(cursor, me, "scan_chronology")
            if clock_block:
                return clock_block
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            stage = (request.args.get("stage") or "sorting").strip().lower()
            employee = (request.args.get("employee") or "").strip() or None
            bag_id = (request.args.get("bag_id") or "").strip() or None
            confidence = (request.args.get("confidence") or "").strip() or None
            machine = (request.args.get("machine") or "").strip() or None
            activity_type = (request.args.get("activity_type") or "all").strip().lower()
            order_type = (request.args.get("order_type") or request.args.get("service_type") or "").strip() or None
            status = (request.args.get("status") or request.args.get("bag_status") or "").strip() or None
            view_mode = (request.args.get("view_mode") or "").strip() or None
            drying_duration_raw = (
                request.args.get("drying_duration_minutes")
                or request.args.get("drying_duration")
                or ""
            ).strip()
            drying_duration_minutes = None
            if drying_duration_raw:
                try:
                    drying_duration_minutes = int(drying_duration_raw)
                except ValueError:
                    return jsonify({"error": "drying_duration_minutes must be an integer"}), 400
            service_types = parse_service_types(request.args.get("service_types"))
            payload = build_scan_chronology_payload(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                stage=stage,
                employee_filter=employee,
                bag_id_filter=bag_id,
                confidence_filter=confidence,
                machine_filter=machine,
                activity_type_filter=activity_type,
                drying_duration_minutes=drying_duration_minutes,
                order_type_filter=order_type,
                status_filter=status,
                view_mode=view_mode,
                service_types=service_types,
            )
            return jsonify(json_safe_rinse(payload))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    def _local_session_write(session_id: int | None, action: str):
        """Scan Chronology local sessions only — never touches payroll/attendance tables."""
        from backend.scan_chronology_local_sessions import (
            create_local_session,
            delete_local_session,
            update_local_session,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.management_pin_access import scan_chronology_allowed

            if not scan_chronology_allowed(
                cursor,
                user_org_id(me),
                int(me.get("user_id") or me.get("id") or 0),
                me.get("roles") or [],
            ):
                return jsonify({"error": "Forbidden"}), 403
            from backend.mobile_pin_clock import pin_request_clock_block

            clock_block = pin_request_clock_block(cursor, me, "scan_chronology")
            if clock_block:
                return clock_block
            ok, err_j, err_c = _require_manager_or_admin(me)
            if not ok:
                return err_j, err_c
            org = user_org_id(me)
            actor = me.get("user_id") or me.get("id")
            body = request.get_json(silent=True) or {}
            fields = {
                "employee": body.get("employee"),
                "role": body.get("role"),
                "start_et": body.get("start_et"),
                "end_et": body.get("end_et"),
            }
            if action == "create":
                row = create_local_session(cursor, org, actor_user_id=actor, **fields)
            elif action == "update":
                row = update_local_session(cursor, org, session_id, actor_user_id=actor, **fields)
            else:
                delete_local_session(cursor, org, session_id)
                row = {"id": session_id}
            conn.commit()
            return jsonify({"ok": True, "session": json_safe_rinse(row)})
        except LookupError as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 404
        except ValueError as exc:
            conn.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/scan-chronology/local-sessions", methods=["POST"])
    def rinse_scan_chronology_local_session_create():
        return _local_session_write(None, "create")

    @app.route(
        "/rinse/shift-analysis/scan-chronology/local-sessions/<int:session_id>",
        methods=["PUT"],
    )
    def rinse_scan_chronology_local_session_update(session_id: int):
        return _local_session_write(session_id, "update")

    @app.route(
        "/rinse/shift-analysis/scan-chronology/local-sessions/<int:session_id>",
        methods=["DELETE"],
    )
    def rinse_scan_chronology_local_session_delete(session_id: int):
        return _local_session_write(session_id, "delete")

    @app.route("/rinse/shift-analysis/process-flow-calculator", methods=["GET", "POST"])
    def rinse_shift_analysis_process_flow_calculator():
        """
        Read-only Process Flow inter-stage queue calculator.

        Durations apply to Sort/Wash/Dry START scans for next-stage availability.
        Queue departures use actual Wash START / Dry START / folding completion.
        """
        from backend.rinse_process_flow_chronology import (
            ProcessFlowValidationError,
            build_process_flow_calculator_payload,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)

            body = request.get_json(silent=True) if request.method == "POST" else None
            body = body if isinstance(body, dict) else {}

            raw_date = str(
                (body.get("date_et") if body else None)
                or request.args.get("date_et")
                or request.args.get("date_start")
                or ""
            ).strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400

            def _opt_int(key_body, *arg_keys):
                if key_body in body and body.get(key_body) is not None and str(body.get(key_body)).strip() != "":
                    return body.get(key_body)
                for k in arg_keys:
                    raw = (request.args.get(k) or "").strip()
                    if raw:
                        return raw
                return None

            checkpoints = body.get("checkpoints") if body else None
            if checkpoints is None:
                raw_checkpoints = (
                    request.args.get("checkpoints") or request.args.get("checkpoint_times") or ""
                ).strip()
                checkpoints = [p.strip() for p in raw_checkpoints.split(",") if p.strip()]
            if not isinstance(checkpoints, list):
                return jsonify({"error": "checkpoints must be a list of times"}), 400

            start_time = (
                body.get("start_time")
                or body.get("interval_start")
                or body.get("start_time_et")
                or request.args.get("start_time")
                or request.args.get("interval_start")
                or request.args.get("start_time_et")
            )

            payload = build_process_flow_calculator_payload(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                checkpoints=checkpoints,
                start_time=start_time,
                sort_duration_minutes=_opt_int(
                    "sort_duration_minutes", "sort_minutes", "sort_assumption_minutes"
                ),
                wash_duration_minutes=_opt_int(
                    "wash_duration_minutes", "wash_minutes", "wash_assumption_minutes"
                ),
                dry_duration_minutes=_opt_int(
                    "dry_duration_minutes",
                    "dry_minutes",
                    "dry_assumption_minutes",
                    "drying_duration_minutes",
                ),
            )
            return jsonify(json_safe_rinse(payload))
        except ProcessFlowValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/sorting-chronology", methods=["GET"])
    def rinse_shift_analysis_sorting_chronology():
        """Legacy sorting chronology endpoint — delegates to scan-chronology stage=sorting."""
        from backend.rinse_scan_chronology import build_scan_chronology_payload
        from backend.rinse_sorting_chronology import build_sorting_chronology_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.management_pin_access import scan_chronology_allowed

            if not scan_chronology_allowed(
                cursor,
                user_org_id(me),
                int(me.get("user_id") or me.get("id") or 0),
                me.get("roles") or [],
            ):
                return jsonify({"error": "Forbidden"}), 403
            from backend.mobile_pin_clock import pin_request_clock_block

            clock_block = pin_request_clock_block(cursor, me, "scan_chronology")
            if clock_block:
                return clock_block
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            employee = (request.args.get("employee") or "").strip() or None
            bag_id = (request.args.get("bag_id") or "").strip() or None
            confidence = (request.args.get("confidence") or "").strip() or None
            if request.args.get("stage"):
                payload = build_scan_chronology_payload(
                    cursor,
                    tenant_oid,
                    selected_date_et=selected,
                    stage="sorting",
                    employee_filter=employee,
                    bag_id_filter=bag_id,
                    confidence_filter=confidence,
                )
            else:
                payload = build_sorting_chronology_payload(
                    cursor,
                    tenant_oid,
                    selected_date_et=selected,
                    employee_filter=employee,
                    bag_id_filter=bag_id,
                    confidence_filter=confidence,
                )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/employee-productivity", methods=["GET"])
    def rinse_shift_analysis_employee_productivity():
        """Phase 2 — employee productivity only (full bags, no full dashboard reload)."""
        from backend.rinse_employee_completed_bags import (
            build_employee_productivity_dashboard_payload,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            rush_filter = (request.args.get("rush_filter") or "all").strip().lower()
            # Step-1 path builds from the day snapshot and ignores baseline_ctx.
            # Only pay for baseline scrape hunting on the legacy at-vendor fallback.
            baseline_ctx = None
            try:
                from backend.rinse_veewash_workload import (
                    VEEWASH_ORG_ID,
                    get_step1_activation_date,
                    is_step1_enabled,
                )

                use_step1 = (
                    int(tenant_oid) == VEEWASH_ORG_ID
                    and is_step1_enabled(cursor, tenant_oid)
                    and (get_step1_activation_date(cursor, tenant_oid) or selected) <= selected
                )
            except Exception:
                use_step1 = False
            if not use_step1:
                from backend.rinse_shift_monitor_baseline import (
                    build_baseline_context,
                    get_shift_monitor_baseline,
                )

                baseline_ctx = build_baseline_context(
                    cursor, tenant_oid, get_shift_monitor_baseline(cursor, tenant_oid)
                )
            payload = build_employee_productivity_dashboard_payload(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                baseline_ctx=baseline_ctx,
                rush_filter=rush_filter,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return _public_server_error("Unable to load employee productivity.", exc)
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/employee-productivity/bags", methods=["GET"])
    def rinse_shift_analysis_employee_productivity_bags():
        """Lazy employee expand — bags + payroll sessions for one employee."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            employee = (request.args.get("employee") or "").strip()
            if not employee:
                return jsonify({"error": "employee required"}), 400
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            rush_filter = (request.args.get("rush_filter") or "all").strip().lower()
            from backend.rinse_employee_productivity_settings import (
                include_hd_in_employee_productivity,
            )
            from backend.rinse_employee_productivity_sessions import (
                apply_productivity_session_context_to_section,
                resolve_customer_names_for_bags,
            )
            from backend.rinse_simple_shift_performance import _load_rinse_user_maps
            from backend.rinse_step1_productivity_fast import (
                build_employee_productivity_bags_page,
            )

            include_hd = include_hd_in_employee_productivity(cursor, tenant_oid)
            page = build_employee_productivity_bags_page(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                employee=employee,
                include_hd=include_hd,
                rush_filter=rush_filter,
                page=int(request.args.get("page") or 1),
                page_size=int(request.args.get("page_size") or 100),
            )
            bags = list(page.get("bags") or [])
            if bags:
                bags = resolve_customer_names_for_bags(
                    cursor, tenant_oid, bags, selected_date_et=selected
                )
            mini = {
                "employees": [
                    {
                        "employee": employee,
                        "bags": bags,
                        "completed_bags": (page.get("pagination") or {}).get("total"),
                    }
                ]
            }
            user_maps = _load_rinse_user_maps(cursor, tenant_oid)
            mini = apply_productivity_session_context_to_section(
                cursor,
                tenant_oid,
                mini,
                selected_date_et=selected,
                user_maps=user_maps,
            )
            match = (mini.get("employees") or [None])[0] or {}
            return jsonify(
                json_safe_rinse(
                    {
                        "selected_date_et": selected.isoformat(),
                        "employee": employee,
                        "sessions": match.get("sessions") or [],
                        "bags": match.get("bags") or bags,
                        "completed_bags": match.get("bags") or bags,
                        "pagination": page.get("pagination"),
                        "summary": {
                            "total_sessions": match.get("total_sessions"),
                            "total_session_minutes": match.get("total_session_minutes"),
                            "total_idle_minutes": match.get("total_idle_minutes"),
                            "idle_pct": match.get("session_idle_pct"),
                            "first_session": match.get("first_session"),
                            "last_session": match.get("last_session"),
                            "completed_bags": match.get("completed_bags"),
                            "total_completed_lbs": match.get("total_completed_lbs"),
                        },
                        "employee_row": match,
                    }
                )
            )
        except Exception as exc:
            return _public_server_error("Unable to load employee productivity bags.", exc)
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/employee-productivity/bag-session-assignment",
        methods=["POST"],
    )
    def rinse_shift_analysis_bag_session_assignment():
        """Persist manual bag → payroll session mapping (does not alter ownership/payroll)."""
        from backend.rinse_employee_productivity_sessions import (
            upsert_manual_bag_session_assignment,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            bag_id = (body.get("bag_id") or "").strip()
            session_id = body.get("session_id")
            employee_name = body.get("employee") or body.get("employee_name")
            segment_id = body.get("segment_id")
            raw_date = (body.get("date_et") or body.get("selected_date_et") or "").strip()
            if not bag_id or not raw_date:
                return jsonify({"error": "bag_id and date_et required"}), 400
            selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            try:
                seg_id = int(segment_id) if segment_id is not None and segment_id != "" else None
            except (TypeError, ValueError):
                seg_id = None
            row = upsert_manual_bag_session_assignment(
                cursor,
                tenant_oid,
                bag_id=bag_id,
                selected_date_et=selected,
                session_id=session_id,
                segment_id=seg_id,
                employee_name=employee_name,
                assigned_by_user_id=me.get("id") if isinstance(me, dict) else None,
                note=body.get("note"),
            )
            conn.commit()
            return jsonify({"ok": True, "assignment": row})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return _public_server_error("Unable to save bag session assignment.", exc)
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/workload-productivity-debug", methods=["GET"])
    def rinse_shift_analysis_workload_productivity_debug():
        """Debug — workload ↔ employee productivity reconciliation audit."""
        from backend.rinse_employee_completed_bags import build_workload_productivity_debug_payload
        from backend.rinse_shift_monitor_baseline import (
            build_baseline_context,
            get_shift_monitor_baseline,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date_start") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                selected = _today_et()
            else:
                selected = parse_date_value(raw_date)
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            rush_filter = (request.args.get("rush_filter") or "all").strip().lower()
            baseline_ctx = build_baseline_context(
                cursor, tenant_oid, get_shift_monitor_baseline(cursor, tenant_oid)
            )
            payload = build_workload_productivity_debug_payload(
                cursor,
                tenant_oid,
                selected_date_et=selected,
                baseline_ctx=baseline_ctx,
                rush_filter=rush_filter,
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster", methods=["GET"])
    def rinse_shift_analysis_daily_roster_get():
        from backend.daily_shift_roster import build_roster_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            raw_date = (request.args.get("date_et") or request.args.get("date") or "").strip()
            if not raw_date:
                from backend.rinse_scheduled_scrape import _today_et

                roster_date = _today_et()
            else:
                roster_date = parse_date_value(raw_date)
            if not isinstance(roster_date, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster", methods=["POST"])
    def rinse_shift_analysis_daily_roster_create():
        from backend.daily_shift_roster import build_roster_payload, create_roster_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_date = (body.get("date_et") or body.get("roster_date") or "").strip()
            if not raw_date:
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            roster_date = parse_date_value(raw_date)
            if not isinstance(roster_date, date):
                return jsonify({"error": "date_et must be YYYY-MM-DD"}), 400
            entry, err = create_roster_entry(
                cursor,
                tenant_oid,
                roster_date=roster_date,
                data=body,
            )
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            payload["entry"] = entry
            return jsonify(json_safe_rinse(payload)), 201
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster/<int:entry_id>", methods=["PUT"])
    def rinse_shift_analysis_daily_roster_update(entry_id: int):
        from backend.daily_shift_roster import build_roster_payload, get_roster_entry, update_roster_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_roster_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "roster entry not found"}), 404
            body = request.get_json(silent=True) or {}
            entry, err = update_roster_entry(cursor, tenant_oid, entry_id, body)
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            roster_date = parse_date_value(existing.get("roster_date"))
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            payload["entry"] = entry
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster/<int:entry_id>", methods=["DELETE"])
    def rinse_shift_analysis_daily_roster_delete(entry_id: int):
        from backend.daily_shift_roster import build_roster_payload, delete_roster_entry, get_roster_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_roster_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "roster entry not found"}), 404
            ok, err = delete_roster_entry(cursor, tenant_oid, entry_id)
            if not ok:
                return jsonify({"error": err or "delete failed"}), 400
            conn.commit()
            roster_date = parse_date_value(existing.get("roster_date"))
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster/batch-save", methods=["POST"])
    def rinse_shift_analysis_daily_roster_batch_save():
        from backend.daily_shift_roster import batch_save_roster_entries, build_roster_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_date = (body.get("date_et") or body.get("roster_date") or "").strip()
            if not raw_date:
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            roster_date = parse_date_value(raw_date)
            if not isinstance(roster_date, date):
                return jsonify({"error": "date_et must be YYYY-MM-DD"}), 400
            entries = body.get("entries") or []
            if not isinstance(entries, list) or not entries:
                return jsonify({"error": "entries array required"}), 400
            created, err = batch_save_roster_entries(
                cursor,
                tenant_oid,
                roster_date=roster_date,
                entries=entries,
            )
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            payload["saved_count"] = len(created)
            return jsonify(json_safe_rinse(payload)), 201
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster/import-from-payroll", methods=["POST"])
    def rinse_shift_analysis_daily_roster_import_payroll():
        from backend.daily_shift_roster import build_roster_payload
        from backend.daily_shift_roster_payroll import import_payroll_records_into_roster

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_date = (body.get("date_et") or body.get("roster_date") or "").strip()
            if not raw_date:
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            roster_date = parse_date_value(raw_date)
            if not isinstance(roster_date, date):
                return jsonify({"error": "date_et must be YYYY-MM-DD"}), 400
            added, _, err = import_payroll_records_into_roster(
                cursor,
                tenant_oid,
                roster_date=roster_date,
                conn=conn,
            )
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            payload["imported_count"] = added
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/daily-roster/refresh-from-payroll", methods=["POST"])
    def rinse_shift_analysis_daily_roster_refresh_payroll():
        from backend.daily_shift_roster import build_roster_payload
        from backend.daily_shift_roster_payroll import refresh_roster_from_payroll

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_date = (body.get("date_et") or body.get("roster_date") or "").strip()
            if not raw_date:
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            roster_date = parse_date_value(raw_date)
            if not isinstance(roster_date, date):
                return jsonify({"error": "date_et must be YYYY-MM-DD"}), 400
            refreshed, err = refresh_roster_from_payroll(
                cursor,
                tenant_oid,
                roster_date=roster_date,
                conn=conn,
            )
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            payload = build_roster_payload(
                cursor, tenant_oid, roster_date=roster_date, conn=conn
            )
            payload["refreshed_count"] = refreshed
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule", methods=["GET"])
    def rinse_shift_analysis_weekly_schedule_get():
        from backend.planned_weekly_schedule import ensure_week_schedule_carried_forward

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            raw_week = (request.args.get("week_start") or "").strip()
            from backend.business_time import business_today
            from backend.weekly_schedule_week import (
                current_schedule_monday,
                display_week_storage,
                parse_schedule_date,
                schedule_monday_containing,
            )

            if not raw_week:
                week_start = current_schedule_monday(business_today())
            else:
                parsed_week = parse_schedule_date(raw_week)
                week_start = schedule_monday_containing(parsed_week) if parsed_week else None
            if not isinstance(week_start, date):
                return jsonify({"error": "week_start must be YYYY-MM-DD"}), 400
            from backend.weekly_schedule_display_settings import validate_schedule_week_access

            week_err = validate_schedule_week_access(week_start, me.get("roles"))
            if week_err:
                return jsonify({"error": week_err}), 403
            from backend.weekly_schedule_template import ensure_cleaning_tasks_migrated

            if ensure_cleaning_tasks_migrated(cursor, tenant_oid) is not None:
                conn.commit()
            mon_sat_storage, _sunday_storage = display_week_storage(week_start)
            carry = ensure_week_schedule_carried_forward(
                conn, cursor, tenant_oid, week_start=mon_sat_storage
            )
            if carry:
                conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, week_start, me.get("roles"))
            if carry:
                carried_from = parse_schedule_date(carry.get("source_week_start"))
                payload["carried_forward_from"] = (
                    (carried_from + timedelta(days=1)).isoformat()
                    if carried_from
                    else carry.get("source_week_start")
                )
                payload["carried_forward"] = carry
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_create():
        from backend.planned_weekly_schedule import create_entry, normalize_day_of_week
        from backend.weekly_schedule_week import resolve_schedule_write

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_week = (body.get("week_start") or "").strip()
            if not raw_week:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            dow = normalize_day_of_week(body.get("day_of_week"))
            if dow is None:
                return jsonify({"error": "day_of_week must be 0-6 (Sun-Sat)"}), 400
            resolved = resolve_schedule_write(raw_week, dow)
            if resolved is None:
                return jsonify({"error": "week_start must be YYYY-MM-DD"}), 400
            monday, storage = resolved
            entry, err = create_entry(
                conn,
                cursor,
                tenant_oid,
                week_start=storage,
                data=body,
            )
            if err:
                return jsonify({"error": err}), 400
            err = _sync_entry_day_tasks(cursor, tenant_oid, storage, entry, body)
            if err:
                conn.rollback()
                return jsonify({"error": err}), 400
            sync = _sync_schedule_template(conn, cursor, tenant_oid, storage)
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["entry"] = entry
            payload["template_sync"] = sync
            return jsonify(json_safe_rinse(payload)), 201
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_update(entry_id: int):
        from backend.planned_weekly_schedule import get_entry, update_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "schedule entry not found"}), 404
            body = request.get_json(silent=True) or {}
            entry, err = update_entry(conn, cursor, tenant_oid, entry_id, body)
            if err:
                return jsonify({"error": err}), 400
            storage = _entry_storage(entry)
            monday = _entry_display_monday(existing)
            err = _sync_entry_day_tasks(cursor, tenant_oid, storage, entry, body)
            if err:
                conn.rollback()
                return jsonify({"error": err}), 400
            sync = _sync_schedule_template(conn, cursor, tenant_oid, storage)
            old_storage = _entry_storage(existing)
            if old_storage != storage:
                _sync_schedule_template(conn, cursor, tenant_oid, old_storage)
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["entry"] = entry
            payload["template_sync"] = sync
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>", methods=["DELETE"])
    def rinse_shift_analysis_weekly_schedule_delete(entry_id: int):
        from backend.planned_weekly_schedule import delete_entry, get_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "schedule entry not found"}), 404
            monday = _entry_display_monday(existing)
            storage = _entry_storage(existing)
            if not delete_entry(cursor, tenant_oid, entry_id):
                return jsonify({"error": "schedule entry not found"}), 404
            sync = _sync_schedule_template(conn, cursor, tenant_oid, storage)
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["template_sync"] = sync
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>/move", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_move(entry_id: int):
        from backend.planned_weekly_schedule import get_entry, move_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "schedule entry not found"}), 404
            body = request.get_json(silent=True) or {}
            entry, err = move_entry(
                conn,
                cursor,
                tenant_oid,
                entry_id,
                user_id=body.get("user_id"),
                day_of_week=body.get("day_of_week"),
            )
            if err:
                return jsonify({"error": err}), 400
            monday = _entry_display_monday(existing)
            sync = _sync_schedule_template(conn, cursor, tenant_oid, _entry_storage(existing))
            if entry:
                _sync_schedule_template(conn, cursor, tenant_oid, _entry_storage(entry))
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["entry"] = entry
            payload["template_sync"] = sync
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>/duplicate", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_duplicate(entry_id: int):
        from backend.planned_weekly_schedule import duplicate_entry, get_entry

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "schedule entry not found"}), 404
            body = request.get_json(silent=True) or {}
            entry, err = duplicate_entry(
                conn,
                cursor,
                tenant_oid,
                entry_id,
                user_id=body.get("user_id"),
                day_of_week=body.get("day_of_week"),
            )
            if err:
                return jsonify({"error": err}), 400
            monday = _entry_display_monday(existing)
            sync = _sync_schedule_template(conn, cursor, tenant_oid, _entry_storage(existing))
            if entry:
                _sync_schedule_template(conn, cursor, tenant_oid, _entry_storage(entry))
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["entry"] = entry
            payload["template_sync"] = sync
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    def _copy_shift_response(entry_id: int, *, apply: bool):
        from backend.planned_weekly_schedule import get_entry
        from backend.planned_weekly_schedule_copy import apply_copy_shift, preview_copy_shift

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            existing = get_entry(cursor, tenant_oid, entry_id)
            if not existing:
                return jsonify({"error": "schedule entry not found"}), 404
            body = request.get_json(silent=True) or {}
            kwargs = {
                "user_ids": body.get("user_ids") or [],
                "days_of_week": body.get("days_of_week") or [],
                "conflict_mode": body.get("conflict_mode") or "skip",
                "resolutions": body.get("resolutions") or [],
                "task_roles": body.get("task_roles") if "task_roles" in body else None,
                "activity_modes": body.get("activity_modes") if "activity_modes" in body else None,
            }
            if not apply:
                preview, err = preview_copy_shift(conn, cursor, tenant_oid, entry_id, **kwargs)
                if err:
                    return jsonify({"error": err}), 400
                return jsonify(json_safe_rinse(preview))
            result, err = apply_copy_shift(
                conn,
                cursor,
                tenant_oid,
                entry_id,
                confirm_replace=bool(body.get("confirm_replace")),
                **kwargs,
            )
            if err:
                conn.rollback()
                preview, _preview_err = preview_copy_shift(conn, cursor, tenant_oid, entry_id, **kwargs)
                status = 409 if err.startswith("Resolve flagged") or err.startswith("Confirm replacement") else 400
                return jsonify({"error": err, "preview": preview}), status
            monday = _entry_display_monday(existing)
            sync = _sync_schedule_template(conn, cursor, tenant_oid, _entry_storage(existing))
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            if sync and sync.get("weeks"):
                result["message"] += f" This week is the template, so {len(sync['weeks'])} later week(s) were updated."
            result["template_sync"] = sync
            payload["copy"] = result
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>/copy-preview", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_copy_preview(entry_id: int):
        return _copy_shift_response(entry_id, apply=False)

    @app.route("/rinse/shift-analysis/weekly-schedule/<int:entry_id>/copy", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_copy(entry_id: int):
        return _copy_shift_response(entry_id, apply=True)

    @app.route("/rinse/shift-analysis/weekly-schedule/exclusions", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_exclusion():
        from backend.planned_weekly_schedule import set_employee_exclusion
        from backend.weekly_schedule_week import (
            display_week_storage,
            parse_schedule_date,
            schedule_monday_containing,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_week = (body.get("week_start") or "").strip()
            if not raw_week:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            parsed_week = parse_schedule_date(raw_week)
            if parsed_week is None:
                return jsonify({"error": "week_start must be YYYY-MM-DD"}), 400
            if parsed_week.weekday() == 6:
                storage = parsed_week
                monday = parsed_week + timedelta(days=1)
            else:
                monday = schedule_monday_containing(parsed_week)
                storage, _sunday_storage = display_week_storage(monday)
            excluded_raw = body.get("excluded")
            if excluded_raw is None:
                return jsonify({"error": "excluded is required (boolean)"}), 400
            excluded, err = set_employee_exclusion(
                conn,
                cursor,
                tenant_oid,
                week_start=storage,
                user_id=body.get("user_id"),
                excluded=bool(excluded_raw),
            )
            if err:
                return jsonify({"error": err}), 400
            sync = _sync_schedule_template(conn, cursor, tenant_oid, storage)
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["template_sync"] = sync
            payload["excluded"] = excluded
            payload["user_id"] = int(body.get("user_id") or 0)
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/cascade", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_cascade():
        """One-time copy of the source week onto the selected future weeks (replaces them)."""
        from backend.weekly_schedule_template import copy_to_selected_weeks
        from backend.weekly_schedule_week import parse_schedule_date, schedule_monday_containing

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_source = (body.get("source_week_start") or "").strip()
            source = parse_schedule_date(raw_source)
            if source is None:
                return jsonify({"error": "source_week_start required (YYYY-MM-DD)"}), 400
            targets = body.get("target_weeks")
            if not isinstance(targets, list):
                legacy = (body.get("target_week_start") or "").strip()
                targets = [legacy] if legacy else []
            result, err = copy_to_selected_weeks(
                conn,
                cursor,
                tenant_oid,
                source_week_start=source,
                target_weeks=targets,
                user_id=me.get("id"),
            )
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            payload = _display_week_payload(
                conn, cursor, tenant_oid, schedule_monday_containing(source), me.get("roles")
            )
            payload["cascade"] = result
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/future-weeks", methods=["GET"])
    def rinse_shift_analysis_weekly_schedule_future_weeks():
        from backend.weekly_schedule_template import list_future_weeks

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            source = (request.args.get("source_week_start") or "").strip()
            if not source:
                return jsonify({"error": "source_week_start required (YYYY-MM-DD)"}), 400
            from backend.weekly_schedule_week import parse_schedule_date, schedule_monday_containing

            weeks = list_future_weeks(cursor, user_org_id(me), source_week_start=source)
            shown = schedule_monday_containing(parse_schedule_date(source))
            return jsonify({"source_week_start": shown.isoformat() if shown else source, "weeks": weeks})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/template", methods=["POST", "DELETE"])
    def rinse_shift_analysis_weekly_schedule_template():
        """POST: make the source week the ongoing template for all later weeks. DELETE: stop it."""
        from backend.weekly_schedule_template import disable_template, enable_template
        from backend.weekly_schedule_week import parse_schedule_date, schedule_monday_containing

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_week = (
                body.get("week_start") or body.get("source_week_start") or request.args.get("week_start") or ""
            ).strip()
            week_start = parse_schedule_date(raw_week)
            if not isinstance(week_start, date):
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            if request.method == "DELETE":
                result = disable_template(cursor, tenant_oid, user_id=me.get("id"))
            else:
                result, err = enable_template(
                    conn, cursor, tenant_oid, source_week_start=week_start, user_id=me.get("id")
                )
                if err:
                    return jsonify({"error": err}), 400
            conn.commit()
            payload = _display_week_payload(
                conn, cursor, tenant_oid, schedule_monday_containing(week_start), me.get("roles")
            )
            payload["cascade"] = result
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/bulk-employer", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_bulk_employer():
        from backend.planned_weekly_schedule import bulk_set_week_entry_employer_affiliation
        from backend.weekly_schedule_week import (
            display_week_storage,
            parse_schedule_date,
            schedule_monday_containing,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            raw_week = (body.get("week_start") or "").strip()
            if not raw_week:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            parsed_week = parse_schedule_date(raw_week)
            if parsed_week is None:
                return jsonify({"error": "week_start must be YYYY-MM-DD"}), 400
            employer_affiliation = (body.get("employer_affiliation") or "").strip()
            if not employer_affiliation:
                return jsonify({"error": "employer_affiliation required"}), 400
            if parsed_week.weekday() == 6:
                monday = parsed_week + timedelta(days=1)
                updated, err, skipped = bulk_set_week_entry_employer_affiliation(
                    conn,
                    cursor,
                    tenant_oid,
                    week_start=parsed_week,
                    employer_affiliation=employer_affiliation,
                )
                if err:
                    return jsonify({"error": err}), 400
                sync = _sync_schedule_template(conn, cursor, tenant_oid, parsed_week)
            else:
                monday = schedule_monday_containing(parsed_week)
                mon_sat_storage, sunday_storage = display_week_storage(monday)
                updated_mon, err, skipped_mon = bulk_set_week_entry_employer_affiliation(
                    conn,
                    cursor,
                    tenant_oid,
                    week_start=mon_sat_storage,
                    employer_affiliation=employer_affiliation,
                    days=(1, 2, 3, 4, 5, 6),
                )
                if err:
                    return jsonify({"error": err}), 400
                updated_sun, err, skipped_sun = bulk_set_week_entry_employer_affiliation(
                    conn,
                    cursor,
                    tenant_oid,
                    week_start=sunday_storage,
                    employer_affiliation=employer_affiliation,
                    days=(0,),
                )
                if err:
                    return jsonify({"error": err}), 400
                updated = int(updated_mon or 0) + int(updated_sun or 0)
                skipped = list(skipped_mon or []) + list(skipped_sun or [])
                sync = _sync_schedule_template(conn, cursor, tenant_oid, mon_sat_storage)
                _sync_schedule_template(conn, cursor, tenant_oid, sunday_storage)
            conn.commit()
            payload = _display_week_payload(conn, cursor, tenant_oid, monday, me.get("roles"))
            payload["template_sync"] = sync
            payload["entries_updated"] = updated
            payload["entries_skipped"] = skipped
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/display-settings", methods=["GET"])
    def rinse_shift_analysis_weekly_schedule_display_settings_get():
        from backend.weekly_schedule_display_settings import get_weekly_schedule_display_settings

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            return jsonify(
                json_safe_rinse(get_weekly_schedule_display_settings(cursor, tenant_oid))
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/display-settings", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_display_settings_put():
        from backend.weekly_schedule_display_settings import save_weekly_schedule_display_settings

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            saved = save_weekly_schedule_display_settings(cursor, tenant_oid, body)
            conn.commit()
            return jsonify(json_safe_rinse(saved))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    # Operational schedule roles (job assignments) — not account permission roles.
    @app.route("/rinse/shift-analysis/weekly-schedule/roles", methods=["GET"])
    def rinse_shift_analysis_weekly_schedule_roles_get():
        from backend.weekly_schedule_roles import list_role_catalog, role_groups_payload

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            return jsonify(
                json_safe_rinse(
                    {
                        "roles": list_role_catalog(cursor, tenant_oid),
                        "groups": role_groups_payload(cursor, tenant_oid),
                    }
                )
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/roles", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_roles_create():
        from backend.weekly_schedule_roles import create_role, list_role_catalog

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            role, err = create_role(cursor, tenant_oid, request.get_json(silent=True) or {})
            if err:
                return jsonify({"error": err}), 400
            conn.commit()
            return (
                jsonify(json_safe_rinse({"role": role, "roles": list_role_catalog(cursor, tenant_oid)})),
                201,
            )
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/roles/<role_code>", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_roles_update(role_code: str):
        from backend.weekly_schedule_roles import list_role_catalog, update_role

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            from backend.planned_weekly_schedule_responsibilities import (
                migrate_timed_tasks_to_responsibilities,
            )
            from backend.weekly_schedule_template import current_week_start

            was_timed = next(
                (
                    r.get("uses_time_slots", True)
                    for r in list_role_catalog(cursor, tenant_oid)
                    if r["code"] == str(role_code or "").strip().lower()
                ),
                True,
            )
            role, err = update_role(cursor, tenant_oid, role_code, request.get_json(silent=True) or {})
            if err:
                status = 404 if err == "schedule role not found" else 400
                return jsonify({"error": err}), status
            converted = None
            if was_timed and not role.get("uses_time_slots", True):
                converted = migrate_timed_tasks_to_responsibilities(
                    cursor, tenant_oid, task_roles={role["code"]}, from_week=current_week_start()
                )
            conn.commit()
            return jsonify(
                json_safe_rinse(
                    {
                        "role": role,
                        "roles": list_role_catalog(cursor, tenant_oid),
                        "converted_to_tasks": len(converted["moved"]) if converted else 0,
                    }
                )
            )
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    def _role_group_mutation(action):
        from backend.weekly_schedule_roles import list_role_catalog, list_role_groups

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            group, err = action(cursor, tenant_oid, request.get_json(silent=True) or {})
            if err:
                return jsonify({"error": err}), 404 if err == "group not found" else 400
            conn.commit()
            return jsonify(
                json_safe_rinse(
                    {
                        "group": group,
                        "groups": list_role_groups(cursor, tenant_oid),
                        "roles": list_role_catalog(cursor, tenant_oid),
                    }
                )
            )
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/role-groups", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_role_group_create():
        from backend.weekly_schedule_roles import create_role_group

        return _role_group_mutation(create_role_group)

    @app.route("/rinse/shift-analysis/weekly-schedule/role-groups/order", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_role_group_reorder():
        from backend.weekly_schedule_roles import reorder_role_groups

        return _role_group_mutation(lambda c, oid, body: (None, reorder_role_groups(c, oid, body.get("codes"))))

    @app.route("/rinse/shift-analysis/weekly-schedule/role-groups/<group_code>", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_role_group_update(group_code: str):
        from backend.weekly_schedule_roles import update_role_group

        return _role_group_mutation(lambda c, oid, body: update_role_group(c, oid, group_code, body))

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_responsibility_create():
        from backend.planned_weekly_schedule import normalize_day_of_week
        from backend.planned_weekly_schedule_responsibilities import (
            create_responsibility,
            responsibility_week_snapshot,
        )
        from backend.weekly_schedule_week import resolve_schedule_write

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            dow = normalize_day_of_week(body.get("day_of_week"))
            if dow is None:
                return jsonify({"error": "day_of_week must be 0-6 (Sun-Sat)"}), 400
            resolved = resolve_schedule_write((body.get("week_start") or "").strip() or None, dow)
            if resolved is None:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            _monday, storage = resolved
            before_rows = responsibility_week_snapshot(cursor, tenant_oid, storage)
            item, err = create_responsibility(conn, cursor, tenant_oid, week_start=storage, data=body)
            if err:
                conn.rollback()
                return jsonify({"error": err}), 400
            sync = _sync_schedule_template(conn, cursor, tenant_oid, storage)
            conn.commit()
            payload = _responsibility_assignment_payload(
                cursor, tenant_oid, storage, before_rows, template_sync=sync, responsibility=item
            )
            return jsonify(json_safe_rinse(payload)), 201
        except Exception as exc:
            from backend.task_activity_item_responsibility import ItemResponsibilityConflict

            conn.rollback()
            if isinstance(exc, ItemResponsibilityConflict):
                return jsonify(
                    {"error": str(exc), "code": "item_responsibility", "items": exc.items}
                ), 409
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities/assign", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_responsibility_assign():
        from backend.planned_weekly_schedule import normalize_day_of_week
        from backend.planned_weekly_schedule_responsibilities import (
            assign_tasks_for_days,
            authenticated_actor_id,
            responsibility_week_snapshot,
        )
        from backend.weekly_schedule_week import (
            display_week_storage,
            parse_schedule_date,
            schedule_monday_containing,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            parsed_week = parse_schedule_date((body.get("week_start") or "").strip() or None)
            if parsed_week is None:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            raw_days = body.get("days_of_week")
            if raw_days is None:
                raw_days = body.get("days")
            if raw_days is None and body.get("day_of_week") is not None:
                raw_days = [body.get("day_of_week")]
            days: list[int] = []
            for raw_day in raw_days or []:
                dow = normalize_day_of_week(raw_day)
                if dow is None:
                    return jsonify({"error": "day_of_week must be 0-6 (Sun-Sat)"}), 400
                if dow not in days:
                    days.append(dow)
            if not days:
                return jsonify({"error": "choose at least one date"}), 400
            actor_id = authenticated_actor_id(me)
            assignment = {key: value for key, value in body.items() if key != "actor_user_id"}
            if parsed_week.weekday() == 6:
                groups = [(parsed_week, days)]
                monday = schedule_monday_containing(parsed_week)
            else:
                monday = schedule_monday_containing(parsed_week)
                mon_sat_storage, sunday_storage = display_week_storage(monday)
                groups = []
                other_days = [day for day in days if day != 0]
                if other_days:
                    groups.append((mon_sat_storage, other_days))
                if 0 in days:
                    groups.append((sunday_storage, [0]))
            before = {storage: responsibility_week_snapshot(cursor, tenant_oid, storage) for storage, _days in groups}
            item = None
            sync = None
            for storage, group_days in groups:
                made, err = assign_tasks_for_days(
                    conn,
                    cursor,
                    tenant_oid,
                    week_start=storage,
                    data={**assignment, "days_of_week": group_days},
                    actor_user_id=actor_id,
                )
                if err:
                    conn.rollback()
                    return jsonify({"error": err}), 400
                sync = _sync_schedule_template(conn, cursor, tenant_oid, storage) or sync
                if item is None:
                    item = made
                elif made:
                    item = {
                        "items": list(item.get("items") or []) + list(made.get("items") or []),
                        "assignment_group_ids": list(item.get("assignment_group_ids") or [])
                        + list(made.get("assignment_group_ids") or []),
                        "timing_warnings": list(item.get("timing_warnings") or [])
                        + [warning for warning in made.get("timing_warnings") or [] if warning not in (item.get("timing_warnings") or [])],
                    }
            conn.commit()
            payload = _merged_responsibility_payload(
                cursor, tenant_oid, before, monday, template_sync=sync, assigned_tasks=item
            )
            return jsonify(json_safe_rinse(payload)), 201
        except Exception as exc:
            from backend.task_activity_item_responsibility import ItemResponsibilityConflict

            conn.rollback()
            if isinstance(exc, ItemResponsibilityConflict):
                return jsonify(
                    {"error": str(exc), "code": "item_responsibility", "items": exc.items}
                ), 409
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities/reorder", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_responsibility_reorder():
        from backend.planned_weekly_schedule import normalize_day_of_week
        from backend.planned_weekly_schedule_responsibilities import reorder_day_tasks, responsibility_week_snapshot
        from backend.weekly_schedule_week import resolve_schedule_write

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            dow = normalize_day_of_week(body.get("day_of_week"))
            if dow is None:
                return jsonify({"error": "day_of_week must be 0-6 (Sun-Sat)"}), 400
            resolved = resolve_schedule_write((body.get("week_start") or "").strip() or None, dow)
            if resolved is None:
                return jsonify({"error": "week_start required (YYYY-MM-DD)"}), 400
            _monday, storage = resolved
            before_rows = responsibility_week_snapshot(cursor, tenant_oid, storage)
            _, err = reorder_day_tasks(
                cursor,
                tenant_oid,
                week_start=storage,
                day_of_week=dow,
                user_id=body.get("user_id"),
                ordered_ids=body.get("ordered_ids") or [],
            )
            if err:
                conn.rollback()
                return jsonify({"error": err}), 400
            conn.commit()
            payload = _responsibility_assignment_payload(cursor, tenant_oid, storage, before_rows)
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities/<int:responsibility_id>/move", methods=["POST"])
    def rinse_shift_analysis_weekly_schedule_responsibility_move(responsibility_id: int):
        from backend.planned_weekly_schedule_responsibilities import (
            get_responsibility,
            move_task_assignment,
            responsibility_week_snapshot,
        )
        from backend.weekly_schedule_week import (
            display_monday_for_storage,
            display_week_storage,
            parse_schedule_date,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            existing = get_responsibility(cursor, tenant_oid, responsibility_id)
            if not existing:
                return jsonify({"error": "responsibility not found"}), 404
            storage = parse_schedule_date(existing.get("week_start"))
            if storage is None:
                return jsonify({"error": "responsibility not found"}), 404
            monday = display_monday_for_storage(storage, int(existing.get("day_of_week") or 0))
            mon_sat_storage, sunday_storage = display_week_storage(monday)
            before = {
                week: responsibility_week_snapshot(cursor, tenant_oid, week)
                for week in (mon_sat_storage, sunday_storage)
            }
            from backend.planned_weekly_schedule_responsibilities import authenticated_actor_id

            item, err = move_task_assignment(
                conn,
                cursor,
                tenant_oid,
                responsibility_id,
                {key: value for key, value in body.items() if key != "actor_user_id"},
                actor_user_id=authenticated_actor_id(me),
            )
            if err:
                conn.rollback()
                status = 404 if err == "responsibility not found" else 409 if err.startswith("unscheduled:") or "already started" in err else 400
                return jsonify({"error": err, "code": "unscheduled" if err.startswith("unscheduled:") else "active" if "already started" in err else "invalid"}), status
            _sync_schedule_template(conn, cursor, tenant_oid, mon_sat_storage)
            _sync_schedule_template(conn, cursor, tenant_oid, sunday_storage)
            conn.commit()
            payload = _merged_responsibility_payload(
                cursor, tenant_oid, before, monday, responsibility=item
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities/<int:responsibility_id>", methods=["PUT"])
    def rinse_shift_analysis_weekly_schedule_responsibility_update(responsibility_id: int):
        from backend.planned_weekly_schedule_responsibilities import (
            get_responsibility,
            responsibility_week_snapshot,
            update_responsibility,
        )
        from backend.weekly_schedule_week import (
            display_monday_for_storage,
            display_week_storage,
            parse_schedule_date,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            from backend.planned_weekly_schedule_responsibilities import authenticated_actor_id

            tenant_oid = user_org_id(me)
            body = dict(request.get_json(silent=True) or {})
            body.pop("actor_user_id", None)
            server_actor = authenticated_actor_id(me)
            if server_actor is not None:
                body["actor_user_id"] = server_actor
            existing = get_responsibility(cursor, tenant_oid, responsibility_id)
            if not existing:
                return jsonify({"error": "responsibility not found"}), 404
            storage = parse_schedule_date(existing.get("week_start"))
            if storage is None:
                return jsonify({"error": "responsibility not found"}), 404
            monday = display_monday_for_storage(storage, int(existing.get("day_of_week") or 0))
            mon_sat_storage, sunday_storage = display_week_storage(monday)
            before = {
                week: responsibility_week_snapshot(cursor, tenant_oid, week)
                for week in (mon_sat_storage, sunday_storage)
            }
            try:
                item, err = update_responsibility(conn, cursor, tenant_oid, responsibility_id, body)
            except Exception as exc:
                from backend.task_activity_item_responsibility import ItemResponsibilityConflict

                if isinstance(exc, ItemResponsibilityConflict):
                    conn.rollback()
                    return jsonify(
                        {
                            "error": str(exc),
                            "code": "item_responsibility",
                            "items": exc.items,
                        }
                    ), 409
                raise
            if err:
                conn.rollback()
                status = 404 if err == "responsibility not found" else 409 if "already started" in err else 400
                return jsonify({"error": err, "code": "active" if "already started" in err else "invalid"}), status
            sync = _sync_schedule_template(conn, cursor, tenant_oid, mon_sat_storage)
            _sync_schedule_template(conn, cursor, tenant_oid, sunday_storage)
            conn.commit()
            payload = _merged_responsibility_payload(
                cursor, tenant_oid, before, monday, template_sync=sync, responsibility=item
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/weekly-schedule/responsibilities/<int:responsibility_id>", methods=["DELETE"])
    def rinse_shift_analysis_weekly_schedule_responsibility_delete(responsibility_id: int):
        from backend.planned_weekly_schedule_responsibilities import (
            delete_assignment,
            responsibility_week_snapshot,
            responsibility_week_start,
        )

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            week_start = responsibility_week_start(cursor, tenant_oid, responsibility_id)
            if week_start is None:
                return jsonify({"error": "responsibility not found"}), 404
            before_rows = responsibility_week_snapshot(cursor, tenant_oid, week_start)
            if not delete_assignment(cursor, tenant_oid, responsibility_id):
                conn.rollback()
                return jsonify({"error": "responsibility not found"}), 404
            sync = _sync_schedule_template(conn, cursor, tenant_oid, week_start)
            conn.commit()
            payload = _responsibility_assignment_payload(
                cursor, tenant_oid, week_start, before_rows, template_sync=sync
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/rinse/sync/both", methods=["POST"])
    def rinse_sync_both():
        """Run Ready for Vendor presence sync first, then At Vendor scheduled scrape."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)

            body = request.get_json(silent=True) or {}
            dry_run = bool(body.get("dry_run", False))

            from backend.rinse_manual_sync_dispatch import dispatch_manual_rinse_sync

            dispatch = dispatch_manual_rinse_sync(
                conn,
                tenant_oid,
                dry_run=dry_run,
            )
            payload = dispatch.to_payload()
            if payload.get("ready_for_vendor_sync", {}).get("status") == "disabled":
                payload["ready_for_vendor_sync"]["skipped_reason"] = (
                    payload["ready_for_vendor_sync"].get("skipped_reason")
                    or "enable_ready_for_vendor_scrape=false"
                )
            return jsonify(json_safe_rinse(payload)), dispatch.http_status
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/rinse/sync/targeted-pending-refresh", methods=["POST"])
    def rinse_sync_targeted_pending_refresh():
        """Direct ?q=BAGID refresh for pending workload bags missing from latest portal crawl."""
        import os

        from backend.rinse_bag_export_runner import _parse_env_truthy

        # Scheduled refresh stays on the ACA job. This HTTP route must not
        # start Playwright inside a gunicorn worker when remote-only is set.
        if _parse_env_truthy(os.getenv("RINSE_SCRAPE_REMOTE_ONLY")):
            from backend.rinse_aca_job_trigger import remote_only_user_message

            return (
                jsonify(
                    {
                        "error": remote_only_user_message(),
                        "dispatch_mode": "remote_only_blocked",
                    }
                ),
                503,
            )

        from backend.rinse_off_portal_scan_refresh import refresh_pending_workload_scans_via_direct_lookup
        from backend.rinse_scheduled_scrape import _today_et

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            dry_run = bool(body.get("dry_run", False))
            rush_only = bool(body.get("rush_only", False))
            bag_ids = body.get("bag_ids")
            if bag_ids is not None and not isinstance(bag_ids, list):
                return jsonify({"error": "bag_ids must be an array"}), 400
            raw_date = (body.get("date_et") or "").strip()
            selected = parse_date_value(raw_date) if raw_date else _today_et()
            if not isinstance(selected, date):
                return jsonify({"error": "date_et required (YYYY-MM-DD)"}), 400
            from backend.rinse_shift_monitor_baseline import (
                build_baseline_context,
                get_shift_monitor_baseline,
            )

            baseline_ctx = build_baseline_context(
                cursor, tenant_oid, get_shift_monitor_baseline(cursor, tenant_oid)
            )
            batch_id = body.get("upload_batch_id")
            payload = refresh_pending_workload_scans_via_direct_lookup(
                cursor,
                tenant_oid,
                upload_batch_id=int(batch_id) if batch_id else None,
                selected_date_et=selected,
                baseline_ctx=baseline_ctx,
                bag_ids=bag_ids,
                dry_run=dry_run,
                rush_only=rush_only,
            )
            if not dry_run:
                conn.commit()
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/shift-capacity-planner/settings", methods=["GET"])
    def rinse_shift_capacity_planner_settings_get():
        from backend.shift_capacity_planner_settings import get_shift_capacity_planner_settings

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            return jsonify(
                json_safe_rinse(get_shift_capacity_planner_settings(cursor, tenant_oid))
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/shift-capacity-planner/settings", methods=["PUT"])
    def rinse_shift_capacity_planner_settings_put():
        from backend.shift_capacity_planner_settings import save_shift_capacity_planner_settings

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            gate = require_admin_or_ops or require_admin
            _, err_gate, code_gate = gate(cursor)
            if err_gate:
                return err_gate, code_gate
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            saved = save_shift_capacity_planner_settings(cursor, tenant_oid, body)
            conn.commit()
            return jsonify(json_safe_rinse(saved))
        except ValueError as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    def _planner_sim_auth(cursor):
        me, err_resp, err_code = require_user(cursor)
        if err_resp:
            return None, err_resp, err_code
        gate = require_admin_or_ops or require_admin
        _, err_gate, code_gate = gate(cursor)
        if err_gate:
            return None, err_gate, code_gate
        return me, None, None

    @app.route("/rinse/shift-analysis/shift-capacity-planner/simulations", methods=["GET"])
    def rinse_shift_capacity_planner_simulations_list():
        from backend.shift_capacity_saved_simulations import list_saved_simulations

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            rows = list_saved_simulations(cursor, tenant_oid)
            return jsonify(json_safe_rinse({"simulations": rows}))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/shift-capacity-planner/simulations", methods=["POST"])
    def rinse_shift_capacity_planner_simulations_create():
        from backend.shift_capacity_saved_simulations import create_saved_simulation

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            created = create_saved_simulation(
                cursor,
                tenant_oid,
                name=body.get("name"),
                scenario_payload=body.get("scenario_payload") or {},
                user_id=me.get("id") if isinstance(me, dict) else None,
                last_run_summary=body.get("last_run_summary"),
            )
            conn.commit()
            return jsonify(json_safe_rinse(created)), 201
        except ValueError as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/shift-capacity-planner/simulations/<int:simulation_id>",
        methods=["GET"],
    )
    def rinse_shift_capacity_planner_simulations_get(simulation_id: int):
        from backend.shift_capacity_saved_simulations import get_saved_simulation

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            row = get_saved_simulation(cursor, tenant_oid, simulation_id)
            if not row:
                return jsonify({"error": "simulation not found"}), 404
            return jsonify(json_safe_rinse(row))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/shift-capacity-planner/simulations/<int:simulation_id>",
        methods=["PUT"],
    )
    def rinse_shift_capacity_planner_simulations_put(simulation_id: int):
        from backend.shift_capacity_saved_simulations import update_saved_simulation

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            updated = update_saved_simulation(
                cursor,
                tenant_oid,
                simulation_id,
                scenario_payload=body.get("scenario_payload"),
                name=body.get("name"),
                user_id=me.get("id") if isinstance(me, dict) else None,
                last_run_summary=body.get("last_run_summary"),
            )
            conn.commit()
            return jsonify(json_safe_rinse(updated))
        except LookupError:
            conn.rollback()
            return jsonify({"error": "simulation not found"}), 404
        except ValueError as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/shift-capacity-planner/simulations/<int:simulation_id>",
        methods=["PATCH"],
    )
    def rinse_shift_capacity_planner_simulations_patch(simulation_id: int):
        from backend.shift_capacity_saved_simulations import rename_saved_simulation

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            body = request.get_json(silent=True) or {}
            updated = rename_saved_simulation(
                cursor,
                tenant_oid,
                simulation_id,
                name=body.get("name"),
                user_id=me.get("id") if isinstance(me, dict) else None,
            )
            conn.commit()
            return jsonify(json_safe_rinse(updated))
        except LookupError:
            conn.rollback()
            return jsonify({"error": "simulation not found"}), 404
        except ValueError as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/rinse/shift-analysis/shift-capacity-planner/simulations/<int:simulation_id>",
        methods=["DELETE"],
    )
    def rinse_shift_capacity_planner_simulations_delete(simulation_id: int):
        from backend.shift_capacity_saved_simulations import delete_saved_simulation

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = _planner_sim_auth(cursor)
            if err_resp:
                return err_resp, err_code
            tenant_oid = user_org_id(me)
            ok = delete_saved_simulation(cursor, tenant_oid, simulation_id)
            if not ok:
                return jsonify({"error": "simulation not found"}), 404
            conn.commit()
            return jsonify({"ok": True, "id": simulation_id})
        except Exception as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/rinse/shift-analysis/shift-capacity-planner/simulate", methods=["GET", "POST"])
    def rinse_shift_capacity_planner_simulate():
        import json

        from backend.shift_capacity.planner_instrumentation import (
            PlannerRequestTiming,
            new_planner_request_id,
        )

        timing = PlannerRequestTiming(new_planner_request_id())
        timing.mark("request_received")
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
            else:
                body = {k: request.args.get(k) for k in request.args if request.args.get(k) is not None}
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                # Opt-in local preview only (never on by default in production).
                import os

                remote = (request.remote_addr or "").strip()
                allow_local_preview = os.getenv(
                    "LOCAL_MANAGEMENT_PLANNER_PREVIEW", ""
                ).strip().lower() in ("1", "true", "yes")
                if not (
                    allow_local_preview
                    and remote in ("127.0.0.1", "::1")
                    and bool(body.get("management_mode"))
                ):
                    return err_resp, err_code
            timing.mark("auth_complete")
            staffing_plan = body.get("staffing_plan") if isinstance(body.get("staffing_plan"), dict) else {}
            timing.set_meta(
                bag_count=body.get("bag_count"),
                washer_count=body.get("washer_count"),
                dryer_count=body.get("dryer_count"),
                staffing_interval_count=len(staffing_plan.get("intervals") or []),
                management_mode=bool(body.get("management_mode")),
                compact=bool(body.get("management_mode")),
            )
            payload = simulate_shift_capacity(body, timing=timing)
            timing.mark("serialization_start")
            safe = json_safe_rinse(payload)
            timing.mark("serialization_end")
            response_bytes = len(json.dumps(safe, default=str))
            inputs = payload.get("inputs") if isinstance(payload, dict) else {}
            timing.set_meta(
                response_bytes=response_bytes,
                generated_parent_bags=inputs.get("bag_count"),
            )
            if isinstance(safe, dict):
                safe["_server_timing"] = timing.finish()
            return jsonify(safe)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()
