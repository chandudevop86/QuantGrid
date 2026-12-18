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


@pytest.mark.parametrize("symbol,segment,other", [
    ("NIFTY", "IDX_I", "NSE_EQ"),
    ("RELIANCE", "NSE_EQ", "IDX_I"),
])
def test_provider_rejects_wrong_segment_and_invalid_quote_without_marking_fresh(
    monkeypatch, symbol, segment, other,
):
    from types import SimpleNamespace
    from Backend.infrastructure.market_data import dhan_provider as module

    provider = module.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda _: {
        "security_id": "13", "exchange_segment": segment,
    })
    marks = []
    monkeypatch.setattr(provider, "mark_fetch", lambda: marks.append(True) or "test-time")
    response = {"data": {other: {"13": {"last_price": 999}}}}

    def ohlc(**kwargs):
        assert kwargs["securities"] == {segment: [13]}
        return response

    monkeypatch.setattr(module, "dhan_sdk_client", lambda: SimpleNamespace(ohlc_data=ohlc))
    with pytest.raises(module.MarketDataProviderError, match="LTP"):
        provider.get_ltp(symbol)
    assert marks == []

    for invalid in ("nan", "inf", -1, 0, "not-a-price", True):
        response["data"][segment] = {"13": {"last_price": invalid}}
        with pytest.raises(module.MarketDataProviderError, match="LTP"):
            provider.get_ltp(symbol)
        assert marks == []

    response["data"][segment] = {"13": {"last_price": "125.5"}}
    quote = provider.get_ltp(symbol)
    assert quote["price"] == quote["ltp"] == 125.5
    assert marks == [True]
