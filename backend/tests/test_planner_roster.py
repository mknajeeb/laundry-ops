"""Washpro employees stay schedulable without VeeWash payroll or role tracking."""

from backend.operations_planner_v2_store import access_from_row, flags_from_row
from backend.payroll_schedule import operational_employee_can_be_scheduled, planner_adds_unconfigured_worker


def test_missing_planner_flags_leave_the_manager_week_available():
    flags = flags_from_row(None)
    assert flags["manager_pilot"] is True
    assert flags["employee_pilot"] is True
    assert flags["paystub_access"] is False


def test_explicit_planner_flag_off_stays_off():
    flags = flags_from_row({"manager_pilot": 0, "employee_pilot": 0, "paystub_access": 0})
    assert flags["manager_pilot"] is False
    assert flags["employee_pilot"] is False


def test_missing_access_row_opens_the_published_schedule_only():
    access = access_from_row(None)
    assert access == {"schedule_enabled": True, "hours_enabled": False, "paystub_enabled": False}
    closed = access_from_row({"schedule_enabled": 0, "hours_enabled": 0, "paystub_enabled": 0})
    assert closed["schedule_enabled"] is False


def test_unset_washpro_affiliation_still_schedules_an_active_employee():
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["CLOCK"],
        profile_present=True,
        profile_active=True,
    )
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["CHECKOUT"],
        profile_present=False,
    )


def test_administrator_alone_is_not_a_schedulable_employee():
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["ADMIN", "SUPER_ADMIN", "PLATFORM_ADMIN"],
    ) is False
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["OPS"],
    ) is False
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["ADMIN", "EMPLOYEE"],
    ) is True


def test_company_affiliation_rule_stays_in_place_when_the_company_uses_it():
    assert planner_adds_unconfigured_worker(
        eligible=True,
        has_profile=False,
        company_uses_explicit_affiliation=True,
    ) is True
    assert planner_adds_unconfigured_worker(
        eligible=True,
        has_profile=True,
        company_uses_explicit_affiliation=True,
    ) is False
    assert planner_adds_unconfigured_worker(
        eligible=True,
        has_profile=True,
        company_uses_explicit_affiliation=False,
    ) is True


def test_explicit_none_and_non_operational_roles_stay_off_the_roster():
    assert operational_employee_can_be_scheduled(
        business_entity="none",
        role_codes=["CLOCK"],
    ) is False
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["RINSE"],
    ) is False
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["CLOCK"],
        profile_present=True,
        profile_active=False,
    ) is False
    assert operational_employee_can_be_scheduled(
        business_entity=None,
        role_codes=["CLOCK"],
        terminated=True,
    ) is False
