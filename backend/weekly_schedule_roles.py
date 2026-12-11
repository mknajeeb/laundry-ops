"""Operational weekly-schedule roles (org-scoped settings over built-in role codes).

These are job assignments on the planned schedule (Sort, Lint Cleaning, Self Service, …).
They are intentionally separate from account permission roles (``roles`` / ``user_roles``):
nothing here grants or checks access.

Built-in roles need no seeding — a row is written only when an org edits one.
Custom roles always use a ``custom_`` code so stored entries stay parseable without a DB hit.
Roles are never deleted; deactivating hides them from new assignments while existing
schedule rows keep their code and continue to display.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from backend.planned_weekly_schedule import (
    CUSTOM_ROLE_PREFIX,
    HOUR_TRACKED_ROLES,
    is_schedule_role_code,
)
from backend.ta_helpers import invalidate_schema_cache, table_exists

ROLE_NAME_MAX = 64
REMARKS_MAX = 255

ROLE_GROUPS: tuple[tuple[str, str], ...] = (
    # First four mirror ta_task_categories codes used by attendance.
    ("RINSE_WF", "Rinse WF"),
    ("RINSE_HD", "Rinse HD"),
    ("DROP_OFF", "Drop Off"),
    ("DHS", "DHS"),
    ("SELF_SERVICE", "Self Service"),
    ("CLEANING", "Cleaning"),
)
ROLE_GROUP_CODES = frozenset(code for code, _ in ROLE_GROUPS)

BUILTIN_ROLE_DEFAULTS: tuple[dict[str, Any], ...] = (
    {"code": "wash", "name": "Wash", "role_group": "RINSE_WF", "display_order": 10},
    {"code": "sort", "name": "Sort", "role_group": "RINSE_WF", "display_order": 20},
    {"code": "weigher", "name": "Weigher", "role_group": "RINSE_WF", "display_order": 30},
    {"code": "dry", "name": "Dry", "role_group": "RINSE_WF", "display_order": 35},
    {"code": "fold", "name": "Fold", "role_group": "RINSE_WF", "display_order": 40},
    {"code": "post_weigh", "name": "Post-Weigh", "role_group": "RINSE_WF", "display_order": 45},
    {"code": "pt_washer", "name": "PT Washer", "role_group": "RINSE_WF", "display_order": 50},
    {"code": "pt_sorter", "name": "PT Sorter", "role_group": "RINSE_WF", "display_order": 60},
    {"code": "pt_folder", "name": "PT Folder", "role_group": "RINSE_WF", "display_order": 70},
    {"code": "hd_operator", "name": "HD Operator", "role_group": "RINSE_HD", "display_order": 80},
    {"code": "hd_folder", "name": "HD Folder", "role_group": "RINSE_HD", "display_order": 90},
    {"code": "non_rinse_folder", "name": "Non-Rinse Folder", "role_group": "DROP_OFF", "display_order": 100},
    {"code": "attendant", "name": "Attendant", "role_group": "SELF_SERVICE", "display_order": 110},
    {
        "code": "lint_cleaning",
        "name": "Lint Cleaning",
        "role_group": "CLEANING",
        "display_order": 120,
        "uses_time_slots": False,
        "remarks_enabled": True,
    },
    {
        "code": "floor_cleaning",
        "name": "Floor Cleaning",
        "role_group": "CLEANING",
        "display_order": 130,
        "uses_time_slots": False,
        "remarks_enabled": True,
    },
    {
        "code": "washer_cleaning",
        "name": "Washer Cleaning",
        "role_group": "CLEANING",
        "display_order": 140,
        "uses_time_slots": False,
        "remarks_enabled": True,
    },
    {
        "code": "drop_off_customer",
        "name": "Drop Off Customer",
        "role_group": "DROP_OFF",
        "display_order": 150,
        "uses_time_slots": False,
        "remarks_enabled": True,
    },
    {
        "code": "self_service",
        "name": "Self Service",
        "role_group": "SELF_SERVICE",
        "display_order": 160,
        "uses_time_slots": False,
        "remarks_enabled": True,
    },
)
BUILTIN_ROLE_CODES = frozenset(r["code"] for r in BUILTIN_ROLE_DEFAULTS)
PREFERRED_SHORT_CODES = {
    "wash": "WSH",
    "sort": "SRT",
    "weigher": "WGH",
    "dry": "DRY",
    "fold": "FLD",
    "post_weigh": "PWG",
    "pt_washer": "PTW",
    "pt_sorter": "PTS",
    "pt_folder": "PTF",
    "hd_operator": "HDO",
    "hd_folder": "HDF",
    "non_rinse_folder": "NRF",
    "attendant": "ATD",
    "lint_cleaning": "LNT",
    "floor_cleaning": "FLR",
    "washer_cleaning": "WCL",
    "drop_off_customer": "DRP",
    "self_service": "SSV",
}
CLEANING_TASK_CODES = frozenset({"lint_cleaning", "floor_cleaning", "washer_cleaning"})
DEFAULT_ROLE_GROUP = "RINSE_WF"
KIND_ROLE = "role"
KIND_TASK = "task"

_CUSTOM_SLUG_MAX = 24


def ensure_weekly_schedule_roles_table(cursor) -> None:
    if table_exists(cursor, "weekly_schedule_roles"):
        return
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS weekly_schedule_roles (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          code VARCHAR(40) NOT NULL,
          name VARCHAR(64) NOT NULL,
          role_group VARCHAR(32) NULL DEFAULT NULL,
          display_order INT NOT NULL DEFAULT 0,
          active TINYINT(1) NOT NULL DEFAULT 1,
          uses_time_slots TINYINT(1) NOT NULL DEFAULT 1,
          remarks_enabled TINYINT(1) NOT NULL DEFAULT 0,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          updated_at TIMESTAMP NULL ON UPDATE CURRENT_TIMESTAMP,
          UNIQUE KEY uq_wsr_org_code (organization_id, code),
          INDEX idx_wsr_org_order (organization_id, display_order)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    invalidate_schema_cache()


def _builtin_default(code: str) -> dict[str, Any] | None:
    for item in BUILTIN_ROLE_DEFAULTS:
        if item["code"] == code:
            return item
    return None


def normalize_short_code(raw: Any) -> str | None:
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw or "")).upper()
    if len(text) != 3:
        return None
    return text


def propose_short_code(code: str, name: str, taken: set[str]) -> str:
    """A unique three-character proposal. Stored codes win; this fills blanks only."""
    folded = str(name or "").casefold()
    seed = "VFD" if "veewash" in folded and "folder" in folded else ""
    if not seed:
        seed = PREFERRED_SHORT_CODES.get(str(code or "").strip().lower(), "")
    if not seed:
        words = re.findall(r"[A-Za-z0-9]+", str(name or code or "role")) or ["ROL"]
        seed = f"{''.join(word[0] for word in words)}{words[0]}".upper()
    seed = re.sub(r"[^A-Z0-9]", "X", seed).ljust(3, "X")[:3]
    if seed not in taken:
        return seed
    for mark in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        nxt = f"{seed[:2]}{mark}"
        if nxt not in taken:
            return nxt
    return seed


def assign_short_codes(catalog: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    taken: set[str] = set()
    out: list[dict[str, Any]] = []
    for role in catalog:
        row = dict(role)
        stored = normalize_short_code(row.get("short_code"))
        if stored and stored not in taken:
            row["short_code"] = stored
        else:
            row["short_code"] = propose_short_code(str(row.get("code") or ""), str(row.get("name") or ""), taken)
        taken.add(row["short_code"])
        out.append(row)
    return out


def _role_record(base: Mapping[str, Any], *, builtin: bool, company_defined: bool = False) -> dict[str, Any]:
    code = str(base["code"])
    timed = bool(base.get("uses_time_slots", True))
    return {
        "code": code,
        "name": str(base.get("name") or code),
        "short_code": normalize_short_code(base.get("short_code")),
        "kind": KIND_ROLE if timed else KIND_TASK,
        "role_group": base.get("role_group") or None,
        "display_order": int(base.get("display_order") or 0),
        "active": bool(base.get("active", True)),
        "uses_time_slots": timed,
        # Tasks always carry instructions.
        "remarks_enabled": bool(base.get("remarks_enabled", False)) or not timed,
        "builtin": builtin,
        "company_defined": bool(company_defined),
        "hour_tracked": code in HOUR_TRACKED_ROLES,
    }


def is_task_role(role: str, catalog: Mapping[str, Mapping[str, Any]]) -> bool:
    info = catalog.get(role)
    return bool(info) and not info.get("uses_time_slots", True)


GROUPS_TABLE = "weekly_schedule_role_groups"
GROUP_LABEL_MAX = 64
_GROUP_CODE_MAX = 32
CUSTOM_GROUP_PREFIX = "G_"


def ensure_role_groups_table(cursor) -> None:
    if table_exists(cursor, GROUPS_TABLE):
        return
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {GROUPS_TABLE} (
          id INT AUTO_INCREMENT PRIMARY KEY,
          organization_id INT NOT NULL,
          code VARCHAR(32) NOT NULL,
          label VARCHAR(64) NOT NULL,
          display_order INT NOT NULL DEFAULT 0,
          active TINYINT(1) NOT NULL DEFAULT 1,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          updated_at TIMESTAMP NULL ON UPDATE CURRENT_TIMESTAMP,
          UNIQUE KEY uq_wsrg_org_code (organization_id, code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    invalidate_schema_cache()


def _builtin_groups() -> dict[str, dict[str, Any]]:
    return {
        code: {"code": code, "label": label, "display_order": (i + 1) * 10, "active": True, "builtin": True}
        for i, (code, label) in enumerate(ROLE_GROUPS)
    }


def list_role_groups(cursor, organization_id: int) -> list[dict[str, Any]]:
    """Built-in groups overlaid with org edits, plus org-created groups, in display order.

    Roles store the group ``code``; renaming changes only the label, so assignments never move.
    """
    by_code = _builtin_groups()
    ensure_role_groups_table(cursor)
    cursor.execute(
        f"SELECT code, label, display_order, active FROM {GROUPS_TABLE} WHERE organization_id = %s",
        (int(organization_id),),
    )
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict) or not row.get("code"):
            continue
        code = str(row["code"]).strip().upper()
        by_code[code] = {
            "code": code,
            "label": str(row.get("label") or code),
            "display_order": int(row.get("display_order") or 0),
            "active": bool(row.get("active", True)),
            "builtin": code in ROLE_GROUP_CODES,
        }
    return sorted(by_code.values(), key=lambda g: (g["display_order"], g["label"].casefold()))


def role_groups_payload(cursor=None, organization_id: int | None = None) -> list[dict[str, Any]]:
    if cursor is None or organization_id is None:
        return sorted(_builtin_groups().values(), key=lambda g: g["display_order"])
    return list_role_groups(cursor, organization_id)


def _upsert_group(cursor, organization_id: int, group: Mapping[str, Any]) -> None:
    ensure_role_groups_table(cursor)
    cursor.execute(
        f"""
        INSERT INTO {GROUPS_TABLE} (organization_id, code, label, display_order, active)
        VALUES (%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE label=VALUES(label), display_order=VALUES(display_order), active=VALUES(active)
        """,
        (
            int(organization_id),
            group["code"],
            group["label"],
            int(group.get("display_order") or 0),
            1 if group.get("active", True) else 0,
        ),
    )


def _validate_group_fields(
    data: Mapping[str, Any],
    current: Mapping[str, Any],
    groups: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    out = dict(current)
    if "label" in data or "name" in data:
        label = " ".join(str(data.get("label", data.get("name")) or "").split())
        if not label:
            return None, "group name is required"
        if len(label) > GROUP_LABEL_MAX:
            return None, f"group name must be at most {GROUP_LABEL_MAX} characters"
        if any(g["code"] != current.get("code") and g["label"].casefold() == label.casefold() for g in groups):
            return None, f"a group named {label} already exists"
        out["label"] = label
    if "display_order" in data:
        try:
            out["display_order"] = int(data.get("display_order"))
        except (TypeError, ValueError):
            return None, "display_order must be an integer"
    if "active" in data:
        out["active"] = _parse_bool(data.get("active"), bool(out.get("active", True)))
    return out, None


def create_role_group(cursor, organization_id: int, data: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    groups = list_role_groups(cursor, organization_id)
    base = {
        "code": "",
        "label": "",
        "display_order": max((g["display_order"] for g in groups), default=0) + 10,
        "active": True,
    }
    if not str(data.get("label", data.get("name")) or "").strip():
        return None, "group name is required"
    group, err = _validate_group_fields(data, base, groups)
    if err or group is None:
        return None, err
    slug = re.sub(r"[^A-Z0-9]+", "_", group["label"].upper()).strip("_") or "GROUP"
    room = _GROUP_CODE_MAX - len(CUSTOM_GROUP_PREFIX)
    taken = {g["code"] for g in groups}
    code, n = f"{CUSTOM_GROUP_PREFIX}{slug[:room]}", 2
    while code in taken:
        suffix = f"_{n}"
        code = f"{CUSTOM_GROUP_PREFIX}{slug[: room - len(suffix)]}{suffix}"
        n += 1
    group["code"] = code
    _upsert_group(cursor, organization_id, group)
    return {**group, "builtin": False}, None


def update_role_group(
    cursor, organization_id: int, code: str, data: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    groups = list_role_groups(cursor, organization_id)
    key = str(code or "").strip().upper()
    current = next((g for g in groups if g["code"] == key), None)
    if not current:
        return None, "group not found"
    group, err = _validate_group_fields(data, current, groups)
    if err or group is None:
        return None, err
    _upsert_group(cursor, organization_id, group)
    return group, None


def reorder_role_groups(cursor, organization_id: int, codes: Sequence[str]) -> str | None:
    groups = {g["code"]: g for g in list_role_groups(cursor, organization_id)}
    ordered = [str(c or "").strip().upper() for c in codes or []]
    if not ordered or any(c not in groups for c in ordered) or len(set(ordered)) != len(ordered):
        return "codes must list existing groups once each"
    rest = [c for c in groups if c not in ordered]
    for i, code in enumerate(ordered + rest):
        _upsert_group(cursor, organization_id, {**groups[code], "display_order": (i + 1) * 10})
    return None


def _has_short_code_column(cursor) -> bool:
    """True when the explicit short_code migration has been applied. Never alters the table."""
    cursor.execute("SHOW COLUMNS FROM weekly_schedule_roles LIKE 'short_code'")
    return cursor.fetchone() is not None


def list_role_catalog(cursor, organization_id: int) -> list[dict[str, Any]]:
    """Built-in defaults overlaid with org overrides, plus org custom roles, in display order."""
    by_code: dict[str, dict[str, Any]] = {
        item["code"]: _role_record(item, builtin=True) for item in BUILTIN_ROLE_DEFAULTS
    }
    ensure_weekly_schedule_roles_table(cursor)
    columns = "code, name, role_group, display_order, active, uses_time_slots, remarks_enabled"
    if _has_short_code_column(cursor):
        columns = f"{columns}, short_code"
    cursor.execute(
        f"""
        SELECT {columns}
        FROM weekly_schedule_roles
        WHERE organization_id = %s
        """,
        (int(organization_id),),
    )
    for row in cursor.fetchall() or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip().lower()
        if not code or not is_schedule_role_code(code):
            continue
        builtin = code in BUILTIN_ROLE_CODES
        # Timed custom roles require custom_ prefix; untimed task definitions may use any
        # valid code (Task Management upserts) and must remain assignable/listable.
        uses_time_slots = bool(row.get("uses_time_slots", True))
        if not builtin and not code.startswith(CUSTOM_ROLE_PREFIX) and uses_time_slots:
            continue
        by_code[code] = _role_record({**row, "code": code}, builtin=builtin, company_defined=True)
    ordered = sorted(by_code.values(), key=lambda r: (r["display_order"], r["name"].casefold()))
    return assign_short_codes(ordered)


def default_role_catalog() -> list[dict[str, Any]]:
    return assign_short_codes([_role_record(item, builtin=True) for item in BUILTIN_ROLE_DEFAULTS])


def catalog_index(catalog: Sequence[Mapping[str, Any]] | None) -> dict[str, dict[str, Any]]:
    rows = catalog if catalog is not None else default_role_catalog()
    return {str(r["code"]): dict(r) for r in rows}


def role_assignment_error(
    role: str,
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    timed: bool,
    already_assigned: bool = False,
) -> str | None:
    """Why ``role`` cannot be used for a new timed shift / daily responsibility (None = OK).

    ``already_assigned`` keeps existing rows editable after the role is deactivated or its
    time-slot setting changes, so settings never invalidate historical schedules.
    """
    info = catalog.get(role)
    if not info:
        return f"unknown schedule role: {role}"
    if already_assigned:
        return None
    if not info.get("active", True):
        return f"{info.get('name') or role} is inactive"
    if timed and not info.get("uses_time_slots", True):
        return f"{info.get('name') or role} is a task (assigned by day, without times)"
    if not timed and info.get("uses_time_slots", True):
        return f"{info.get('name') or role} is a role and requires start and end times"
    return None


def normalize_remarks(raw: Any) -> str | None:
    if raw is None:
        return None
    text = " ".join(str(raw).split())
    if not text:
        return None
    return text[:REMARKS_MAX]


def accept_remarks(
    role: str,
    remarks: str | None,
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    existing: set[str] | None = None,
) -> str | None:
    """Keep remarks for tasks and remarks-enabled roles, or when unchanged from the stored value."""
    if not remarks:
        return None
    info = catalog.get(role) or {}
    if info.get("remarks_enabled") or not info.get("uses_time_slots", True):
        return remarks
    if existing and remarks in existing:
        return remarks
    return None


def _parse_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _validate_role_fields(
    data: Mapping[str, Any],
    current: Mapping[str, Any],
    catalog: Sequence[Mapping[str, Any]],
    groups: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    out = dict(current)
    if "name" in data:
        name = " ".join(str(data.get("name") or "").split())
        if not name:
            return None, "name is required"
        if len(name) > ROLE_NAME_MAX:
            return None, f"name must be at most {ROLE_NAME_MAX} characters"
        clash = next(
            (
                r
                for r in catalog
                if r["code"] != current.get("code") and str(r["name"]).casefold() == name.casefold()
            ),
            None,
        )
        if clash:
            return None, f"a role or task named {name} already exists"
        out["name"] = name
    if "kind" in data:
        kind = str(data.get("kind") or "").strip().lower()
        if kind not in {KIND_ROLE, KIND_TASK}:
            return None, "kind must be role or task"
        out["uses_time_slots"] = kind == KIND_ROLE
        if kind == KIND_TASK:
            out["remarks_enabled"] = True
    if "role_group" in data:
        raw_group = str(data.get("role_group") or "").strip().upper()
        known = {g["code"]: g for g in (groups if groups is not None else role_groups_payload())}
        if raw_group and raw_group not in known:
            return None, f"unknown group: {raw_group}"
        if raw_group and raw_group != current.get("role_group") and not known[raw_group].get("active", True):
            return None, f"{known[raw_group]['label']} is an inactive group"
        out["role_group"] = raw_group or None
    if "display_order" in data:
        try:
            out["display_order"] = int(data.get("display_order"))
        except (TypeError, ValueError):
            return None, "display_order must be an integer"
    if "short_code" in data:
        short = normalize_short_code(data.get("short_code"))
        if not short:
            return None, "role code must be three letters or digits"
        clash = next(
            (
                r
                for r in catalog
                if r.get("code") != current.get("code") and normalize_short_code(r.get("short_code")) == short
            ),
            None,
        )
        if clash:
            return None, f"{short} is already used by {clash.get('name') or clash.get('code')}"
        out["short_code"] = short
    for key in ("active", "uses_time_slots", "remarks_enabled"):
        if key in data and not (key != "active" and "kind" in data):
            out[key] = _parse_bool(data.get(key), bool(out.get(key)))
    if not out.get("uses_time_slots", True):
        out["remarks_enabled"] = True
    return out, None


def _upsert_role(cursor, organization_id: int, role: Mapping[str, Any]) -> None:
    ensure_weekly_schedule_roles_table(cursor)
    values = [
        int(organization_id),
        role["code"],
        role["name"],
        role.get("role_group"),
        int(role.get("display_order") or 0),
        1 if role.get("active", True) else 0,
        1 if role.get("uses_time_slots", True) else 0,
        1 if role.get("remarks_enabled") else 0,
    ]
    if _has_short_code_column(cursor):
        cursor.execute(
            """
            INSERT INTO weekly_schedule_roles (
                organization_id, code, name, role_group, display_order,
                active, uses_time_slots, remarks_enabled, short_code
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE
                name=VALUES(name),
                role_group=VALUES(role_group),
                display_order=VALUES(display_order),
                active=VALUES(active),
                uses_time_slots=VALUES(uses_time_slots),
                remarks_enabled=VALUES(remarks_enabled),
                short_code=VALUES(short_code)
            """,
            (*values, normalize_short_code(role.get("short_code"))),
        )
        return
    cursor.execute(
        """
        INSERT INTO weekly_schedule_roles (
            organization_id, code, name, role_group, display_order,
            active, uses_time_slots, remarks_enabled
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
            name=VALUES(name),
            role_group=VALUES(role_group),
            display_order=VALUES(display_order),
            active=VALUES(active),
            uses_time_slots=VALUES(uses_time_slots),
            remarks_enabled=VALUES(remarks_enabled)
        """,
        tuple(values),
    )


def _custom_code_for_name(name: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:_CUSTOM_SLUG_MAX] or "role"
    code = f"{CUSTOM_ROLE_PREFIX}{slug}"
    n = 2
    while code in taken:
        suffix = f"_{n}"
        code = f"{CUSTOM_ROLE_PREFIX}{slug[: _CUSTOM_SLUG_MAX - len(suffix)]}{suffix}"
        n += 1
    return code


def create_role(
    cursor,
    organization_id: int,
    data: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    catalog = list_role_catalog(cursor, organization_id)
    if not str(data.get("name") or "").strip():
        return None, "name is required"
    next_order = max((int(r["display_order"]) for r in catalog), default=0) + 10
    base = {
        "code": "",
        "name": "",
        "role_group": DEFAULT_ROLE_GROUP,
        "display_order": next_order,
        "active": True,
        "uses_time_slots": True,
        "remarks_enabled": False,
    }
    role, err = _validate_role_fields(data, base, catalog, list_role_groups(cursor, organization_id))
    if err or role is None:
        return None, err
    role["code"] = _custom_code_for_name(role["name"], {r["code"] for r in catalog})
    if not role.get("short_code"):
        taken = {str(r.get("short_code")) for r in catalog if r.get("short_code")}
        role["short_code"] = propose_short_code(role["code"], role["name"], taken)
    _upsert_role(cursor, organization_id, role)
    return _role_record(role, builtin=False), None


def update_role(
    cursor,
    organization_id: int,
    code: str,
    data: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    catalog = list_role_catalog(cursor, organization_id)
    key = str(code or "").strip().lower()
    current = next((r for r in catalog if r["code"] == key), None)
    if not current:
        return None, "schedule role not found"
    role, err = _validate_role_fields(data, current, catalog, list_role_groups(cursor, organization_id))
    if err or role is None:
        return None, err
    if "short_code" in data and not _has_short_code_column(cursor):
        return None, "Apply the role code migration before saving a role code"
    _upsert_role(cursor, organization_id, role)
    return _role_record(role, builtin=bool(_builtin_default(key))), None
