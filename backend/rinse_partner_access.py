"""Temporary Rinse partner Performance access gate.

Restore Rinse partner Performance by setting
``RINSE_PARTNER_PERFORMANCE_ENABLED = True`` here and the matching frontend
constant in ``frontend/src/constants/rinsePartnerAccess.js``.

Management roles keep dashboard access regardless of this flag. The gate does
not change Performance calculations, approval records, or historical data.
Stored partner module configuration is left unchanged so restore is a flag flip.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

# Temporary: hide partner-facing Performance until reporting methodology is validated.
RINSE_PARTNER_PERFORMANCE_ENABLED = False

HUB_ROLES = frozenset({"ADMIN", "OPS", "MANAGER", "SUPER_ADMIN", "PLATFORM_ADMIN"})
RINSE_PARTNER_ROLES = frozenset({"RINSE"})


def rinse_partner_performance_enabled() -> bool:
    return bool(RINSE_PARTNER_PERFORMANCE_ENABLED)


def _role_set(me: Mapping[str, Any] | None) -> set[str]:
    raw: Sequence[Any] | str = (me or {}).get("roles") or []
    if isinstance(raw, str):
        raw = [x for x in raw.split(",") if x]
    return {str(r).upper() for r in raw}


def is_rinse_dashboard_hub_user(me: Mapping[str, Any] | None) -> bool:
    return bool(_role_set(me) & HUB_ROLES)


def rinse_partner_may_read_performance(me: Mapping[str, Any] | None) -> bool:
    """True when this session may read /api/rinse-dashboard/*."""
    if is_rinse_dashboard_hub_user(me):
        return True
    if not rinse_partner_performance_enabled():
        return False
    roles = _role_set(me)
    if roles & RINSE_PARTNER_ROLES:
        return True
    from backend.weekly_schedule_display_settings import is_rinse_schedule_viewer

    return is_rinse_schedule_viewer(list(roles))
