import pytest

from Backend.application.options.option_buyer_limits import OptionBuyerLimits, check_live_budget


@pytest.mark.parametrize("ask,existing,pending,eligible", [
    (50, 11000, 750, True),
    (50, 11000, 751, False),
    (0, 0, 0, False),
    (250, 0, 0, False),
])
def test_absolute_cap_even_with_relaxed_policy(ask, existing, pending, eligible):
    result = check_live_budget(
        ask=ask, lot_size=65, lots=1,
        existing_open_premium_rupees=existing,
        pending_reserved_premium_rupees=pending,
        limits=OptionBuyerLimits(live_enabled=True, live_max_total_exposure_rupees=100000),
    )
    assert result["eligible"] is eligible


def test_default_policy_never_authorizes_live():
    result = check_live_budget(
        ask=50, lot_size=65, lots=1, existing_open_premium_rupees=0,
    )
    assert not result["eligible"]
    assert "live_execution_disabled" in result["reasons"]


@pytest.mark.parametrize("capital,reserve,expected", [(20000,5000,15000),(10000,5000,5000),(30000,0,15000),(20000,10000,10000),(float("nan"),5000,0)])
def test_planned_capital_policy(capital, reserve, expected):
    result = check_live_budget(ask=50, lot_size=65, lots=1, existing_open_premium_rupees=0,
        limits=OptionBuyerLimits(planned_capital_rupees=capital, minimum_cash_reserve_rupees=reserve))
    assert result["max_exposure_rupees"] == expected
    assert not result["eligible"]
