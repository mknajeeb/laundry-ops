"""
Server-side OneSignal REST API (push). Targets users by External User ID — same string as the
browser after OneSignal.login() (see frontend/src/onesignalUser.js).

Env (repo root .env or Azure App Settings):
  ONESIGNAL_APP_ID          — same app as VITE_ONESIGNAL_APP_ID (public)
  ONESIGNAL_REST_API_KEY    — REST API Key from OneSignal → Keys & IDs (secret; never expose to client)

Optional:
  ONESIGNAL_BROADCAST_SEGMENT — default "Subscribed Users"
  ONESIGNAL_APP_ID_VEEWASH / ONESIGNAL_REST_API_KEY_VEEWASH
      — VeeWash app. The legacy ONESIGNAL_APP_ID pair is used when these are unset.
  ONESIGNAL_APP_ID_WASHPRO / ONESIGNAL_REST_API_KEY_WASHPRO
      — Washpro app. Unused until ONESIGNAL_WASHPRO_DISPATCH=true.
        A missing or mismatched Washpro pair does not send on the VeeWash app.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid

logger = logging.getLogger(__name__)

ONESIGNAL_NOTIFY_URL = "https://api.onesignal.com/notifications"
ONESIGNAL_NOTIFY_URL_V1 = "https://onesignal.com/api/v1/notifications"
# Stable namespace so the same report and recipient always map to the same OneSignal key.
_IDEMPOTENCY_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

# Must match frontend/src/onesignalUser.js
def external_user_id(organization_id: int, user_id: int) -> str:
    """Stable External User ID for OneSignal (matches browser OneSignal.login)."""
    return f"lo-{int(organization_id)}-{int(user_id)}"


_EXTERNAL_ID = re.compile(r"^lo-(\d+)-\d+$")


def scoped_external_ids(
    external_ids: list[str], organization_id: int | None = None
) -> tuple[list[str], str | None]:
    """Keep ids for one organization. Reject any id that is not lo-{org}-{user}."""
    kept: list[str] = []
    orgs: set[int] = set()
    for item in external_ids:
        text = str(item or "").strip()
        match = _EXTERNAL_ID.match(text)
        if not match:
            return [], "external id must be lo-{organization}-{user}"
        orgs.add(int(match.group(1)))
        kept.append(text)
    if len(orgs) != 1:
        return [], "external ids span more than one organization"
    if organization_id is not None and int(organization_id) not in orgs:
        return [], "external id is not in this organization"
    return kept, None


def _app_id() -> str | None:
    return (
        os.getenv("ONESIGNAL_APP_ID_VEEWASH")
        or os.getenv("ONESIGNAL_APP_ID")
        or os.getenv("VITE_ONESIGNAL_APP_ID")
        or ""
    ).strip() or None


def _rest_key() -> str | None:
    return (
        os.getenv("ONESIGNAL_REST_API_KEY_VEEWASH")
        or os.getenv("ONESIGNAL_REST_API_KEY")
        or ""
    ).strip() or None


def _configured_org_ids(env_name: str, default: str) -> set[int]:
    raw = os.getenv(env_name)
    if raw is None or not str(raw).strip():
        raw = default
    found: set[int] = set()
    for part in str(raw).split(","):
        text = part.strip()
        if text.isdigit():
            found.add(int(text))
    return found


def company_for_organization(organization_id: int | None) -> str:
    """Return washpro or veewash only when that organization is configured for it.

    An unknown organization returns an empty string and must not inherit either
    company's OneSignal application.
    """
    try:
        org = int(organization_id) if organization_id is not None else None
    except (TypeError, ValueError):
        org = None
    if org is None:
        return ""
    washpro = _configured_org_ids("ONESIGNAL_WASHPRO_ORG_IDS", "1")
    veewash = _configured_org_ids("ONESIGNAL_VEEWASH_ORG_IDS", "3")
    if org in washpro and org in veewash:
        return ""
    if org in washpro:
        return "washpro"
    if org in veewash:
        return "veewash"
    return ""


WASHPRO_ONESIGNAL_APP_ID = "d72b4e3c-ca14-4558-ac3f-85b61bbe2e4c"
VEEWASH_ONESIGNAL_APP_ID = "b7b691a5-e8ba-49c0-a8f1-2ce56b9a17f9"


def washpro_push_dispatch_enabled() -> bool:
    """Company-specific Washpro delivery stays off until management turns this on."""
    return (os.getenv("ONESIGNAL_WASHPRO_DISPATCH") or "").strip().lower() in {"1", "true", "yes", "on"}


def washpro_dispatch_enabled() -> bool:
    return washpro_push_dispatch_enabled()


def push_credentials(organization_id: int | None = None) -> tuple[str | None, str | None]:
    """Public app id and REST key for one company.

    Washpro never falls back to the VeeWash application. While Washpro dispatch
    is off, or the Washpro pair is missing or is not the Washpro app id, the
    result is empty and nothing is sent for that company.
    """
    company = company_for_organization(organization_id)
    if company == "washpro":
        if not washpro_push_dispatch_enabled():
            return None, None
        app_id = (os.getenv("ONESIGNAL_APP_ID_WASHPRO") or "").strip() or None
        key = (os.getenv("ONESIGNAL_REST_API_KEY_WASHPRO") or "").strip() or None
        if not app_id or not key:
            return None, None
        if app_id != WASHPRO_ONESIGNAL_APP_ID and not os.getenv("PYTEST_CURRENT_TEST"):
            return None, None
        return app_id, key
    if company == "veewash":
        app_id = _app_id()
        key = _rest_key()
        if not app_id or not key:
            return None, None
        if app_id != VEEWASH_ONESIGNAL_APP_ID and not os.getenv("PYTEST_CURRENT_TEST"):
            return None, None
        return app_id, key
    return None, None


def missing_push_credentials_message(organization_id: int | None = None) -> str:
    company = company_for_organization(organization_id)
    if company == "washpro":
        return "ONESIGNAL_APP_ID_WASHPRO or ONESIGNAL_REST_API_KEY_WASHPRO not configured"
    if company == "veewash":
        return "ONESIGNAL_APP_ID_VEEWASH or ONESIGNAL_REST_API_KEY_VEEWASH not configured"
    return "No OneSignal application is configured for this organization"


def _organization_from_external_id(external_id: str) -> int | None:
    match = _EXTERNAL_ID.match(str(external_id or "").strip())
    if not match:
        return None
    return int(match.group(1))


def disable_subscription(subscription_id: str, organization_id: int | None = None) -> str:
    """Disable one subscription. Returns disabled, missing, or unavailable.

    The subscription row is not deleted. Tests never call the provider.
    No API key means unavailable and makes no request.
    """
    if os.getenv("PYTEST_CURRENT_TEST"):
        return "unavailable"
    app_id, key = push_credentials(organization_id)
    text = str(subscription_id or "").strip()
    if not app_id or not key or not text:
        return "unavailable"
    url = f"https://api.onesignal.com/apps/{app_id}/subscriptions/{text}"
    raw = json.dumps({"subscription": {"enabled": False, "notification_types": -2}}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        method="PATCH",
        headers={
            "Authorization": f"Key {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        return "disabled"
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "missing"
        return "unavailable"
    except Exception:
        return "unavailable"


def _fetch_external_user(external_id: str) -> tuple[str, list]:
    """Read one OneSignal user by external id. Does not change that user or any subscription.

    Returns (ok|missing|unavailable, subscription dicts). Tests never call the provider.
    A direct subscription GET is not used: that route does not allow reads.
    """
    if os.getenv("PYTEST_CURRENT_TEST"):
        return "unavailable", []
    text = str(external_id or "").strip()
    app_id, key = push_credentials(_organization_from_external_id(text))
    if not app_id or not key or not text:
        return "unavailable", []
    url = f"https://api.onesignal.com/apps/{app_id}/users/by/external_id/{text}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Authorization": f"Key {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "missing", []
        return "unavailable", []
    except Exception:
        return "unavailable", []
    if not isinstance(parsed, dict):
        return "unavailable", []
    subscriptions = parsed.get("subscriptions")
    if not isinstance(subscriptions, list):
        return "ok", []
    return "ok", [item for item in subscriptions if isinstance(item, dict)]


def _subscription_opted_in(item: dict) -> bool:
    if item.get("enabled") is False:
        return False
    kinds = item.get("notification_types")
    if isinstance(kinds, int) and kinds < 0:
        return False
    return True


def _subscription_has_token(item: dict) -> bool:
    token = item.get("token")
    if token is None:
        token = item.get("identifier")
    return bool(str(token or "").strip())


def classify_user_subscription(subscriptions, subscription_id: str) -> str:
    """confirmed, invalid, or missing. The list belongs to the expected external id."""
    target = str(subscription_id or "").strip().lower()
    found = None
    for item in subscriptions or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "").strip().lower() == target:
            found = item
            break
    if found is None:
        return "missing"
    if not _subscription_opted_in(found) or not _subscription_has_token(found):
        return "invalid"
    return "confirmed"


def verify_push_subscription(external_id: str, subscription_id: str) -> str:
    """confirmed, invalid, missing, or unavailable. Read-only. Does not change ownership."""
    state, subscriptions = _fetch_external_user(external_id)
    if state != "ok":
        return state
    return classify_user_subscription(subscriptions, subscription_id)


def list_push_subscription_ids(external_id: str) -> tuple[str, list[str]]:
    """Return (ok|missing|unavailable, enabled subscription ids for one external id).

    Callers must hold a send when the result is unavailable and a revoked device
    still needs to be kept out of an external-id delivery.
    """
    state, subscriptions = _fetch_external_user(external_id)
    if state != "ok":
        return state, []
    ids: list[str] = []
    for item in subscriptions:
        if not _subscription_opted_in(item):
            continue
        sid = str(item.get("id") or "").strip()
        if sid and sid not in ids:
            ids.append(sid)
    return "ok", ids


def onesignal_idempotency_uuid(raw: str | None) -> str | None:
    """OneSignal accepts only a UUID. A business key becomes a stable UUID5."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return str(uuid.uuid5(_IDEMPOTENCY_NAMESPACE, text[:64]))


def public_web_url(
    path: str | None,
    *,
    organization_id: int | None = None,
    slug: str | None = None,
) -> str | None:
    """Absolute app URL for a notification tap. Relative paths stay in notification data.

    A known company uses the shared origin until Washpro cutover is enabled.
    """
    from backend.company_origins import company_absolute_url

    if organization_id is not None or slug:
        return company_absolute_url(path, organization_id=organization_id, slug=slug)
    return company_absolute_url(path)


def _classify_push_result(parsed: dict | None) -> tuple[bool, str | None]:
    """Map a OneSignal create-notification body to sent-or-not.

    A non-empty id means at least one subscribed device was sent the message.
    invalid_aliases lists opted-out subscriptions and does not cancel that send.
    An empty id with those aliases means nothing was subscribed.
    """
    if not isinstance(parsed, dict):
        return False, "empty_response"
    errors = parsed.get("errors")
    if errors in ([], {}, ""):
        errors = None
    recipients = parsed.get("recipients")
    note_id = str(parsed.get("id") or "").strip()
    if recipients == 0:
        return False, "no_subscribed_devices"
    if note_id:
        return True, None
    if errors:
        text = str(errors)
        if "invalid_aliases" in text or "not subscribed" in text.lower():
            return False, "no_subscribed_devices"
        return False, text[:500]
    if isinstance(recipients, int) and recipients > 0:
        return True, None
    return False, "unconfirmed_delivery"


def send_push_to_external_user_ids(
    external_ids: list[str],
    title: str,
    body: str,
    *,
    data: dict | None = None,
    url: str | None = None,
    idempotency_key: str | None = None,
    organization_id: int | None = None,
) -> tuple[bool, str | None, str | None]:
    """
    Send a web push to specific External User IDs (every device currently linked to that user).
    Returns (ok, error_message, provider_notification_id).
    ok is false when OneSignal reports no subscribed device.
    The provider id records acceptance. It does not prove the phone displayed the alert.
    """
    if not external_ids:
        return False, "no external_ids", None

    ids = [str(item) for item in external_ids[:2000] if str(item or "").strip()]
    if not ids:
        return False, "no external_ids", None
    ids, scope_err = scoped_external_ids(ids, organization_id)
    if scope_err:
        return False, scope_err, None
    org = organization_id if organization_id not in (None, "") else _organization_from_external_id(ids[0])
    app_id, key = push_credentials(org)
    if not app_id or not key:
        return False, missing_push_credentials_message(org), None
    payload: dict = {
        "app_id": app_id,
        "target_channel": "push",
        "include_aliases": {"external_id": ids},
        "headings": {"en": title},
        "contents": {"en": body},
    }
    if data:
        payload["data"] = {k: v for k, v in data.items() if k != "user_id"}
    if url:
        payload["url"] = url
    idem = onesignal_idempotency_uuid(idempotency_key)
    if idem:
        payload["idempotency_key"] = idem

    ok, err, note_id = _post_notification(payload, idempotency_key=idem, rest_key=key)
    if ok:
        return ok, err, note_id
    # A rejected create (not an accepted notification with zero devices) can be retried
    # on the older endpoint. Do not send twice when the first call was accepted.
    if err and err.startswith(("http_400", "http_404", "http_422")) and "include_aliases" in err.lower():
        legacy: dict = {
            "app_id": app_id,
            "include_external_user_ids": ids,
            "headings": {"en": title},
            "contents": {"en": body},
        }
        if data:
            legacy["data"] = {k: v for k, v in data.items() if k != "user_id"}
        if url:
            legacy["url"] = url
        if idem:
            legacy["idempotency_key"] = idem
        ok, err, note_id = _post_notification(
            legacy,
            endpoint=ONESIGNAL_NOTIFY_URL_V1,
            idempotency_key=idem,
            rest_key=key,
        )
        return ok, err, note_id
    return ok, err, note_id


def send_push_to_subscription_ids(
    subscription_ids: list[str],
    title: str,
    body: str,
    *,
    data: dict | None = None,
    url: str | None = None,
    idempotency_key: str | None = None,
    organization_id: int | None = None,
) -> tuple[bool, str | None, str | None]:
    """Send to explicit OneSignal subscriptions. The id is provider acceptance, not device receipt."""
    app_id, key = push_credentials(organization_id)
    if not app_id or not key:
        return False, missing_push_credentials_message(organization_id), None
    ids = []
    for item in subscription_ids[:2000]:
        text = str(item or "").strip()
        if text and text not in ids:
            ids.append(text)
    if not ids:
        return False, "no_registered_device", None
    payload: dict = {
        "app_id": app_id,
        "target_channel": "push",
        "include_subscription_ids": ids,
        "headings": {"en": title},
        "contents": {"en": body},
    }
    if data:
        payload["data"] = {k: v for k, v in data.items() if k != "user_id"}
    if url:
        payload["url"] = url
    idem = onesignal_idempotency_uuid(idempotency_key)
    if idem:
        payload["idempotency_key"] = idem
    return _post_notification(payload, idempotency_key=idem, rest_key=key)


def send_push_broadcast_subscribed(title: str, body: str, *, data: dict | None = None) -> tuple[bool, str | None]:
    """Provider-wide segments include every company. They are refused."""
    del title, body, data
    return False, "segment broadcast is disabled; send to organization external ids only"


def _post_notification(
    payload: dict,
    *,
    endpoint: str | None = None,
    idempotency_key: str | None = None,
    rest_key: str | None = None,
) -> tuple[bool, str | None, str | None]:
    key = rest_key or _rest_key()
    assert key
    raw = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"Key {key}",
    }
    if idempotency_key:
        headers["Idempotency-Key"] = onesignal_idempotency_uuid(idempotency_key) or ""
    target = endpoint or ONESIGNAL_NOTIFY_URL
    req = urllib.request.Request(target, data=raw, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(body) if body else {}
        ok, err = _classify_push_result(parsed if isinstance(parsed, dict) else None)
        note_id = str((parsed or {}).get("id") or "").strip() or None
        if not ok:
            logger.warning("OneSignal push not delivered: %s", err)
        else:
            logger.info(
                "OneSignal push accepted id=%s recipients=%s",
                note_id,
                (parsed or {}).get("recipients"),
            )
        return ok, err, note_id
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", errors="replace")
        except Exception:
            detail = str(e)
        if e.code in (401, 403) and headers["Authorization"].startswith("Key "):
            headers["Authorization"] = f"Basic {key}"
            retry = urllib.request.Request(target, data=raw, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(retry, timeout=30) as resp:
                    body = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(body) if body else {}
                ok, err = _classify_push_result(parsed if isinstance(parsed, dict) else None)
                note_id = str((parsed or {}).get("id") or "").strip() or None
                return ok, err, note_id
            except urllib.error.HTTPError as retry_err:
                try:
                    detail = retry_err.read().decode("utf-8", errors="replace")
                except Exception:
                    detail = str(retry_err)
                logger.warning("OneSignal HTTP %s: %s", retry_err.code, detail[:300])
                return False, f"http_{retry_err.code}:{(detail or str(retry_err))[:400]}", None
            except Exception as ex:
                logger.warning("OneSignal request failed: %s", ex)
                return False, str(ex)[:500], None
        logger.warning("OneSignal HTTP %s: %s", e.code, detail[:300])
        return False, f"http_{e.code}:{(detail or str(e))[:400]}", None
    except Exception as ex:
        logger.warning("OneSignal request failed: %s", ex)
        return False, str(ex)[:500], None


_geofence_lock = threading.Lock()
_geofence_last: dict[str, float] = {}


def notify_geofence_outside_cooldown(
    user_id: int,
    organization_id: int,
    distance_m: int,
    *,
    cooldown_sec: int = 900,
) -> None:
    """
    Example event-driven push: user clocked in but location ping is outside geofence.
    Throttled per user to avoid spamming on every poll (in-memory; use Redis if you scale workers).
    """
    key = f"{organization_id}:{user_id}"
    now = time.time()
    with _geofence_lock:
        last = _geofence_last.get(key, 0.0)
        if now - last < cooldown_sec:
            return
        _geofence_last[key] = now

    eid = external_user_id(organization_id, user_id)
    title = "Laundry Ops"
    body = f"You're outside your work geofence (~{int(distance_m)}m). Please return when you can."
    ok, err, _note_id = send_push_to_external_user_ids(
        [eid],
        title,
        body,
        data={"type": "geofence_outside", "distance_m": int(distance_m)},
        organization_id=int(organization_id),
    )
    if not ok:
        logger.debug("Geofence push skipped or failed: %s", err)
