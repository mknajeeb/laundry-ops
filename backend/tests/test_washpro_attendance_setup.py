import pytest

from backend import attendance_role_customers
from backend.scripts import washpro_attendance_setup as setup


def test_setup_reuses_identifiers_and_removes_legacy_options_without_deleting_rows():
    snapshot = {table: [] for table in setup.FIELDS}
    snapshot[setup.CATEGORIES] = [
        {"id": 8, "code": "RINSE_WF", "active": 1, "name": "Rinse WF", "sort_order": 0,
         "picker_group": None, "picker_logo_url": None},
        {"id": 9, "code": "DHS", "active": 1, "name": "DHS", "sort_order": 1,
         "picker_group": None, "picker_logo_url": None},
    ]
    snapshot[setup.ROLES] = [
        {"id": 18, "code": "OPERATOR", "name": "Operator", "active": 1, "picker_label": None},
        {"id": 19, "code": "SORT", "name": "Sort", "active": 1, "picker_label": None},
        {"id": 20, "code": "FOLDER", "name": "Folder", "active": 1, "picker_label": None},
    ]
    snapshot[setup.ASSIGNMENTS] = [
        {"id": 24, "category_id": 8, "role_id": 18, "active": 1, "sort_order": 0},
        {"id": 25, "category_id": 8, "role_id": 19, "active": 1, "sort_order": 1},
    ]
    plan = setup.build_plan(snapshot)
    assert next(op for op in plan if op["table"] == setup.ASSIGNMENTS and op["id"] == 25)["after"] == {"active": 0}
    assert next(op for op in plan if op["table"] == setup.ROLES and op["id"] == 18)["after"] == {"picker_label": "Wash-Dry"}
    assert not any(op["table"] == setup.ROLES and op["id"] == 19 for op in plan)
    assert len([op for op in plan if op["table"] == setup.LINKS]) == 6
    assert all(op["after"]["category_id"] == f"{setup.CATEGORIES}:WASHPRO"
               for op in plan if op["table"] == setup.LINKS)
    assert next(op for op in plan if op["table"] == setup.CATEGORIES and op["id"] == 9)["after"] == {"active": 0}


def test_setup_refuses_ambiguous_role_identity():
    snapshot = {table: [] for table in setup.FIELDS}
    snapshot[setup.ROLES] = [{"code": "OPERATOR"}, {"code": "WASH_DRY"}]
    with pytest.raises(ValueError, match="Multiple matches"):
        setup.build_plan(snapshot)


@pytest.mark.parametrize("org", [1, 3])
def test_removed_customer_does_not_stick_in_cached_selection_tree(monkeypatch, org):
    tree = [{"id": 8, "roles": [{"role_id": 18}]}]
    grouped = {18: [{"id": 9, "category_id": 8, "name": "Customer"}]}
    monkeypatch.setattr(attendance_role_customers, "customers_by_role", lambda cur, org_id: grouped)
    with_customer = attendance_role_customers.attach_customers_to_tree(None, org, tree)
    assert with_customer[0]["roles"][0]["customers"][0]["id"] == 9
    grouped.clear()
    without_customer = attendance_role_customers.attach_customers_to_tree(None, org, tree)
    assert without_customer == [{"id": 8, "roles": [{"role_id": 18}]}]
