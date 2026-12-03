"""Notification center facts.

Readiness and broadcast planning are pure. Dispatch stays off until a separate
approval. Planning a broadcast does not send, write, or change routing.
"""

from __future__ import annotations

import hashlib
from typing import Any

from backend.push_devices import classify_registration

DISPATCH_ENABLED = False
SUPPORTED_CHANNELS = ("push",)
EXCLUSION_TABLE = "notification_broadcast_exclusions"

READINESS_ORDER = (
    "ready",
    "verification_pending",
    "permission_required",
    "opted_out",
    "admin_revoked",
    "unlinked",
    "not_registered",
)


def readiness_copy(code: str) -> dict[str, str]:
    text = {
        "ready": ("Ready", "This phone can receive a push."),
        "verification_pending": (
            "Verification pending",
            "The phone is registered. Open Mobile Ops once so the provider check can finish.",
        ),
        "permission_required": (
            "Needs attention",
            "Notifications are denied in the phone settings. Allow them for Mobile Ops, then tap refresh.",
        ),
        "opted_out": (
            "Needs attention",
            "Open Mobile Ops and tap refresh. Leave the phone permission allowed.",
        ),
        "admin_revoked": (
            "Blocked",
            "An administrator must allow reconnect. Refresh on the phone cannot clear this block.",
        ),
        "unlinked": (
            "Needs attention",
            "Open Mobile Ops and tap refresh.",
        ),
        "not_registered": (
            "Not registered",
            "Add Mobile Ops to the home screen, sign in with the employee PIN, and allow notifications.",
        ),
    }
    label, action = text.get(code, text["not_registered"])
    return {"code": code if code in text else "not_registered", "label": label, "action": action}


def pick_readiness(devices: list[dict] | None) -> str:
    rows = list(devices or [])
    if not rows:
        return "not_registered"
    classes = [classify_registration(row) for row in rows]
    if any(item["group"] == "eligible" and item["reason"] == "ready" for item in classes):
        return "ready"
    if any(item["reason"] == "verification_pending" for item in classes):
        return "verification_pending"
    if any(item["reason"] == "permission_required" for item in classes):
        return "permission_required"
    if any(item["reason"] in {"opted_out", "provider_invalid"} for item in classes):
        return "opted_out"
    if any(item["reason"] == "admin_revoked" for item in classes):
        return "admin_revoked"
    if any(item["group"] == "revoked" for item in classes):
        return "unlinked"
    return "not_registered"


def _employee_name(row: dict) -> str:
    explicit = str(row.get("employee_name") or "").strip()
    if explicit:
        return explicit
    full = " ".join(part for part in (str(row.get("first_name") or "").strip(), str(row.get("last_name") or "").strip()) if part)
    return full or str(row.get("display_name") or row.get("username") or "Employee")


def roster_entry(employee: dict, devices: list[dict] | None) -> dict:
    owned = [row for row in (devices or []) if int(row.get("user_id") or employee.get("id") or 0) == int(employee["id"])]
    code = pick_readiness(owned)
    copy = readiness_copy(code)
    platforms = []
    verified = None
    for device in owned:
        platform = str(device.get("platform") or "").strip()
        if platform and platform not in platforms:
            platforms.append(platform)
        stamp = device.get("last_verified_at")
        if stamp and (verified is None or str(stamp) > str(verified)):
            verified = stamp
    return {
        "user_id": int(employee["id"]),
        "employee_name": _employee_name(employee),
        "username": employee.get("username") or "",
        "device_count": len(owned),
        "platforms": platforms,
        "readiness": copy["code"],
        "readiness_label": copy["label"],
        "action": copy["action"],
        "last_registration": verified if code != "not_registered" else None,
        "reachable": code in {"ready", "verification_pending"},
    }


def readiness_roster(employees: list[dict], devices: list[dict] | None) -> list[dict]:
    """One row per active employee, including people with no phone."""
    by_user: dict[int, list[dict]] = {}
    for device in devices or []:
        by_user.setdefault(int(device["user_id"]), []).append(device)
    rows = []
    seen = set()
    for employee in employees:
        if int(employee.get("active", 1)) != 1:
            continue
        uid = int(employee["id"])
        if uid in seen:
            continue
        seen.add(uid)
        rows.append(roster_entry(employee, by_user.get(uid, [])))
    rows.sort(key=lambda item: (item["employee_name"].lower(), item["username"].lower(), item["user_id"]))
    return rows


def roster_counts(rows: list[dict]) -> dict[str, int]:
    counts = {code: 0 for code in READINESS_ORDER}
    for row in rows:
        counts[row["readiness"]] = counts.get(row["readiness"], 0) + 1
    ready = counts["ready"] + counts["verification_pending"]
    attention = counts["permission_required"] + counts["opted_out"] + counts["unlinked"]
    return {
        "employees": len(rows),
        "ready": counts["ready"],
        "verification_pending": counts["verification_pending"],
        "reachable": ready,
        "needs_attention": max(attention, 0),
        "not_registered": counts["not_registered"],
        **counts,
    }


def critical_assignees(assignees: list[dict], roster: list[dict], labels: dict[str, str] | None = None) -> list[dict]:
    """Assigned accounts with no reachable phone. Reachable assignees are omitted."""
    by_id = {int(row["user_id"]): row for row in roster}
    names = labels or {}
    missing = []
    for person in assignees:
        uid = int(person["user_id"])
        entry = by_id.get(uid)
        if entry and entry["reachable"]:
            continue
        keys = [str(key) for key in (person.get("event_keys") or [])]
        code = (entry or {}).get("readiness") or "not_registered"
        copy = readiness_copy(code)
        missing.append(
            {
                "user_id": uid,
                "employee_name": (entry or {}).get("employee_name") or person.get("employee_name") or "Employee",
                "username": (entry or {}).get("username") or "",
                "readiness": copy["code"],
                "readiness_label": copy["label"],
                "action": (entry or {}).get("action") or copy["action"],
                "event_keys": keys,
                "categories": [names.get(key) or key for key in keys],
                "reachable": False,
            }
        )
    missing.sort(key=lambda item: (item["employee_name"].lower(), item["username"].lower(), item["user_id"]))
    return missing


def delivery_result(status: str) -> str:
    code = str(status or "")
    if code == "sent":
        return "accepted"
    if code in {"queued", "submitted"}:
        return code
    if code in {"no_subscription", "no_subscribed_devices", "revocation_hold"}:
        return "no_device"
    return "failed"


def group_delivery_events(rows: list[dict], labels: dict[str, str] | None = None) -> list[dict]:
    """Readable events. Provider acceptance is not delivery confirmation."""
    names = labels or {}
    buckets: dict[tuple, dict] = {}
    order: list[tuple] = []
    for row in rows:
        event_key = str(row.get("event_key") or "notification")
        when = str(row.get("created_at") or "")
        minute = when[:16]
        key = (event_key, minute)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "event_key": event_key,
                "title": names.get(event_key) or event_key,
                "when": when,
                "recipients": [],
                "accepted": 0,
                "unavailable": 0,
                "failed": 0,
                "queued": 0,
                "submitted": 0,
            }
            buckets[key] = bucket
            order.append(key)
        result = delivery_result(str(row.get("status") or ""))
        if result == "accepted":
            bucket["accepted"] += 1
        elif result == "no_device":
            bucket["unavailable"] += 1
        elif result == "queued":
            bucket["queued"] += 1
        elif result == "submitted":
            bucket["submitted"] += 1
        else:
            bucket["failed"] += 1
        bucket["recipients"].append(
            {
                "user_id": row.get("user_id"),
                "employee_name": row.get("employee_name") or "Employee",
                "result": result,
            }
        )
    events = []
    for key in order:
        bucket = buckets[key]
        people = {item.get("user_id") for item in bucket["recipients"]}
        bucket["recipient_count"] = len(people)
        bucket["confirmed_delivered"] = 0
        bucket["acknowledged"] = 0
        events.append(bucket)
    return events


def _active_in_org(employees: list[dict], organization_id: int) -> list[dict]:
    chosen = []
    seen = set()
    for employee in employees:
        if int(employee.get("organization_id") or 0) != int(organization_id):
            continue
        if int(employee.get("active", 1)) != 1:
            continue
        uid = int(employee["id"])
        if uid in seen:
            continue
        seen.add(uid)
        chosen.append(employee)
    return chosen


def usable_groups(groups: list[dict], employees: list[dict], organization_id: int) -> list[dict]:
    active_ids = {int(employee["id"]) for employee in _active_in_org(employees, organization_id)}
    visible = []
    for group in groups:
        if int(group.get("organization_id") or 0) != int(organization_id):
            continue
        members = []
        for uid in group.get("member_ids") or []:
            number = int(uid)
            if number in active_ids and number not in members:
                members.append(number)
        if not members:
            continue
        visible.append(
            {
                "id": int(group["id"]),
                "name": group.get("name") or "Group",
                "member_ids": members,
                "member_count": len(set(members)),
            }
        )
    return visible


def normalize_exclusion_ids(active_ids, requested_ids) -> list[int]:
    """Keep only active accounts in this organization. Other ids are ignored."""
    active = {int(uid) for uid in active_ids}
    chosen = []
    seen = set()
    for raw in requested_ids or []:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        if uid not in active or uid in seen:
            continue
        seen.add(uid)
        chosen.append(uid)
    return chosen


def all_employee_ids(active_ids, excluded_ids) -> list[int]:
    """All Employees is every active account minus saved exclusions."""
    excluded = {int(uid) for uid in excluded_ids or []}
    return [int(uid) for uid in active_ids if int(uid) not in excluded]


def ensure_broadcast_exclusion_table(cursor) -> None:
    from backend.ta_helpers import table_exists

    if cursor is None or table_exists(cursor, EXCLUSION_TABLE):
        return
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {EXCLUSION_TABLE} (
          organization_id INT NOT NULL,
          user_id INT NOT NULL,
          excluded_by_user_id INT NULL,
          updated_at DATETIME NOT NULL,
          PRIMARY KEY (organization_id, user_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )


def list_broadcast_exclusion_ids(cursor, organization_id: int) -> list[int]:
    from backend.ta_helpers import table_exists

    if cursor is None or not table_exists(cursor, EXCLUSION_TABLE):
        return []
    cursor.execute(
        f"SELECT user_id FROM {EXCLUSION_TABLE} WHERE organization_id=%s ORDER BY user_id",
        (int(organization_id),),
    )
    return [int(row["user_id"]) for row in cursor.fetchall() or []]


def save_broadcast_exclusions(cursor, organization_id: int, requested_ids, actor_user_id: int, active_ids) -> list[int]:
    """Replace this organization's All Employees exclusions. Does not touch assignments or devices."""
    from backend.payroll_identity import eastern_now_naive

    ensure_broadcast_exclusion_table(cursor)
    chosen = normalize_exclusion_ids(active_ids, requested_ids)
    cursor.execute(
        f"DELETE FROM {EXCLUSION_TABLE} WHERE organization_id=%s",
        (int(organization_id),),
    )
    stamp = eastern_now_naive().strftime("%Y-%m-%d %H:%M:%S")
    for uid in chosen:
        cursor.execute(
            f"""
            INSERT INTO {EXCLUSION_TABLE}
              (organization_id, user_id, excluded_by_user_id, updated_at)
            VALUES (%s, %s, %s, %s)
            """,
            (int(organization_id), uid, int(actor_user_id), stamp),
        )
    return chosen


def broadcast_key(organization_id: int, actor_user_id: int, title: str, message: str, user_ids: list[int]) -> str:
    raw = "|".join(
        [
            str(int(organization_id)),
            str(int(actor_user_id)),
            " ".join(str(title or "").split()),
            " ".join(str(message or "").split()),
            ",".join(str(int(uid)) for uid in sorted(set(user_ids))),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def plan_broadcast(
    *,
    organization_id: int,
    audience: str,
    selected_ids: list[int] | None,
    group_id: int | None,
    employees: list[dict],
    devices: list[dict] | None,
    groups: list[dict] | None,
    actor_user_id: int,
    title: str,
    message: str,
    excluded_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Who would be notified. Does not send and does not include mere device owners."""
    active = _active_in_org(employees, organization_id)
    by_id = {int(employee["id"]): employee for employee in active}
    excluded = set(normalize_exclusion_ids(by_id, excluded_ids))
    mode = str(audience or "")
    if mode == "all":
        chosen_ids = all_employee_ids(by_id, excluded)
    elif mode == "selected":
        chosen_ids = [int(uid) for uid in (selected_ids or []) if int(uid) in by_id]
    elif mode == "group":
        match = next((group for group in usable_groups(groups or [], employees, organization_id) if int(group["id"]) == int(group_id or 0)), None)
        if match is None:
            return {"ok": False, "error": "empty_group", "dispatch_enabled": False}
        chosen_ids = list(match["member_ids"])
    else:
        return {"ok": False, "error": "unknown_audience", "dispatch_enabled": False}
    unique_ids = sorted(set(chosen_ids))
    explicit = [] if mode == "all" else [uid for uid in unique_ids if uid in excluded]
    full_roster = {row["user_id"]: row for row in readiness_roster(active, devices)}
    roster = {uid: full_roster[uid] for uid in unique_ids}
    reachable = []
    unreachable = []
    targets = []
    seen_subscriptions = set()
    devices_by_user: dict[int, list[dict]] = {}
    for device in devices or []:
        devices_by_user.setdefault(int(device.get("user_id") or 0), []).append(device)
    for uid in unique_ids:
        entry = roster[uid]
        person = {
            "user_id": uid,
            "employee_name": entry["employee_name"],
            "username": entry["username"],
            "readiness_label": entry["readiness_label"],
        }
        if entry["reachable"]:
            reachable.append(person)
            for device in devices_by_user.get(uid, []):
                if pick_readiness([device]) not in {"ready", "verification_pending"}:
                    continue
                marker = str(device.get("id") or device.get("subscription_id") or "")
                if not marker or marker in seen_subscriptions:
                    continue
                if int(device.get("organization_id") or organization_id) != int(organization_id):
                    continue
                seen_subscriptions.add(marker)
                targets.append({"user_id": uid})
        else:
            unreachable.append(person)

    def brief(uid: int) -> dict:
        entry = full_roster[uid]
        return {
            "user_id": uid,
            "employee_name": entry["employee_name"],
            "username": entry["username"],
        }

    return {
        "ok": True,
        "dispatch_enabled": DISPATCH_ENABLED,
        "channel": "push",
        "channels": list(SUPPORTED_CHANNELS),
        "audience": mode,
        "title": " ".join(str(title or "").split()),
        "message": " ".join(str(message or "").split()),
        "organization_employee_count": len(by_id),
        "excluded_count": len(excluded),
        "excluded": [brief(uid) for uid in sorted(excluded)],
        "recipient_count": len(unique_ids),
        "included": [brief(uid) for uid in unique_ids],
        "override_count": len(explicit),
        "overrides": [brief(uid) for uid in explicit],
        "reachable_count": len(reachable),
        "unreachable_count": len(unreachable),
        "target_count": len(targets),
        "reachable": reachable,
        "unreachable": unreachable,
        "idempotency_key": broadcast_key(organization_id, actor_user_id, title, message, unique_ids),
    }


def reserve_broadcast(seen: set[str], key: str) -> dict[str, Any]:
    if key in seen:
        return {"ok": False, "error": "duplicate", "sent": 0}
    seen.add(key)
    return {"ok": True, "error": None, "sent": 0}


def dispatch_broadcast(plan: dict) -> dict[str, Any]:
    """Refuse live sending. A disabled dispatch writes nothing and contacts no provider."""
    if not DISPATCH_ENABLED:
        return {"ok": False, "error": "dispatch_disabled", "sent": 0, "delivered": 0}
    return {"ok": False, "error": "dispatch_not_implemented", "sent": 0, "delivered": 0}


def assert_manager(is_manager: bool) -> None:
    if not is_manager:
        raise PermissionError("manager_required")


def load_center(cursor, organization_id: int) -> dict[str, Any]:
    """Read-only center payload. Does not change recipients, devices, or routing."""
    from backend.notification_assignments import search_active_users
    from backend.notification_catalog import AUTOMATIC_NOTIFICATIONS, MANAGEMENT_CATEGORIES
    from backend.push_devices import CursorDeviceStore, assigned_push_recipients, persistent_routing_is_active
    from backend.ta_helpers import table_exists

    employees = [
        {**row, "organization_id": int(organization_id), "active": 1}
        for row in search_active_users(cursor, organization_id, "")
    ]
    devices = []
    if table_exists(cursor, "push_device_registrations"):
        devices = CursorDeviceStore(cursor).list_for_organization(organization_id)
    roster = readiness_roster(employees, devices)
    excluded_ids = [
        uid for uid in list_broadcast_exclusion_ids(cursor, organization_id)
        if any(row["user_id"] == uid for row in roster)
    ]
    by_roster = {row["user_id"]: row for row in roster}
    assignees = assigned_push_recipients(cursor, organization_id) if table_exists(cursor, "push_device_registrations") else []
    labels = {row["event_key"]: row["label"] for row in (*MANAGEMENT_CATEGORIES, *AUTOMATIC_NOTIFICATIONS)}
    deliveries = []
    if table_exists(cursor, "notification_delivery_log"):
        cursor.execute(
            """
            SELECT l.created_at, l.event_key, l.user_id, l.status
            FROM notification_delivery_log l
            WHERE l.organization_id=%s AND l.channel='push'
            ORDER BY l.id DESC
            LIMIT 80
            """,
            (int(organization_id),),
        )
        names = {row["user_id"]: row["employee_name"] for row in roster}
        for row in cursor.fetchall() or []:
            created = row.get("created_at")
            deliveries.append(
                {
                    "created_at": created if isinstance(created, str) else (created.strftime("%Y-%m-%d %H:%M:%S") if created else ""),
                    "event_key": row.get("event_key"),
                    "user_id": row.get("user_id"),
                    "employee_name": names.get(row.get("user_id")) or "Employee",
                    "status": row.get("status"),
                }
            )
    groups = []
    if table_exists(cursor, "notification_groups") and table_exists(cursor, "notification_group_members"):
        cursor.execute(
            "SELECT id, name FROM notification_groups WHERE organization_id=%s ORDER BY name",
            (int(organization_id),),
        )
        for group in cursor.fetchall() or []:
            cursor.execute(
                "SELECT user_id FROM notification_group_members WHERE group_id=%s",
                (int(group["id"]),),
            )
            groups.append(
                {
                    "id": int(group["id"]),
                    "organization_id": int(organization_id),
                    "name": group.get("name") or "Group",
                    "member_ids": [int(member["user_id"]) for member in cursor.fetchall() or []],
                }
            )
    return {
        "dispatch_enabled": DISPATCH_ENABLED,
        "channels": list(SUPPORTED_CHANNELS),
        "persistent_device_routing_active": persistent_routing_is_active(cursor, organization_id),
        "counts": roster_counts(roster),
        "excluded_count": len(excluded_ids),
        "excluded_user_ids": excluded_ids,
        "excluded_accounts": [
            {
                "user_id": uid,
                "employee_name": by_roster[uid]["employee_name"],
                "username": by_roster[uid]["username"],
            }
            for uid in excluded_ids
        ],
        "employees": roster,
        "critical_assignees": critical_assignees(assignees, roster, labels),
        "groups": usable_groups(groups, employees, organization_id),
        "deliveries": group_delivery_events(deliveries, labels),
        "checklist": [
            "Add Mobile Ops to the iPhone or Android home screen.",
            "The employee signs in with their own PIN.",
            "Allow notifications when the phone asks.",
            "If it says Turned off, the employee taps refresh.",
            "A manager cannot allow the phone's notification permission remotely.",
        ],
    }
