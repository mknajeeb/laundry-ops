"""Continuous Rinse sync chain: sequential loop, watchdog, zombie recovery, successor start."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.rinse_scrape_lease import (
    current_execution_name,
    read_lease,
)
from backend.rinse_scrape_runs import (
    _parse_result_json,
    mysql_lock_is_held,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def failure_backoff_seconds() -> int:
    """Small pause only after a failed cycle so a crash loop cannot hot-spin.

    Successful runs start the next cycle immediately (0). Default 15s after failure.
    """
    try:
        return max(0, int(os.getenv("RINSE_SCRAPE_FAILURE_BACKOFF_SEC", "15")))
    except (TypeError, ValueError):
        return 15


def hard_runtime_ceiling_seconds() -> int:
    """Whole-cycle ceiling from production history (7d max 58.5m, p99 49m).

    Playwright subprocess timeout stays 1800s. This ceiling is the full
    scrape+import+Stage-B envelope, not a shortened portal timeout.
    """
    try:
        return max(1800, int(os.getenv("RINSE_SCRAPE_HARD_CEILING_SEC", "4200")))
    except (TypeError, ValueError):
        return 4200


def stall_seconds() -> int:
    try:
        return max(60, int(os.getenv("RINSE_SCRAPE_STALL_SECONDS", "480")))
    except (TypeError, ValueError):
        return 480


def expected_cycle_seconds() -> int:
    """p95 production duration (~37m) used for freshness warning tolerance."""
    try:
        return max(600, int(os.getenv("RINSE_SCRAPE_EXPECTED_CYCLE_SEC", "2200")))
    except (TypeError, ValueError):
        return 2200


def replica_handoff_seconds() -> int:
    try:
        return max(60, int(os.getenv("RINSE_SCRAPE_REPLICA_HANDOFF_SEC", "180")))
    except (TypeError, ValueError):
        return 180


def replica_timeout_seconds() -> int:
    try:
        return max(600, int(os.getenv("RINSE_SCRAPE_REPLICA_TIMEOUT_SEC", "7200")))
    except (TypeError, ValueError):
        return 7200


def _progress_datetime(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None) if raw.tzinfo else raw
    if isinstance(raw, str) and raw.strip():
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")[:26]).replace(tzinfo=None)
        except (TypeError, ValueError):
            return None
    return None


def classify_running_row(
    row: dict[str, Any],
    *,
    now: datetime | None = None,
    lease: dict[str, Any] | None = None,
) -> str:
    """healthy | stalled | over_ceiling."""
    now_utc = now or _utcnow()
    started = row.get("started_at")
    if isinstance(started, datetime):
        started = started.replace(tzinfo=None) if started.tzinfo else started
        if (now_utc - started).total_seconds() > hard_runtime_ceiling_seconds():
            return "over_ceiling"
    detail = _parse_result_json(row.get("result_json"))
    progress = detail.get("progress") if isinstance(detail.get("progress"), dict) else {}
    last_progress = _progress_datetime(progress.get("last_progress_at")) or _progress_datetime(
        progress.get("last_heartbeat_at")
    )
    if lease:
        last_progress = (
            _progress_datetime(lease.get("last_progress_at"))
            or _progress_datetime(lease.get("heartbeat_at"))
            or last_progress
        )
    if last_progress is None and isinstance(started, datetime):
        last_progress = started
    if last_progress is None:
        return "stalled"
    if (now_utc - last_progress).total_seconds() >= stall_seconds():
        return "stalled"
    return "healthy"


def recover_stalled_running_rows(cursor, organization_id: int) -> list[dict[str, Any]]:
    """Orphan reclaim via shared multi-signal policy (not worker-progress stall)."""
    from backend.rinse_scrape_liveness import reclaim_orphan_owner

    result = reclaim_orphan_owner(cursor, int(organization_id))
    if result.get("action") != "reclaimed":
        return []
    run_id = int(result.get("run_id") or 0)
    try:
        from backend.rinse_aca_job_trigger import stop_foreign_running_executions

        stop_foreign_running_executions(
            keep_execution_name=current_execution_name(),
        )
    except Exception:
        pass
    return [
        {
            "run_id": run_id,
            "action": "FAILED_ORPHAN_RECLAIM",
            "reason": result.get("reason"),
        }
    ]


def recover_zombie_aca_executions(cursor, organization_id: int) -> list[dict[str, Any]]:
    """DB terminal + ACA still Running → cancel foreign executions."""
    from backend.rinse_scrape_runs import ensure_rinse_scrape_runs_table

    ensure_rinse_scrape_runs_table(cursor)
    org = int(organization_id)
    cursor.execute(
        """
        SELECT id, status
        FROM rinse_scrape_runs
        WHERE organization_id = %s
        ORDER BY started_at DESC
        LIMIT 1
        """,
        (org,),
    )
    latest = cursor.fetchone() or {}
    status = str((latest or {}).get("status") or "")
    lock_held, _ = mysql_lock_is_held(cursor, org)
    if status == "running" or lock_held:
        return []
    keep = current_execution_name()
    if not keep:
        return [{"skipped": "no_execution_name"}]
    try:
        from backend.rinse_aca_job_trigger import stop_foreign_running_executions

        stopped = stop_foreign_running_executions(
            keep_execution_name=keep,
        )
    except Exception as exc:
        return [{"error": str(exc)}]
    return [{"zombie_stopped": stopped, "db_status": status}]


def start_successor_execution(*, run_type: str = "scheduled") -> dict[str, Any]:
    from backend.rinse_aca_job_trigger import start_rinse_scrape_chain_job

    print(
        f"CHAIN_BOUNDARY successor_request_start utc={_utcnow().isoformat()}Z",
        flush=True,
    )
    result = start_rinse_scrape_chain_job(run_type=run_type)
    out = {
        "ok": bool(result.ok),
        "execution_name": result.execution_name,
        "error_message": result.error_message,
    }
    print(
        f"CHAIN_BOUNDARY successor_request_complete utc={_utcnow().isoformat()}Z "
        f"ok={out['ok']} execution={out.get('execution_name')}",
        flush=True,
    )
    return out


def _running_aca_executions() -> list[str]:
    try:
        from backend.rinse_aca_job_trigger import list_running_job_executions

        return [str(x) for x in list_running_job_executions()]
    except Exception as exc:
        print(f"CHAIN_BOUNDARY list_running_failed: {exc}", flush=True)
        return []


def _successor_start_lock_name(organization_id: int) -> str:
    return f"rinse_scrape_successor_start_org_{int(organization_id)}"


def _ensure_successor_attempt_columns(cursor) -> None:
    from backend.rinse_scrape_lease import ensure_rinse_scrape_org_lease_table
    from backend.ta_helpers import table_has_column

    ensure_rinse_scrape_org_lease_table(cursor)
    if not table_has_column(cursor, "rinse_scrape_org_lease", "last_successor_attempt_at"):
        cursor.execute(
            """
            ALTER TABLE rinse_scrape_org_lease
            ADD COLUMN last_successor_attempt_at DATETIME(6) NULL AFTER fence_reason,
            ADD COLUMN last_successor_attempt_result VARCHAR(512) NULL AFTER last_successor_attempt_at
            """
        )


def recovery_backoff_seconds() -> int:
    try:
        return max(60, int(os.getenv("RINSE_RECOVERY_BACKOFF_SEC", "900")))
    except (TypeError, ValueError):
        return 900


def recovery_max_starts_per_hour() -> int:
    try:
        return max(1, int(os.getenv("RINSE_RECOVERY_MAX_STARTS_PER_HOUR", "3")))
    except (TypeError, ValueError):
        return 3


def recovery_start_backoff(cursor, organization_id: int, *, now_utc: datetime | None = None) -> dict[str, Any] | None:
    """Refuse repeated recovery starts that would become a restart storm."""
    org = int(organization_id)
    now = now_utc or _utcnow()
    try:
        cursor.execute(
            """
            SELECT last_successor_attempt_at, last_successor_attempt_result
            FROM rinse_scrape_org_lease
            WHERE organization_id = %s
            """,
            (org,),
        )
        row = cursor.fetchone() or {}
    except Exception:
        return None
    last_at = row.get("last_successor_attempt_at") if isinstance(row, dict) else None
    last_result = str((row.get("last_successor_attempt_result") if isinstance(row, dict) else "") or "")
    if not last_at or "start_failed" not in last_result:
        return None
    if isinstance(last_at, datetime):
        age = (now - last_at.replace(tzinfo=None)).total_seconds()
    else:
        return None
    wait = recovery_backoff_seconds()
    if age < wait:
        return {
            "reason": "recovery_backoff",
            "retry_after_seconds": int(wait - age),
            "last_attempt_age_seconds": int(age),
        }
    return None


def recovery_hourly_limit(cursor, organization_id: int, *, now_utc: datetime | None = None) -> dict[str, Any] | None:
    """Cap recovery starts after the image fix so a failing scrape cannot storm.

    Cron may still start its own ticks. Watchdog recovery is refused once the
    last hour already contains the cron budget plus the recovery allowance.
    """
    org = int(organization_id)
    now = now_utc or _utcnow()
    window_start = now - timedelta(hours=1)
    try:
        cursor.execute(
            """
            SELECT COUNT(*) AS n
            FROM rinse_scrape_runs
            WHERE organization_id = %s
              AND started_at >= %s
            """,
            (org, window_start),
        )
        row = cursor.fetchone() or {}
    except Exception:
        return None
    if isinstance(row, dict):
        count = int(row.get("n") or 0)
    elif row:
        count = int(row[0] or 0)
    else:
        count = 0
    # Four 15-minute cron ticks plus the recovery allowance.
    limit = 4 + recovery_max_starts_per_hour()
    if count >= limit:
        return {
            "reason": "recovery_hourly_limit",
            "starts_last_hour": count,
            "limit": limit,
        }
    return None


def record_successor_attempt(
    cursor,
    organization_id: int,
    result: dict[str, Any],
) -> None:
    """Persist the latest successor-start decision for ops/debug (lease row only)."""
    _ensure_successor_attempt_columns(cursor)
    org = int(organization_id)
    now = _utcnow()
    summary = (
        f"trigger={result.get('trigger')} "
        f"restarted={result.get('restarted')} "
        f"reason={result.get('reason')} "
        f"exec={result.get('execution_name') or ''} "
        f"err={result.get('error_message') or ''}"
    )[:512]
    cursor.execute(
        """
        UPDATE rinse_scrape_org_lease
        SET last_successor_attempt_at = %s,
            last_successor_attempt_result = %s,
            updated_at = %s
        WHERE organization_id = %s
        """,
        (now, summary, now, org),
    )


def chain_is_idle_for_recovery(
    cursor,
    organization_id: int,
    *,
    now: datetime | None = None,
) -> bool:
    """True when no live owner exists and the chain should accept one successor."""
    from backend.rinse_scrape_liveness import is_owned_execution_live, read_lease_liveness

    org = int(organization_id)
    now_utc = now or _utcnow()
    if _running_aca_executions():
        return False
    lock_held, _ = mysql_lock_is_held(cursor, org)
    if lock_held and is_owned_execution_live(cursor, org, now=now_utc):
        return False
    lease = read_lease_liveness(cursor, org) or read_lease(cursor, org) or {}
    owner_run = lease.get("owner_run_id")
    if not owner_run:
        return True
    if is_owned_execution_live(cursor, org, now=now_utc):
        return False
    # Stale owner_run_id on a terminal run — not idle until reclaim clears it.
    from backend.rinse_scrape_runs import ensure_rinse_scrape_runs_table

    ensure_rinse_scrape_runs_table(cursor)
    cursor.execute(
        """
        SELECT status FROM rinse_scrape_runs
        WHERE organization_id = %s AND id = %s LIMIT 1
        """,
        (org, int(owner_run)),
    )
    row = cursor.fetchone() or {}
    status = str((row or {}).get("status") or "")
    return status not in ("", "running")


def ensure_chain_successor(
    cursor,
    organization_id: int,
    *,
    run_type: str = "scheduled",
    trigger: str = "dead_chain",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Start exactly one recovery successor when the chain is genuinely idle.

    Dedup guards (all must pass before start):
    - no ACA execution currently Running
    - MySQL scrape lock not held by a live owner
    - no lease owner_run_id with a fresh supervisor heartbeat
    """
    from backend.rinse_scrape_liveness import (
        is_owned_execution_live,
        orphan_stall_seconds,
        read_lease_liveness,
    )

    org = int(organization_id)
    now_utc = now or _utcnow()
    lease = read_lease_liveness(cursor, org) or read_lease(cursor, org) or {}

    def _blocked(reason: str, **extra: Any) -> dict[str, Any]:
        out = {
            "restarted": False,
            "reason": reason,
            "trigger": trigger,
            "generation": lease.get("generation"),
            **extra,
        }
        record_successor_attempt(cursor, org, out)
        print(
            f"CHAIN_BOUNDARY ensure_successor_blocked org={org} trigger={trigger} "
            f"reason={reason} detail={extra}",
            flush=True,
        )
        return out

    running = _running_aca_executions()
    if running:
        return _blocked("aca_already_running", running_executions=running)

    lock_held, _ = mysql_lock_is_held(cursor, org)
    if lock_held and is_owned_execution_live(cursor, org, now=now_utc):
        return _blocked("healthy_lock_held")

    owner_run = lease.get("owner_run_id")
    if owner_run:
        if is_owned_execution_live(cursor, org, now=now_utc):
            return _blocked(
                "live_lease_owner",
                owner_run_id=int(owner_run),
            )
        return _blocked(
            "owner_present_await_reclaim",
            owner_run_id=int(owner_run),
            orphan_stall_sec=orphan_stall_seconds(),
        )

    if not chain_is_idle_for_recovery(cursor, org, now=now_utc):
        return _blocked("not_idle_for_recovery")

    # Exactly-once start guard across concurrent watchdog replicas.
    lock_name = _successor_start_lock_name(org)
    cursor.execute("SELECT GET_LOCK(%s, 0) AS got", (lock_name,))
    got_row = cursor.fetchone() or {}
    got = got_row.get("got") if isinstance(got_row, dict) else (got_row[0] if got_row else 0)
    if not int(got or 0):
        return _blocked("successor_start_in_progress")

    try:
        running = _running_aca_executions()
        if running:
            return _blocked("aca_already_running", running_executions=running)

        started = start_successor_execution(run_type=run_type)
        out = {
            "restarted": bool(started.get("ok")),
            "reason": "started" if started.get("ok") else "start_failed",
            "trigger": trigger,
            "generation": lease.get("generation"),
            **started,
        }
        record_successor_attempt(cursor, org, out)
        print(
            f"CHAIN_BOUNDARY ensure_successor org={org} trigger={trigger} "
            f"restarted={out['restarted']} exec={out.get('execution_name')} "
            f"gen={out.get('generation')} err={out.get('error_message') or ''}",
            flush=True,
        )
        return out
    finally:
        try:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        except Exception:
            pass


def maybe_restart_dead_chain(cursor, organization_id: int) -> dict[str, Any]:
    """Compatibility wrapper — prefer ensure_chain_successor (legacy continuous)."""
    return ensure_chain_successor(
        cursor, organization_id, trigger="maybe_restart_dead_chain"
    )


def ensure_recovery_once(
    cursor,
    organization_id: int,
    *,
    trigger: str = "watchdog_recovery",
    now_et: datetime | None = None,
) -> dict[str, Any]:
    """
    Start at most one schedule recovery scrape (--once) when ACTIVE work was missed.

    Unlike ensure_chain_successor, this does NOT start merely because no ACA
    execution is Running. Quiet idle is healthy and never starts a scrape.
    """
    from backend.rinse_aca_job_trigger import start_rinse_scrape_aca_job
    from backend.rinse_scrape_liveness import is_owned_execution_live, read_lease_liveness
    from backend.rinse_scrape_runs import mysql_lock_is_held
    from backend.rinse_scrape_schedule import (
        get_last_completed_tick_key,
        load_schedule_config,
        missed_active_tick,
    )

    org = int(organization_id)
    now_utc = _utcnow()
    cfg = load_schedule_config(cursor, organization_id=org)
    last_key = get_last_completed_tick_key(cursor, org)
    decision = missed_active_tick(
        now_et,
        cfg,
        last_completed_tick_key=last_key,
    )

    def _blocked(reason: str, *, persist: bool = True, **extra: Any) -> dict[str, Any]:
        out = {
            "restarted": False,
            "reason": reason,
            "trigger": trigger,
            "mode": decision.mode,
            "tick_key": decision.tick_key,
            **extra,
        }
        # Do not write lease "successor attempt" for routine expected-idle outcomes;
        # those fire every watchdog tick and are not recovery actions.
        if persist and reason not in {
            "quiet_expected_idle",
            "no_missed_tick",
            "within_miss_grace",
            "tick_already_completed",
            "no_active_tick_to_recover",
            "recovery_backoff",
            "recovery_hourly_limit",
        }:
            record_successor_attempt(cursor, org, out)
        print(
            f"RECOVERY_BOUNDARY blocked org={org} trigger={trigger} "
            f"reason={reason} mode={decision.mode} tick={decision.tick_key}",
            flush=True,
        )
        return out

    if decision.quiet_suppresses_automatic_start or decision.mode == "QUIET":
        return _blocked("quiet_expected_idle", persist=False)

    if not decision.scrape_due or not decision.recovery_start_permitted:
        return _blocked(decision.reason or "no_missed_tick", persist=False)

    running = _running_aca_executions()
    if running:
        return _blocked("aca_already_running", running_executions=running)

    lock_held, _ = mysql_lock_is_held(cursor, org)
    if lock_held and is_owned_execution_live(cursor, org, now=now_utc):
        return _blocked("healthy_lock_held")

    lease = read_lease_liveness(cursor, org) or read_lease(cursor, org) or {}
    owner_run = lease.get("owner_run_id")
    if owner_run and is_owned_execution_live(cursor, org, now=now_utc):
        return _blocked("live_lease_owner", owner_run_id=int(owner_run))

    backoff = recovery_start_backoff(cursor, org, now_utc=now_utc)
    if backoff:
        return _blocked(backoff["reason"], **{k: v for k, v in backoff.items() if k != "reason"})

    hourly = recovery_hourly_limit(cursor, org, now_utc=now_utc)
    if hourly:
        return _blocked(hourly["reason"], **{k: v for k, v in hourly.items() if k != "reason"})

    lock_name = _successor_start_lock_name(org)
    cursor.execute("SELECT GET_LOCK(%s, 0) AS got", (lock_name,))
    got_row = cursor.fetchone() or {}
    got = got_row.get("got") if isinstance(got_row, dict) else (got_row[0] if got_row else 0)
    if not int(got or 0):
        return _blocked("recovery_start_in_progress")

    try:
        running = _running_aca_executions()
        if running:
            return _blocked("aca_already_running", running_executions=running)

        started = start_rinse_scrape_aca_job(org, run_type="scheduled")
        out = {
            "restarted": bool(started.ok),
            "reason": "recovery_started" if started.ok else "start_failed",
            "trigger": trigger,
            "mode": decision.mode,
            "tick_key": decision.tick_key,
            "execution_name": started.execution_name,
            "error_message": started.error_message,
        }
        record_successor_attempt(cursor, org, out)
        print(
            f"RECOVERY_BOUNDARY start org={org} trigger={trigger} "
            f"restarted={out['restarted']} tick={out.get('tick_key')} "
            f"exec={out.get('execution_name')} err={out.get('error_message') or ''}",
            flush=True,
        )
        return out
    finally:
        try:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        except Exception:
            pass


def run_continuous_scheduled_loop(
    conn,
    *,
    organization_ids: list[int] | None = None,
    run_type: str = "scheduled",
    dry_run: bool = False,
    max_cycles: int | None = None,
    force_fail: bool = False,
    force_stall: bool = False,
    loop_started_at: datetime | None = None,
) -> list[Any]:
    """Run scrape cycles back-to-back until replica handoff or max_cycles."""
    from backend.rinse_scheduled_scrape import (
        parse_scheduled_org_ids,
        run_all_scheduled_scrapes,
        scheduled_scrape_enabled,
    )

    if not scheduled_scrape_enabled() and not dry_run:
        raise RuntimeError("RINSE_SCHEDULED_SCRAPE_ENABLED is not set")

    orgs = organization_ids if organization_ids is not None else parse_scheduled_org_ids()
    started = loop_started_at or _utcnow()
    budget = replica_timeout_seconds() - replica_handoff_seconds()
    all_results: list[Any] = []
    cycle = 0
    raw_max = max_cycles
    if raw_max is None:
        try:
            env_max = os.getenv("RINSE_SCRAPE_MAX_CYCLES")
            raw_max = int(env_max) if env_max and str(env_max).strip() else None
        except (TypeError, ValueError):
            raw_max = None

    while True:
        cycle += 1
        elapsed = (_utcnow() - started).total_seconds()
        if elapsed >= budget:
            print(
                f"rinse chain handoff: replica budget {int(elapsed)}s >= {budget}s",
                flush=True,
            )
            break
        cursor = conn.cursor(dictionary=True, buffered=True)
        try:
            for oid in orgs:
                try:
                    actions = recover_stalled_running_rows(cursor, int(oid))
                    if actions:
                        print(f"rinse watchdog org={oid} {actions}", flush=True)
                        conn.commit()
                    zombies = recover_zombie_aca_executions(cursor, int(oid))
                    if zombies:
                        print(f"rinse zombie recovery org={oid} {zombies}", flush=True)
                        conn.commit()
                except Exception as recover_exc:
                    print(f"rinse watchdog/zombie error org={oid}: {recover_exc}", flush=True)
                    try:
                        conn.rollback()
                    except Exception:
                        pass
        finally:
            try:
                cursor.close()
            except Exception:
                pass

        print(f"rinse continuous cycle {cycle} start", flush=True)
        os.environ["RINSE_SCRAPE_FORCE_FAIL"] = "1" if (force_fail and cycle == 1) else "0"
        os.environ["RINSE_SCRAPE_FORCE_STALL"] = "1" if (force_stall and cycle == 1) else "0"
        cycle_wall_start = _utcnow()
        try:
            results = run_all_scheduled_scrapes(
                conn,
                organization_ids=orgs,
                run_type=run_type,
                dry_run=dry_run,
            )
        except Exception as cycle_exc:
            print(f"rinse continuous cycle {cycle} crashed: {cycle_exc}", flush=True)
            results = []
            failed = True
            all_results.extend(results)
            wait = failure_backoff_seconds()
            if wait:
                print(f"rinse failure backoff {wait}s then next cycle", flush=True)
                time.sleep(wait)
            if raw_max is not None and cycle >= int(raw_max):
                print(f"rinse continuous loop stop after max_cycles={raw_max}", flush=True)
                break
            continue
        all_results.extend(results)
        finished_ats = [
            getattr(r, "finished_at", None)
            for r in results
            if getattr(r, "finished_at", None) is not None
        ]
        if finished_ats:
            last_fin = max(
                (f.replace(tzinfo=None) if getattr(f, "tzinfo", None) else f)
                for f in finished_ats
            )
            gap = (_utcnow() - last_fin).total_seconds()
            print(
                f"CHAIN_BOUNDARY next_cycle_eligible gap_from_last_finish_sec={gap:.3f} "
                f"cycle={cycle}",
                flush=True,
            )
        if results and all(
            str(getattr(r, "status", "") or "") == "skipped"
            and "ALREADY_RUNNING" in str(getattr(r, "error_message", "") or "")
            for r in results
        ):
            print("rinse continuous loop: another replica holds the chain; exit", flush=True)
            break
        failed = any(str(getattr(r, "status", "") or "") == "failed" for r in results)
        if raw_max is not None and cycle >= int(raw_max):
            print(f"rinse continuous loop stop after max_cycles={raw_max}", flush=True)
            break
        if failed:
            wait = failure_backoff_seconds()
            if wait:
                print(f"rinse failure backoff {wait}s then next cycle", flush=True)
                time.sleep(wait)
        # Success: next cycle immediately (no post-run wait).
        print(
            f"CHAIN_BOUNDARY next_cycle_launch cycle={cycle + 1} "
            f"after_cycle_elapsed_sec={(_utcnow() - cycle_wall_start).total_seconds():.3f}",
            flush=True,
        )
    os.environ.pop("RINSE_SCRAPE_FORCE_FAIL", None)
    os.environ.pop("RINSE_SCRAPE_FORCE_STALL", None)
    return all_results
