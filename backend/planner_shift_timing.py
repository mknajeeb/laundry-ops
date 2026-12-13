"""Role and break clocks are local to the shift's ET business day."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from backend.daily_shift_roster import parse_time_value

DAY_MINUTES = 24 * 60


def wall_minutes(value: Any) -> int | None:
    clock = parse_time_value(value)
    return clock.hour * 60 + clock.minute if clock is not None else None


def clock_on_shift(clock: int, origin: int) -> int:
    """A clock earlier than the shift's start belongs to the following calendar day."""
    return origin + (clock - origin) % DAY_MINUTES


def place_interval(start: int, end: int, origin: int) -> tuple[int, int]:
    placed = clock_on_shift(start, origin)
    return placed, placed + ((end - start) % DAY_MINUTES or DAY_MINUTES)


def role_has_flexible_end(item: Mapping[str, Any], *, legacy_open_shift: bool = False) -> bool:
    explicit = item.get("flexible_end")
    if explicit is not None:
        return explicit in (True, 1, "1", "true", "True")
    # Older start-only shifts stored the final segment with a null end and no flag.
    return legacy_open_shift and bool(item.get("start_time")) and item.get("end_time") in (None, "")


@dataclass(frozen=True)
class RoleWindow:
    index: int
    start: int
    end: int | None
    flexible: bool


def role_windows(
    assignments: Sequence[Mapping[str, Any]], shift_start: Any, shift_end: Any,
) -> tuple[list[RoleWindow], int | None]:
    origin = wall_minutes(shift_start)
    if origin is None:
        return [], None
    end_clock = wall_minutes(shift_end)
    shift_boundary = place_interval(origin, end_clock, origin)[1] if end_clock is not None else None
    windows = []
    for index, item in enumerate(assignments):
        if item.get("full_shift") is True:
            continue
        start = wall_minutes(item.get("start_time"))
        if start is None:
            continue
        flexible = role_has_flexible_end(item, legacy_open_shift=shift_end is None)
        end = None if flexible else wall_minutes(item.get("end_time"))
        if flexible or end is not None:
            windows.append((clock_on_shift(start, origin), index, start, end, flexible))
    windows.sort()
    result = []
    for position, (start, index, clock, end, flexible) in enumerate(windows):
        if flexible:
            effective = windows[position + 1][0] if position + 1 < len(windows) else shift_boundary
        else:
            effective = place_interval(clock, end, origin)[1]
        result.append(RoleWindow(index, start, effective, flexible))
    return result, shift_boundary


def role_windows_error(
    assignments: Sequence[Mapping[str, Any]], shift_start: Any, shift_end: Any,
    *, allow_parallel_fixed: bool = False,
) -> str | None:
    windows, boundary = role_windows(assignments, shift_start, shift_end)
    origin = wall_minutes(shift_start)
    if origin is None:
        return None
    limit = boundary if boundary is not None else origin + DAY_MINUTES
    for position, window in enumerate(windows):
        if window.start >= limit or (window.end is not None and window.end > limit):
            return "role segments must be within the shift"
        if window.start == window.end:
            return "role segments overlap"
        for earlier in windows[:position]:
            if earlier.end is not None and earlier.end <= window.start:
                continue
            same_role = assignments[earlier.index]["role"] == assignments[window.index]["role"]
            if same_role or not allow_parallel_fixed or earlier.flexible or window.flexible:
                return "role segments overlap"
    return None


def role_assignments_with_effective_ends(
    assignments: Sequence[Mapping[str, Any]], shift_start: Any, shift_end: Any,
) -> list[dict[str, Any]]:
    """Expose derived ends without turning them into saved clocks or confirmed shift hours."""
    windows, _ = role_windows(assignments, shift_start, shift_end)
    effective = {window.index: window.end for window in windows if window.flexible}
    out = []
    for index, item in enumerate(assignments):
        row = dict(item)
        row.pop("effective_end_time", None)
        if index in effective:
            end = effective[index]
            row.update(
                end_time=None,
                flexible_end=True,
                effective_end_time=None if end is None else f"{end // 60 % 24:02d}:{end % 60:02d}",
            )
        out.append(row)
    return out
