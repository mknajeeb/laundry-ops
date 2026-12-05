"""Authoritative web origins for the two company frontends.

Storage and authorization stay on the shared API. This module only chooses
the browser origin for a generated link.

Washpro cutover stays off until WASHPRO_ORIGIN_CUTOVER is set. While it is
off, both companies keep the current shared origin, so existing bookmarks
and VeeWash installations are unchanged.
"""

from __future__ import annotations

import os

VEEWASH_ORG_ID = 3
WASHPRO_ORG_ID = 1
VEEWASH_SLUG = "veewash"
WASHPRO_SLUG = "washpro"

VEEWASH_WEB_ORIGIN = "https://zealous-bay-0fb502610.4.azurestaticapps.net"
WASHPRO_WEB_ORIGIN = "https://brave-ground-0020c3210.8.azurestaticapps.net"

_ORG_SLUGS = {
    VEEWASH_ORG_ID: VEEWASH_SLUG,
    WASHPRO_ORG_ID: WASHPRO_SLUG,
}


def _clean_origin(value: str | None) -> str:
    return str(value or "").strip().rstrip("/")


def washpro_origin_cutover_enabled() -> bool:
    return (os.getenv("WASHPRO_ORIGIN_CUTOVER") or "").strip().lower() in {"1", "true", "yes"}


def slug_for_organization(organization_id: int | None) -> str:
    try:
        return _ORG_SLUGS.get(int(organization_id), "")
    except (TypeError, ValueError):
        return ""


def shared_web_origin() -> str:
    """Origin used for every company until the Washpro cutover is enabled."""
    for key in ("PUBLIC_APP_URL", "FRONTEND_URL"):
        configured = _clean_origin(os.getenv(key))
        if configured:
            return configured
    raw = os.getenv("CORS_ALLOWED_ORIGINS") or os.getenv("CORS_ORIGINS") or ""
    for part in raw.split(","):
        candidate = _clean_origin(part)
        if (
            candidate.startswith("https://")
            and "localhost" not in candidate
            and "127.0.0.1" not in candidate
        ):
            return candidate
    return ""


def origin_for_company(*, organization_id: int | None = None, slug: str | None = None) -> str:
    clean = str(slug or slug_for_organization(organization_id) or "").strip().lower()
    if clean == WASHPRO_SLUG and washpro_origin_cutover_enabled():
        return _clean_origin(os.getenv("WASHPRO_WEB_ORIGIN")) or WASHPRO_WEB_ORIGIN
    if clean == VEEWASH_SLUG:
        configured = _clean_origin(os.getenv("VEEWASH_WEB_ORIGIN"))
        if configured:
            return configured
    return shared_web_origin()


def company_absolute_url(
    path: str | None,
    *,
    organization_id: int | None = None,
    slug: str | None = None,
) -> str | None:
    raw_path = str(path or "").strip()
    if not raw_path.startswith("/") or raw_path.startswith("//"):
        return None
    base = origin_for_company(organization_id=organization_id, slug=slug)
    if not base:
        return None
    return base + raw_path


def same_organization(user_organization_id, requested_organization_id) -> bool:
    """An ordinary account may act only for the organization stored on that account."""
    try:
        user_org = int(user_organization_id)
        requested = int(requested_organization_id)
    except (TypeError, ValueError):
        return False
    return user_org > 0 and user_org == requested


def cross_organization_request(user_organization_id, requested_organization_id) -> bool:
    """True when the client asked for a company other than the account's company.

    A missing request does not widen access. Hostname is not consulted.
    """
    if requested_organization_id in (None, ""):
        return False
    return not same_organization(user_organization_id, requested_organization_id)
