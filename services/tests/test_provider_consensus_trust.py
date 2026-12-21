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
        datetime.now(timezone.utc) + timedelta(seconds=3),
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
