import pytest

from Backend.infrastructure.market_data.dhan_provider import _extract_quote


@pytest.mark.parametrize("nested", [False, True])
def test_quote_isolated_by_exchange_segment(nested):
    index_quote = {"last_price": 22000}
    equity_quote = {"last_price": 125}
    data = {"IDX_I": {"13": index_quote}, "NSE_EQ": {"13": equity_quote}}
    raw = {"data": {"data": data} if nested else data}
    assert _extract_quote(raw, "13", "IDX_I") == index_quote
    assert _extract_quote(raw, "13", "NSE_EQ") == equity_quote


def test_missing_segment_does_not_fall_back_to_index():
    raw = {"data": {"IDX_I": {"13": {"last_price": 22000}}}}
    assert _extract_quote(raw, "13", "NSE_EQ") == {}


def test_missing_security_does_not_return_another_quote():
    raw = {"data": {"NSE_EQ": {"14": {"last_price": 125}}}}
    assert _extract_quote(raw, "13", "NSE_EQ") == {}
