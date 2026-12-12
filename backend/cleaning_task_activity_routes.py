"""Public PIN + authenticated dashboard routes for Cleaning / Tasks."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Optional

from flask import jsonify, request

from backend.attendance_pin_break import _gate_common
from backend.attendance_pin_punch import INVALID_PIN_MESSAGE
from backend.business_time import business_today
from backend.cleaning_task_activity import (
    CleaningTaskError,
    approve_activity,
    attendance_cleaning_snapshot,
    complete_task,
    complete_untimed_task,
    apply_rinse_task_dashboard_scope,
    dashboard_summary,
    ensure_cleaning_task_activity_tables,
    list_employee_day_tasks,
    list_supervisor_queue,
    list_tasks_to_verify,
    record_post_complete_choice,
    reject_activity,
    start_task,
    user_can_verify_activity,
)
from backend.cleaning_task_group_execution import (
    checkoff_group_item,
    complete_group_activity,
    start_group_activity,
)
from backend.task_activity_groups import (
    ActivityGroupError,
    is_activity_group_code,
    list_activity_groups,
    retire_activity_group,
    upsert_activity_group,
)
from backend.task_catalog import (
    TaskCatalogError,
    list_categories,
    list_task_definitions,
    reorder_categories,
    seed_builtin_categories,
    upsert_category,
    upsert_task_definition,
)
from backend.task_checklist import (
    list_checklists,
    list_checklists_to_verify,
    reject_checklist_item,
    upsert_checklist,
    verify_checklist,
    verify_checklist_group,
)
from backend.employee_mobile_pin_access import (
    MobilePinAccessDeniedError,
    assert_optional_pin_hub_module,
    employee_allows_module,
)
from backend.management_pin_access import HUB_ROLES, role_set


def _parse_date(raw: Any) -> date | None:
    if raw in (None, ""):
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _can_review(cursor, org_id: int, user_id: int, roles: set[str]) -> bool:
    if roles & HUB_ROLES:
        return True
    if employee_allows_module(cursor, int(org_id), int(user_id), "cleaning_task_review"):
        return True
    if employee_allows_module(cursor, int(org_id), int(user_id), "team_status"):
        return True
    return False


def register_cleaning_task_activity_routes(
    app,
    *,
    require_user: Callable,
    user_org_id: Callable,
    fetch_user_roles: Callable,
    get_request_ip: Callable,
    parse_date_value: Callable | None = None,
):
    del parse_date_value

    def _pin_gate(action_prefix: str, *, require_clocked_in: bool = True):
        from backend.db import get_db

        data = request.json or {}
        org_slug = (data.get("organization_slug") or data.get("organization") or "").strip().lower()
        pin = data.get("pin")
        hub_token = str(data.get("hub_token") or "").strip() or None
        conn = get_db()
        try:
            if require_clocked_in:
                ctx, err = _gate_common(
                    conn,
                    org_slug,
                    pin,
                    hub_token,
                    fetch_user_roles,
                    get_request_ip(),
                    action_prefix=action_prefix,
                )
                if err:
                    return None, conn, err
                return ctx, conn, None

            # Review may work even when supervisor is not clocked in — resolve hub/PIN only.
            from backend.attendance_pin_break import _resolve_matched
            from backend.attendance_pin_punch import (
                KIOSK_DISABLED_MESSAGE,
                PIN_LEN_KIOSK,
                fetch_organization_by_slug,
                is_rate_limited,
                shared_device_attendance_enabled,
            )
            from backend.payroll_identity import payroll_profiles_active

            org_slug = (org_slug or "").strip().lower()
            pin_clean = str(pin or "").strip()
            hub_clean = str(hub_token or "").strip() or None
            if not org_slug or (not hub_clean and not pin_clean):
                return None, conn, ({"ok": False, "error": INVALID_PIN_MESSAGE}, 400)
            if pin_clean and (not pin_clean.isdigit() or len(pin_clean) != PIN_LEN_KIOSK):
                return None, conn, ({"ok": False, "error": INVALID_PIN_MESSAGE}, 400)
            if not payroll_profiles_active(conn):
                return None, conn, ({"ok": False, "error": KIOSK_DISABLED_MESSAGE}, 503)
            org = fetch_organization_by_slug(conn, org_slug)
            if not org:
                return None, conn, ({"ok": False, "error": INVALID_PIN_MESSAGE}, 401)
            org_id = int(org["id"])
            if not shared_device_attendance_enabled(conn, org_id):
                return None, conn, ({"ok": False, "error": KIOSK_DISABLED_MESSAGE}, 503)
            if is_rate_limited(conn, org_id, get_request_ip()):
                return None, conn, ({"ok": False, "error": INVALID_PIN_MESSAGE}, 429)
            matched, err = _resolve_matched(
                conn,
                org_id,
                org_slug,
                pin_clean,
                hub_clean,
                fetch_user_roles,
                get_request_ip(),
                action_prefix=action_prefix,
            )
            if err:
                return None, conn, err
            return {
                "org_id": org_id,
                "org_slug": org_slug,
                "matched": matched,
                "user_id": int(matched["id"]),
                "session": None,
            }, conn, None
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

    @app.route("/api/public/attendance/pin-cleaning-tasks", methods=["POST"])
    def public_pin_cleaning_tasks_list():
        ctx, conn, err = _pin_gate("cleaning_list", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            ensure_cleaning_task_activity_tables(cursor)
            day = _parse_date((request.json or {}).get("business_date")) or business_today()
            payload = list_employee_day_tasks(
                cursor, int(ctx["org_id"]), int(ctx["user_id"]), business_date=day
            )
            snap = attendance_cleaning_snapshot(cursor, int(ctx["org_id"]), int(ctx["user_id"]))
            conn.commit()
            return jsonify({"ok": True, **payload, **snap})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not load cleaning tasks."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/start", methods=["POST"])
    def public_pin_cleaning_tasks_start():
        ctx, conn, err = _pin_gate("cleaning_start", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            responsibility_id = data.get("responsibility_id")
            if responsibility_id is None:
                return jsonify({"ok": False, "error": "responsibility_id is required"}), 400
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            session = ctx.get("session") or {}
            # Dispatch activity groups to shared-timer start.
            day = list_employee_day_tasks(
                cursor, int(ctx["org_id"]), int(ctx["user_id"])
            )
            target = next(
                (
                    t
                    for t in (day.get("tasks") or [])
                    if int(t.get("responsibility_id") or 0) == int(responsibility_id)
                ),
                None,
            )
            start_fn = (
                start_group_activity
                if target and (target.get("is_activity_group") or is_activity_group_code(target.get("role")))
                else start_task
            )
            activity = start_fn(
                conn,
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                responsibility_id=int(responsibility_id),
                shift_session_id=int(session["id"]) if session.get("id") else None,
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not start cleaning task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/group-checkoff", methods=["POST"])
    def public_pin_cleaning_tasks_group_checkoff():
        ctx, conn, err = _pin_gate("cleaning_group_checkoff", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            task_code = data.get("task_code") or data.get("role")
            if activity_id is None or not task_code:
                return jsonify({"ok": False, "error": "activity_id and task_code are required"}), 400
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            activity = checkoff_group_item(
                conn,
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                activity_id=int(activity_id),
                task_code=str(task_code),
                completion_input=data.get("completion_input") or data.get("input"),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not check off group task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/complete-group", methods=["POST"])
    def public_pin_cleaning_tasks_complete_group():
        ctx, conn, err = _pin_gate("cleaning_complete_group", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            if activity_id is None:
                return jsonify({"ok": False, "error": "activity_id is required"}), 400
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            activity = complete_group_activity(
                conn,
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                activity_id=int(activity_id),
                remark=data.get("remark") or data.get("employee_remark"),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not complete activity group."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/remarks", methods=["POST"])
    def public_pin_cleaning_tasks_remarks():
        ctx, conn, err = _pin_gate("cleaning_remark", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            if activity_id is None:
                return jsonify({"ok": False, "error": "activity_id is required"}), 400
            cursor = conn.cursor(dictionary=True)
            from backend.cleaning_task_activity import _employee_names, get_activity
            from backend.task_activity_groups import get_activity_group, is_activity_group_code
            from backend.task_activity_remarks import append_remark, list_remarks_for_activity

            row = get_activity(cursor, int(ctx["org_id"]), int(activity_id))
            if not row or int(row.get("user_id") or 0) != int(ctx["user_id"]):
                return jsonify({"ok": False, "error": "That activity is not yours."}), 403
            task_code = str(data.get("task_code") or "").strip() or None
            if task_code and is_activity_group_code(row.get("role")):
                group = get_activity_group(cursor, int(ctx["org_id"]), role_code=str(row.get("role") or ""))
                codes = {str(item.get("task_code") or "") for item in (group or {}).get("items") or []}
                if task_code not in codes:
                    return jsonify({"ok": False, "error": "That checklist item is not on this activity."}), 400
            names = _employee_names(cursor, int(ctx["org_id"]), [int(ctx["user_id"])])
            try:
                remark = append_remark(
                    cursor,
                    organization_id=int(ctx["org_id"]),
                    activity=row,
                    author_user_id=int(ctx["user_id"]),
                    author_name=names.get(int(ctx["user_id"])) or f"User #{int(ctx['user_id'])}",
                    author_role="employee",
                    body=str(data.get("body") or data.get("remark") or ""),
                    task_code=task_code,
                    names=names,
                )
            except ValueError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 400
            conn.commit()
            return jsonify(
                {
                    "ok": True,
                    "remark": remark,
                    "remarks": list_remarks_for_activity(cursor, int(ctx["org_id"]), row),
                }
            )
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not save the remark."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/complete", methods=["POST"])
    def public_pin_cleaning_tasks_complete():
        ctx, conn, err = _pin_gate("cleaning_complete", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            if activity_id is None:
                return jsonify({"ok": False, "error": "activity_id is required"}), 400
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            activity = complete_task(
                conn,
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                activity_id=int(activity_id),
                completion_input=data.get("completion_input") or data.get("input"),
                remark=data.get("remark") or data.get("employee_remark"),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not complete task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/complete-untimed", methods=["POST"])
    def public_pin_cleaning_tasks_complete_untimed():
        ctx, conn, err = _pin_gate("cleaning_complete_untimed", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            rid = data.get("responsibility_id")
            if rid is None:
                return jsonify({"ok": False, "error": "responsibility_id is required"}), 400
            cursor = conn.cursor(dictionary=True)
            try:
                assert_optional_pin_hub_module(
                    cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                )
            except MobilePinAccessDeniedError as exc:
                return jsonify({"ok": False, "error": str(exc)}), 403
            activity = complete_untimed_task(
                conn,
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                responsibility_id=int(rid),
                shift_session_id=ctx.get("shift_id"),
                completion_input=data.get("completion_input") or data.get("input"),
                remark=data.get("remark") or data.get("employee_remark"),
                submission_id=data.get("submission_id"),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not complete task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/verify-queue", methods=["POST"])
    def public_pin_cleaning_tasks_verify_queue():
        """Tasks to Verify — peer or supervisor, including cross-day / next-day items."""
        ctx, conn, err = _pin_gate("cleaning_verify_queue", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            cursor = conn.cursor(dictionary=True)
            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            # Peer verifiers only need cleaning_tasks; supervisors/review grant also ok.
            if not can_sup:
                try:
                    assert_optional_pin_hub_module(
                        cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                    )
                except MobilePinAccessDeniedError as exc:
                    return jsonify({"ok": False, "error": str(exc)}), 403
            day = _parse_date((request.json or {}).get("business_date")) or business_today()
            payload = list_tasks_to_verify(
                cursor,
                int(ctx["org_id"]),
                int(ctx["user_id"]),
                as_of=day,
                verifier_roles=sorted(roles),
                has_supervisor_review=can_sup,
            )
            checklists = list_checklists_to_verify(
                cursor,
                int(ctx["org_id"]),
                int(ctx["user_id"]),
                as_of=day,
                has_supervisor_review=can_sup,
            )
            return jsonify({"ok": True, **payload, "checklists": checklists.get("checklists") or []})
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/checklist-verify", methods=["POST"])
    def public_pin_cleaning_tasks_checklist_verify():
        ctx, conn, err = _pin_gate("cleaning_checklist_verify", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            if not can_sup:
                try:
                    assert_optional_pin_hub_module(
                        cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                    )
                except MobilePinAccessDeniedError as exc:
                    return jsonify({"ok": False, "error": str(exc)}), 403
            biz = _parse_date(data.get("business_date"))
            if not biz:
                return jsonify({"ok": False, "error": "business_date is required"}), 400
            group_id = data.get("group_id")
            if group_id not in (None, ""):
                result = verify_checklist_group(
                    cursor,
                    organization_id=int(ctx["org_id"]),
                    checklist_id=int(data.get("checklist_id") or 0),
                    group_id=int(group_id),
                    business_date=biz,
                    verifier_user_id=int(ctx["user_id"]),
                    has_supervisor_review=can_sup,
                )
            else:
                result = verify_checklist(
                    cursor,
                    organization_id=int(ctx["org_id"]),
                    checklist_id=int(data.get("checklist_id") or 0),
                    business_date=biz,
                    verifier_user_id=int(ctx["user_id"]),
                    has_supervisor_review=can_sup,
                )
            conn.commit()
            return jsonify({"ok": True, "checklist": result})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not verify checklist."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/checklist-reject-item", methods=["POST"])
    def public_pin_cleaning_tasks_checklist_reject_item():
        ctx, conn, err = _pin_gate("cleaning_checklist_reject_item", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            if not can_sup:
                try:
                    assert_optional_pin_hub_module(
                        cursor, int(ctx["org_id"]), int(ctx["user_id"]), "cleaning_tasks"
                    )
                except MobilePinAccessDeniedError as exc:
                    return jsonify({"ok": False, "error": str(exc)}), 403
            activity = reject_checklist_item(
                cursor,
                organization_id=int(ctx["org_id"]),
                activity_id=int(data.get("activity_id") or 0),
                verifier_user_id=int(ctx["user_id"]),
                reason=str(data.get("reason") or ""),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not reject checklist item."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/next", methods=["POST"])
    def public_pin_cleaning_tasks_next():
        ctx, conn, err = _pin_gate("cleaning_next", require_clocked_in=True)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            result = record_post_complete_choice(
                cursor,
                organization_id=int(ctx["org_id"]),
                user_id=int(ctx["user_id"]),
                activity_id=int(data.get("activity_id") or 0),
                choice=str(data.get("choice") or ""),
            )
            conn.commit()
            return jsonify({"ok": True, **result})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not record next step."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/review", methods=["POST"])
    def public_pin_cleaning_tasks_review():
        ctx, conn, err = _pin_gate("cleaning_review", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            cursor = conn.cursor(dictionary=True)
            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            if not _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles):
                return jsonify({"ok": False, "error": "Supervisor task review is not available for this PIN."}), 403
            data = request.json or {}
            day = _parse_date(data.get("business_date")) or business_today()
            progress_day = _parse_date(data.get("progress_date")) or day
            payload = list_supervisor_queue(
                cursor,
                int(ctx["org_id"]),
                business_date=day,
                status=data.get("status"),
                user_id=int(data["user_id"]) if data.get("user_id") not in (None, "") else None,
                role=str(data["role"]).strip() if data.get("role") else None,
            )
            try:
                from backend.facility_cleaning import CATEGORY_CODE
                from backend.facility_machines import list_exclusions, list_machines
                from backend.task_catalog import list_task_definitions
                from backend.task_recurrence import (
                    MACHINE_CLEANINGS,
                    list_occurrences,
                    machine_week_targets,
                    materialize_schedule_weeks,
                    weekly_task_progress,
                )
                from backend.planned_weekly_schedule import normalize_week_start

                materialize_schedule_weeks(cursor, int(ctx["org_id"]), progress_day)
                week = normalize_week_start(progress_day)
                tasks = [
                    task
                    for task in list_task_definitions(cursor, int(ctx["org_id"]))
                    if task.get("category_code") == CATEGORY_CODE or (task.get("recurrence") or {}).get("mode") == "recurring"
                ]
                occurrences = list_occurrences(cursor, int(ctx["org_id"]), week) if week else []
                progress = []
                for task in tasks:
                    rule = task.get("recurrence") or {}
                    mine = [row for row in occurrences if row.get("task_code") == task.get("code")]
                    if rule.get("mode") != "recurring" and not mine:
                        continue
                    item = {
                        "task_code": task.get("code"),
                        "name": task.get("name"),
                        "recurring": rule.get("mode") == "recurring",
                        "assignee_user_ids": rule.get("assignee_user_ids") or [],
                        **weekly_task_progress(
                            frequency=int(rule.get("weekly_frequency") or 1),
                            occurrences=mine,
                            today=business_today(),
                        ),
                    }
                    if week and ("washer" in str(task.get("code")) or "dryer" in str(task.get("code"))):
                        from datetime import timedelta
                        from backend.rinse_scan_time import system_datetime_to_et

                        kind = "washer" if "washer" in str(task.get("code")) else "dryer"
                        machines = list_machines(cursor, int(ctx["org_id"]), machine_type=kind)
                        cursor.execute(
                            f"SELECT machine_code, occurrence_key, user_id, verified, completed_at FROM {MACHINE_CLEANINGS} WHERE organization_id=%s AND task_code=%s",
                            (int(ctx["org_id"]), task.get("code")),
                        )
                        cleanings = []
                        for row in cursor.fetchall() or []:
                            if not isinstance(row, dict):
                                continue
                            completed = system_datetime_to_et(row.get("completed_at"))
                            if completed and week <= completed.date() < week + timedelta(days=7):
                                cleanings.append(row)
                        exclusions = list_exclusions(cursor, int(ctx["org_id"]))
                        targets = machine_week_targets(
                            machines,
                            cleanings,
                            exclusions,
                            frequency=int(rule.get("weekly_frequency") or 1),
                            week_start=week,
                        )
                        by_code = {str(machine.get("machine_code") or ""): machine for machine in machines}
                        shown = []
                        for row in targets["machines"]:
                            machine = by_code.get(row["machine_code"], {})
                            shown.append({**row, "display_number": machine.get("display_number") or row["machine_code"], "excluded": False})
                        included = {row["machine_code"] for row in shown}
                        for machine in machines:
                            code = str(machine.get("machine_code") or "")
                            if code in included:
                                continue
                            shown.append(
                                {
                                    "machine_code": code,
                                    "display_number": machine.get("display_number") or code,
                                    "excluded": True,
                                    "reason": machine.get("exclusion_reason") or machine.get("operational_status") or "Not eligible",
                                    "remaining": 0,
                                    "employees": [],
                                }
                            )
                        item["machines"] = shown
                    progress.append(item)
                names = {}
                try:
                    assignee_ids = sorted({int(uid) for item in progress for uid in (item.get("assignee_user_ids") or []) if uid})
                    if assignee_ids:
                        marks = ",".join(["%s"] * len(assignee_ids))
                        cursor.execute(
                            f"SELECT id, display_name FROM users WHERE id IN ({marks})",
                            tuple(assignee_ids),
                        )
                        for row in cursor.fetchall() or []:
                            if isinstance(row, dict) and row.get("id"):
                                names[int(row["id"])] = row.get("display_name") or f"Employee {row['id']}"
                except Exception:
                    names = {}
                for item in progress:
                    item["assignees"] = [names.get(int(uid), f"Employee {uid}") for uid in (item.get("assignee_user_ids") or [])]
                payload["facility_progress"] = {
                    "week_start": week.isoformat() if week else None,
                    "tasks": progress,
                    "exclusions": list_exclusions(cursor, int(ctx["org_id"])),
                }
            except Exception:
                payload["facility_progress"] = None
            conn.commit()
            return jsonify({"ok": True, "supervisor_id": int(ctx["user_id"]), **payload})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not load task review."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/approve", methods=["POST"])
    def public_pin_cleaning_tasks_approve():
        ctx, conn, err = _pin_gate("cleaning_approve", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            from backend.cleaning_task_activity import get_activity

            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            from backend.cleaning_task_activity import approve_activity_ids

            ids = data.get("activity_ids") or data.get("activity_id")
            if ids is None:
                return jsonify({"ok": False, "error": "activity_id is required"}), 400
            if not isinstance(ids, list):
                ids = [ids]
            ordered = []
            for aid in ids:
                iid = int(aid)
                if iid not in ordered:
                    ordered.append(iid)
            for iid in ordered:
                row = get_activity(cursor, int(ctx["org_id"]), iid)
                if not row:
                    raise CleaningTaskError("Task activity not found.", status=404)
                if not user_can_verify_activity(
                    cursor,
                    organization_id=int(ctx["org_id"]),
                    activity=row,
                    verifier_user_id=int(ctx["user_id"]),
                    verifier_roles=sorted(roles),
                    has_supervisor_review=can_sup,
                ):
                    return jsonify(
                        {"ok": False, "error": "You are not authorized to verify this task."}
                    ), 403
            approved = approve_activity_ids(
                cursor,
                organization_id=int(ctx["org_id"]),
                activity_ids=ordered,
                supervisor_user_id=int(ctx["user_id"]),
                approve_all=bool(data.get("approve_all")),
                supervisor_remark=data.get("supervisor_remark") or data.get("remark"),
            )
            conn.commit()
            return jsonify({"ok": True, "activities": approved})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not verify task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/resolve-unassigned-verification", methods=["POST"])
    def public_pin_resolve_unassigned_verification():
        """Manager resolution when nobody eligible holds the verifying schedule role."""
        ctx, conn, err = _pin_gate("cleaning_resolve_unassigned", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            from backend.cleaning_task_activity import resolve_unassigned_schedule_verification

            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            activity = resolve_unassigned_schedule_verification(
                cursor,
                organization_id=int(ctx["org_id"]),
                activity_id=int(data.get("activity_id") or 0),
                manager_user_id=int(ctx["user_id"]),
                reason=str(data.get("reason") or ""),
                as_of=_parse_date(data.get("business_date")) or business_today(),
                has_supervisor_review=can_sup,
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not resolve verification."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/public/attendance/pin-cleaning-tasks/reject", methods=["POST"])
    def public_pin_cleaning_tasks_reject():
        ctx, conn, err = _pin_gate("cleaning_reject", require_clocked_in=False)
        if err:
            body, status = err
            try:
                conn.close()
            except Exception:
                pass
            return jsonify(body), status
        try:
            data = request.json or {}
            cursor = conn.cursor(dictionary=True)
            from backend.cleaning_task_activity import get_activity

            roles = {str(r).upper() for r in (ctx["matched"].get("_roles") or [])}
            can_sup = _can_review(cursor, int(ctx["org_id"]), int(ctx["user_id"]), roles)
            from backend.cleaning_task_activity import reject_activity_ids

            raw_ids = data.get("activity_ids") or data.get("activity_id")
            if raw_ids is None:
                return jsonify({"ok": False, "error": "activity_id is required"}), 400
            if not isinstance(raw_ids, list):
                raw_ids = [raw_ids]
            ordered = []
            for aid in raw_ids:
                iid = int(aid)
                if iid not in ordered:
                    ordered.append(iid)
            for iid in ordered:
                row = get_activity(cursor, int(ctx["org_id"]), iid)
                if not row:
                    return jsonify({"ok": False, "error": "Task activity not found."}), 404
                if not user_can_verify_activity(
                    cursor,
                    organization_id=int(ctx["org_id"]),
                    activity=row,
                    verifier_user_id=int(ctx["user_id"]),
                    verifier_roles=sorted(roles),
                    has_supervisor_review=can_sup,
                ):
                    return jsonify(
                        {"ok": False, "error": "You are not authorized to reject this task."}
                    ), 403
            rejected = reject_activity_ids(
                cursor,
                organization_id=int(ctx["org_id"]),
                activity_ids=ordered,
                supervisor_user_id=int(ctx["user_id"]),
                reason=str(data.get("reason") or data.get("rejection_reason") or ""),
            )
            conn.commit()
            return jsonify({"ok": True, "activities": rejected, "activity": rejected[0] if rejected else None})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": exc.message, **exc.payload}), exc.status
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"ok": False, "error": "Could not reject task."}), 500
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard", methods=["GET"])
    def management_task_dashboard():
        """Management Task Dashboard (edit-capable for managers; Rinse is read-only)."""
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            roles = role_set(me)
            rinse_only = is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES)
            if not (roles & HUB_ROLES) and not rinse_only:
                # Managers via hub roles, or Rinse viewers; also allow cleaning_task_review grant.
                uid = int(me.get("user_id") or me.get("id") or 0)
                if not employee_allows_module(cursor, int(org_id), uid, "cleaning_task_review"):
                    return jsonify({"error": "Forbidden"}), 403
            day = _parse_date(request.args.get("date") or request.args.get("business_date")) or business_today()
            user_filter = request.args.get("user_id")
            payload = dashboard_summary(
                cursor,
                int(org_id),
                business_date=day,
                user_id=int(user_filter) if user_filter not in (None, "") else None,
                role=(request.args.get("role") or "").strip() or None,
                status=(request.args.get("status") or "").strip() or None,
            )
            payload["read_only"] = bool(rinse_only)
            payload["can_approve"] = not rinse_only
            payload["can_manual_complete"] = (not rinse_only) and bool(
                (roles & HUB_ROLES)
                or employee_allows_module(
                    cursor, int(org_id), int(me.get("user_id") or me.get("id") or 0), "cleaning_task_review"
                )
            )
            payload["can_manage_tasks"] = (not rinse_only) and bool(roles & HUB_ROLES)
            # Hide Rinse-facing policy banners; keep fields for managers who want them.
            if rinse_only:
                payload["approval_policy_label"] = None
                payload = apply_rinse_task_dashboard_scope(payload)
            return jsonify(payload)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/approve", methods=["POST"])
    def management_task_dashboard_approve():
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            roles = role_set(me)
            if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
                return jsonify({"error": "Rinse access is read-only for the Task Dashboard."}), 403
            uid = int(me.get("user_id") or me.get("id") or 0)
            if not (roles & HUB_ROLES) and not employee_allows_module(
                cursor, int(org_id), uid, "cleaning_task_review"
            ):
                return jsonify({"error": "Forbidden"}), 403
            data = request.json or {}
            from backend.cleaning_task_activity import approve_activity_ids

            ids = data.get("activity_ids") or data.get("activity_id")
            if ids is None:
                return jsonify({"error": "activity_id is required"}), 400
            if not isinstance(ids, list):
                ids = [ids]
            # Independence (self + shared co-participant) is enforced inside approve_activity
            # for both PIN and Management paths.
            approved = approve_activity_ids(
                cursor,
                organization_id=int(org_id),
                activity_ids=ids,
                supervisor_remark=data.get("supervisor_remark") or data.get("remark"),
                supervisor_user_id=uid,
                approve_all=bool(data.get("approve_all")),
            )
            conn.commit()
            return jsonify({"ok": True, "activities": approved})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/remarks", methods=["POST"])
    def management_task_dashboard_remarks():
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            roles = role_set(me)
            if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
                return jsonify({"error": "Rinse access is read-only for the Task Dashboard."}), 403
            uid = int(me.get("user_id") or me.get("id") or 0)
            if not (roles & HUB_ROLES) and not employee_allows_module(
                cursor, int(org_id), uid, "cleaning_task_review"
            ):
                return jsonify({"error": "Forbidden"}), 403
            data = request.json or {}
            activity_id = data.get("activity_id")
            if activity_id is None:
                return jsonify({"error": "activity_id is required"}), 400
            from backend.cleaning_task_activity import _employee_names, get_activity
            from backend.task_activity_remarks import append_remark, list_remarks_for_activity

            row = get_activity(cursor, int(org_id), int(activity_id))
            if not row:
                return jsonify({"error": "Task activity not found."}), 404
            names = _employee_names(cursor, int(org_id), [uid])
            author_role = "management" if roles & HUB_ROLES else "supervisor"
            try:
                remark = append_remark(
                    cursor,
                    organization_id=int(org_id),
                    activity=row,
                    author_user_id=uid,
                    author_name=names.get(uid) or str(me.get("display_name") or me.get("username") or f"User #{uid}"),
                    author_role=author_role,
                    body=str(data.get("body") or data.get("remark") or ""),
                    task_code=str(data.get("task_code") or "").strip() or None,
                    names=names,
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            conn.commit()
            return jsonify(
                {
                    "ok": True,
                    "remark": remark,
                    "remarks": list_remarks_for_activity(cursor, int(org_id), row),
                }
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/reject", methods=["POST"])
    def management_task_dashboard_reject():
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            roles = role_set(me)
            if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
                return jsonify({"error": "Rinse access is read-only for the Task Dashboard."}), 403
            uid = int(me.get("user_id") or me.get("id") or 0)
            if not (roles & HUB_ROLES) and not employee_allows_module(
                cursor, int(org_id), uid, "cleaning_task_review"
            ):
                return jsonify({"error": "Forbidden"}), 403
            from backend.cleaning_task_activity import reject_activity_ids

            data = request.json or {}
            raw_ids = data.get("activity_ids") or data.get("activity_id")
            if raw_ids is None:
                return jsonify({"error": "activity_id is required"}), 400
            if not isinstance(raw_ids, list):
                raw_ids = [raw_ids]
            rejected = reject_activity_ids(
                cursor,
                organization_id=int(org_id),
                activity_ids=raw_ids,
                supervisor_user_id=uid,
                reason=str(data.get("reason") or data.get("rejection_reason") or ""),
            )
            conn.commit()
            return jsonify({"ok": True, "activities": rejected, "activity": rejected[0] if rejected else None})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _mgmt_write_gate(*, require_hub: bool = False):
        """Shared gate for supervisor write actions. Rinse always 403."""
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        me, err_resp, err_code = require_user(cursor)
        if err_resp:
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, None, (err_resp, err_code)
        org_id = user_org_id(me)
        roles = role_set(me)
        uid = int(me.get("user_id") or me.get("id") or 0)
        if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, None, (
                jsonify({"error": "Rinse access is read-only for the Task Dashboard."}),
                403,
            )
        if require_hub and not (roles & HUB_ROLES):
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, None, (jsonify({"error": "Forbidden"}), 403)
        if not (roles & HUB_ROLES) and not employee_allows_module(
            cursor, int(org_id), uid, "cleaning_task_review"
        ):
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, None, (jsonify({"error": "Forbidden"}), 403)
        return conn, cursor, org_id, me, None

    @app.route("/api/management/task-dashboard/monthly", methods=["GET"])
    def management_task_dashboard_monthly():
        from backend.cleaning_task_dashboard_analytics import (
            TaskDashboardRangeError,
            monthly_task_performance,
        )
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            roles = role_set(me)
            rinse_only = is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES)
            if not (roles & HUB_ROLES) and not rinse_only:
                uid = int(me.get("user_id") or me.get("id") or 0)
                if not employee_allows_module(cursor, int(org_id), uid, "cleaning_task_review"):
                    return jsonify({"error": "Forbidden"}), 403
            year = request.args.get("year")
            month = request.args.get("month")
            start_raw = (request.args.get("start") or "").strip()
            end_raw = (request.args.get("end") or "").strip()
            start_date = end_date = None
            if start_raw and end_raw:
                from datetime import date as date_cls

                try:
                    start_date = date_cls.fromisoformat(start_raw[:10])
                    end_date = date_cls.fromisoformat(end_raw[:10])
                except ValueError:
                    return jsonify({"error": "start and end must be YYYY-MM-DD"}), 400

            def _page_int(field: str) -> int | None:
                raw = request.args.get(field)
                if raw in (None, ""):
                    return None
                try:
                    return int(raw)
                except (TypeError, ValueError):
                    raise TaskDashboardRangeError(f"{field} must be an integer")

            try:
                payload = monthly_task_performance(
                    cursor,
                    int(org_id),
                    year=int(year) if year not in (None, "") else None,
                    month=int(month) if month not in (None, "") else None,
                    category_code=(request.args.get("category") or request.args.get("category_code") or "").strip()
                    or None,
                    rinse_eligible_only=bool(rinse_only),
                    start_date=start_date,
                    end_date=end_date,
                    group_by=(request.args.get("group_by") or "daily"),
                    include_assignments=str(request.args.get("include_assignments") or "") in {"1", "true", "yes"},
                    assignment_offset=_page_int("assignment_offset") or 0,
                    assignment_limit=_page_int("assignment_limit"),
                    history_offset=_page_int("history_offset") or 0,
                    history_limit=_page_int("history_limit"),
                    employee_id=(request.args.get("employee_id") or "").strip() or None,
                    activity=(request.args.get("activity") or request.args.get("role") or "").strip() or None,
                    status_filter=(request.args.get("status") or "").strip() or None,
                )
            except TaskDashboardRangeError as exc:
                return jsonify({"error": str(exc)}), 400
            if rinse_only and payload.get("assignments"):
                from backend.cleaning_task_activity import _strip_rinse_management_fields

                payload["assignments"] = [
                    _strip_rinse_management_fields(row) for row in payload["assignments"]
                ]
            payload["read_only"] = bool(rinse_only)
            payload["can_approve"] = not rinse_only
            payload["can_manual_complete"] = (not rinse_only) and bool(
                (roles & HUB_ROLES)
                or employee_allows_module(
                    cursor, int(org_id), int(me.get("user_id") or me.get("id") or 0), "cleaning_task_review"
                )
            )
            payload["can_manage_tasks"] = (not rinse_only) and bool(roles & HUB_ROLES)
            if rinse_only:
                # Monthly chart has no labor fields; still flag for clients.
                payload["hide_labor_metrics"] = True
                payload["rinse_scope"] = {
                    "pin_original_only": True,
                    "manual_and_voided_excluded": True,
                    "labor_hidden": True,
                }
            return jsonify(payload)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/manual-complete", methods=["POST"])
    def management_task_dashboard_manual_complete():
        from backend.cleaning_task_manual_completion import (
            parse_manual_payload,
            record_manual_completion,
        )

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            parsed = parse_manual_payload(data)
            if not parsed.get("responsibility_id") or not parsed.get("employee_user_id"):
                return jsonify({"error": "responsibility_id and employee_user_id are required"}), 400
            activity = record_manual_completion(
                conn,
                cursor,
                organization_id=int(org_id),
                supervisor_user_id=int(me.get("user_id") or me.get("id") or 0),
                responsibility_id=int(parsed["responsibility_id"]),
                employee_user_id=int(parsed["employee_user_id"]),
                completed_at=parsed["completed_at"],
                started_at=parsed.get("started_at"),
                reason=parsed["reason"],
                remarks=parsed.get("remarks"),
                group_item_codes=parsed.get("group_item_codes") or [],
                shared_item_completions=parsed.get("shared_item_completions") or [],
                business_date=parsed.get("business_date"),
                administrative_acknowledgment=bool(parsed.get("administrative_acknowledgment")),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/correct-completion", methods=["POST"])
    def management_task_dashboard_correct_completion():
        from backend.cleaning_task_manual_completion import (
            correct_completion_record,
            parse_manual_payload,
        )

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            parsed = parse_manual_payload(data, require_completed_at=False)
            activity_id = parsed.get("activity_id")
            if not activity_id:
                return jsonify({"error": "activity_id is required"}), 400
            if len(parsed.get("reason") or "") < 3:
                return jsonify({"error": "A correction reason is required"}), 400
            activity = correct_completion_record(
                cursor,
                organization_id=int(org_id),
                supervisor_user_id=int(me.get("user_id") or me.get("id") or 0),
                activity_id=int(activity_id),
                reason=parsed["reason"],
                remarks=parsed.get("remarks"),
                completed_at=parsed.get("completed_at"),
                started_at=parsed.get("started_at"),
                employee_user_id=parsed.get("employee_user_id"),
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/update-record", methods=["POST"])
    def management_task_dashboard_update_record():
        """Edit start/end and/or business date with required reason (soft audit)."""
        from backend.cleaning_task_record_management import update_activity_record

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            if not activity_id:
                return jsonify({"error": "activity_id is required"}), 400
            activity = update_activity_record(
                conn,
                cursor,
                organization_id=int(org_id),
                editor_user_id=int(me.get("user_id") or me.get("id") or 0),
                activity_id=int(activity_id),
                reason=str(data.get("reason") or ""),
                remarks=data.get("remarks"),
                started_at=data.get("started_at"),
                ended_at=data.get("ended_at"),
                business_date=data.get("business_date"),
            )
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/resolve-unassigned-verification", methods=["POST"])
    def management_resolve_unassigned_verification():
        """Authorized resolution when the verifying schedule role has no eligible employee."""
        from backend.cleaning_task_activity import resolve_unassigned_schedule_verification

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            activity = resolve_unassigned_schedule_verification(
                cursor,
                organization_id=int(org_id),
                activity_id=int(data.get("activity_id") or 0),
                manager_user_id=int(me.get("user_id") or me.get("id") or 0),
                reason=str(data.get("reason") or ""),
                as_of=_parse_date(data.get("business_date")) or business_today(),
                has_supervisor_review=True,
            )
            conn.commit()
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/excuse-participant", methods=["POST"])
    def management_task_dashboard_excuse_participant():
        """Excuse or reassign an absent employee without creating time or check-offs."""
        from backend.cleaning_task_shared_execution import excuse_or_reassign_participant

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            result = excuse_or_reassign_participant(
                cursor,
                organization_id=int(org_id),
                actor_user_id=int(me.get("user_id") or me.get("id") or 0),
                shared_session_id=int(data["shared_session_id"]) if data.get("shared_session_id") else None,
                employee_user_id=int(data.get("employee_user_id") or 0),
                reason=str(data.get("reason") or ""),
                action=str(data.get("action") or "excuse"),
                replacement_user_id=int(data["replacement_user_id"]) if data.get("replacement_user_id") else None,
                assignment_group_id=data.get("assignment_group_id"),
                role=data.get("role"),
                business_date=data.get("business_date"),
                assigned_user_ids=data.get("assigned_user_ids") or [],
            )
            conn.commit()
            return jsonify(result)
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/activity-groups/<int:group_id>/retire", methods=["POST"])
    def management_task_catalog_activity_group_retire(group_id: int):
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            data = request.json or {}
            result = retire_activity_group(
                cursor,
                int(org_id),
                int(group_id),
                permanent=bool(data.get("permanent")),
            )
            conn.commit()
            return jsonify({"ok": True, **result})
        except ActivityGroupError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/correct-participation", methods=["POST"])
    def management_task_dashboard_correct_participation():
        """Correct one employee's timer without checking off checklist items."""
        from backend.cleaning_task_record_management import correct_employee_participation

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            if not data.get("responsibility_id") or not data.get("employee_user_id"):
                return jsonify({"error": "responsibility_id and employee_user_id are required"}), 400
            result = correct_employee_participation(
                conn,
                cursor,
                organization_id=int(org_id),
                supervisor_user_id=int(me.get("user_id") or me.get("id") or 0),
                responsibility_id=int(data.get("responsibility_id")),
                employee_user_id=int(data.get("employee_user_id")),
                business_date=data.get("business_date"),
                participation_status=str(data.get("participation_status") or ""),
                sessions=data.get("sessions") or [],
                reason=str(data.get("reason") or ""),
                activity_id=int(data["activity_id"]) if data.get("activity_id") else None,
            )
            return jsonify(result)
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/void-activity", methods=["POST"])
    def management_task_dashboard_void_activity():
        """Soft-void an activity from operational reporting (no physical delete)."""
        from backend.cleaning_task_record_management import void_activity_record

        conn, cursor, org_id, me, err = _mgmt_write_gate(require_hub=False)
        if err:
            return err
        try:
            data = request.json or {}
            activity_id = data.get("activity_id")
            if not activity_id:
                return jsonify({"error": "activity_id is required"}), 400
            activity = void_activity_record(
                conn,
                cursor,
                organization_id=int(org_id),
                editor_user_id=int(me.get("user_id") or me.get("id") or 0),
                activity_id=int(activity_id),
                reason=str(data.get("reason") or ""),
                remarks=data.get("remarks"),
            )
            return jsonify({"ok": True, "activity": activity})
        except CleaningTaskError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message, **exc.payload}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-dashboard/activity-history", methods=["GET"])
    def management_task_dashboard_activity_history():
        """Management-only revision history for one activity."""
        from backend.cleaning_task_record_management import list_activity_revisions
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            roles = role_set(me)
            if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
                return jsonify({"error": "Rinse access is read-only for Task Management."}), 403
            activity_id = request.args.get("activity_id")
            if not activity_id:
                return jsonify({"error": "activity_id is required"}), 400
            revisions = list_activity_revisions(cursor, int(org_id), int(activity_id))
            return jsonify({"ok": True, "revisions": revisions})
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _mgmt_catalog_gate():
        from backend.db import get_db
        from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        me, err_resp, err_code = require_user(cursor)
        if err_resp:
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, (err_resp, err_code)
        org_id = user_org_id(me)
        roles = role_set(me)
        if is_rinse_schedule_viewer(roles) and not (roles & HUB_ROLES):
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, (jsonify({"error": "Rinse access is read-only for Task Management."}), 403)
        if not (roles & HUB_ROLES):
            try:
                conn.close()
            except Exception:
                pass
            return None, None, None, (jsonify({"error": "Forbidden"}), 403)
        return conn, cursor, org_id, None

    @app.route("/api/management/task-catalog", methods=["GET"])
    def management_task_catalog():
        """Task Management — categories + task definitions."""
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            seed_builtin_categories(cursor, int(org_id))
            from backend.facility_cleaning import ensure_facility_cleaning

            ensure_facility_cleaning(cursor, int(org_id))
            conn.commit()
            from backend.task_verification_policy import (
                ensure_verification_policy_schema,
                get_global_verification_policy,
            )

            ensure_verification_policy_schema(cursor)
            conn.commit()
            return jsonify(
                {
                    "categories": list_categories(cursor, int(org_id)),
                    "tasks": list_task_definitions(cursor, int(org_id)),
                    "checklists": list_checklists(cursor, int(org_id)),
                    "activity_groups": list_activity_groups(
                        cursor, int(org_id), include_inactive=True
                    ),
                    "verification_policy": get_global_verification_policy(cursor, int(org_id)),
                }
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/assignees", methods=["GET"])
    def management_task_catalog_assignees():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            cursor.execute(
                """
                SELECT id, COALESCE(NULLIF(display_name, ''), username) AS name
                FROM users
                WHERE organization_id=%s AND active=1
                ORDER BY name
                """,
                (int(org_id),),
            )
            return jsonify({"assignees": cursor.fetchall() or []})
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/templates/end-of-day-closing", methods=["GET"])
    def management_task_catalog_end_of_day_template():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        del cursor, org_id
        try:
            from backend.end_of_day_closing_template import end_of_day_closing_payload

            return jsonify(end_of_day_closing_payload())
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-completion-photos/<token>", methods=["GET"])
    def management_task_completion_photo(token):
        from flask import Response

        from backend.db import get_db
        from backend.task_completion_photos import get_photo

        conn = get_db()
        try:
            cursor = conn.cursor(dictionary=True)
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            org_id = user_org_id(me)
            if not org_id:
                return jsonify({"error": "Organization required"}), 400
            row = get_photo(cursor, int(org_id), token)
            if not row:
                return jsonify({"error": "Photo not found"}), 404
            blob = row.get("image_blob")
            if isinstance(blob, memoryview):
                blob = blob.tobytes()
            return Response(blob or b"", mimetype=str(row.get("content_type") or "image/jpeg"))
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/verification-policy", methods=["GET", "PUT"])
    def management_task_catalog_verification_policy():
        """Org-global verification default (Global → Group → Task hierarchy root)."""
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            from backend.task_verification_policy import (
                VerificationPolicyError,
                get_global_verification_policy,
                upsert_global_verification_policy,
            )

            if request.method == "GET":
                return jsonify({"verification_policy": get_global_verification_policy(cursor, int(org_id))})
            me, _, _ = require_user(cursor)
            uid = int((me or {}).get("user_id") or (me or {}).get("id") or 0) or None
            row = upsert_global_verification_policy(
                cursor,
                int(org_id),
                request.json or {},
                updated_by_user_id=uid,
            )
            conn.commit()
            return jsonify({"ok": True, "verification_policy": row})
        except VerificationPolicyError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/activity-groups", methods=["POST"])
    def management_task_catalog_activity_group_upsert():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            data = request.json or {}
            gid = data.get("id")
            row = upsert_activity_group(
                cursor,
                int(org_id),
                data,
                group_id=int(gid) if gid not in (None, "") else None,
            )
            conn.commit()
            return jsonify({"ok": True, "activity_group": row})
        except ActivityGroupError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        except TaskCatalogError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/categories", methods=["POST"])
    def management_task_catalog_category_create():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            row = upsert_category(cursor, int(org_id), request.json or {})
            conn.commit()
            return jsonify({"ok": True, "category": row})
        except TaskCatalogError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/categories/<int:category_id>", methods=["PUT"])
    def management_task_catalog_category_update(category_id: int):
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            row = upsert_category(cursor, int(org_id), request.json or {}, category_id=int(category_id))
            conn.commit()
            return jsonify({"ok": True, "category": row})
        except TaskCatalogError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/categories/reorder", methods=["POST"])
    def management_task_catalog_category_reorder():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            codes = (request.json or {}).get("ordered_codes") or []
            rows = reorder_categories(cursor, int(org_id), codes)
            conn.commit()
            return jsonify({"ok": True, "categories": rows})
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/tasks", methods=["POST"])
    def management_task_catalog_task_upsert():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            data = request.json or {}
            code = str(data.get("code") or "").strip()
            row = upsert_task_definition(cursor, int(org_id), code, data)
            try:
                from backend.task_recurrence import materialize_schedule_weeks

                materialize_schedule_weeks(cursor, int(org_id), business_today())
            except Exception:
                pass
            conn.commit()
            return jsonify({"ok": True, "task": row})
        except TaskCatalogError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/api/management/task-catalog/checklists", methods=["POST"])
    def management_task_catalog_checklist_upsert():
        conn, cursor, org_id, err = _mgmt_catalog_gate()
        if err:
            return err
        try:
            data = request.json or {}
            cid = data.get("id")
            row = upsert_checklist(
                cursor,
                int(org_id),
                data,
                checklist_id=int(cid) if cid not in (None, "") else None,
            )
            conn.commit()
            return jsonify({"ok": True, "checklist": row})
        except TaskCatalogError as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return jsonify({"error": exc.message}), exc.status
        finally:
            try:
                conn.close()
            except Exception:
                pass
