"""Profile saves must not treat a payroll classification label as an unknown permission."""

from backend.washpro_roles import permission_role_ids, role_codes_from_rows

SYSTEM = {
    "id": 7,
    "code": "SYSTEM",
    "name": "System user (not on payroll)",
    "organization_id": 0,
}
CLOCK = {"id": 4, "code": "CLOCK", "name": "Clock", "organization_id": 3}


def test_system_user_label_resolves_to_the_existing_permission():
    ids, missing = permission_role_ids(
        [SYSTEM, CLOCK],
        ["SYSTEM", "SYSTEM USER (NOT ON PAYROLL)"],
    )
    assert missing is None
    assert ids == [7]


def test_classification_label_alone_does_not_invent_a_second_role():
    ids, missing = permission_role_ids([SYSTEM], ["System user (not on payroll)"])
    assert missing is None
    assert ids == [7]


def test_unknown_permission_is_rejected_without_matching_a_payroll_label():
    ids, missing = permission_role_ids([SYSTEM, CLOCK], ["W-2", "CLOCK"])
    assert ids is None
    assert missing == ["W-2"]


def test_tenant_permission_wins_when_it_is_listed_first():
    tenant = {"id": 19, "code": "SYSTEM", "name": "System user (not on payroll)", "organization_id": 3}
    ids, missing = permission_role_ids([tenant, SYSTEM], ["SYSTEM USER (NOT ON PAYROLL)"])
    assert missing is None
    assert ids == [19]


def test_loaded_roles_are_permission_codes_not_labels():
    assert role_codes_from_rows(
        [
            {"code": "SYSTEM", "name": "System user (not on payroll)"},
            {"code": "CLOCK", "name": "Clock"},
        ]
    ) == ["SYSTEM", "CLOCK"]
