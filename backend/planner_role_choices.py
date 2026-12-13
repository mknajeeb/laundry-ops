"""Tenant-owned scheduling roles over the stable weekly-schedule code registry."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from backend.planned_weekly_schedule import ScheduleWriteContext
from backend.ta_helpers import table_exists
from backend.weekly_schedule_roles import (
    ROLE_NAME_MAX,
    _custom_code_for_name,
    _upsert_role,
    catalog_index,
    list_role_catalog,
)

TABLE = "ops_planner_scheduling_roles"
MIGRATION = "planner_scheduling_roles_v1.sql"
# Initial Planner configuration for Washpro (organization 1). Do not seed
# from live attendance: changing clock-in assignments must not change this list.
_WASHPRO_INITIAL = {"wash": "Wash-Dry", "fold": "Fold", "hd_operator": "Hang Dry"}
_EDITABLE = ("name", "short_code", "color", "display_order", "active")
_MIN_ORDER = -2_147_483_648
_MAX_ORDER = 2_147_483_647


def scheduling_roles_ready(cursor) -> bool:
    return table_exists(cursor, TABLE)


def planner_role_catalog(
    cursor, organization_id: int, catalog: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Keep inactive codes readable, project Planner metadata, and leave tasks alone."""
    org = int(organization_id)
    if catalog is None:
        catalog = list_role_catalog(cursor, org)
    overrides = {}
    if scheduling_roles_ready(cursor):
        cursor.execute(
            f"SELECT code, name, short_code, color, display_order, active FROM {TABLE} WHERE organization_id=%s",
            (org,),
        )
        overrides = {row["code"]: row for row in cursor.fetchall() or []}
    out = []
    for role in catalog:
        row = dict(role)
        if row.get("uses_time_slots", True):
            code = row["code"]
            if org == 1 and row.get("builtin"):
                row["active"] = bool(row.get("active", True) and code in _WASHPRO_INITIAL)
                if code in _WASHPRO_INITIAL:
                    row["name"] = _WASHPRO_INITIAL[code]
            row["color"] = None
            row.update({field: value for field, value in overrides.get(code, {}).items()
                        if field in _EDITABLE and value is not None})
            row["active"] = bool(row.get("active", True))
        out.append(row)
    return sorted(out, key=lambda row: (row["display_order"], row["name"].casefold(), row["code"]))


class PlannerSchedulingRoleWriteContext(ScheduleWriteContext):
    """Validate new assignments against Planner roles; normal edits keep stored roles."""

    def catalog(self) -> dict[str, dict[str, Any]]:
        if self._catalog is None:
            self._catalog = catalog_index(planner_role_catalog(self.cursor, self.organization_id))
        return self._catalog


def list_planner_role_choices(catalog: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [public_scheduling_role(row) for row in catalog if row.get("active", True) and row.get("uses_time_slots", True)]


def public_scheduling_role(row: Mapping[str, Any]) -> dict[str, Any]:
    return {field: row.get(field) for field in ("code", *_EDITABLE)}


def scheduling_role_payload(catalog: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"roles": [public_scheduling_role(row) for row in catalog if row.get("uses_time_slots", True)]}


class SchedulingRoleNotFound(ValueError):
    pass


def _validate_fields(data: Mapping[str, Any], code: str | None, catalog) -> dict[str, Any]:
    if not data or any(field not in _EDITABLE for field in data):
        raise ValueError("Provide only scheduling role name, abbreviation, color, display order or active state.")
    changes = {}
    if "name" in data or code is None:
        raw = data.get("name")
        name = " ".join(raw.split()) if isinstance(raw, str) else ""
        if not name or len(name) > ROLE_NAME_MAX:
            raise ValueError(f"Enter a role name of 1–{ROLE_NAME_MAX} characters.")
        if any(row["code"] != code and row["name"].casefold() == name.casefold() for row in catalog):
            raise ValueError(f"A role or task named {name} already exists.")
        changes["name"] = name
    if "short_code" in data or code is None:
        raw = data.get("short_code")
        mark = raw.strip().upper() if isinstance(raw, str) else ""
        if not re.fullmatch(r"[A-Z0-9]{3}", mark):
            raise ValueError("Enter a three-character abbreviation using letters or numbers.")
        if any(row["code"] != code and row.get("short_code") == mark for row in catalog):
            raise ValueError(f"Abbreviation {mark} is already in use.")
        changes["short_code"] = mark
    if "color" in data:
        raw = data["color"]
        if raw is not None and (not isinstance(raw, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", raw)):
            raise ValueError("Color must be a six-digit hex value.")
        changes["color"] = raw.lower() if raw is not None else None
    if "display_order" in data:
        order = data["display_order"]
        if type(order) is not int or not _MIN_ORDER <= order <= _MAX_ORDER:
            raise ValueError("Display order must be a whole number in range.")
        changes["display_order"] = order
    if "active" in data:
        if type(data["active"]) is not bool:
            raise ValueError("Active must be true or false.")
        changes["active"] = data["active"]
    return changes


def _write_override(cursor, organization_id: int, code: str, changes: Mapping[str, Any]) -> None:
    # Field names are drawn only from the fixed whitelist, never from request data.
    fields = [field for field in _EDITABLE if field in changes]
    columns = ", ".join(fields)
    markers = ", ".join(["%s"] * (len(fields) + 2))
    updates = ", ".join(f"{field}=VALUES({field})" for field in fields)
    cursor.execute(
        f"INSERT INTO {TABLE} (organization_id, code, {columns}) VALUES ({markers}) "
        f"ON DUPLICATE KEY UPDATE {updates}",
        (int(organization_id), code, *(changes[field] for field in fields)),
    )


def create_scheduling_role(cursor, organization_id: int, catalog, data: Mapping[str, Any]) -> str:
    changes = _validate_fields(data, None, catalog)
    changes.setdefault("active", True)
    changes.setdefault("display_order", min(_MAX_ORDER, max((row["display_order"] for row in catalog), default=0) + 10))
    code = _custom_code_for_name(changes["name"], {row["code"] for row in catalog})
    # Register exactly one new stable timed code so copies, stored schedules and
    # older readers recognize it. Subsequent Planner edits touch only the overlay.
    _upsert_role(cursor, organization_id, {
        **changes, "code": code, "uses_time_slots": True, "role_group": None,
    })
    _write_override(cursor, organization_id, code, changes)
    return code


def update_scheduling_role(cursor, organization_id: int, catalog, code: str, data: Mapping[str, Any]) -> None:
    if not any(row["code"] == code and row.get("uses_time_slots", True) for row in catalog):
        raise SchedulingRoleNotFound("Scheduling role not found.")
    _write_override(cursor, organization_id, code, _validate_fields(data, code, catalog))


def reorder_scheduling_roles(cursor, organization_id: int, catalog, codes) -> None:
    before = [row["code"] for row in catalog if row.get("uses_time_slots", True)]
    if (not isinstance(codes, list) or not all(isinstance(code, str) for code in codes)
            or len(codes) != len(before) or set(codes) != set(before)):
        raise ValueError("Reload Scheduling Role Maintenance and include each scheduling role once.")
    if codes == before:
        return
    # Reuse occupied order positions where possible so moving a scheduling role
    # does not need to touch task order. Widen ties into strictly increasing ranks.
    order = _MIN_ORDER - 1
    by_code = {row["code"]: row["display_order"] for row in catalog}
    for index, (previous, code) in enumerate(zip(before, codes)):
        order = min(max(by_code[previous], order + 1), _MAX_ORDER - len(codes) + index + 1)
        if order != by_code[code]:
            _write_override(cursor, organization_id, code, {"display_order": order})
