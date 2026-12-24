from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from Backend.application.provider_consensus_engine import ProviderConsensusEngine


class QuoteProvider:
    provider_name = "trust-test-provider"

    def __init__(self, timestamp, *, reported_delay=0, ltp=23850):
        self.timestamp = timestamp
        self.reported_delay = reported_delay
        self.ltp = ltp

    def health_check(self):
        return {"configured": True, "healthy": True}

    def get_ltp(self, symbol):
        payload = {"ltp": self.ltp, "timestamp": self.timestamp}
        if self.reported_delay is not None:
            payload["feed_delay_seconds"] = self.reported_delay
        return payload


def _engine(provider):
    return ProviderConsensusEngine(providers=[provider])


@pytest.mark.parametrize(
    "timestamp",
    [
        None,
        datetime(2026, 12, 21, 9, 15),
        datetime.now(timezone.utc) + timedelta(days=1),
        datetime.now(timezone.utc) - timedelta(seconds=8),
        "not-a-timestamp",
    ],
)
def test_consensus_rejects_missing_invalid_future_or_stale_quote_time(timestamp):
    provider = QuoteProvider(timestamp, reported_delay=0)
    with pytest.raises(RuntimeError, match="No failover provider available"):
        _engine(provider).build_consensus("NIFTY")


def test_exchange_timestamp_overrides_provider_claim_of_zero_delay():
    provider = QuoteProvider(datetime.now(timezone.utc) - timedelta(seconds=8), reported_delay=0)
    with pytest.raises(RuntimeError, match="No failover provider available"):
        _engine(provider).build_consensus("NIFTY")


def test_missing_delay_metadata_is_derived_from_aware_exchange_timestamp():
    provider = QuoteProvider(datetime.now(timezone.utc) - timedelta(seconds=1), reported_delay=None)
    result = _engine(provider).build_consensus("NIFTY")
    assert result.accepted is True
    assert result.selected_provider == provider.provider_name
    assert 0 <= result.snapshots[0].feed_delay_seconds <= 5


def test_non_finite_price_cannot_be_selected():
    provider = QuoteProvider(datetime.now(timezone.utc), ltp=float("inf"))
    with pytest.raises(RuntimeError, match="No failover provider available"):
        _engine(provider).build_consensus("NIFTY")


def test_market_data_ltp_missing_or_invalid_exchange_time_is_not_cached_as_fresh(monkeypatch):
    from types import SimpleNamespace

    from Backend.application import market_data_service as market_module

    provider = SimpleNamespace(
        provider_name="test-provider",
        live_suitable=True,
        warning=None,
        normalize_symbol=lambda symbol: symbol.upper(),
        get_ltp=lambda symbol: {"ltp": 23850},
    )
    service = object.__new__(market_module.MarketDataService)
    service.provider = provider
    service.ttl = 5
    service._assert_provider_allowed = lambda mode: None
    service._cache_key = lambda *parts: "market-ltp-test"
    service._cache_get = lambda key, allow_expired=False: None
    writes = []
    service._cache_set = lambda key, value: writes.append((key, value))
    monkeypatch.setattr(market_module, "observe_market_data_cache", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_tick", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_delay", lambda *args: None)

    result = service.get_ltp("NIFTY", mode="paper")

    assert result["timestamp"] is None
    assert result["feed_delay_seconds"] is None
    assert result["cache_status"] == "unverified"
    assert result["provider_warning"] == "exchange_quote_timestamp_unverified"
    assert writes == []


@pytest.mark.parametrize(
    "timestamp",
    [
        datetime(2026, 12, 21, 9, 15),
        datetime.now(timezone.utc) + timedelta(days=1),
        "not-a-timestamp",
    ],
)
def test_market_data_feed_delay_rejects_naive_future_and_malformed_times(timestamp):
    from Backend.application.market_data_service import _feed_delay_seconds

    assert _feed_delay_seconds(timestamp) is None


def test_market_data_ltp_does_not_serve_cached_quote_after_exchange_time_expires(monkeypatch):
    from types import SimpleNamespace

    from Backend.application import market_data_service as market_module

    now = datetime.now(timezone.utc)
    provider = SimpleNamespace(
        provider_name="test-provider",
        live_suitable=True,
        warning=None,
        normalize_symbol=lambda symbol: symbol.upper(),
        get_ltp=lambda symbol: {"ltp": 23860, "timestamp": datetime.now(timezone.utc)},
    )
    service = object.__new__(market_module.MarketDataService)
    service.provider = provider
    service.ttl = 5
    service._assert_provider_allowed = lambda mode: None
    service._cache_key = lambda *parts: "market-ltp-cache-test"
    service._cache_get = lambda key, allow_expired=False: {
        "ltp": 23850,
        "timestamp": now - timedelta(seconds=10),
    }
    writes = []
    service._cache_set = lambda key, value: writes.append(value)
    monkeypatch.setattr(market_module, "observe_market_data_cache", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_tick", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_delay", lambda *args: None)

    result = service.get_ltp("NIFTY", mode="paper")

    assert result["ltp"] == 23860
    assert result["cache_status"] == "fresh"
    assert len(writes) == 1

@pytest.mark.parametrize("ltp", [float("nan"), float("inf"), float("-inf")])
def test_market_data_ltp_rejects_non_finite_prices_before_cache(monkeypatch, ltp):
    from types import SimpleNamespace

    from Backend.application import market_data_service as market_module

    provider = SimpleNamespace(
        provider_name="test-provider",
        live_suitable=True,
        warning=None,
        normalize_symbol=lambda symbol: symbol.upper(),
        get_ltp=lambda symbol: {"ltp": ltp, "timestamp": datetime.now(timezone.utc)},
    )
    service = object.__new__(market_module.MarketDataService)
    service.provider = provider
    service.ttl = 5
    service._assert_provider_allowed = lambda mode: None
    service._cache_key = lambda *parts: "market-ltp-non-finite-test"
    service._cache_get = lambda key, allow_expired=False: None
    writes = []
    service._cache_set = lambda key, value: writes.append((key, value))
    monkeypatch.setattr(market_module, "observe_market_data_cache", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_tick", lambda *args: None)
    monkeypatch.setattr(market_module, "observe_market_data_delay", lambda *args: None)

    with pytest.raises(market_module.MarketDataProviderError, match="finite and positive"):
        service.get_ltp("NIFTY", mode="paper")

    assert writes == []
