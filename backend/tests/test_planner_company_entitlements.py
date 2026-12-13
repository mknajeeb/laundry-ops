"""Tasks and Task Review require their own company entitlement.

The proposal is not applied to production. These checks cover both companies.
"""

from backend.tenant_entitlements import effective_company_module, module_key_for_path, with_planner_entitlements

VEEWASH = [
    {"module_key": "dashboard", "enabled": 1},
    {"module_key": "scoreboard", "enabled": 1},
]
WASHPRO = [
    {"module_key": "dashboard", "enabled": 1},
    {"module_key": "scoreboard", "enabled": 0},
]


def test_a_company_with_no_entitlement_rows_does_not_receive_planner_modules():
    assert effective_company_module([], "operations_planner") is False
    assert effective_company_module(None, "tasks") is False
    assert effective_company_module([], "task_review") is False
    session = with_planner_entitlements([], {"dashboard": True, "payroll": True, "people": True})
    assert session["operations_planner"] is False
    assert session["tasks"] is False
    assert session["task_review"] is False
    assert session["dashboard"] is True
    assert session["payroll"] is True


def test_missing_task_keys_do_not_follow_dashboard_for_either_company():
    for rows in (VEEWASH, WASHPRO):
        assert effective_company_module(rows, "operations_planner") is True
        assert effective_company_module(rows, "tasks") is False
        assert effective_company_module(rows, "task_review") is False


def test_an_explicit_row_is_independent_of_dashboard_and_scoreboard():
    washpro_off = WASHPRO + [
        {"module_key": "operations_planner", "enabled": 0}, {"module_key": "tasks", "enabled": 1},
    ]
    veewash_tasks_off = VEEWASH + [{"module_key": "tasks", "enabled": 0}]
    review_on_without_scoreboard = [
        {"module_key": "dashboard", "enabled": 0},
        {"module_key": "scoreboard", "enabled": 0},
        {"module_key": "task_review", "enabled": 1},
    ]
    assert effective_company_module(washpro_off, "operations_planner") is False
    assert effective_company_module(washpro_off, "tasks") is True
    assert effective_company_module(veewash_tasks_off, "tasks") is False
    assert effective_company_module(veewash_tasks_off, "operations_planner") is True
    assert effective_company_module(review_on_without_scoreboard, "task_review") is True
    assert effective_company_module(review_on_without_scoreboard, "operations_planner") is False


def test_one_company_off_does_not_change_the_other_company_map():
    veewash = with_planner_entitlements(
        VEEWASH + [{"module_key": "tasks", "enabled": 1}], {"dashboard": True, "scoreboard": True},
    )
    washpro = with_planner_entitlements(
        WASHPRO + [{"module_key": "tasks", "enabled": 0}],
        {"dashboard": True, "scoreboard": False, "production": False, "finance": False},
    )
    assert veewash["tasks"] is True
    assert washpro["tasks"] is False
    assert washpro["operations_planner"] is True
    assert washpro["scoreboard"] is False
    assert module_key_for_path("/operations-planner/v2/week") == "operations_planner"
    assert module_key_for_path("/api/management/task-dashboard") == "task_review"
    assert module_key_for_path("/api/public/attendance/pin-cleaning-tasks/review") == "task_review"
    assert module_key_for_path("/api/public/attendance/pin-cleaning-tasks/approve") == "task_review"
    assert module_key_for_path("/api/public/attendance/pin-cleaning-tasks/checklist-verify") == "task_review"
    assert module_key_for_path("/api/public/attendance/pin-cleaning-tasks") == "tasks"
