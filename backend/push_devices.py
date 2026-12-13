"""Persistent OneSignal device registry.

A phone stays eligible after PIN lock, session expiry, and process restart.
The registry key is the OneSignal subscription id. PINs and push tokens are
never stored. Registration timestamps are America/New_York wall times.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from backend.onesignal_client import external_user_id

MIGRATION_FILE = "backend/sql/push_device_registrations_v1.sql"
_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_BLOCKING_REASONS = frozenset({"admin_revoked", "lost_stolen", "credential_reset"})
_DIAGNOSTIC_REASONS = frozenset({
    "subscription_pending",
    "permission_required",
    "login_failed",
    "sdk_timeout",
    "sdk_unavailable",
})
# These stay disabled at the provider so a return to legacy routing cannot reach them.
SECURITY_PROVIDER_DISABLE = frozenset(
    {"admin_revoked", "lost_stolen", "credential_reset", "account_deactivated"}
)
ROUTING_TABLE = "push_device_routing_activation"
_PLATFORMS = frozenset({"ios", "android", "web"})


class PushDeviceError(Exception):
    def __init__(self, code: str, **details):
        super().__init__(code)
        self.code = code
        self.details = details


def normalize_platform(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("ios", "iphone", "ipad"):
        return "ios"
    if text == "android":
        return "android"
    if text in _PLATFORMS:
        return text
    return "web"


def require_uuid(value: Any, *, field: str) -> str:
    text = str(value or "").strip()
    if not _UUID.match(text) or text.isdigit():
        raise PushDeviceError(f"invalid_{field}")
    return text.lower()


def employee_label(row: dict | None) -> str:
    if not row:
        return "Employee"
    first = str(row.get("first_name") or "").strip()
    last = str(row.get("last_name") or "").strip()
    full = f"{first} {last}".strip()
    if full:
        return full
    display = str(row.get("display_name") or "").strip()
    return display or "Employee"


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M:%S ET")


def public_registration(row: dict | None, *, employee_name: str, blocked: bool = False) -> dict:
    """Client-facing state. Omits subscription ids, tokens, and PINs."""
    linked = bool(row) and row.get("status") == "active" and not blocked
    provider = str((row or {}).get("provider_sync") or "missing")
    enabled = linked and bool((row or {}).get("opted_in")) and provider == "confirmed"
    reason = str((row or {}).get("revocation_reason") or "")
    if blocked and reason == "credential_reset":
        status = "credential_reset"
    elif blocked:
        status = "blocked"
    else:
        status = str(row.get("status")) if row else "absent"
    return {
        "ok": True,
        "linked": linked,
        "notifications_enabled": enabled,
        "provider_sync": provider if row else "missing",
        "employee_name": employee_name,
        "device_class": str((row or {}).get("device_class") or "") or None,
        "last_verified_at": (
            _stamp(row.get("last_verified_at"))
            if row and isinstance(row.get("last_verified_at"), datetime)
            else (str(row.get("last_verified_at")) if row and row.get("last_verified_at") else None)
        ),
        "status": status,
        "receipt": "unconfirmed",
    }


def retain_devices_on_pin_change(rows: list[dict] | None = None) -> list[dict]:
    """A new PIN does not revoke a phone the employee already registered."""
    return list(rows or [])


def apply_revoke(row: dict, *, reason: str, relink_blocked: bool, now: datetime, actor_user_id: int | None) -> dict:
    if row.get("status") == "revoked" and row.get("revocation_reason") == reason:
        return row
    updated = dict(row)
    updated["status"] = "revoked"
    updated["opted_in"] = 0
    updated["relink_blocked"] = 1 if relink_blocked or reason in _BLOCKING_REASONS else 0
    updated["revoked_at"] = now
    updated["revocation_reason"] = reason[:64]
    updated["updated_at"] = now
    updated["_event"] = {
        "organization_id": row["organization_id"],
        "user_id": row["user_id"],
        "subscription_id": row["subscription_id"],
        "action": "revoked",
        "reason": reason[:64],
        "actor_user_id": actor_user_id,
        "created_at": now,
    }
    return updated


_EXPLICIT_RELINK = frozenset({"pin_login", "reconnect"})
PERSONAL_DEVICE_CLASSES = frozenset({"personal_employee", "personal_management"})
SHARED_DEVICE_CLASS = "shared_operational"
DEVICE_CLASSES = PERSONAL_DEVICE_CLASSES | {SHARED_DEVICE_CLASS}


def _same_employee_credential_relink(existing: dict | None, command: dict) -> bool:
    """A password reset stops delivery until that same employee signs in and registers again."""
    if not existing or existing.get("status") != "revoked":
        return False
    if existing.get("revocation_reason") != "credential_reset":
        return False
    if str(command.get("source") or "") not in _EXPLICIT_RELINK:
        return False
    try:
        return (
            int(existing["organization_id"]) == int(command["organization_id"])
            and int(existing["user_id"]) == int(command["user_id"])
        )
    except (TypeError, ValueError, KeyError):
        return False


def apply_registration(existing: dict | None, command: dict) -> dict:
    """Decide the next row for one subscription. Does not write."""
    source = command["source"]
    now = command["now"]
    if not _same_employee_credential_relink(existing, command):
        if existing and int(existing.get("relink_blocked") or 0) and existing.get("status") == "revoked":
            return {"row": existing, "event": None, "created": False, "blocked": True}
        if (
            existing
            and existing.get("status") == "revoked"
            and existing.get("revocation_reason") in _BLOCKING_REASONS
        ):
            return {"row": existing, "event": None, "created": False, "blocked": True}

    same_account = (
        existing is not None
        and int(existing["organization_id"]) == int(command["organization_id"])
        and int(existing["user_id"]) == int(command["user_id"])
    )
    if existing and not same_account and source in ("check", "refresh"):
        return {"row": None, "event": None, "created": False, "blocked": False}
    existing_class = str((existing or {}).get("device_class") or "")
    if (
        existing
        and not same_account
        and existing_class != SHARED_DEVICE_CLASS
        and source in ("pin_login", "reconnect", "reopen", "refresh", "check")
    ):
        # A personal phone, and an existing phone with no class yet, stays with
        # its owner. Only a shared operational phone moves to the next employee.
        return {
            "row": existing,
            "event": None,
            "created": False,
            "blocked": False,
            "held": True,
        }
    if existing and same_account and existing.get("status") == "revoked" and source == "check":
        return {"row": existing, "event": None, "created": False, "blocked": False}
    if not existing and source == "check":
        return {"row": None, "event": None, "created": False, "blocked": False}

    created = existing is None
    reassigned = existing is not None and not same_account
    row = dict(existing or {})
    if created:
        row = {
            "id": None,
            "registered_at": now,
            "created_at": now,
        }
    row.update(
        {
            "organization_id": int(command["organization_id"]),
            "user_id": int(command["user_id"]),
            "external_id": command["external_id"],
            "subscription_id": command["subscription_id"],
            "installation_id": command.get("installation_id"),
            "platform": command["platform"],
            "permission_state": command.get("permission"),
            "opted_in": 1 if command.get("opted_in") else 0,
            "provider_sync": command["provider_sync"],
            "status": "active",
            "relink_blocked": 0,
            "last_verified_at": now,
            "revoked_at": None,
            "revocation_reason": None,
            "updated_at": now,
            "detail_suppressed": 0,
        }
    )
    requested_class = str(command.get("device_class") or "")
    if requested_class in DEVICE_CLASSES and (created or same_account or existing_class == SHARED_DEVICE_CLASS):
        row["device_class"] = requested_class
    elif existing_class:
        row["device_class"] = existing_class
    if created and "registered_at" not in row:
        row["registered_at"] = now
    action = "linked" if created else ("reassigned" if reassigned else "verified")
    event = {
        "organization_id": row["organization_id"],
        "user_id": row["user_id"],
        "subscription_id": row["subscription_id"],
        "action": action,
        "reason": None,
        "actor_user_id": command["user_id"],
        "created_at": now,
    }
    away_event = None
    if reassigned and existing is not None:
        away_event = {
            "organization_id": int(existing["organization_id"]),
            "user_id": int(existing["user_id"]),
            "subscription_id": command["subscription_id"],
            "action": "reassigned_away",
            "reason": "reassigned",
            "actor_user_id": command["user_id"],
            "created_at": now,
        }
    return {
        "row": row,
        "event": event,
        "away_event": away_event,
        "created": created,
        "blocked": False,
    }


def classify_registration(row: dict | None) -> dict:
    """Separate a saved phone from assignment and from delivery.

    An active opted-in phone stays eligible when provider verification has not
    completed. Opted out and missing permission need attention. Only a revoked
    row is revoked, and a self-unlink is not an administrator block.
    """
    record = row or {}
    status = str(record.get("status") or "")
    reason = str(record.get("revocation_reason") or "")
    blocked = int(record.get("relink_blocked") or 0) == 1
    if status == "revoked" and (blocked or reason in _BLOCKING_REASONS or reason == "account_deactivated"):
        return {"group": "revoked", "reason": "admin_revoked", "action": "allow_reconnect"}
    if status == "revoked":
        return {"group": "revoked", "reason": reason or "unlinked", "action": "employee_reconnect"}
    permission = str(record.get("permission_state") or record.get("permission") or "")
    if permission == "denied":
        return {"group": "attention", "reason": "permission_required", "action": "grant_permission"}
    if not record.get("opted_in"):
        return {"group": "attention", "reason": "opted_out", "action": "reconnect"}
    provider = str(record.get("provider_sync") or "")
    if provider == "invalid":
        return {"group": "attention", "reason": "provider_invalid", "action": "reconnect"}
    if provider == "unavailable":
        return {"group": "eligible", "reason": "verification_pending", "action": "none"}
    return {"group": "eligible", "reason": "ready", "action": "none"}


def _shown_time(value: Any) -> str:
    if isinstance(value, datetime):
        return _stamp(value)
    return str(value or "").strip()


def registration_reference(subscription_id: Any) -> str:
    """Short label for an administrator. Never the full subscription id."""
    compact = re.sub(r"[^0-9a-fA-F]", "", str(subscription_id or ""))
    return compact[:8].lower()


def admin_device_views(rows: list[dict]) -> list[dict]:
    """Device details for one employee. Omits subscription ids and tokens."""
    views = []
    for row in rows or []:
        classified = classify_registration(row)
        views.append(
            {
                "id": int(row["id"]) if row.get("id") is not None else None,
                "platform": normalize_platform(row.get("platform")),
                "status": str(row.get("status") or ""),
                "permission_state": str(row.get("permission_state") or ""),
                "opted_in": bool(int(row.get("opted_in") or 0)),
                "provider_sync": str(row.get("provider_sync") or "missing"),
                "readiness": classified["reason"],
                "registered_at": _shown_time(row.get("registered_at")),
                "last_verified_at": _shown_time(row.get("last_verified_at")),
                "relink_blocked": int(row.get("relink_blocked") or 0) == 1,
                "revocation_reason": str(row.get("revocation_reason") or ""),
                "registration_ref": registration_reference(row.get("subscription_id")),
                "can_reconnect": classified["action"] == "allow_reconnect",
            }
        )
    return views


def summarize_devices(rows: list[dict]) -> list[dict]:
    """One line per employee. No subscription ids or tokens."""
    grouped: dict[int, dict] = {}
    for row in rows:
        uid = int(row["user_id"])
        bucket = grouped.get(uid)
        if bucket is None:
            bucket = {
                "user_id": uid,
                "employee_name": employee_label(row),
                "active_devices": 0,
                "platforms": [],
                "last_verified_at": None,
                "eligible": False,
                "devices": [],
            }
            grouped[uid] = bucket
        status = str(row.get("status") or "")
        classified = classify_registration(row)
        if status == "active":
            bucket["active_devices"] += 1
        if classified["group"] == "eligible" and int(row.get("user_active") or 1) == 1:
            bucket["eligible"] = True
        platform = str(row.get("platform") or "web")
        if platform not in bucket["platforms"]:
            bucket["platforms"].append(platform)
        verified = row.get("last_verified_at")
        if verified is not None and (bucket["last_verified_at"] is None or str(verified) > str(bucket["last_verified_at"])):
            bucket["last_verified_at"] = verified if isinstance(verified, str) else _stamp(verified)
        bucket["devices"].append(
            {
                "id": row.get("id"),
                "platform": platform,
                "device_class": row.get("device_class") or None,
                "status": status,
                "opted_in": bool(row.get("opted_in")),
                "provider_sync": row.get("provider_sync"),
                "permission_state": row.get("permission_state") or row.get("permission"),
                "group": classified["group"],
                "reason": classified["reason"],
                "action": classified["action"],
                "last_verified_at": verified if isinstance(verified, str) else (_stamp(verified) if verified else None),
                "revocation_reason": row.get("revocation_reason"),
            }
        )
    result = []
    for bucket in grouped.values():
        groups = {device.get("group") for device in bucket["devices"]}
        if "eligible" in groups:
            bucket["group"] = "eligible"
        elif "attention" in groups:
            bucket["group"] = "attention"
        else:
            bucket["group"] = "revoked"
        bucket["verification_pending"] = any(
            device.get("reason") == "verification_pending" for device in bucket["devices"]
        )
        result.append(bucket)
    result.sort(key=lambda item: item["employee_name"].lower())
    return result


class MemoryDeviceStore:
    """Test double. Production uses CursorDeviceStore, which reads MySQL."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.events: list[dict] = []
        self._next = 1

    def get_by_subscription(self, subscription_id: str) -> dict | None:
        row = self.rows.get(subscription_id)
        return dict(row) if row else None

    def get_by_id(self, registration_id: int) -> dict | None:
        for row in self.rows.values():
            if int(row.get("id") or 0) == int(registration_id):
                return dict(row)
        return None

    def insert(self, row: dict) -> dict:
        saved = dict(row)
        saved["id"] = self._next
        self._next += 1
        self.rows[saved["subscription_id"]] = saved
        return dict(saved)

    def update(self, row: dict) -> dict:
        saved = dict(row)
        self.rows[saved["subscription_id"]] = saved
        return dict(saved)

    def add_event(self, event: dict) -> None:
        self.events.append(dict(event))

    def list_for_user(self, organization_id: int, user_id: int) -> list[dict]:
        return [
            dict(row)
            for row in self.rows.values()
            if int(row["organization_id"]) == int(organization_id) and int(row["user_id"]) == int(user_id)
        ]

    def list_for_organization(self, organization_id: int) -> list[dict]:
        return [dict(row) for row in self.rows.values() if int(row["organization_id"]) == int(organization_id)]

    def active_subscription_ids(self, organization_id: int, user_id: int, *, user_active: bool = True) -> list[str]:
        if not user_active:
            return []
        return [
            row["subscription_id"]
            for row in self.rows.values()
            if int(row["organization_id"]) == int(organization_id)
            and int(row["user_id"]) == int(user_id)
            and row.get("status") == "active"
            and bool(row.get("opted_in"))
        ]


class CursorDeviceStore:
    def __init__(self, cursor):
        self.cursor = cursor

    def get_by_subscription(self, subscription_id: str) -> dict | None:
        self.cursor.execute(
            "SELECT * FROM push_device_registrations WHERE subscription_id=%s LIMIT 1",
            (subscription_id,),
        )
        return self.cursor.fetchone()

    def get_by_id(self, registration_id: int) -> dict | None:
        self.cursor.execute(
            "SELECT * FROM push_device_registrations WHERE id=%s LIMIT 1",
            (int(registration_id),),
        )
        return self.cursor.fetchone()

    def insert(self, row: dict) -> dict:
        self.cursor.execute(
            """
            INSERT INTO push_device_registrations (
              organization_id, user_id, external_id, subscription_id, installation_id,
              platform, permission_state, opted_in, provider_sync, status, relink_blocked,
              registered_at, last_verified_at, revoked_at, revocation_reason, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                row["organization_id"],
                row["user_id"],
                row["external_id"],
                row["subscription_id"],
                row.get("installation_id"),
                row["platform"],
                row.get("permission_state"),
                1 if row.get("opted_in") else 0,
                row["provider_sync"],
                row["status"],
                1 if row.get("relink_blocked") else 0,
                row["registered_at"],
                row["last_verified_at"],
                row.get("revoked_at"),
                row.get("revocation_reason"),
                row.get("updated_at"),
            ),
        )
        saved = dict(row)
        saved["id"] = getattr(self.cursor, "lastrowid", None)
        self._store_device_class(saved)
        self._store_detail_suppressed(saved)
        return saved

    def update(self, row: dict) -> dict:
        self.cursor.execute(
            """
            UPDATE push_device_registrations
            SET organization_id=%s, user_id=%s, external_id=%s, installation_id=%s,
                platform=%s, permission_state=%s, opted_in=%s, provider_sync=%s,
                status=%s, relink_blocked=%s, last_verified_at=%s, revoked_at=%s,
                revocation_reason=%s, updated_at=%s
            WHERE id=%s
            """,
            (
                row["organization_id"],
                row["user_id"],
                row["external_id"],
                row.get("installation_id"),
                row["platform"],
                row.get("permission_state"),
                1 if row.get("opted_in") else 0,
                row["provider_sync"],
                row["status"],
                1 if row.get("relink_blocked") else 0,
                row["last_verified_at"],
                row.get("revoked_at"),
                row.get("revocation_reason"),
                row.get("updated_at"),
                row["id"],
            ),
        )
        self._store_device_class(row)
        self._store_detail_suppressed(row)
        return row

    def _store_device_class(self, row: dict) -> None:
        kind = str(row.get("device_class") or "")
        if kind not in DEVICE_CLASSES:
            return
        from backend.ta_helpers import table_has_column

        if not table_has_column(self.cursor, "push_device_registrations", "device_class"):
            return
        self.cursor.execute(
            "UPDATE push_device_registrations SET device_class=%s WHERE subscription_id=%s",
            (kind, row["subscription_id"]),
        )

    def _store_detail_suppressed(self, row: dict) -> None:
        if "detail_suppressed" not in row:
            return
        from backend.ta_helpers import table_has_column

        if not table_has_column(self.cursor, "push_device_registrations", "detail_suppressed"):
            return
        self.cursor.execute(
            "UPDATE push_device_registrations SET detail_suppressed=%s WHERE subscription_id=%s",
            (1 if row.get("detail_suppressed") else 0, row["subscription_id"]),
        )

    def add_event(self, event: dict) -> None:
        self.cursor.execute(
            """
            INSERT INTO push_device_registration_events (
              organization_id, user_id, subscription_id, action, reason, actor_user_id, created_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                event["organization_id"],
                event.get("user_id"),
                event["subscription_id"],
                event["action"],
                event.get("reason"),
                event.get("actor_user_id"),
                event["created_at"],
            ),
        )

    def list_for_user(self, organization_id: int, user_id: int) -> list[dict]:
        self.cursor.execute(
            """
            SELECT * FROM push_device_registrations
            WHERE organization_id=%s AND user_id=%s
            """,
            (int(organization_id), int(user_id)),
        )
        return list(self.cursor.fetchall() or [])

    def list_for_organization(self, organization_id: int) -> list[dict]:
        from backend.ta_helpers import table_exists

        payroll = table_exists(self.cursor, "payroll_profiles")
        name_sql = (
            "pp.first_name, pp.last_name, u.display_name, COALESCE(u.active, 1) AS user_active"
            if payroll
            else "NULL AS first_name, NULL AS last_name, u.display_name, COALESCE(u.active, 1) AS user_active"
        )
        join = "LEFT JOIN payroll_profiles pp ON pp.user_id = r.user_id" if payroll else ""
        self.cursor.execute(
            f"""
            SELECT r.id, r.organization_id, r.user_id, r.platform, r.status, r.opted_in,
                   r.permission_state, r.provider_sync, r.relink_blocked,
                   r.last_verified_at, r.revocation_reason, {name_sql}
            FROM push_device_registrations r
            JOIN users u ON u.id = r.user_id AND u.organization_id = r.organization_id
            {join}
            WHERE r.organization_id=%s
            """,
            (int(organization_id),),
        )
        return list(self.cursor.fetchall() or [])

    def active_subscription_ids(self, organization_id: int, user_id: int, *, user_active: bool = True) -> list[str]:
        if not user_active:
            return []
        self.cursor.execute(
            """
            SELECT r.subscription_id
            FROM push_device_registrations r
            JOIN users u ON u.id = r.user_id AND u.organization_id = r.organization_id
            WHERE r.organization_id=%s AND r.user_id=%s
              AND r.status='active' AND r.opted_in=1
              AND COALESCE(u.active, 1)=1
            """,
            (int(organization_id), int(user_id)),
        )
        return [str(row["subscription_id"]) for row in (self.cursor.fetchall() or []) if row.get("subscription_id")]


def _write(store, decision: dict) -> dict:
    row = decision.get("row")
    if decision.get("created") and row is not None:
        row = store.insert(row)
        decision["row"] = row
    elif row is not None and decision.get("event") is not None:
        row = store.update(row)
        decision["row"] = row
    event = decision.get("event")
    if event and "_event" not in (row or {}):
        store.add_event(event)
    if decision.get("away_event"):
        store.add_event(decision["away_event"])
    extra = (row or {}).pop("_event", None) if row is not None else None
    if extra:
        store.add_event(extra)
    return decision


def register_device(store, command: dict, *, employee_name: str) -> dict:
    if command.get("employee_active") is False:
        view = public_registration(None, employee_name=employee_name)
        view["status"] = "inactive"
        return view
    subscription_id = require_uuid(command.get("subscription_id"), field="subscription")
    installation = command.get("installation_id")
    if installation:
        installation = require_uuid(installation, field="installation")
    provider = command.get("provider_sync") or "unavailable"
    if provider == "mismatch":
        view = public_registration(None, employee_name=employee_name)
        view["provider_sync"] = "mismatch"
        return view
    if provider == "missing":
        existing = store.get_by_subscription(subscription_id)
        if (
            existing
            and int(existing["organization_id"]) == int(command["organization_id"])
            and int(existing["user_id"]) == int(command["user_id"])
            and existing.get("status") == "active"
        ):
            revoke_device(
                store,
                existing,
                reason="stale_subscription",
                relink_blocked=False,
                now=command["now"],
                actor_user_id=command["user_id"],
            )
        view = public_registration(None, employee_name=employee_name)
        view["provider_sync"] = "missing"
        return view
    if provider == "unconfirmed":
        existing = store.get_by_subscription(subscription_id)
        if existing and (
            int(existing["organization_id"]) != int(command["organization_id"])
            or int(existing["user_id"]) != int(command["user_id"])
        ):
            return public_registration(None, employee_name=employee_name)
    prepared = dict(command)
    prepared["subscription_id"] = subscription_id
    prepared["installation_id"] = installation
    prepared["platform"] = normalize_platform(command.get("platform"))
    prepared["external_id"] = external_user_id(command["organization_id"], command["user_id"])
    if not command.get("opted_in"):
        # An opted-out phone is not eligible. Do not clear a self-unlink or an
        # administrator block by saving that state as an active registration.
        existing = store.get_by_subscription(subscription_id)
        if existing and int(existing.get("relink_blocked") or 0) and existing.get("status") == "revoked":
            return public_registration(existing, employee_name=employee_name, blocked=True)
        view = public_registration(None, employee_name=employee_name)
        view["status"] = "permission"
        view["provider_sync"] = "invalid"
        return view
    if installation and command.get("source") != "check":
        for prior in store.list_for_user(command["organization_id"], command["user_id"]):
            if (
                prior.get("installation_id") == installation
                and prior.get("subscription_id") != subscription_id
                and prior.get("status") == "active"
            ):
                revoke_device(
                    store,
                    prior,
                    reason="subscription_replaced",
                    relink_blocked=False,
                    now=command["now"],
                    actor_user_id=command["user_id"],
                )
    existing = store.get_by_subscription(subscription_id)
    different_employee = existing is not None and (
        int(existing["organization_id"]) != int(prepared["organization_id"])
        or int(existing["user_id"]) != int(prepared["user_id"])
    )
    # A shared phone moves only after OneSignal confirms the new external id.
    # An unread or missing provider result leaves the previous employee in place.
    if different_employee and provider != "confirmed":
        view = public_registration(None, employee_name=employee_name)
        view["provider_sync"] = provider
        view["status"] = "failed"
        return view
    decision = apply_registration(existing, prepared)
    if decision.get("held"):
        held_row = dict(decision.get("row") or {})
        held_row["detail_suppressed"] = 1
        if held_row.get("subscription_id"):
            store.update(held_row)
        view = public_registration(held_row, employee_name=employee_name)
        view["status"] = "held"
        view["linked"] = False
        view["owner_user_id"] = int(held_row.get("user_id") or 0)
        view["push_text"] = "generic_until_owner_returns"
        return view
    if decision.get("blocked"):
        view = public_registration(decision.get("row"), employee_name=employee_name, blocked=True)
        return view
    if decision.get("event") or decision.get("created"):
        _write(store, decision)
    return public_registration(decision.get("row"), employee_name=employee_name)


def revoke_device(store, row: dict, *, reason: str, relink_blocked: bool, now: datetime, actor_user_id: int | None) -> dict:
    revoked = apply_revoke(row, reason=reason, relink_blocked=relink_blocked, now=now, actor_user_id=actor_user_id)
    event = revoked.pop("_event", None)
    if not event:
        return revoked
    store.update(revoked)
    store.add_event(event)
    if reason in SECURITY_PROVIDER_DISABLE:
        from backend.onesignal_client import disable_subscription

        state = disable_subscription(
            str(row.get("subscription_id") or ""),
            organization_id=row.get("organization_id"),
        )
        if state != "disabled":
            store.add_event(
                {
                    "organization_id": row["organization_id"],
                    "user_id": row.get("user_id"),
                    "subscription_id": row["subscription_id"],
                    "action": "provider_disable_unconfirmed",
                    "reason": reason[:64],
                    "actor_user_id": actor_user_id,
                    "created_at": now,
                }
            )
    return revoked


def allow_device_reconnect(store, row: dict, *, now: datetime, actor_user_id: int | None) -> dict:
    """Clear an administrative block. The device stays revoked until the employee reconnects."""
    updated = dict(row)
    updated["relink_blocked"] = 0
    if updated.get("revocation_reason") in _BLOCKING_REASONS:
        updated["revocation_reason"] = "reconnect_allowed"
    updated["updated_at"] = now
    store.update(updated)
    store.add_event(
        {
            "organization_id": updated["organization_id"],
            "user_id": updated.get("user_id"),
            "subscription_id": updated["subscription_id"],
            "action": "reconnect_allowed",
            "reason": "reconnect_allowed",
            "actor_user_id": actor_user_id,
            "created_at": now,
        }
    )
    return updated


def revoke_user_devices(store, *, organization_id: int, user_id: int, reason: str, relink_blocked: bool, now: datetime, actor_user_id: int | None = None) -> int:
    count = 0
    for row in store.list_for_user(organization_id, user_id):
        if row.get("status") != "active":
            continue
        revoke_device(
            store,
            row,
            reason=reason,
            relink_blocked=relink_blocked,
            now=now,
            actor_user_id=actor_user_id,
        )
        count += 1
    return count


def sync_push_devices_for_account_change(store, *, organization_id: int, user_id: int, changed: dict, now: datetime, actor_user_id: int | None = None) -> str:
    """Password reset and deactivation revoke. A PIN change keeps the phones."""
    closing = ("active" in changed and not changed.get("active")) or bool(changed.get("termination_date"))
    if closing:
        revoke_user_devices(
            store,
            organization_id=organization_id,
            user_id=user_id,
            reason="account_deactivated",
            relink_blocked=False,
            now=now,
            actor_user_id=actor_user_id,
        )
        return "account_deactivated"
    if changed.get("password"):
        revoke_user_devices(
            store,
            organization_id=organization_id,
            user_id=user_id,
            reason="credential_reset",
            relink_blocked=True,
            now=now,
            actor_user_id=actor_user_id,
        )
        return "credential_reset"
    if "attendance_pin" in changed:
        retain_devices_on_pin_change(store.list_for_user(organization_id, user_id))
        return "pin_retained"
    return "unchanged"


def active_subscription_ids(cursor, organization_id: int, user_id: int) -> list[str]:
    return CursorDeviceStore(cursor).active_subscription_ids(organization_id, user_id)


def blocked_subscription_ids_from(rows, events, organization_id: int, user_id: int) -> list[str]:
    """Subscriptions that must not receive this employee's alerts.

    Covers a revoked row still owned by the employee and a phone moved to someone else.
    Organization is part of the match so another organization's rows do not apply.
    """
    org = int(organization_id)
    user = int(user_id)
    found: list[str] = []
    seen: set[str] = set()
    active_now: set[str] = set()
    for row in rows or []:
        if int(row.get("organization_id") or 0) != org or int(row.get("user_id") or 0) != user:
            continue
        sid = str(row.get("subscription_id") or "").strip()
        if row.get("status") == "active" and sid:
            active_now.add(sid)
            continue
        if row.get("status") != "revoked":
            continue
        if sid and sid not in seen:
            seen.add(sid)
            found.append(sid)
    for event in events or []:
        if event.get("action") != "reassigned_away":
            continue
        if int(event.get("organization_id") or 0) != org or int(event.get("user_id") or 0) != user:
            continue
        sid = str(event.get("subscription_id") or "").strip()
        if not sid or sid in seen or sid in active_now:
            continue
        seen.add(sid)
        found.append(sid)
    return found


def legacy_delivery_plan(blocked_ids, live_state: str, live_ids) -> dict:
    """Choose a legacy send that cannot include a revoked or reassigned subscription.

    No blocked ids keeps the external-id send, so existing legitimate subscriptions stay addressed.
    A blocked id switches to the provider's current list minus those ids.
    An unknown provider list is a hold. It is not an external-id send.
    """
    blocked: list[str] = []
    seen: set[str] = set()
    for sid in blocked_ids or []:
        text = str(sid or "").strip()
        if text and text not in seen:
            seen.add(text)
            blocked.append(text)
    if not blocked:
        return {"mode": "external", "subscription_ids": [], "blocked": [], "detail": None}
    state = live_state
    ids = list(live_ids or [])
    if state == "missing":
        state = "ok"
        ids = []
    if state != "ok":
        return {"mode": "hold", "subscription_ids": [], "blocked": blocked, "detail": "revocation_hold"}
    allowed: list[str] = []
    for sid in ids:
        text = str(sid or "").strip()
        if text and text not in seen and text not in allowed:
            allowed.append(text)
    if not allowed:
        return {"mode": "none", "subscription_ids": [], "blocked": blocked, "detail": "no_subscribed_devices"}
    return {"mode": "subscriptions", "subscription_ids": allowed, "blocked": blocked, "detail": None}


def blocked_subscription_ids(cursor, organization_id: int, user_id: int) -> list[str]:
    from backend.ta_helpers import table_exists

    if cursor is None or not table_exists(cursor, "push_device_registrations"):
        return []
    cursor.execute(
        """
        SELECT subscription_id, status
        FROM push_device_registrations
        WHERE organization_id=%s AND user_id=%s AND status IN ('revoked', 'active')
        """,
        (int(organization_id), int(user_id)),
    )
    rows = [
        {
            "organization_id": int(organization_id),
            "user_id": int(user_id),
            "status": row.get("status"),
            "subscription_id": row.get("subscription_id"),
        }
        for row in (cursor.fetchall() or [])
    ]
    events = []
    if table_exists(cursor, "push_device_registration_events"):
        cursor.execute(
            """
            SELECT subscription_id
            FROM push_device_registration_events
            WHERE organization_id=%s AND user_id=%s AND action='reassigned_away'
            """,
            (int(organization_id), int(user_id)),
        )
        events = [
            {
                "organization_id": int(organization_id),
                "user_id": int(user_id),
                "action": "reassigned_away",
                "subscription_id": row.get("subscription_id"),
            }
            for row in (cursor.fetchall() or [])
        ]
    return blocked_subscription_ids_from(rows, events, organization_id, user_id)


def persistent_routing_is_active(cursor, organization_id: int) -> bool:
    """False when the flag table is absent, the organization has no row, or the row is 0."""
    from backend.ta_helpers import table_exists

    if cursor is None or not table_exists(cursor, ROUTING_TABLE):
        return False
    cursor.execute(
        f"SELECT persistent_device_routing_active FROM {ROUTING_TABLE} WHERE organization_id=%s",
        (int(organization_id),),
    )
    row = cursor.fetchone()
    return bool(row and int(row.get("persistent_device_routing_active") or 0) == 1)


def missing_assigned_recipients(assigned: list[dict], eligible_user_ids: set[int]) -> list[dict]:
    """Assigned people with no eligible device. They would stop receiving pushes if routing turns on."""
    missing = []
    for person in assigned:
        uid = int(person["user_id"])
        if uid in eligible_user_ids:
            continue
        missing.append(
            {
                "user_id": uid,
                "employee_name": person.get("employee_name") or "Employee",
                "event_keys": list(person.get("event_keys") or []),
            }
        )
    return missing


def set_persistent_device_routing(
    cursor,
    *,
    organization_id: int,
    active: bool,
    actor_user_id: int | None,
    confirm_missing: bool,
    now: datetime,
    missing_recipients: list[dict],
) -> dict:
    """Turn persistent routing on or off. Does not delete registrations or re-enable revoked devices."""
    if active and missing_recipients and not confirm_missing:
        raise PushDeviceError("missing_recipients", missing_recipients=missing_recipients)
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, ROUTING_TABLE):
        raise PushDeviceError("schema_missing")
    cursor.execute(
        f"""
        INSERT INTO {ROUTING_TABLE}
          (organization_id, persistent_device_routing_active, updated_by_user_id, updated_at)
        VALUES (%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          persistent_device_routing_active=VALUES(persistent_device_routing_active),
          updated_by_user_id=VALUES(updated_by_user_id),
          updated_at=VALUES(updated_at)
        """,
        (int(organization_id), 1 if active else 0, actor_user_id, now),
    )
    cursor.execute(
        """
        INSERT INTO push_device_registration_events
          (organization_id, user_id, subscription_id, action, reason, actor_user_id, created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            int(organization_id),
            actor_user_id,
            "organization",
            "routing_activated" if active else "routing_deactivated",
            "confirm_missing" if confirm_missing else None,
            actor_user_id,
            now,
        ),
    )
    return {
        "persistent_device_routing_active": bool(active),
        "missing_recipients": missing_recipients,
    }


def assigned_push_recipients(cursor, organization_id: int) -> list[dict]:
    """Management-assigned recipients. Empty when assignment tables are not present."""
    from backend.notification_assignments import assignment_tables_ready, resolve_assigned_recipients
    from backend.notification_catalog import MANAGEMENT_CATEGORIES

    if not assignment_tables_ready(cursor):
        return []
    people: dict[int, dict] = {}
    for category in MANAGEMENT_CATEGORIES:
        key = category["event_key"]
        for uid in resolve_assigned_recipients(cursor, organization_id, key):
            slot = people.setdefault(
                int(uid),
                {"user_id": int(uid), "employee_name": "", "event_keys": []},
            )
            slot["event_keys"].append(key)
    for uid, person in people.items():
        person["employee_name"] = employee_label(_employee_row(cursor, organization_id, uid))
    return list(people.values())


def device_management_report(cursor, organization_id: int) -> dict:
    from backend.ta_helpers import table_exists

    employees = []
    if table_exists(cursor, "push_device_registrations"):
        employees = summarize_devices(CursorDeviceStore(cursor).list_for_organization(organization_id))
    eligible = {int(row["user_id"]) for row in employees if row.get("eligible")}
    missing = missing_assigned_recipients(assigned_push_recipients(cursor, organization_id), eligible)
    return {
        "persistent_device_routing_active": persistent_routing_is_active(cursor, organization_id),
        "eligible_employee_count": len(eligible),
        "attention_employee_count": sum(1 for row in employees if row.get("group") == "attention"),
        "revoked_employee_count": sum(1 for row in employees if row.get("group") == "revoked"),
        "registered_employee_count": len(employees),
        "missing_recipients": missing,
        "employees": employees,
        "deliveries": recent_push_deliveries(cursor, organization_id),
    }


def recent_push_deliveries(cursor, organization_id: int, limit: int = 8) -> list[dict]:
    """Recent provider results. Acceptance is not proof the phone displayed it."""
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "notification_delivery_log"):
        return []
    cursor.execute(
        """
        SELECT l.created_at, l.event_key, l.user_id, l.channel, l.status
        FROM notification_delivery_log l
        WHERE l.organization_id=%s AND l.channel='push'
        ORDER BY l.id DESC
        LIMIT %s
        """,
        (int(organization_id), int(limit)),
    )
    rows = []
    for row in cursor.fetchall() or []:
        status = str(row.get("status") or "")
        if status == "sent":
            outcome = "accepted"
        elif status in ("no_subscription", "no_subscribed_devices"):
            outcome = "no_device"
        else:
            outcome = "failed"
        created = row.get("created_at")
        rows.append(
            {
                "created_at": created if isinstance(created, str) else (_stamp(created) if created else None),
                "event_key": row.get("event_key"),
                "user_id": row.get("user_id"),
                "employee_name": employee_label(_employee_row(cursor, organization_id, int(row["user_id"])))
                if row.get("user_id")
                else "Employee",
                "status": status,
                "outcome": outcome,
            }
        )
    return rows


def _employee_row(cursor, organization_id: int, user_id: int) -> dict | None:
    from backend.ta_helpers import table_exists

    if table_exists(cursor, "payroll_profiles"):
        cursor.execute(
            """
            SELECT u.active, u.display_name, pp.first_name, pp.last_name
            FROM users u
            LEFT JOIN payroll_profiles pp ON pp.user_id = u.id
            WHERE u.id=%s AND u.organization_id=%s
            LIMIT 1
            """,
            (int(user_id), int(organization_id)),
        )
    else:
        cursor.execute(
            """
            SELECT active, display_name, NULL AS first_name, NULL AS last_name
            FROM users
            WHERE id=%s AND organization_id=%s
            LIMIT 1
            """,
            (int(user_id), int(organization_id)),
        )
    return cursor.fetchone()


def employee_device_details(cursor, organization_id: int, user_id: int) -> dict | None:
    """Org-scoped device list for an administrator. No subscription ids."""
    person = _employee_row(cursor, organization_id, user_id)
    if not person:
        return None
    cursor.execute(
        "SELECT username FROM users WHERE id=%s AND organization_id=%s LIMIT 1",
        (int(user_id), int(organization_id)),
    )
    account = cursor.fetchone() or {}
    devices = admin_device_views(CursorDeviceStore(cursor).list_for_user(organization_id, user_id))
    return {
        "employee_id": int(user_id),
        "employee_name": employee_label(person),
        "username": str(account.get("username") or ""),
        "devices": devices,
    }


def recheck_existing_registration(store, row: dict, provider: str, now: datetime) -> dict:
    """Refresh provider_sync on one saved row.

    Does not insert a row, does not change the employee, and does not change
    which subscription the row points at. A failed provider read leaves a
    confirmed row confirmed.
    """
    current = str(row.get("provider_sync") or "")
    next_provider = provider if provider in {"confirmed", "invalid", "missing", "unavailable"} else current
    if next_provider == "unavailable" and current == "confirmed":
        next_provider = "confirmed"
    if not next_provider or next_provider == current:
        return {"row": dict(row), "changed": False}
    updated = dict(row)
    updated["provider_sync"] = next_provider
    updated["organization_id"] = row["organization_id"]
    updated["user_id"] = row["user_id"]
    updated["external_id"] = row["external_id"]
    updated["subscription_id"] = row["subscription_id"]
    updated["status"] = row.get("status")
    updated["last_verified_at"] = now
    updated["updated_at"] = now
    saved = store.update(updated)
    store.add_event(
        {
            "organization_id": int(row["organization_id"]),
            "user_id": int(row["user_id"]),
            "subscription_id": row["subscription_id"],
            "action": "verified",
            "reason": next_provider,
            "actor_user_id": int(row["user_id"]),
            "created_at": now,
        }
    )
    return {"row": saved, "changed": True}


def suspend_shared_devices(store, organization_id: int, user_id: int, subscription_id: str | None, now: datetime) -> dict:
    """Lock on a shared phone stops that employee's alerts. A personal phone is left alone."""
    rows = store.list_for_user(organization_id, user_id)
    if subscription_id:
        one = store.get_by_subscription(str(subscription_id))
        rows = [one] if one else []
    suspended = 0
    for row in rows:
        if not row:
            continue
        if int(row["organization_id"]) != int(organization_id) or int(row["user_id"]) != int(user_id):
            continue
        if str(row.get("device_class") or "") != SHARED_DEVICE_CLASS or row.get("status") != "active":
            continue
        updated = dict(row)
        updated["status"] = "suspended"
        updated["opted_in"] = 0
        updated["updated_at"] = now
        store.update(updated)
        store.add_event(
            {
                "organization_id": int(organization_id),
                "user_id": int(user_id),
                "subscription_id": row["subscription_id"],
                "action": "suspended",
                "reason": "shared_lock",
                "actor_user_id": int(user_id),
                "created_at": now,
            }
        )
        suspended += 1
    return {"ok": True, "suspended": suspended}


def send_own_device_test(cursor, organization_id: int, user_id: int, employee_name: str, now: datetime) -> dict:
    """One push to the signed-in employee. It does not notify anyone else."""
    from backend.notification_service import log_delivery
    from backend.onesignal_client import external_user_id, public_web_url, send_push_to_external_user_ids

    open_path = "/pin"
    ok, err, note_id = send_push_to_external_user_ids(
        [external_user_id(organization_id, user_id)],
        "Notification test",
        f"This phone is registered for {employee_name}. Acceptance is not delivery.",
        data={"type": "notification.test_self", "open_path": open_path},
        url=public_web_url(open_path),
        idempotency_key=f"pin-test-{int(organization_id)}-{int(user_id)}-{now.strftime('%Y%m%d%H%M')}",
        organization_id=int(organization_id),
    )
    detail = f"provider_accepted:{note_id};receipt=unconfirmed" if ok and note_id else err
    log_delivery(
        cursor,
        organization_id=organization_id,
        event_key="notification.test_self",
        user_id=user_id,
        channel="push",
        status="sent" if ok else "failed",
        detail=detail,
        payload={"open_path": open_path, "receipt": "unconfirmed"},
    )
    return {
        "ok": bool(ok),
        "status": "sent" if ok else "failed",
        "detail": detail,
        "receipt": "unconfirmed",
        "employee_name": employee_name,
    }


def handle_pin_push_action(conn, data: dict | None, *, action: str) -> tuple[dict, int]:
    """PIN session required for device actions. Expiry returns 401 and leaves the row in place."""
    from backend.employee_pin_hub import verify_hub_session_token
    from backend.onesignal_client import external_user_id, verify_push_subscription
    from backend.payroll_identity import eastern_now_naive
    from backend.ta_helpers import table_exists, table_has_column

    payload = data or {}
    token = str(payload.get("hub_token") or "").strip()
    if not token:
        return {"ok": False, "error": "pin_required"}, 401
    try:
        claims = verify_hub_session_token(token)
    except ValueError:
        return {"ok": False, "error": "session_expired"}, 401
    cursor = conn.cursor(dictionary=True)
    try:
        if not table_exists(cursor, "push_device_registrations"):
            return {"ok": False, "error": "schema_missing", "migration": MIGRATION_FILE}, 503
        org_id = int(claims["organization_id"])
        user_id = int(claims["employee_id"])
        from backend.tenant_entitlements import organization_module_enabled

        if not organization_module_enabled(cursor, org_id, "notifications", explicit_only=True):
            return {"ok": False, "error": "module_disabled"}, 403
        person = _employee_row(cursor, org_id, user_id)
        if not person or int(person.get("active") if person.get("active") is not None else 1) != 1:
            return {"ok": False, "error": "inactive_employee"}, 403
        name = employee_label(person)
        diagnostic = str(payload.get("diagnostic") or "").strip()
        if action == "register" and diagnostic in _DIAGNOSTIC_REASONS and not str(payload.get("subscription_id") or "").strip():
            return {
                "ok": False,
                "error": diagnostic,
                "linked": False,
                "notifications_enabled": False,
                "employee_name": name,
            }, 409
        store = CursorDeviceStore(cursor)
        now = eastern_now_naive()
        if action == "test":
            return send_own_device_test(cursor, org_id, user_id, name, now), 200
        if action == "suspend":
            return (
                suspend_shared_devices(store, org_id, user_id, str(payload.get("subscription_id") or ""), now),
                200,
            )
        try:
            subscription_id = require_uuid(payload.get("subscription_id"), field="subscription")
        except PushDeviceError as exc:
            return {"ok": False, "error": exc.code}, 400
        if action == "unlink":
            row = store.get_by_subscription(subscription_id)
            if not row or int(row["organization_id"]) != org_id or int(row["user_id"]) != user_id:
                return {"ok": False, "error": "not_found"}, 404
            revoke_device(
                store,
                row,
                reason="unlinked",
                relink_blocked=False,
                now=now,
                actor_user_id=user_id,
            )
            view = public_registration(None, employee_name=name)
            view["status"] = "revoked"
            return view, 200
        source = str(payload.get("source") or "pin_login")
        if source == "shared_status":
            # A local device label alone cannot authorize an SDK identity switch.
            row = store.get_by_subscription(subscription_id)
            allowed = bool(
                row
                and int(row["organization_id"]) == org_id
                and row.get("device_class") == SHARED_DEVICE_CLASS
                and row.get("status") in ("active", "suspended")
            )
            return {"ok": True, "shared_handoff_allowed": allowed}, 200
        if source == "status":
            # Opening the launcher is not permission to change a personal device.
            row = store.get_by_subscription(subscription_id)
            if row and (int(row["organization_id"]) != org_id or int(row["user_id"]) != user_id):
                view = public_registration(None, employee_name=name)
                view["status"] = "held"
                return view, 200
            blocked = bool(row and row.get("status") == "revoked" and (
                int(row.get("relink_blocked") or 0) or row.get("revocation_reason") in _BLOCKING_REASONS
            ))
            return public_registration(row, employee_name=name, blocked=blocked), 200
        requested_class = "" if source == "shared_pin" else str(payload.get("device_class") or "")
        if requested_class in DEVICE_CLASSES and not table_has_column(cursor, "push_device_registrations", "device_class"):
            return {"ok": False, "error": "device_class_unavailable"}, 409
        if source not in ("pin_login", "reconnect", "check", "reopen", "refresh", "shared_pin"):
            source = "pin_login"
        expected = external_user_id(org_id, user_id)
        existing = store.get_by_subscription(subscription_id)
        if source == "shared_pin":
            # PIN handoff is an existing shared-device behavior, not enrollment
            # or a way to rewrite a personal or unclassified registration.
            if not existing or existing.get("device_class") != SHARED_DEVICE_CLASS:
                return public_registration(None, employee_name=name), 200
            if int(existing["organization_id"]) != org_id:
                view = public_registration(None, employee_name=name)
                view["status"] = "held"
                return view, 200
            if int(existing["organization_id"]) == org_id and int(existing["user_id"]) == user_id:
                if existing.get("status") == "active":
                    return public_registration(existing, employee_name=name), 200
                if existing.get("status") == "revoked":
                    blocked = bool(int(existing.get("relink_blocked") or 0) or existing.get("revocation_reason") in _BLOCKING_REASONS)
                    return public_registration(existing, employee_name=name, blocked=blocked), 200
            source = "reopen"
        provider = verify_push_subscription(expected, subscription_id)
        if (
            provider == "unavailable"
            and existing
            and int(existing["organization_id"]) == org_id
            and int(existing["user_id"]) == user_id
            and existing.get("status") == "active"
            and existing.get("provider_sync") == "confirmed"
        ):
            provider = "confirmed"
        try:
            view = register_device(
                store,
                {
                    "organization_id": org_id,
                    "user_id": user_id,
                    "subscription_id": subscription_id,
                    "installation_id": payload.get("installation_id"),
                    "platform": payload.get("platform"),
                    "opted_in": bool(payload.get("opted_in")),
                    "permission": str(payload.get("permission") or "")[:16] or None,
                    "provider_sync": provider,
                    "source": source,
                    "now": now,
                    "device_class": requested_class,
                },
                employee_name=name,
            )
        except PushDeviceError as exc:
            return {"ok": False, "error": exc.code}, 400
        return view, 200
    finally:
        cursor.close()


def sync_account_change(cursor, *, organization_id: int, user_id: int, changed: dict) -> str:
    from backend.payroll_identity import eastern_now_naive
    from backend.ta_helpers import table_exists

    if not table_exists(cursor, "push_device_registrations"):
        return "schema_missing"
    return sync_push_devices_for_account_change(
        CursorDeviceStore(cursor),
        organization_id=int(organization_id),
        user_id=int(user_id),
        changed=changed or {},
        now=eastern_now_naive(),
    )
