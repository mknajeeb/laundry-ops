"""Planner, Tasks, and Task Review stay available until an explicit company row exists.

The proposal is not applied to production. These checks cover both companies.
"""

from backend.tenant_entitlements import effective_company_module

VEEWASH = [
    {"module_key": "dashboard", "enabled": 1},
    {"module_key": "scoreboard", "enabled": 1},
]
WASHPRO = [
    {"module_key": "dashboard", "enabled": 1},
    {"module_key": "scoreboard", "enabled": 0},
]


def test_missing_planner_keys_follow_dashboard_for_both_companies():
    for rows in (VEEWASH, WASHPRO):
        assert effective_company_module(rows, "operations_planner") is True
        assert effective_company_module(rows, "tasks") is True
        assert effective_company_module(rows, "task_review") is True


def test_an_explicit_row_is_independent_of_dashboard_and_scoreboard():
    washpro_off = WASHPRO + [{"module_key": "operations_planner", "enabled": 0}]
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
