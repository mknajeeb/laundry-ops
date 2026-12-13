"""Project staffing choices without changing the catalog used by saved schedules."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from backend.shift_job_tracking import list_active_selection_tree

# Attendance role identities are not schedule codes. In particular, do not
# translate attendance IDs, customer names, or labels into new schedule codes.
_ATTENDANCE_TO_SCHEDULE = {
    "OPERATOR": ("wash", "Wash-Dry"),
    "WASH_DRY": ("wash", "Wash-Dry"),
    "FOLDER": ("fold", "Fold"),
    "FOLD": ("fold", "Fold"),
    "HANG_DRY": ("hd_operator", "Hang Dry"),
}
_HANG_DRY_CATEGORIES = {"RINSE_HD", "RINSE_HANG_DRY"}


def list_planner_role_choices(
    cursor,
    organization_id: int,
    organization_slug: str | None,
    catalog: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Offer active schedule roles from the company's authoritative configuration.

    VeeWash uses its own weekly-schedule catalog, including operational roles
    with no match in its attendance tree. Washpro opts into built-in schedule
    roles through its active Maintenance assignments; its separately configured
    custom schedule roles still belong to the Planner. Neither source controls
    role selection at clock-in or changes existing shifts.
    """
    timed = [row for row in catalog if row.get("active", True) and row.get("uses_time_slots", True)]
    if str(organization_slug or "").strip().lower() != "washpro":
        return [{"code": row["code"], "name": row["name"]} for row in timed]

    labels = {}
    for category in list_active_selection_tree(cursor, organization_id):
        in_hang_dry = str(category.get("code") or "").upper() in _HANG_DRY_CATEGORIES
        for assignment in category["roles"]:
            mapped = _ATTENDANCE_TO_SCHEDULE.get(str(assignment.get("role_code") or "").upper())
            if not mapped:
                # The legacy tree may still contain Sort or other unrelated
                # definitions. There is intentionally no schedule mapping for them.
                continue
            code, default_label = mapped
            if in_hang_dry != (code == "hd_operator"):
                continue
            name = str(assignment.get("role_name") or "").strip()
            label = str(assignment.get("picker_label") or "").strip()
            if not label:
                label = name if name and name.casefold() not in {"operator", "folder"} else default_label
            labels.setdefault(code, label)

    choices = []
    for row in timed:
        code = row["code"]
        if code in labels:
            choices.append({"code": code, "label": labels[code]})
        elif row.get("company_defined") and not row.get("builtin"):
            choices.append({"code": code, "name": row["name"]})
    return choices
