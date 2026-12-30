from datetime import date
from unittest.mock import patch

from backend.supervisor_portal.employee_activity import TASK_DURATION_NOTE, _scan_rows, _task_rows, _task_rows_for_user


def test_scan_rows_keep_only_the_requested_employee():
    payload = {
        "employee_groups": [
            {
                "employee": "Amina Rahman",
                "activities": [
                    {"time_et": "2026-12-28 08:00:00", "bag_id": "B1", "activity_type": "folder", "employee": "Amina Rahman"},
                ],
            },
            {
                "employee": "Luis Ortega",
                "activities": [
                    {"time_et": "2026-12-28 09:00:00", "bag_id": "B2", "activity_type": "sorting", "employee": "Luis Ortega"},
                ],
            },
        ]
    }
    rows = _scan_rows(payload, "Amina Rahman")
    assert [row["bag_id"] for row in rows] == ["B1"]


def test_task_duration_requires_start_and_end():
    rows = _task_rows(
        [
            {
                "assignment_key": "a1",
                "role_label": "Lint",
                "assigned_employees": ["Amina Rahman"],
                "status_label": "Completed",
                "contributions": [{"employee_id": 7, "activity": {"started_at": "2026-12-28 10:00:00", "ended_at": None, "duration_seconds": 600, "timestamp_kind": "work_interval"}}],
            },
            {
                "assignment_key": "a2",
                "role_label": "Washer",
                "assigned_employees": ["Amina Rahman"],
                "status_label": "Completed",
                "contributions": [{"employee_id": 7, "activity": {"started_at": "2026-12-28 11:00:00", "ended_at": "2026-12-28 11:12:00", "duration_seconds": 720, "timestamp_kind": "work_interval"}}],
            },
            {
                "assignment_key": "a3",
                "role_label": "Checklist",
                "assigned_employees": ["Amina Rahman"],
                "status_label": "Completed",
                "contributions": [{"employee_id": 7, "activity": {"started_at": "2026-12-28 12:00:00", "ended_at": "2026-12-28 12:00:00", "timestamp_kind": "checklist_checkoff"}}],
            },
        ],
        7,
        "Amina Rahman",
    )
    assert rows[0]["duration_known"] is False
    assert rows[1]["duration_known"] is True
    assert rows[2]["duration_known"] is False
    assert "verification time" in TASK_DURATION_NOTE


class _UnreadCursor:
    def __init__(self):
        self.unread = False
        self._rows = []

    def execute(self, sql, params=None):
        if self.unread:
            raise RuntimeError("Unread result found")
        self.unread = True
        self._rows = [
            {
                "id": 9,
                "role": "lint_cleaning",
                "status": "completed",
                "started_at": "2026-12-29 10:00:00",
                "ended_at": "2026-12-29 10:12:00",
                "duration_seconds": 720,
            }
        ]

    def fetchall(self):
        self.unread = False
        return list(self._rows)


def test_task_rows_finish_the_query_before_loading_labels():
    cursor = _UnreadCursor()
    with patch("backend.supervisor_portal.employee_activity.table_exists", return_value=True), patch(
        "backend.ta_helpers.table_has_column", return_value=False
    ), patch("backend.cleaning_task_activity._role_catalog", return_value={}), patch(
        "backend.cleaning_task_activity._role_label", return_value="Dryer Lint Cleaning"
    ):
        rows = _task_rows_for_user(cursor, 3, date(2026, 12, 29), 38)
    assert rows[0]["task"] == "Dryer Lint Cleaning"
    assert rows[0]["duration_known"] is True


def test_group_item_rows_are_not_repeated_beside_the_group_task():
    class Cursor:
        def execute(self, sql, params=None):
            self.sql = sql

        def fetchall(self):
            return [
                {"id": 475, "role": "agroup_washer_and_floor_cleaning", "status": "completed", "started_at": "2026-12-30 10:17:44", "ended_at": "2026-12-30 10:27:08", "duration_seconds": 564, "activity_kind": "group"},
                {"id": 477, "role": "washer_cleaning", "status": "approved", "started_at": "2026-12-30 10:26:58", "ended_at": "2026-12-30 10:26:58", "duration_seconds": None, "activity_kind": "group_item", "parent_activity_id": 475},
            ]

    with patch("backend.supervisor_portal.employee_activity.table_exists", return_value=True), patch(
        "backend.ta_helpers.table_has_column", return_value=True
    ), patch("backend.cleaning_task_activity._role_catalog", return_value={}), patch(
        "backend.cleaning_task_activity._role_label", side_effect=lambda role, catalog: role
    ):
        rows = _task_rows_for_user(Cursor(), 3, date(2026, 12, 30), 38)
    assert [row["assignment_key"] for row in rows] == ["activity-475"]
