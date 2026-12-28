from backend.rinse_partner_access import (
    rinse_partner_may_read_performance,
    rinse_partner_performance_enabled,
)
from backend.rinse_dashboard_routes import _can_read_rinse_dashboard


def test_restore_flag_is_explicit_and_currently_off():
    assert rinse_partner_performance_enabled() is False


def test_management_keeps_dashboard_reads_while_rinse_partners_are_gated():
    assert rinse_partner_may_read_performance({"roles": ["ADMIN"]})
    assert rinse_partner_may_read_performance({"roles": ["OPS"]})
    assert rinse_partner_may_read_performance({"roles": ["MANAGER"]})
    assert rinse_partner_may_read_performance({"roles": ["ADMIN", "RINSE"]})
    assert not rinse_partner_may_read_performance({"roles": ["RINSE"]})
    assert not rinse_partner_may_read_performance({"roles": ["CHECKOUT"]})
    assert _can_read_rinse_dashboard({"roles": ["ADMIN"]})
    assert not _can_read_rinse_dashboard({"roles": ["RINSE"]})
    assert not _can_read_rinse_dashboard({"roles": ["CHECKOUT"]})
