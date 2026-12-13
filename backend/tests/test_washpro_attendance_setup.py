import pytest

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
