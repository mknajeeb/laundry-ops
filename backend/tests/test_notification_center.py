"""Notification center planning. No provider and no database writes."""

from backend.notification_center import (
    DISPATCH_ENABLED,
    all_employee_ids,
    assert_manager,
    broadcast_key,
    critical_assignees,
    delivery_result,
    dispatch_broadcast,
    group_delivery_events,
    list_broadcast_exclusion_ids,
    normalize_exclusion_ids,
    plan_broadcast,
    readiness_roster,
    reserve_broadcast,
    roster_counts,
    save_broadcast_exclusions,
    usable_groups,
)

ORG = 3


def _person(uid, name, username, active=1, organization_id=ORG):
    return {
        "id": uid,
        "employee_name": name,
        "username": username,
        "active": active,
        "organization_id": organization_id,
    }


def _phone(uid, *, opted_in=1, permission="granted", provider="confirmed", status="active", platform="ios", device_id=None, reason=None, blocked=0):
    return {
        "id": device_id or uid,
        "organization_id": ORG,
        "user_id": uid,
        "platform": platform,
        "status": status,
        "opted_in": opted_in,
        "permission_state": permission,
        "provider_sync": provider,
        "relink_blocked": blocked,
        "revocation_reason": reason,
        "last_verified_at": "2026-12-03 09:00:00",
    }


def test_roster_includes_active_employees_without_phones():
    employees = [
        _person(16, "Francis Arita", "francis"),
        _person(70, "New Hire", "newhire"),
        _person(71, "Former", "former", active=0),
        _person(80, "Other Org", "other", organization_id=9),
    ]
    devices = [_phone(16, provider="unavailable")]
    roster = readiness_roster(
        [row for row in employees if row["organization_id"] == ORG],
        devices,
    )
    by_id = {row["user_id"]: row for row in roster}
    assert 70 in by_id
    assert by_id[70]["readiness"] == "not_registered"
    assert by_id[16]["readiness"] == "verification_pending"
    assert 71 not in by_id
    assert roster_counts(roster)["employees"] == 2
    assert roster_counts(roster)["not_registered"] == 1


def test_readiness_labels_do_not_call_opted_out_revoked():
    rows = readiness_roster(
        [_person(23, "Super Admin", "veetest"), _person(19, "Jennifer Farfan", "jennifer")],
        [
            _phone(23, opted_in=0, provider="invalid", status="revoked", reason="unlinked"),
            _phone(19, opted_in=0, permission="default", provider="unavailable"),
        ],
    )
    by_id = {row["user_id"]: row for row in rows}
    assert by_id[23]["readiness"] == "unlinked"
    assert by_id[23]["readiness_label"] == "Needs attention"
    assert by_id[19]["readiness"] == "opted_out"
    assert by_id[19]["readiness_label"] == "Needs attention"
    assert "settings" not in by_id[19]["action"].lower()
    denied = readiness_roster(
        [_person(18, "Denied Person", "denied")],
        [_phone(18, opted_in=0, permission="denied")],
    )
    assert denied[0]["readiness"] == "permission_required"
    assert denied[0]["readiness_label"] == "Needs attention"
    assert "denied" in denied[0]["action"].lower()
    blocked = readiness_roster(
        [_person(4, "Blocked Person", "blocked")],
        [_phone(4, status="revoked", opted_in=0, reason="admin_revoked", blocked=1)],
    )
    assert blocked[0]["readiness"] == "admin_revoked"
    assert blocked[0]["readiness_label"] == "Blocked"
    counts = roster_counts(rows + blocked)
    assert counts["needs_attention"] == 2
    assert counts["ready"] == 0


def test_broadcast_reaches_only_the_selected_active_employees():
    employees = [
        _person(1, "Ready Person", "ready"),
        _person(2, "No Phone", "nophone"),
        _person(3, "Inactive", "inactive", active=0),
        _person(4, "Device Only", "deviceonly"),
        _person(9, "Outsider", "out", organization_id=9),
    ]
    devices = [
        _phone(1, device_id=11),
        _phone(1, device_id=12, platform="android"),
        _phone(4, device_id=14),
        _phone(9, device_id=19),
    ]
    # Device-only employee is active but not selected. All-employees includes them.
    selected = plan_broadcast(
        organization_id=ORG,
        audience="selected",
        selected_ids=[1, 2, 3, 9],
        group_id=None,
        employees=employees,
        devices=devices,
        groups=[],
        actor_user_id=15,
        title="Break room",
        message="Floor is closed.",
    )
    assert selected["recipient_count"] == 2
    assert {row["user_id"] for row in selected["reachable"]} == {1}
    assert {row["user_id"] for row in selected["unreachable"]} == {2}
    assert selected["target_count"] == 2
    assert selected["dispatch_enabled"] is False
    assert "subscription_id" not in str(selected)

    everyone = plan_broadcast(
        organization_id=ORG,
        audience="all",
        selected_ids=[],
        group_id=None,
        employees=employees,
        devices=devices,
        groups=[],
        actor_user_id=15,
        title="Break room",
        message="Floor is closed.",
    )
    assert {row["user_id"] for row in everyone["reachable"]} == {1, 4}
    assert everyone["unreachable_count"] == 1


def test_groups_expand_to_unique_active_members_and_empty_groups_hide():
    employees = [_person(1, "Ada", "ada"), _person(2, "Bea", "bea"), _person(3, "Inactive", "old", active=0)]
    groups = [
        {"id": 5, "organization_id": ORG, "name": "Leads", "member_ids": [1, 1, 3]},
        {"id": 6, "organization_id": ORG, "name": "Empty", "member_ids": [3]},
        {"id": 7, "organization_id": 9, "name": "Other", "member_ids": [1]},
    ]
    visible = usable_groups(groups, employees, ORG)
    assert [group["id"] for group in visible] == [5]
    assert visible[0]["member_ids"] == [1]
    plan = plan_broadcast(
        organization_id=ORG,
        audience="group",
        selected_ids=[],
        group_id=5,
        employees=employees,
        devices=[_phone(1)],
        groups=groups,
        actor_user_id=15,
        title="Note",
        message="Hello",
    )
    assert plan["recipient_count"] == 1
    assert plan_broadcast(
        organization_id=ORG,
        audience="group",
        selected_ids=[],
        group_id=6,
        employees=employees,
        devices=[],
        groups=groups,
        actor_user_id=15,
        title="Note",
        message="Hello",
    )["error"] == "empty_group"


def test_dispatch_is_disabled_and_retries_do_not_duplicate():
    assert DISPATCH_ENABLED is False
    plan = {"ok": True}
    assert dispatch_broadcast(plan)["error"] == "dispatch_disabled"
    assert dispatch_broadcast(plan)["sent"] == 0
    seen = set()
    key = broadcast_key(ORG, 15, "Note", "Hello", [1, 2, 2])
    assert reserve_broadcast(seen, key)["ok"] is True
    assert reserve_broadcast(seen, key)["error"] == "duplicate"
    try:
        assert_manager(False)
        raise AssertionError("expected manager_required")
    except PermissionError as exc:
        assert str(exc) == "manager_required"


def test_all_employees_drops_saved_exclusions_and_selected_shows_the_override():
    employees = [
        _person(1, "Ready Person", "ready"),
        _person(2, "Consultant", "alliance"),
        _person(4, "Device Only", "deviceonly"),
        _person(9, "Outsider", "out", organization_id=9),
    ]
    devices = [_phone(1, device_id=11), _phone(4, device_id=14)]
    assert normalize_exclusion_ids([1, 2, 4], [2, 9, "nope", 2]) == [2]
    assert all_employee_ids([1, 2, 4], [2]) == [1, 4]
    everyone = plan_broadcast(
        organization_id=ORG,
        audience="all",
        selected_ids=[],
        group_id=None,
        employees=employees,
        devices=devices,
        groups=[],
        actor_user_id=15,
        title="Note",
        message="Hello",
        excluded_ids=[2, 9],
    )
    assert everyone["organization_employee_count"] == 3
    assert everyone["excluded_count"] == 1
    assert everyone["recipient_count"] == 2
    assert {row["user_id"] for row in everyone["included"]} == {1, 4}
    assert everyone["override_count"] == 0
    selected = plan_broadcast(
        organization_id=ORG,
        audience="selected",
        selected_ids=[2],
        group_id=None,
        employees=employees,
        devices=devices,
        groups=[],
        actor_user_id=15,
        title="Note",
        message="Hello",
        excluded_ids=[2],
    )
    assert selected["recipient_count"] == 1
    assert selected["override_count"] == 1
    assert selected["overrides"][0]["username"] == "alliance"
    assert "subscription_id" not in str(selected)


class _ExclusionCursor:
    def __init__(self):
        self.rows = {}
        self._last = []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if text.startswith("DELETE"):
            org = int(params[0])
            self.rows = {key: value for key, value in self.rows.items() if key[0] != org}
        elif text.startswith("INSERT"):
            org, uid, actor, _stamp = params
            self.rows[(int(org), int(uid))] = actor
        elif text.startswith("SELECT"):
            org = int(params[0])
            self._last = [{"user_id": uid} for (row_org, uid) in sorted(self.rows) if row_org == org]

    def fetchall(self):
        return list(self._last)


def test_exclusions_stay_inside_one_organization(monkeypatch):
    monkeypatch.setattr("backend.ta_helpers.table_exists", lambda _cursor, _name: True)
    cursor = _ExclusionCursor()
    saved = save_broadcast_exclusions(cursor, ORG, [2, 9, 2], 15, [1, 2, 4])
    assert saved == [2]
    save_broadcast_exclusions(cursor, 9, [8], 15, [8])
    assert list_broadcast_exclusion_ids(cursor, ORG) == [2]
    assert list_broadcast_exclusion_ids(cursor, 9) == [8]
    assert dispatch_broadcast({"ok": True})["error"] == "dispatch_disabled"


def test_delivery_history_does_not_invent_receipts():
    events = group_delivery_events(
        [
            {"event_key": "lost_found.item_reported", "created_at": "2026-12-03 09:24:01", "user_id": 1, "status": "sent", "employee_name": "Ada"},
            {"event_key": "lost_found.item_reported", "created_at": "2026-12-03 09:24:02", "user_id": 2, "status": "sent", "employee_name": "Bea"},
            {"event_key": "lost_found.item_reported", "created_at": "2026-12-03 09:24:03", "user_id": 3, "status": "no_subscription", "employee_name": "Cam"},
            {"event_key": "lost_found.item_reported", "created_at": "2026-12-03 09:24:04", "user_id": 4, "status": "failed", "employee_name": "Dee"},
        ],
        {"lost_found.item_reported": "Issue reported"},
    )
    assert events[0]["title"] == "Issue reported"
    assert events[0]["accepted"] == 2
    assert events[0]["unavailable"] == 1
    assert events[0]["failed"] == 1
    assert events[0]["confirmed_delivered"] == 0
    assert events[0]["acknowledged"] == 0
    assert delivery_result("sent") == "accepted"
    gaps = critical_assignees(
        [{"user_id": 1, "employee_name": "Ada"}, {"user_id": 3, "employee_name": "Cam"}],
        readiness_roster([_person(1, "Ada", "ada"), _person(3, "Cam", "cam")], [_phone(1, provider="confirmed")]),
    )
    assert [row["user_id"] for row in gaps] == [3]
    named = critical_assignees(
        [
            {"user_id": 9, "employee_name": "Muhammad Najeeb", "event_keys": ["lost_found.item_reported"]},
            {"user_id": 10, "employee_name": "Muhammad Najeeb", "event_keys": ["lost_found.item_reported"]},
            {"user_id": 1, "employee_name": "Ada", "event_keys": ["lost_found.item_reported"]},
        ],
        readiness_roster(
            [_person(9, "Muhammad Najeeb", "muhammad"), _person(10, "Muhammad Najeeb", "veeadmin"), _person(1, "Ada", "ada")],
            [_phone(1, provider="confirmed")],
        ),
        {"lost_found.item_reported": "Issue Reported"},
    )
    assert [row["username"] for row in named] == ["muhammad", "veeadmin"]
    assert named[0]["categories"] == ["Issue Reported"]
    assert named[0]["reachable"] is False
    assert named[0]["readiness_label"] == "Not registered"
