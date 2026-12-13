"""Management Hub — WF Folder Performance APIs (compartment: Performance)."""

from __future__ import annotations

from datetime import date
from math import isfinite

from flask import jsonify, request

from backend.management_wf_ops_maintenance import refuse_wf_mutation_if_maintenance

from backend.business_time import business_today
from backend.db import get_db
from backend.management_wf_folder_attribution import (
    move_bag_attribution,
    reset_bag_attribution,
)
from backend.management_wf_folder_performance import (
    DEFAULT_LAST_N_SESSIONS,
    build_day_folder_performance,
    build_folder_performance_dashboard,
    find_bag_attribution_context,
    get_session_orders,
    list_move_destinations,
)
from backend.rinse_performance_approvals import (
    exclude_session_publication,
    include_session_publication,
    override_published_rate,
    unapprove_session,
)
from backend.rinse_performance_folder_publisher import (
    approve_folder_day,
    approve_folder_employee_day,
    approve_folder_session,
    attach_publication_status_to_day,
    exclude_folder_employee_day,
    get_folder_benchmark,
    include_folder_employee_day,
    invalidate_folder_approvals_for_date,
    partition_employees_by_exclusion,
    put_folder_benchmark,
    session_card_to_snapshot,
)
from backend.rinse_performance_roles import ROLE_FOLDER, role_is_publishable
from backend.rinse_scan_time import json_safe_rinse

HUB_READ_ROLES = frozenset({"ADMIN", "OPS", "MANAGER", "SUPER_ADMIN", "PLATFORM_ADMIN"})
HUB_WRITE_ROLES = frozenset({"ADMIN", "OPS", "MANAGER", "SUPER_ADMIN", "PLATFORM_ADMIN"})


def _role_set(me: dict) -> set[str]:
    raw = me.get("roles") or []
    if isinstance(raw, str):
        raw = [x for x in raw.split(",") if x]
    return {str(r).upper() for r in raw}


def _actor(me: dict) -> tuple[int | None, str | None]:
    actor_id = me.get("id") if isinstance(me, dict) else None
    actor_name = None
    if isinstance(me, dict):
        actor_name = (
            me.get("name")
            or me.get("display_name")
            or me.get("email")
            or me.get("username")
        )
    return actor_id, str(actor_name) if actor_name else None


def _attach_mutation_employee_day(
    cursor,
    oid: int,
    out: dict,
    *,
    selected: date,
    employee_name: str | None,
    employee_user_id: int | None,
    sessions: list | None,
    session_id: str | None = None,
    publication: dict | None = None,
    mark_status: str | None = None,
) -> dict:
    """Attach authoritative employee_day to a mutation response (no full rebuild)."""
    from backend.rinse_performance_employee_day import (
        apply_session_publication_patch,
        mutation_employee_day_payload,
    )

    if not employee_name and not sessions:
        return out
    sess = list(sessions or [])
    if session_id and (publication or mark_status):
        sess = apply_session_publication_patch(
            sess,
            session_id=session_id,
            publication=publication,
            status=mark_status,
        )
    elif mark_status and sessions:
        # Day-level exclude/include: stamp every session.
        sess = apply_session_publication_patch(
            sess,
            session_ids=[str(s.get("session_id")) for s in sess if s.get("session_id")],
            status=mark_status,
            publication=publication,
        )
    try:
        patch = mutation_employee_day_payload(
            cursor,
            oid,
            selected_date_et=selected,
            employee_name=str(employee_name or (sess[0].get("employee") if sess else "") or ""),
            employee_user_id=int(employee_user_id) if employee_user_id is not None else None,
            sessions=sess,
        )
        out.update(patch)
    except Exception:
        # Never fail the mutation write because of a patch compose error.
        pass
    return out


def _annotate_dashboard(cursor, oid: int, payload: dict, selected: date) -> dict:
    """Attach publication status + employee-day badges.

    Excluded employee-days remain visible (EXCLUDED badge) but are omitted from
    active summary rates. Reconcile-on-GET previously invalidated every approval
    after Approve because list payloads strip nested orders while approve
    fingerprints included them. Fingerprint no longer depends on orders;
    reconcile remains on mutation paths.

    Day-override tables are ensured here (Performance GET) so schema exists before
    Edit Day writes; prefer applying sql/rinse_performance_employee_day_overrides_v1.sql
    explicitly at deploy time when practical.
    """
    from backend.rinse_performance_employee_day import ensure_employee_day_override_tables
    from backend.management_wf_folder_performance import (
        _BASELINE_DAY_STASH,
        build_day_folder_performance,
        _pct_delta,
    )

    ensure_employee_day_override_tables(cursor)
    folder_benchmark = get_folder_benchmark(cursor, oid)
    stashed_baseline = (
        payload.pop(_BASELINE_DAY_STASH, None) if isinstance(payload, dict) else None
    )
    attach_publication_status_to_day(
        cursor, oid, payload, folder_benchmark=folder_benchmark
    )
    try:
        from backend.rinse_performance_supervisor_adjustments import (
            attach_supervisor_adjustments,
        )

        attach_supervisor_adjustments(cursor, oid, payload)
    except Exception:
        payload["supervisor_adjustments"] = payload.get("supervisor_adjustments") or []
    partition_employees_by_exclusion(payload)

    # Backfill Rinse Hub publication cache from authoritative employee-days.
    try:
        from backend.rinse_performance_employee_day import sync_day_payload_publications

        sync_day_payload_publications(
            cursor, oid, payload, business_date_et=selected
        )
    except Exception:
        pass

    # Deltas were computed from pre-publication live sums; recompute from
    # included-only summaries so excluded sessions cannot inflate comparisons.
    deltas = payload.get("deltas")
    if isinstance(deltas, dict) and deltas.get("baseline_date_et"):
        try:
            base_et = date.fromisoformat(str(deltas["baseline_date_et"])[:10])
        except ValueError:
            base_et = None
        if base_et is not None:
            base_day = None
            if isinstance(stashed_baseline, dict):
                got = str(stashed_baseline.get("selected_date_et") or "")[:10]
                if got == base_et.isoformat():
                    base_day = stashed_baseline
            if base_day is None:
                base_day = build_day_folder_performance(
                    cursor,
                    oid,
                    selected_date_et=base_et,
                    attach_customers=False,
                )
            attach_publication_status_to_day(cursor, oid, base_day)
            partition_employees_by_exclusion(base_day)
            cur_summary = payload.get("summary") or {}
            base_summary = base_day.get("summary") or {}
            payload["deltas"] = {
                "baseline_compare": deltas.get("baseline_compare"),
                "baseline_date_et": deltas.get("baseline_date_et"),
                "bags_per_hour_delta_pct": _pct_delta(
                    cur_summary.get("bags_per_hour"), base_summary.get("bags_per_hour")
                ),
                "lbs_per_hour_delta_pct": _pct_delta(
                    cur_summary.get("lbs_per_hour"), base_summary.get("lbs_per_hour")
                ),
            }

    payload["folder_benchmark_lbs_hr"] = folder_benchmark
    try:
        from backend.rinse_performance_auto_approve import get_auto_approve_setting

        payload.update(
            get_auto_approve_setting(
                cursor, oid, target_lbs_per_hour=folder_benchmark
            )
        )
    except Exception:
        payload["auto_approve_at_target"] = False
    payload["performance_unit"] = "employee_day"
    payload["roles_available"] = [
        {
            "role_key": "FOLDER",
            "display_name": "Folder",
            "metrics": ["lbs_per_hour", "bags_per_hour", "pounds", "orders", "hours"],
            "live": True,
            "note": (
                "Folder Performance unit is employee-day. Performance rates use "
                "APPROVED non-excluded sessions only; pending sessions stay visible "
                "in Review but contribute zero until approved. dashboard_rankable "
                "marks fully APPROVED days for Published boards."
            ),
        }
    ]
    return payload


def register_management_wf_folder_performance_routes(
    app,
    *,
    require_user,
    user_org_id,
    parse_date_value,
) -> None:
    def _selected_date_et(raw: str | None = None):
        value = (raw if raw is not None else (request.args.get("date_et") or "")).strip()
        if value:
            try:
                selected = parse_date_value(value)
            except (TypeError, ValueError):
                return None, (jsonify({"error": "Invalid date_et; use YYYY-MM-DD"}), 400)
        else:
            selected = business_today()
        if not isinstance(selected, date):
            return None, (jsonify({"error": "Invalid date_et; use YYYY-MM-DD"}), 400)
        return selected, None

    def _parse_optional_date(raw: str | None):
        value = str(raw or "").strip()
        if not value:
            return None, None
        try:
            selected = parse_date_value(value)
        except (TypeError, ValueError):
            return None, (jsonify({"error": "Invalid date; use YYYY-MM-DD"}), 400)
        if not isinstance(selected, date):
            return None, (jsonify({"error": "Invalid date; use YYYY-MM-DD"}), 400)
        return selected, None

    @app.route("/api/management/performance/wf-folder", methods=["GET"])
    def management_wf_folder_performance():
        """Summary-first Folder Performance dashboard (Performance compartment only)."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_READ_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            selected, err = _selected_date_et()
            if err:
                return err
            compare = (request.args.get("compare") or "today").strip().lower()
            try:
                last_n = int(request.args.get("last_n") or DEFAULT_LAST_N_SESSIONS)
            except (TypeError, ValueError):
                last_n = DEFAULT_LAST_N_SESSIONS
            custom_start, err_cs = _parse_optional_date(request.args.get("start_et"))
            if err_cs:
                return err_cs
            custom_end, err_ce = _parse_optional_date(request.args.get("end_et"))
            if err_ce:
                return err_ce
            # Baseline delta is optional — default on for Today UX, skippable for speed.
            # Baseline is a second request from the client so the first paint
            # does not wait on the same-weekday rebuild.
            include_baseline = str(
                request.args.get("include_baseline")
                or request.args.get("include_baseline_delta")
                or "0"
            ).strip().lower() in {"1", "true", "yes"}
            baseline_only = str(request.args.get("baseline_only") or "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            if baseline_only:
                from backend.management_wf_folder_performance import (
                    COMPARE_SAME_WEEKDAY_LAST_WEEK,
                    resolve_comparison_window,
                )

                window = resolve_comparison_window(
                    anchor_date_et=selected,
                    compare=COMPARE_SAME_WEEKDAY_LAST_WEEK,
                )
                base_day = build_day_folder_performance(
                    cursor,
                    oid,
                    selected_date_et=window["dates"][0],
                    attach_customers=False,
                )
                attach_publication_status_to_day(cursor, oid, base_day)
                partition_employees_by_exclusion(base_day)
                summary = base_day.get("summary") or {}
                return jsonify(
                    {
                        "baseline_only": True,
                        "baseline_date_et": window["dates"][0].isoformat(),
                        "bags_per_hour": summary.get("bags_per_hour"),
                        "lbs_per_hour": summary.get("lbs_per_hour"),
                        "timezone": "America/New_York",
                    }
                )
            payload = build_folder_performance_dashboard(
                cursor,
                oid,
                date_et=selected,
                compare=compare,
                last_n=last_n,
                custom_start=custom_start,
                custom_end=custom_end,
                include_baseline_delta=include_baseline,
            )
            payload = _annotate_dashboard(cursor, oid, payload, selected)
            try:
                conn.commit()
            except Exception:
                pass
            return jsonify(json_safe_rinse(payload))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/sessions/<session_id>/approve",
        methods=["POST"],
    )
    def management_performance_approve_session(role_key: str, session_id: str):
        """Role-generic approve route — Phase 1 FOLDER only."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if not role_is_publishable(rk) or rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            # Fast path: already-rendered session card → skip full-day rebuild.
            session_card = body.get("session") if isinstance(body.get("session"), dict) else None
            if session_card is not None:
                session_card = dict(session_card)
                session_card["session_id"] = str(session_id).strip()
            out = approve_folder_session(
                cursor,
                oid,
                selected_date_et=selected,
                session_id=session_id,
                actor_user_id=actor_id,
                actor_name=actor_name,
                session=session_card,
            )
            sessions = body.get("employee_sessions") or body.get("sessions")
            if out.get("ok") and (sessions or session_card):
                # Prefer top-level body user_id/employee — session cards often omit user_id,
                # and a null user_id makes the frontend patch miss the existing employee-day row.
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee")
                    or body.get("employee_name")
                    or (session_card or {}).get("employee"),
                    employee_user_id=body.get("user_id")
                    or body.get("employee_user_id")
                    or (session_card or {}).get("user_id")
                    or (session_card or {}).get("employee_user_id"),
                    sessions=sessions or ([session_card] if session_card else None),
                    session_id=str(session_id),
                    publication=out.get("publication") or {"status": "APPROVED"},
                    mark_status="APPROVED",
                )
            if out.get("ok"):
                conn.commit()
            else:
                conn.rollback()
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/days/<date_et>/approve",
        methods=["POST"],
    )
    def management_performance_approve_day(role_key: str, date_et: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if not role_is_publishable(rk) or rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            selected, err = _selected_date_et(date_et)
            if err:
                return err
            actor_id, actor_name = _actor(me)
            out = approve_folder_day(
                cursor,
                oid,
                selected_date_et=selected,
                actor_user_id=actor_id,
                actor_name=actor_name,
            )
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/sessions/<session_id>/unapprove",
        methods=["POST"],
    )
    def management_performance_unapprove_session(role_key: str, session_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            out = unapprove_session(
                cursor,
                oid,
                role_key=rk,
                session_id=session_id,
                actor_user_id=actor_id,
                actor_name=actor_name,
                reason="manual_unapprove",
            )
            sessions = body.get("employee_sessions") or body.get("sessions")
            session_card = body.get("session") if isinstance(body.get("session"), dict) else None
            if out.get("ok") and (sessions or session_card):
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected or business_today(),
                    employee_name=body.get("employee")
                    or (session_card or {}).get("employee"),
                    employee_user_id=body.get("user_id")
                    or (session_card or {}).get("user_id"),
                    sessions=sessions or ([session_card] if session_card else None),
                    session_id=str(session_id),
                    publication={"status": "UNAPPROVED"},
                    mark_status="UNAPPROVED",
                )
            if out.get("ok"):
                conn.commit()
            else:
                conn.rollback()
            return jsonify(json_safe_rinse(out))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/sessions/<session_id>/override",
        methods=["POST"],
    )
    def management_performance_override_session(role_key: str, session_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if not role_is_publishable(rk) or rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            raw_rate = body.get("published_metric_value")
            if raw_rate is None or (isinstance(raw_rate, str) and not str(raw_rate).strip()):
                return jsonify(
                    {
                        "ok": False,
                        "status": "missing_rate",
                        "error": (
                            "Enter a manager approved rate. An empty value is not a zero override."
                        ),
                    }
                ), 400
            try:
                if isinstance(raw_rate, bool):
                    raise ValueError("A numeric rate is required")
                rate = float(raw_rate)
            except (TypeError, ValueError):
                return jsonify({"error": "published_metric_value required"}), 400
            explicit_zero = body.get("explicit_zero_rate") is True
            if rate == 0.0 and not explicit_zero:
                return jsonify(
                    {
                        "ok": False,
                        "status": "missing_rate",
                        "error": (
                            "Enter a manager approved rate. An empty value is not a zero override."
                        ),
                    }
                ), 400
            if not isfinite(rate) or rate < 0:
                return jsonify({"error": "published_metric_value must be >= 0"}), 400
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            snap = None
            session_card = body.get("session") if isinstance(body.get("session"), dict) else None
            if body.get("approve_if_needed"):
                from backend.rinse_performance_folder_publisher import (
                    _find_session,
                    session_card_to_snapshot,
                )

                if session_card is not None:
                    sess = dict(session_card)
                    sess["session_id"] = str(session_id).strip()
                    snap = session_card_to_snapshot(sess, business_date_et=selected)
                else:
                    day = build_day_folder_performance(
                        cursor, oid, selected_date_et=selected, attach_customers=False
                    )
                    sess = _find_session(day, session_id)
                    if sess:
                        snap = session_card_to_snapshot(sess, business_date_et=selected)
            out = override_published_rate(
                cursor,
                oid,
                role_key=rk,
                session_id=session_id,
                published_metric_value=rate,
                reason=(body.get("reason") or body.get("note") or None),
                actor_user_id=actor_id,
                actor_name=actor_name,
                approve_if_needed=bool(body.get("approve_if_needed")),
                snapshot=snap,
                explicit_zero=explicit_zero,
            )
            # Attach before commit so employee_day + Hub publication cache persist.
            # Require the full employee session list — a lone session_card would
            # compose a one-session day and wipe sibling sessions in the UI patch.
            sessions = body.get("employee_sessions") or body.get("sessions")
            if out.get("ok") and isinstance(sessions, list) and sessions:
                pub = dict(out.get("publication") or {})
                pub.setdefault("status", "APPROVED")
                pub["published_metric_value"] = out.get(
                    "published_metric_value", pub.get("published_metric_value")
                )
                pub["is_rate_override"] = True
                pub["rate_override_kind"] = out.get("rate_override_kind") or "explicit"
                if out.get("calculated_metric_value") is not None:
                    pub["calculated_metric_value"] = out.get("calculated_metric_value")
                # Derive published_numerator for day aggregation when hours known.
                hours = None
                src = session_card or {}
                try:
                    hours = float(
                        src.get("performance_hours")
                        if src.get("performance_hours") is not None
                        else (snap or {}).get("calculated_denominator")
                        or (snap or {}).get("published_denominator")
                        or 0
                    )
                except (TypeError, ValueError):
                    hours = None
                if hours and hours > 0 and out.get("published_metric_value") is not None:
                    pub["published_numerator"] = round(
                        float(out["published_metric_value"]) * hours, 4
                    )
                    pub["published_denominator"] = hours
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee")
                    or body.get("employee_name")
                    or (session_card or {}).get("employee"),
                    employee_user_id=body.get("user_id")
                    or body.get("employee_user_id")
                    or (session_card or {}).get("user_id")
                    or (session_card or {}).get("employee_user_id"),
                    sessions=sessions,
                    session_id=str(session_id),
                    publication=pub,
                    mark_status="APPROVED",
                )
            if out.get("ok"):
                conn.commit()
            else:
                conn.rollback()
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/sessions/<session_id>/exclude",
        methods=["POST"],
    )
    def management_performance_exclude_session(role_key: str, session_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            snap = None
            if isinstance(body.get("session"), dict):
                snap = session_card_to_snapshot(body["session"], business_date_et=selected)
            out = exclude_session_publication(
                cursor,
                oid,
                role_key=rk,
                session_id=session_id,
                reason=(body.get("reason") or body.get("note") or None),
                actor_user_id=actor_id,
                actor_name=actor_name,
                snapshot=snap,
            )
            conn.commit()
            sessions = body.get("employee_sessions") or body.get("sessions")
            session_card = body.get("session") if isinstance(body.get("session"), dict) else None
            if out.get("ok") and (sessions or session_card):
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee")
                    or (session_card or {}).get("employee"),
                    employee_user_id=body.get("user_id")
                    or (session_card or {}).get("user_id"),
                    sessions=sessions or ([session_card] if session_card else None),
                    session_id=str(session_id),
                    publication=out.get("publication") or {"status": "EXCLUDED"},
                    mark_status="EXCLUDED",
                )
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/employees/approve-day",
        methods=["POST"],
    )
    def management_performance_approve_employee_day(role_key: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            sessions = body.get("sessions") if isinstance(body.get("sessions"), list) else None
            out = approve_folder_employee_day(
                cursor,
                oid,
                selected_date_et=selected,
                employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                employee_name=body.get("employee") or body.get("employee_name"),
                actor_user_id=actor_id,
                actor_name=actor_name,
                sessions=sessions,
            )
            conn.commit()
            if out.get("ok") and sessions:
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee") or body.get("employee_name"),
                    employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                    sessions=sessions,
                    mark_status="APPROVED",
                    publication={"status": "APPROVED"},
                )
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/employees/exclude-day",
        methods=["POST"],
    )
    def management_performance_exclude_employee_day(role_key: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            sessions = body.get("sessions") if isinstance(body.get("sessions"), list) else None
            out = exclude_folder_employee_day(
                cursor,
                oid,
                selected_date_et=selected,
                employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                employee_name=body.get("employee") or body.get("employee_name"),
                reason=(body.get("reason") or body.get("note") or None),
                actor_user_id=actor_id,
                actor_name=actor_name,
                sessions=sessions,
            )
            conn.commit()
            if out.get("ok") and sessions:
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee") or body.get("employee_name"),
                    employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                    sessions=sessions,
                    mark_status="EXCLUDED",
                    publication={"status": "EXCLUDED", "excluded": True},
                )
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/employees/include-day",
        methods=["POST"],
    )
    def management_performance_include_employee_day(role_key: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            actor_id, actor_name = _actor(me)
            sessions = body.get("sessions") if isinstance(body.get("sessions"), list) else None
            out = include_folder_employee_day(
                cursor,
                oid,
                employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                employee_name=body.get("employee") or body.get("employee_name"),
                session_ids=body.get("session_ids")
                or [
                    str(s.get("session_id"))
                    for s in (sessions or [])
                    if isinstance(s, dict) and s.get("session_id")
                ],
                actor_user_id=actor_id,
                actor_name=actor_name,
                reason=(body.get("reason") or None),
            )
            conn.commit()
            selected, _err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if out.get("ok") and sessions and selected:
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected,
                    employee_name=body.get("employee") or body.get("employee_name"),
                    employee_user_id=body.get("user_id") or body.get("employee_user_id"),
                    sessions=sessions,
                    mark_status="UNAPPROVED",
                    publication={"status": "UNAPPROVED", "excluded": False},
                )
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/employees/edit-day",
        methods=["POST"],
    )
    def management_performance_edit_employee_day(role_key: str):
        """Edit Day: average weight (lb/bag) and/or end time of final included session."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            emp_name = body.get("employee") or body.get("employee_name")
            emp_uid = body.get("user_id") or body.get("employee_user_id")
            reason = body.get("reason") or body.get("note") or None
            results: dict = {"ok": True, "date_et": selected.isoformat()}

            has_avg = "average_weight_lbs" in body or "day_average_weight" in body
            has_end = body.get("end_time_et") or body.get("end_time")

            if not has_avg and not has_end:
                return (
                    jsonify(
                        {
                            "error": "Provide average_weight_lbs and/or end_time_et",
                            "status": "missing_fields",
                        }
                    ),
                    400,
                )

            if has_avg:
                from backend.rinse_performance_employee_day import upsert_day_average_weight

                raw_avg = (
                    body["average_weight_lbs"]
                    if "average_weight_lbs" in body
                    else body.get("day_average_weight")
                )
                avg_val = None if raw_avg in (None, "", "clear") else float(raw_avg)
                avg_out = upsert_day_average_weight(
                    cursor,
                    oid,
                    role_key=rk,
                    business_date_et=selected,
                    employee_name=str(emp_name or "").strip(),
                    employee_user_id=int(emp_uid) if emp_uid is not None else None,
                    average_weight_lbs=avg_val,
                    reason=reason,
                    actor_user_id=actor_id,
                    actor_name=actor_name,
                )
                results["average_weight"] = avg_out
                if not avg_out.get("ok"):
                    results["ok"] = False

            sessions = body.get("sessions") if isinstance(body.get("sessions"), list) else None

            if has_end:
                from backend.rinse_performance_employee_day import apply_employee_day_end_time

                end_out = apply_employee_day_end_time(
                    conn,
                    oid,
                    selected_date_et=selected,
                    employee_name=str(emp_name or "").strip(),
                    employee_user_id=int(emp_uid) if emp_uid is not None else None,
                    end_time_et=str(body.get("end_time_et") or body.get("end_time")),
                    reason=reason,
                    actor_user_id=actor_id,
                    actor_name=actor_name,
                    # Client Review sessions avoid a full Folder day rebuild.
                    sessions=sessions,
                )
                results["end_time"] = end_out
                if not end_out.get("ok"):
                    results["ok"] = False
                elif end_out.get("approval_reset"):
                    results["approval_reset"] = True
                    results["approval_reset_session_id"] = end_out.get("session_id")
                    results["approval_reset_reason"] = end_out.get(
                        "approval_reset_reason"
                    )

            if results.get("ok"):
                if sessions:
                    from backend.rinse_performance_employee_day import (
                        apply_session_publication_patch,
                    )

                    patch_sessions = list(sessions)
                    end_out = (
                        results.get("end_time")
                        if isinstance(results.get("end_time"), dict)
                        else None
                    )
                    if (
                        end_out
                        and end_out.get("ok")
                        and end_out.get("session_id")
                        and end_out.get("approval_reset")
                    ):
                        # Reflect new end time + cleared approval in the patch.
                        end_sid = str(end_out["session_id"])
                        end_et = end_out.get("end_time_et")
                        patched = []
                        for raw in patch_sessions:
                            sess = dict(raw)
                            if str(sess.get("session_id") or "") == end_sid:
                                if end_et:
                                    sess["end_time"] = end_et
                                    sess["performance_end"] = end_et
                                # Hours will be authoritative on next silent reconcile;
                                # keep prior hours until then so rates don't go null.
                            patched.append(sess)
                        patch_sessions = apply_session_publication_patch(
                            patched,
                            session_id=end_sid,
                            status="UNAPPROVED",
                            publication={
                                "status": "UNAPPROVED",
                                "is_rate_override": False,
                            },
                        )
                    _attach_mutation_employee_day(
                        cursor,
                        oid,
                        results,
                        selected=selected,
                        employee_name=str(emp_name or "").strip(),
                        employee_user_id=int(emp_uid) if emp_uid is not None else None,
                        sessions=patch_sessions,
                    )
                conn.commit()
            else:
                conn.rollback()
                end_out = results.get("end_time") if isinstance(results.get("end_time"), dict) else {}
                avg_out = (
                    results.get("average_weight")
                    if isinstance(results.get("average_weight"), dict)
                    else {}
                )
                results["error"] = (
                    end_out.get("error")
                    or avg_out.get("error")
                    or end_out.get("status")
                    or avg_out.get("status")
                    or "Edit Day could not be saved"
                )
            status = 200 if results.get("ok") else 400
            return jsonify(json_safe_rinse(results)), status
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/<role_key>/sessions/<session_id>/include",
        methods=["POST"],
    )
    def management_performance_include_session(role_key: str, session_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            rk = str(role_key or "").strip().upper()
            if rk != ROLE_FOLDER:
                return jsonify({"error": f"role_key {rk!r} is not publishable"}), 400
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            actor_id, actor_name = _actor(me)
            out = include_session_publication(
                cursor,
                oid,
                role_key=rk,
                session_id=session_id,
                actor_user_id=actor_id,
                actor_name=actor_name,
                reason=(body.get("reason") or None),
            )
            conn.commit()
            sessions = body.get("employee_sessions") or body.get("sessions")
            session_card = body.get("session") if isinstance(body.get("session"), dict) else None
            if out.get("ok") and (sessions or session_card):
                _attach_mutation_employee_day(
                    cursor,
                    oid,
                    out,
                    selected=selected or business_today(),
                    employee_name=body.get("employee")
                    or (session_card or {}).get("employee"),
                    employee_user_id=body.get("user_id")
                    or (session_card or {}).get("user_id"),
                    sessions=sessions or ([session_card] if session_card else None),
                    session_id=str(session_id),
                    publication=out.get("publication") or {"status": "UNAPPROVED"},
                    mark_status="UNAPPROVED",
                )
            status = 200 if out.get("ok") else 400
            return jsonify(json_safe_rinse(out)), status
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/FOLDER/benchmark", methods=["GET", "PUT"])
    def management_folder_benchmark():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            oid = int(user_org_id(me))
            if request.method == "GET":
                if not (_role_set(me) & HUB_READ_ROLES):
                    return jsonify({"error": "Forbidden"}), 403
                return jsonify(
                    {
                        "role_key": ROLE_FOLDER,
                        "lbs_per_hour_target": get_folder_benchmark(cursor, oid),
                        "benchmark_setting_key": "rinse_folding_lbs_per_hour_target",
                    }
                )
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            raw = body.get("lbs_per_hour_target", body.get("benchmark"))
            try:
                value = float(raw)
            except (TypeError, ValueError):
                return jsonify({"error": "lbs_per_hour_target required"}), 400
            if value <= 0 or value > 500:
                return jsonify({"error": "lbs_per_hour_target out of range"}), 400
            out = put_folder_benchmark(cursor, oid, value)
            conn.commit()
            return jsonify(json_safe_rinse({"ok": True, "role_key": ROLE_FOLDER, **out}))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/FOLDER/auto-approve", methods=["GET", "PUT"])
    def management_folder_auto_approve_setting():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            oid = int(user_org_id(me))
            from backend.rinse_performance_auto_approve import (
                get_auto_approve_setting,
                put_auto_approve_setting,
            )

            if request.method == "GET":
                if not (_role_set(me) & HUB_READ_ROLES):
                    return jsonify({"error": "Forbidden"}), 403
                return jsonify(json_safe_rinse(get_auto_approve_setting(cursor, oid)))
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            body = request.get_json(silent=True) or {}
            enabled = body.get("enabled", body.get("auto_approve_at_target"))
            if not isinstance(enabled, bool):
                return jsonify({"error": "enabled boolean required"}), 400
            out = put_auto_approve_setting(cursor, oid, enabled=enabled)
            conn.commit()
            return jsonify(json_safe_rinse({"ok": True, **out}))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/wf-folder/adjustments", methods=["POST"])
    def management_wf_folder_adjustment():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(body.get("date_et") or body.get("business_date_et"))
            if err:
                return err
            from backend.rinse_performance_supervisor_adjustments import (
                create_or_update_adjustment,
                resolve_bag_cycle,
            )

            actor_id, actor_name = _actor(me)
            cycles = []
            for bag in body.get("bags") or []:
                if not isinstance(bag, dict):
                    continue
                cycle = resolve_bag_cycle(
                    cursor,
                    oid,
                    bag_id=str(bag.get("bag_id") or ""),
                    selected_date_et=selected,
                    order_instance_id=bag.get("order_instance_id"),
                )
                if not cycle:
                    return jsonify({"error": "missing_cycle", "bag_id": bag.get("bag_id")}), 400
                cycle["original_employee"] = bag.get("original_employee")
                cycle["weight_lbs"] = bag.get("weight_lbs")
                cycle["segment_id"] = bag.get("segment_id")
                cycle["from_session_id"] = bag.get("from_session_id")
                cycle["replace_existing"] = bool(bag.get("replace_existing"))
                cycles.append(cycle)
            out = create_or_update_adjustment(
                cursor,
                oid,
                business_date_et=selected,
                employee_user_id=body.get("employee_user_id"),
                employee_name=str(body.get("employee_name") or ""),
                reason=str(body.get("reason") or ""),
                notes=body.get("notes"),
                adjustment_key=body.get("adjustment_key"),
                target_session_id=body.get("target_session_id"),
                raw_orders=body.get("raw_orders"),
                raw_lbs=body.get("raw_lbs"),
                raw_hours=body.get("raw_hours"),
                corrected_orders=body.get("corrected_orders"),
                corrected_lbs=body.get("corrected_lbs"),
                corrected_hours=body.get("corrected_hours"),
                approved_lbs_per_hour=body.get("approved_lbs_per_hour"),
                actor_user_id=actor_id,
                actor_name=actor_name,
                bag_cycles=cycles,
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(json_safe_rinse(out)), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/wf-folder/adjustments/<adjustment_key>/publication",
        methods=["POST"],
    )
    def management_wf_folder_adjustment_publication(adjustment_key: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            body = request.get_json(silent=True) or {}
            from backend.rinse_performance_supervisor_adjustments import (
                set_adjustment_publication,
            )

            actor_id, actor_name = _actor(me)
            out = set_adjustment_publication(
                cursor,
                oid,
                adjustment_key=adjustment_key,
                status=str(body.get("status") or ""),
                actor_user_id=actor_id,
                actor_name=actor_name,
                reason=body.get("reason"),
            )
            if not out.get("ok"):
                conn.rollback()
                return jsonify(json_safe_rinse(out)), 400
            conn.commit()
            return jsonify(json_safe_rinse(out))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route(
        "/api/management/performance/wf-folder/sessions/<session_id>/orders",
        methods=["GET"],
    )
    def management_wf_folder_session_orders(session_id: str):
        """Lazy session order drill-down — no full scan chronology."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_READ_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            selected, err = _selected_date_et()
            if err:
                return err
            payload = get_session_orders(
                cursor,
                oid,
                selected_date_et=selected,
                session_id=session_id,
            )
            if payload.get("error") == "session_not_found":
                return jsonify(json_safe_rinse(payload)), 404
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/wf-folder/unmapped", methods=["GET"])
    def management_wf_folder_unmapped():
        """Folder Performance exception queues (Needs Attribution + Outside Session)."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_READ_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            selected, err = _selected_date_et()
            if err:
                return err
            day = build_day_folder_performance(
                cursor,
                oid,
                selected_date_et=selected,
                attach_customers=True,
            )
            return jsonify(
                json_safe_rinse(
                    {
                        "selected_date_et": selected.isoformat(),
                        "needs_attribution_count": day.get("needs_attribution_count")
                        or 0,
                        "needs_attribution_orders": day.get("needs_attribution_orders")
                        or [],
                        "outside_folder_session_count": day.get(
                            "outside_folder_session_count"
                        )
                        or 0,
                        "outside_folder_session_orders": day.get(
                            "outside_folder_session_orders"
                        )
                        or [],
                        "unmapped_count": day.get("unmapped_count") or 0,
                        "orders": day.get("unmapped_orders") or [],
                    }
                )
            )
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/wf-folder/destinations", methods=["GET"])
    def management_wf_folder_destinations():
        """Move picker: mapped users with activity on the selected ET day only."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_READ_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            selected, err = _selected_date_et()
            if err:
                return err
            payload = list_move_destinations(
                cursor, oid, selected_date_et=selected
            )
            return jsonify(json_safe_rinse(payload))
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/wf-folder/attribution/move", methods=["POST"])
    def management_wf_folder_attribution_move():
        """Move one or many orders to a destination employee/session (auditable)."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            bag_ids_raw = body.get("bag_ids") or body.get("bag_id")
            if isinstance(bag_ids_raw, str):
                bag_ids = [bag_ids_raw]
            elif isinstance(bag_ids_raw, list):
                bag_ids = [str(b) for b in bag_ids_raw if b]
            else:
                bag_ids = []
            bag_ids = sorted({str(b).strip().upper() for b in bag_ids if str(b).strip()})
            if not bag_ids:
                return jsonify({"error": "bag_ids required"}), 400
            to_employee = (body.get("to_employee") or body.get("employee") or "").strip()
            if not to_employee:
                return jsonify({"error": "to_employee required"}), 400
            to_session_id = body.get("to_session_id") or body.get("session_id")
            to_segment_id = body.get("to_segment_id") or body.get("segment_id")
            try:
                seg_id = (
                    int(to_segment_id)
                    if to_segment_id is not None and to_segment_id != ""
                    else None
                )
            except (TypeError, ValueError):
                seg_id = None
            note = body.get("note")
            actor_name = None
            if isinstance(me, dict):
                actor_name = (
                    me.get("name")
                    or me.get("display_name")
                    or me.get("email")
                    or me.get("username")
                )
            actor_id = me.get("id") if isinstance(me, dict) else None

            day = build_day_folder_performance(
                cursor, oid, selected_date_et=selected, attach_customers=False
            )
            results = []
            for bid in bag_ids:
                ctx = find_bag_attribution_context(day, bid)
                if not ctx:
                    results.append({"bag_id": bid, "ok": False, "error": "bag_not_found"})
                    continue
                original = (
                    ctx.get("original_scanner")
                    or ctx.get("original_employee_name")
                    or ctx.get("credited_employee")
                    or ctx.get("employee")
                    or "Unknown"
                )
                row = move_bag_attribution(
                    cursor,
                    oid,
                    bag_id=bid,
                    selected_date_et=selected,
                    original_employee_name=str(original),
                    original_scanner_name=str(
                        ctx.get("original_scanner") or original
                    ),
                    original_completion_et=ctx.get("completion_time")
                    or ctx.get("completion_timestamp")
                    or ctx.get("completion_time_et"),
                    from_employee_name=ctx.get("effective_employee")
                    or ctx.get("credited_employee")
                    or ctx.get("employee"),
                    from_session_id=ctx.get("session_id"),
                    to_employee_name=to_employee,
                    to_session_id=to_session_id,
                    to_segment_id=seg_id,
                    actor_user_id=actor_id,
                    actor_name=str(actor_name) if actor_name else None,
                    note=note,
                )
                results.append({"ok": True, **row})
            conn.commit()

            # Recalculate immediately after reassignment
            refreshed = build_folder_performance_dashboard(
                cursor,
                oid,
                date_et=selected,
                compare="today",
                include_baseline_delta=False,
            )
            # Attribution changes Folder credit → invalidate published snapshots for the day
            try:
                invalidate_folder_approvals_for_date(
                    cursor,
                    oid,
                    selected_date_et=selected,
                    reason="attribution_move",
                    actor_user_id=actor_id,
                    actor_name=str(actor_name) if actor_name else None,
                )
                conn.commit()
            except Exception:
                pass
            refreshed = _annotate_dashboard(cursor, oid, refreshed, selected)
            try:
                conn.commit()
            except Exception:
                pass
            return jsonify(
                json_safe_rinse(
                    {
                        "ok": True,
                        "moved": sum(1 for r in results if r.get("ok")),
                        "results": results,
                        "dashboard": refreshed,
                    }
                )
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/api/management/performance/wf-folder/attribution/reset", methods=["POST"])
    def management_wf_folder_attribution_reset():
        """Reset override(s) back to original scanner attribution."""
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code = require_user(cursor)
            if err_resp:
                return err_resp, err_code
            if not (_role_set(me) & HUB_WRITE_ROLES):
                return jsonify({"error": "Forbidden"}), 403
            oid = int(user_org_id(me))
            blocked = refuse_wf_mutation_if_maintenance(cursor, oid)
            if blocked:
                return blocked
            body = request.get_json(silent=True) or {}
            selected, err = _selected_date_et(
                body.get("date_et") or body.get("selected_date_et")
            )
            if err:
                return err
            bag_ids_raw = body.get("bag_ids") or body.get("bag_id")
            if isinstance(bag_ids_raw, str):
                bag_ids = [bag_ids_raw]
            elif isinstance(bag_ids_raw, list):
                bag_ids = [str(b) for b in bag_ids_raw if b]
            else:
                bag_ids = []
            bag_ids = sorted({str(b).strip().upper() for b in bag_ids if str(b).strip()})
            if not bag_ids:
                return jsonify({"error": "bag_ids required"}), 400
            actor_id, actor_name = _actor(me)
            results = []
            for bid in bag_ids:
                row = reset_bag_attribution(
                    cursor,
                    oid,
                    bag_id=bid,
                    selected_date_et=selected,
                    actor_user_id=actor_id,
                    actor_name=str(actor_name) if actor_name else None,
                    note=body.get("note"),
                )
                results.append({"ok": True, **row})
            conn.commit()
            refreshed = build_folder_performance_dashboard(
                cursor,
                oid,
                date_et=selected,
                compare="today",
                include_baseline_delta=False,
            )
            try:
                invalidate_folder_approvals_for_date(
                    cursor,
                    oid,
                    selected_date_et=selected,
                    reason="attribution_reset",
                    actor_user_id=actor_id,
                    actor_name=str(actor_name) if actor_name else None,
                )
                conn.commit()
            except Exception:
                pass
            refreshed = _annotate_dashboard(cursor, oid, refreshed, selected)
            try:
                conn.commit()
            except Exception:
                pass
            return jsonify(
                json_safe_rinse(
                    {
                        "ok": True,
                        "reset": sum(1 for r in results if r.get("reset")),
                        "results": results,
                        "dashboard": refreshed,
                    }
                )
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500
        finally:
            cursor.close()
            conn.close()
