"""Washpro can end a break without assigning an operational role."""

from unittest.mock import MagicMock, patch

from backend.attendance_pin_break import perform_pin_break_resume


def _patches(*, tracking):
    matched = {"id": 66, "first_name": "Test"}
    return (
        patch("backend.attendance_pin_break.payroll_profiles_active", return_value=True),
        patch(
            "backend.attendance_pin_break.fetch_organization_by_slug",
            return_value={"id": 1, "slug": "washpro"},
        ),
        patch("backend.attendance_pin_break.shared_device_attendance_enabled", return_value=True),
        patch("backend.attendance_pin_break.is_rate_limited", return_value=False),
        patch("backend.attendance_pin_break.resolve_user_by_attendance_pin", return_value=matched),
        patch("backend.attendance_pin_break._active_shift", return_value={"id": 900}),
        patch("backend.attendance_pin_break.get_open_break", return_value={"id": 4}),
        patch(
            "backend.attendance_pin_break.is_category_role_tracking_enabled",
            return_value=tracking,
        ),
        patch("backend.attendance_pin_break.record_pin_attempt"),
    )


def test_resume_without_role_tracking_ends_the_break_and_keeps_the_shift():
    conn = MagicMock()
    ended = {"id": 4, "break_end_at": "2026-12-09 18:40:00"}
    patches = _patches(tracking=False)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patch(
        "backend.attendance_pin_break.end_break_on_session",
        return_value=(ended, None),
    ) as end_break:
        body, status = perform_pin_break_resume(
            conn, "washpro", "0000", lambda *_a, **_k: set(), "127.0.0.1"
        )
    assert status == 200
    assert body["ok"] is True
    assert body["on_break"] is False
    assert body["needs_selection"] is False
    assert body["segment"] is None
    assert body["action"] == "break_resume"
    end_break.assert_called_once()
    assert end_break.call_args.kwargs["require_role_when_tracking"] is False
    assert "category_id" not in end_break.call_args.kwargs or end_break.call_args.kwargs.get("category_id") is None


def test_resume_with_role_tracking_still_asks_for_a_role():
    conn = MagicMock()
    tree = [{"id": 1, "name": "Floor", "roles": [{"role_id": 2, "role_name": "Folder"}]}]
    patches = _patches(tracking=True)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patch(
        "backend.shift_job_tracking.seed_default_categories_and_roles"
    ), patch(
        "backend.shift_job_tracking.list_active_selection_tree",
        return_value=tree,
    ), patch(
        "backend.attendance_pin_break.end_break_on_session"
    ) as end_break:
        body, status = perform_pin_break_resume(
            conn, "veewash", "0000", lambda *_a, **_k: set(), "127.0.0.1"
        )
    assert status == 200
    assert body["needs_selection"] is True
    assert body["on_break"] is True
    assert body["selection_tree"] == tree
    end_break.assert_not_called()
