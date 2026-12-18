from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import pytest


def test_dhan_nested_provider_error_preserves_code_and_message():
    from Backend.presentation.api import market_api

    error = HTTPError(
        "https://api.dhan.co/v2/optionchain",
        429,
        "Too Many Requests",
        {},
        BytesIO(b'{"data":{"805":"Too many requests. Further requests may result in the user being blocked."},"status":"failed"}'),
    )

    detail = market_api._dhan_http_error_detail(error)

    assert "805" in detail
    assert "Too many requests" in detail
    assert "access-token" not in detail.lower()


def test_yahoo_market_data_provider_selected(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "local")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "yahoo")
    reset_backend_modules()

    from Backend.infrastructure.data.market_data_provider import YahooMarketDataProvider, get_market_data_provider

    provider = get_market_data_provider()
    assert isinstance(provider, YahooMarketDataProvider)
    assert provider.warning


def test_broker_market_data_provider_placeholder(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "local")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "broker")
    reset_backend_modules()

    from Backend.infrastructure.data.market_data_provider import FutureBrokerMarketDataProvider, get_market_data_provider

    assert isinstance(get_market_data_provider(), FutureBrokerMarketDataProvider)


def test_market_data_service_selects_all_supported_providers(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "local")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    reset_backend_modules()

    from Backend.application.market_data_service import select_market_data_provider

    assert select_market_data_provider("yahoo").provider_name == "yahoo"
    assert select_market_data_provider("kite").provider_name == "kite"
    assert select_market_data_provider("upstox").provider_name == "upstox"
    assert select_market_data_provider("dhan").provider_name == "dhan"
    assert select_market_data_provider("fyers").provider_name == "fyers"
    assert select_market_data_provider("angel").provider_name == "angel"


def test_market_data_provider_interface_aliases(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "local")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    reset_backend_modules()

    from Backend.domain.market_data.provider import MarketDataProvider

    class FakeProvider(MarketDataProvider):
        provider_name = "fake"

        def get_ltp(self, symbol: str):
            return {"symbol": symbol.upper(), "price": 100}

        def get_candles(self, symbol: str, interval: str, period: str, limit: int):
            return []

        def subscribe_ticks(self, symbols):
            return None

        def normalize_symbol(self, symbol: str):
            return symbol.upper()

        def health_check(self):
            return {"provider": self.provider_name, "healthy": True}

    provider = FakeProvider()
    assert provider.get_latest_price("nifty")["price"] == 100
    assert provider.get_market_status("nifty")["symbol"] == "NIFTY"


def test_nse_market_data_provider_placeholder(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "local")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "nse")
    reset_backend_modules()

    from Backend.infrastructure.data.market_data_provider import FutureNseMarketDataProvider, get_market_data_provider

    provider = get_market_data_provider()
    assert isinstance(provider, FutureNseMarketDataProvider)
    assert provider.live_suitable is True


def test_live_config_rejects_yahoo_by_default(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "postgresql://quant:secret@localhost/quantgrid")
    monkeypatch.setenv("QUANTGRID_ENABLE_LIVE_TRADING", "true")
    monkeypatch.setenv("QUANTGRID_LIVE_MONEY_APPROVED", "true")
    monkeypatch.setenv("BROKER_LIVE_ENABLED", "true")
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    monkeypatch.setenv("QUANTGRID_CAPITAL", "100000")
    monkeypatch.setenv("QUANTGRID_RISK_PER_TRADE_PCT", "1")
    monkeypatch.setenv("QUANTGRID_MAX_DAILY_LOSS", "3000")
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "yahoo")
    reset_backend_modules()

    from Backend.core.config import validate_security_config

    try:
        validate_security_config()
    except RuntimeError as exc:
        assert "Yahoo is paper/demo only" in str(exc)
    else:
        raise AssertionError("live trading must reject Yahoo unless explicitly allowed")


def test_live_config_supports_requested_yahoo_env_alias(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "postgresql://quant:secret@localhost/quantgrid")
    monkeypatch.setenv("QUANTGRID_ENABLE_LIVE_TRADING", "true")
    monkeypatch.setenv("QUANTGRID_LIVE_MONEY_APPROVED", "true")
    monkeypatch.setenv("BROKER_LIVE_ENABLED", "true")
    monkeypatch.setenv("QUANTGRID_BROKER_PROVIDER", "dhan")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    monkeypatch.setenv("QUANTGRID_CAPITAL", "100000")
    monkeypatch.setenv("QUANTGRID_RISK_PER_TRADE_PCT", "1")
    monkeypatch.setenv("QUANTGRID_MAX_DAILY_LOSS", "3000")
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "yahoo")
    monkeypatch.setenv("QUANTGRID_ALLOW_YAHOO_LIVE", "true")
    reset_backend_modules()

    from Backend.core.config import get_settings

    assert get_settings().allow_yahoo_for_live is True


def test_market_provider_status_endpoint_reports_provider(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "yahoo")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    class FakeService:
        def health(self, symbol: str = "NIFTY", interval: str = "1m"):
            return {
                "provider_name": "fake-nse",
                "provider": "fake-nse",
                "paper_suitable": True,
                "live_suitable": True,
                "latest_fetch_at": "2026-05-29T09:16:00+05:30",
                "fresh": True,
                "stale": False,
            }

    monkeypatch.setattr(market_api, "get_market_data_service", lambda: FakeService())
    result = market_api.get_market_provider_status(_role="viewer")

    assert result["provider_name"] == "fake-nse"
    assert result["paper_suitable"] is True
    assert result["suitability"] == "live"
    assert result["freshness"] == "fresh"
    assert result["latest_fetch_time"] == "2026-05-29T09:16:00+05:30"
    assert "latest_fetch_at" in result


def test_market_provider_status_reports_paper_suitability(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    class FakeService:
        def health(self, symbol: str = "NIFTY", interval: str = "1m"):
            return {
                "provider_name": "yahoo",
                "provider": "yahoo",
                "paper_suitable": True,
                "live_suitable": False,
                "latest_fetch_at": None,
                "fresh": False,
                "stale": True,
            }

    monkeypatch.setattr(market_api, "get_market_data_service", lambda: FakeService())
    result = market_api.get_market_provider_status(_role="viewer")

    assert result["suitability"] == "paper"
    assert result["freshness"] == "stale"


def test_provider_health_failure_reports_feed_down(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("QUANTGRID_MARKET_DATA_PROVIDER", "kite")
    reset_backend_modules()

    from Backend.application.market_data_service import get_market_data_service

    health = get_market_data_service().health("NIFTY")

    assert health["feed_status"] == "FEED DOWN"
    assert health["fresh"] is False
    assert health["errors"]


def test_option_chain_prefers_dhan_provider(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    def fake_dhan_payload(path, body):
        if path == "optionchain/expirylist":
            return {"status": "success", "data": {"data": ["2026-12-31"]}}
        return {
            "status": "success",
            "data": {
                "data": {
                    "oc": {
                        "23400.000000": {
                            "ce": {
                                "last_price": 101.5,
                                "oi": 1000,
                                "volume": 50,
                                "implied_volatility": 14.2,
                                "greeks": {"delta": 0.52, "theta": -4.1},
                                "top_bid_price": 101.0,
                                "top_bid_quantity": 75,
                                "top_ask_price": 102.0,
                                "top_ask_quantity": 80,
                            },
                            "pe": {
                                "last_price": 88.25,
                                "oi": 900,
                                "volume": 45,
                                "implied_volatility": 15.1,
                                "greeks": {"delta": -0.48, "theta": -3.9},
                            },
                        }
                    }
                }
            }
        }

    monkeypatch.setattr(market_api, "get_price", lambda symbol, _role=None: {"price": 23400})
    monkeypatch.setattr(market_api, "_dhan_option_payload", fake_dhan_payload)
    monkeypatch.setattr(market_api, "_yahoo_option_rows", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Yahoo should not be used")))

    result = market_api.get_option_chain("NIFTY", strikes_each_side=1, _role="viewer")

    assert result["source"] == "dhan-option-chain"
    assert result["warning"] is None
    atm_row = next(row for row in result["rows"] if row["strike"] == 23400)
    assert atm_row["ce"]["ltp"] == 101.5
    assert atm_row["pe"]["oi"] == 900
    assert atm_row["ce"]["greeks"]["delta"] == 0.52
    assert atm_row["pe"]["greeks"]["delta"] == -0.48
    assert atm_row["ce"]["bid"]["price"] == 101.0


def test_dhan_option_rows_cache_prevents_duplicate_provider_calls(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    monkeypatch.setenv("QUANTGRID_OPTION_CHAIN_CACHE_SECONDS", "60")
    market_api._DHAN_OPTION_CACHE.clear()
    market_api._DHAN_OPTION_COOLDOWN_UNTIL = 0.0
    calls = 0

    def provider(path, body):
        nonlocal calls
        calls += 1
        if path == "optionchain/expirylist":
            return {"status": "success", "data": {"data": ["2026-12-31"]}}
        return {"status": "success", "data": {"data": {"oc": {}}}}

    monkeypatch.setattr(market_api, "_dhan_option_provider_payload", provider)

    first = market_api._dhan_option_rows("NIFTY", [23400])
    second = market_api._dhan_option_rows("NIFTY", [23400])

    assert first == second
    assert calls == 2


def test_dhan_429_activates_cooldown_without_retrying_provider(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    monkeypatch.setenv("QUANTGRID_DHAN_429_COOLDOWN_SECONDS", "300")
    market_api._DHAN_OPTION_CACHE.clear()
    market_api._DHAN_OPTION_COOLDOWN_UNTIL = 0.0
    calls = 0

    def rate_limited(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("Dhan option-chain API failed with HTTP 429: Too many requests")

    monkeypatch.setattr(market_api, "_dhan_option_provider_payload", rate_limited)

    with pytest.raises(RuntimeError, match="cooldown activated"):
        market_api._dhan_option_rows("NIFTY", [23400])
    with pytest.raises(RuntimeError, match="cooldown is active"):
        market_api._dhan_option_rows("NIFTY", [23400])

    assert calls == 1
    diagnostics = market_api._option_chain_diagnostics("Dhan option-chain cooldown is active. Retry after 299 seconds.")
    assert diagnostics["code"] == "dhan_rate_limited"
    assert diagnostics["retry_after_seconds"] == 299


def test_dhan_option_rows_honors_shared_redis_cooldown(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    market_api._DHAN_OPTION_CACHE.clear()
    market_api._DHAN_OPTION_COOLDOWN_UNTIL = 0.0
    monkeypatch.setattr(market_api.redis_service, "cooldown_remaining", lambda name, **kw: 120)
    monkeypatch.setattr(
        market_api,
        "_dhan_option_provider_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Dhan called during shared cooldown")),
    )

    with pytest.raises(RuntimeError, match="cooldown is active"):
        market_api._dhan_option_rows("NIFTY", [23400])


def test_dhan_option_rows_does_not_fetch_when_another_process_owns_lock(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token")
    market_api._DHAN_OPTION_CACHE.clear()
    market_api._DHAN_OPTION_COOLDOWN_UNTIL = 0.0
    monkeypatch.setattr(market_api.redis_service, "cooldown_remaining", lambda name, **kw: None)
    monkeypatch.setattr(market_api.redis_service, "acquire_lock", lambda name, ttl_seconds: "")
    monkeypatch.setattr(
        market_api,
        "_dhan_option_provider_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("duplicate Dhan fetch")),
    )

    with pytest.raises(RuntimeError, match="already in progress"):
        market_api._dhan_option_rows("NIFTY", [23400])


def test_dhan_option_payload_matches_dhanhq_client_payload(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("QUANTGRID_BROKER_CLIENT_ID", "client-123")
    monkeypatch.setenv("QUANTGRID_BROKER_ACCESS_TOKEN", "token-456")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"data": ["2026-12-31"]}'

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(market_api, "urlopen", fake_urlopen)

    payload = market_api._dhan_option_payload(
        "optionchain/expirylist",
        {"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I"},
    )

    assert payload == {"data": ["2026-12-31"]}
    assert captured["url"] == "https://api.dhan.co/v2/optionchain/expirylist"
    assert captured["payload"] == {
        "UnderlyingScrip": 13,
        "UnderlyingSeg": "IDX_I",
    }
    assert "dhanClientId" not in captured["payload"]
    assert captured["headers"]["Access-token"] == "token-456"
    assert captured["headers"]["Client-id"] == "client-123"


def test_option_chain_uses_dhan_sdk_when_available(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    class FakeDhan:
        def expiry_list(self, security_id, exchange_segment):
            assert security_id == 13
            assert exchange_segment == "IDX_I"
            return {"status": "success", "data": {"data": ["2026-12-31"]}}

        def option_chain(self, security_id, exchange_segment, expiry):
            assert security_id == 13
            assert exchange_segment == "IDX_I"
            assert expiry == "2026-12-31"
            return {
                "status": "success",
                "data": {
                    "data": {
                        "oc": {
                            "23400.000000": {
                                "ce": {"last_price": 101.5, "oi": 1000, "volume": 50},
                                "pe": {"last_price": 88.25, "oi": 900, "volume": 45},
                            }
                        }
                    }
                },
            }

    monkeypatch.setattr(market_api, "get_price", lambda symbol, _role=None: {"price": 23400})
    monkeypatch.setattr(market_api, "dhan_sdk_client", lambda: FakeDhan())
    monkeypatch.setattr(
        market_api,
        "_dhan_option_payload",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("direct HTTP should not be used when SDK works")),
    )

    result = market_api.get_option_chain("NIFTY", strikes_each_side=1, _role="viewer")

    assert result["source"] == "dhan-option-chain"
    assert result["provider_available"] is True
    assert result["expiry"] == "2026-12-31"


def test_dhan_failure_payload_preserves_reason():
    from Backend.presentation.api import market_api

    payload = {
        "status": "failure",
        "remarks": {
            "error_code": "DH-904",
            "error_message": "Invalid access for option chain",
        },
        "data": "",
    }

    try:
        market_api._ensure_dhan_success(payload)
    except RuntimeError as exc:
        assert "DH-904" in str(exc)
        assert "Invalid access for option chain" in str(exc)
    else:
        raise AssertionError("Dhan failure payload should raise")


def test_dhan_failure_payload_with_null_remarks_explains_entitlement_checks():
    from Backend.presentation.api import market_api

    payload = {
        "status": "failure",
        "remarks": {"error_code": None, "error_type": None, "error_message": None},
        "data": "",
    }

    try:
        market_api._ensure_dhan_success(payload)
    except RuntimeError as exc:
        message = str(exc)
        assert "without an error message" in message
        assert "Data APIs" in message
        assert "IP is whitelisted" in message
    else:
        raise AssertionError("Dhan failure payload should raise")


def test_option_chain_reports_dhan_token_rejected(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    monkeypatch.setattr(market_api, "get_price", lambda symbol, _role=None: {"price": 23400})
    monkeypatch.setattr(
        market_api,
        "_dhan_option_rows",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Dhan rejected the saved access token. Open Dhan Login and save a fresh token.")),
    )
    monkeypatch.setattr(
        market_api,
        "_yahoo_option_rows",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("HTTP Error 401: Unauthorized")),
    )

    result = market_api.get_option_chain("NIFTY", strikes_each_side=1, _role="viewer")

    assert result["source"] == "option-chain-unavailable"
    assert result["provider_available"] is False
    assert result["rows"] == []
    assert result["live_rows_available"] is False
    assert result["data_quality"]["reason"] == "option_chain_rows_unavailable"
    assert result["fallback_message"] == result["warning"]
    assert result["pcr"] is None
    assert result["max_pain"] is None
    assert result["provider_diagnostics"]["status"] == "BLOCKED"
    assert result["provider_diagnostics"]["live_rows_available"] is False
    assert "save a fresh token" in result["warning"]
    assert "HTTP Error 401" not in result["warning"]


def test_option_chain_null_dhan_remarks_returns_operator_diagnostics(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    null_remarks_message = (
        "Dhan option-chain API rejected the request without an error message. "
        "Profile login can still pass in this state; verify that Dhan Data APIs / "
        "Option Chain are enabled for this account and that this server's outbound "
        'IP is whitelisted. Raw remarks: {"error_code": null, "error_type": null, "error_message": null}'
    )
    monkeypatch.setattr(market_api, "get_price", lambda symbol, _role=None: {"price": 23400})
    monkeypatch.setattr(
        market_api,
        "_dhan_option_rows",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError(null_remarks_message)),
    )
    monkeypatch.setattr(
        market_api,
        "_yahoo_option_rows",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Yahoo unavailable")),
    )

    result = market_api.get_option_chain("NIFTY", strikes_each_side=1, _role="viewer")

    diagnostics = result["provider_diagnostics"]
    assert result["source"] == "option-chain-unavailable"
    assert diagnostics["code"] == "dhan_data_api_or_ip_whitelist"
    assert diagnostics["profile_login_can_pass"] is True
    assert any("Option Chain" in item for item in diagnostics["likely_causes"])
    assert any("outbound public IP" in item for item in diagnostics["suggested_actions"])
    assert result["data_quality"]["message"] == result["warning"]


def test_option_chain_falls_back_when_price_provider_is_unavailable(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.presentation.api import market_api

    monkeypatch.setattr(
        market_api,
        "get_price",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("price feed down")),
    )

    result = market_api.get_option_chain("NIFTY", strikes_each_side=1, _role="viewer")

    assert result["source"] == "option-chain-unavailable"
    assert result["live_rows_available"] is False
    assert result["provider_available"] is False
    assert result["data_quality"]["reason"] == "live_provider_unavailable"
    assert result["fallback_message"] == result["warning"]
    assert result["underlying_price"] is None
    assert result["pcr"] is None
    assert result["max_pain"] is None
    assert result["rows"] == []
    assert "price feed down" in result["warning"]


def test_market_data_service_memory_cache_fresh_and_stale(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("QUANTGRID_MARKET_CACHE_TTL_SECONDS", "1")
    reset_backend_modules()

    from Backend.application.market_data_service import MarketDataService
    from Backend.domain.market_data.provider import MarketDataProvider

    class FakeProvider(MarketDataProvider):
        provider_name = "fake-live"
        live_suitable = True
        calls = 0

        def get_ltp(self, symbol: str):
            self.calls += 1
            return {
                "symbol": symbol,
                "ltp": 100,
                "timestamp": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
                "exchange_timezone": "Asia/Kolkata",
            }

        def get_candles(self, symbol: str, interval: str, period: str, limit: int):
            return []

        def subscribe_ticks(self, symbols):
            return None

        def normalize_symbol(self, symbol: str):
            return symbol.upper()

        def health_check(self):
            return self.status_payload() | {"configured": True, "healthy": True}

    provider = FakeProvider()
    service = MarketDataService(provider)
    first = service.get_ltp("NIFTY")
    second = service.get_ltp("NIFTY")

    assert first["cache_status"] == "fresh"
    assert second["cache_status"] == "fresh"
    assert provider.calls == 1


def test_market_data_cache_uses_shared_redis_and_keeps_memory_fallback(monkeypatch):
    from Backend.application import market_data_service

    service = object.__new__(market_data_service.MarketDataService)
    service.ttl = 5
    writes = []
    monkeypatch.setattr(market_data_service.redis_service, "set_json", lambda key, value, ttl_seconds: writes.append((key, value, ttl_seconds)) or True)
    monkeypatch.setattr(market_data_service.redis_service, "get_json", lambda _key: None)

    service._cache_set("quantgrid:market:test", {"price": 100})

    assert writes == [("quantgrid:market:test", {"price": 100}, 5)]
    assert service._cache_get("quantgrid:market:test") == {"price": 100}


def test_live_candle_validation_rejects_non_ist_timezone(monkeypatch):
    from Backend.application.candle_validation import validate_live_candle

    now = datetime(2026, 6, 2, 9, 16, tzinfo=ZoneInfo("Asia/Kolkata"))
    result = validate_live_candle(
        [{"timestamp": "2026-06-02T09:15:00+05:30", "exchange_timezone": "UTC", "close": 100}],
        mode="live",
        source="broker",
        now=now,
    )

    assert result.valid_for_execution is False
    assert any("Asia/Kolkata" in item for item in result.diagnostics)


def test_live_candle_validation_rejects_zero_price():
    from Backend.application.candle_validation import validate_live_candle

    now = datetime(2026, 6, 2, 9, 16, tzinfo=ZoneInfo("Asia/Kolkata"))
    result = validate_live_candle(
        [{"timestamp": "2026-06-02T09:15:00+05:30", "exchange_timezone": "Asia/Kolkata", "close": 0}],
        mode="live",
        source="broker",
        now=now,
    )

    assert result.valid_for_execution is False
    assert any("greater than zero" in item for item in result.diagnostics)


def test_live_candle_validation_rejects_missing_candles():
    from Backend.application.candle_validation import validate_live_candle

    now = datetime(2026, 6, 2, 9, 20, tzinfo=ZoneInfo("Asia/Kolkata"))
    result = validate_live_candle(
        [{"timestamp": "2026-06-02T09:15:00+05:30", "exchange_timezone": "Asia/Kolkata", "close": 100}],
        mode="live",
        source="broker",
        now=now,
    )

    assert result.valid_for_execution is False
    assert result.missing_candles > 2
    assert any("Missing candle count" in item for item in result.diagnostics)


def test_live_candle_validation_rejects_sample_fallback():
    from Backend.application.candle_validation import validate_live_candle

    now = datetime(2026, 6, 2, 9, 16, tzinfo=ZoneInfo("Asia/Kolkata"))
    result = validate_live_candle(
        [{"timestamp": "2026-06-02T09:15:00+05:30", "exchange_timezone": "Asia/Kolkata", "close": 100}],
        mode="live",
        source="sample-fallback",
        now=now,
    )

    assert result.valid_for_execution is False
    assert any("paper/demo only" in item for item in result.diagnostics)


def test_live_market_data_service_rejects_demo_provider(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.application.market_data_service import MarketDataService
    from Backend.domain.market_data.provider import MarketDataProvider, MarketDataProviderError

    class DemoProvider(MarketDataProvider):
        provider_name = "demo-feed"
        live_suitable = False
        paper_suitable = True

        def get_ltp(self, symbol: str):
            return {"symbol": symbol.upper(), "price": 100}

        def get_candles(self, symbol: str, interval: str, period: str, limit: int):
            return []

        def subscribe_ticks(self, symbols):
            return None

        def normalize_symbol(self, symbol: str):
            return symbol.upper()

        def health_check(self):
            return self.status_payload() | {"healthy": True, "configured": True}

    service = MarketDataService(DemoProvider())

    try:
        service.get_ltp("NIFTY", mode="live")
    except MarketDataProviderError as exc:
        assert "demo/paper only" in str(exc)
    else:
        raise AssertionError("live mode must reject demo providers")


def test_live_market_data_service_accepts_fresh_live_provider(monkeypatch):
    from conftest import TEST_SECRET, reset_backend_modules

    monkeypatch.setenv("QUANTGRID_ENV", "test")
    monkeypatch.setenv("QUANTGRID_AUTH_SECRET", TEST_SECRET)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    reset_backend_modules()

    from Backend.application import market_data_service
    from Backend.application.market_data_service import MarketDataService
    from Backend.domain.market_data.provider import MarketDataProvider

    class FreshLiveProvider(MarketDataProvider):
        provider_name = "broker"
        live_suitable = True
        paper_suitable = True

        def get_ltp(self, symbol: str):
            return {
                "symbol": symbol.upper(),
                "price": 100,
                "timestamp": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
                "exchange_timezone": "Asia/Kolkata",
            }

        def get_candles(self, symbol: str, interval: str, period: str, limit: int):
            return [
                {
                    "timestamp": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
                    "exchange_timezone": "Asia/Kolkata",
                    "open": 99,
                    "high": 101,
                    "low": 98,
                    "close": 100,
                    "volume": 100,
                }
            ]

        def subscribe_ticks(self, symbols):
            return None

        def normalize_symbol(self, symbol: str):
            return symbol.upper()

        def health_check(self):
            return self.status_payload() | {"healthy": True, "configured": True}

    monkeypatch.setattr(
        market_data_service,
        "validate_live_candle",
        lambda *args, **kwargs: SimpleNamespace(
            valid=True,
            valid_for_analysis=True,
            valid_for_execution=True,
            market_status="LIVE MARKET",
            delay_seconds=0,
            model_dump=lambda: {"valid_for_execution": True},
        ),
    )
    service = MarketDataService(FreshLiveProvider())

    ltp = service.get_ltp("NIFTY", mode="live")
    candles = service.get_candles("NIFTY", "1m", mode="live")

    assert ltp["price"] == 100
    assert candles["source"] == "live"
    assert candles["fresh"] is True
def test_option_chain_snapshot_builds_verified_context_only_from_live_provider():
    from Backend.presentation.api.market_api import _option_context_from_payload

    timestamp = "2026-07-10T09:20:00+05:30"
    verified = _option_context_from_payload(
        {
            "source": "dhan-option-chain",
            "updated_at": timestamp,
            "provider_available": True,
            "data_quality": {"status": "PASS"},
            "pcr": 1.25,
            "rows": [
                {"strike": 25000, "ce": {"oi": 100, "iv": 14}, "pe": {"oi": 125, "iv": 16}},
            ],
        }
    )
    unavailable = _option_context_from_payload(
        {
            "source": "synthetic-demo-chain",
            "updated_at": timestamp,
            "provider_available": False,
            "data_quality": {"status": "WARN"},
            "pcr": 1.25,
            "rows": [
                {"strike": 25000, "ce": {"oi": 100, "iv": 14}, "pe": {"oi": 125, "iv": 16}},
            ],
        }
    )

    assert verified["pcr"]["available"] is True
    assert verified["pcr"]["live_suitable"] is True
    assert verified["oi_bias"]["value"] == "BULLISH"
    assert verified["call_oi"]["value"] == 100
    assert verified["put_oi"]["value"] == 125
    assert verified["iv"]["value"] == 15
    assert unavailable["pcr"]["available"] is False
    assert unavailable["pcr"]["live_suitable"] is False


def test_dhan_leg_keeps_contract_security_id():
    from Backend.presentation.api.market_api import _dhan_leg_payload

    leg = _dhan_leg_payload({"security_id": 42529, "last_price": 132.8, "oi": 3096145})

    assert leg["security_id"] == 42529
    assert leg["ltp"] == 132.8


def test_option_contract_candles_use_nse_fno_optidx(monkeypatch):
    from Backend.presentation.api import market_api

    captured = {}

    class FakeDhan:
        def intraday_minute_data(self, **kwargs):
            captured.update(kwargs)
            return {
                "timestamp": [1784003400],
                "open": [100],
                "high": [105],
                "low": [98],
                "close": [103],
                "volume": [500],
            }

    monkeypatch.setattr(market_api, "dhan_sdk_client", lambda: FakeDhan())

    result = market_api.get_option_candles("42529", interval="5m", limit=100, _access=object())

    assert captured["security_id"] == "42529"
    assert captured["exchange_segment"] == "NSE_FNO"
    assert captured["instrument_type"] == "OPTIDX"
    assert captured["interval"] == 5
    assert captured["oi"] is True
    assert result["source"] == "dhan-option-candles"
    assert result["candles"][0]["close"] == 103


def test_option_contract_candles_resolve_missing_security_id(monkeypatch):
    from Backend.presentation.api import market_api

    class FakeDhan:
        def intraday_minute_data(self, **kwargs):
            assert kwargs["security_id"] == "42529"
            return {"timestamp": [1784003400], "open": [100], "high": [105], "low": [98], "close": [103], "volume": [500]}

    monkeypatch.setattr(market_api, "_dhan_option_rows", lambda symbol, strikes: ([{"strike": 24500, "ce": {"security_id": 42529}, "pe": {}}], "2026-07-14"))
    monkeypatch.setattr(market_api, "dhan_sdk_client", lambda: FakeDhan())

    result = market_api.get_option_candles("resolve", symbol="NIFTY", strike=24500, side="CE", _access=object())

    assert result["security_id"] == "42529"


def test_yahoo_one_minute_candles_drop_unaligned_current_bar_and_preserve_decimals(monkeypatch):
    from Backend.infrastructure.market_data.yahoo_provider import YahooProvider

    provider = YahooProvider()

    monkeypatch.setattr(
        provider,
        "fetch_chart",
        lambda *_args, **_kwargs: {
            "timestamp": [1791187200, 1791187240],
            "meta": {"timezone": "Asia/Kolkata"},
            "indicators": {
                "quote": [{
                    "open": [22552.25, 22553.75],
                    "high": [22560.50, 22561.25],
                    "low": [22550.10, 22551.20],
                    "close": [22558.35, 22559.45],
                    "volume": [100, 50],
                }]
            },
        },
    )

    candles = provider.get_candles("NIFTY", "1m", "1d", 20)

    assert len(candles) == 1
    assert candles[0]["timestamp"].endswith(":00+00:00")
    assert candles[0]["open"] == 22552.25
    assert candles[0]["high"] == 22560.50
    assert candles[0]["low"] == 22550.10
    assert candles[0]["close"] == 22558.35



@pytest.mark.parametrize(
    "dhan_code, expected_diagnostic",
    [
        ("806", "dhan_data_api_entitlement_rejected"),
        ("807", "dhan_token_expired"),
        ("808", "dhan_invalid_client_or_token"),
        ("809", "dhan_token_invalid"),
        ("810", "dhan_client_id_invalid"),
    ],
)
def test_dhan_data_api_error_codes_are_not_misclassified(dhan_code, expected_diagnostic):
    from Backend.presentation.api import market_api

    response = f"Dhan option-chain API rejected the request ({dhan_code}): authentication failed"
    assert market_api._dhan_data_error_code(response) == dhan_code
    diagnostic = market_api._option_chain_diagnostics(response)
    assert diagnostic["code"] == expected_diagnostic
    assert diagnostic["status"] == "BLOCKED"
    assert diagnostic["live_rows_available"] is False


def test_dhan_error_808_prioritizes_credentials_even_when_profile_matches(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setattr(market_api, "dhan_credentials", lambda: {
        "client_id": "test-client-not-real",
        "access_token": "private-placeholder-not-real",
    })
    monkeypatch.setattr(
        market_api, "_dhan_profile_client_id", lambda access_token: "test-client-not-real"
    )

    def rejected(request, timeout=0):
        raise HTTPError(
            "https://api.dhan.co/v2/optionchain/expirylist",
            401,
            "Unauthorized",
            {},
            BytesIO(
                b'{"status":"failure","remarks":{"error_code":"808",'
                b'"error_message":"Authentication Failed - Client ID or Token invalid"}}'
            ),
        )

    monkeypatch.setattr(market_api, "urlopen", rejected)
    with pytest.raises(RuntimeError) as exc_info:
        market_api._dhan_option_payload(
            "optionchain/expirylist", {"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I"}
        )
    message = str(exc_info.value)
    assert "808" in message
    assert "invalid client ID or access token" in message
    assert "profile success does not prove" in message
    assert "not have an active Data API subscription" not in message
    assert "IP is not whitelisted" not in message
    assert "private-placeholder-not-real" not in message
    assert "test-client-not-real" not in message


def test_dhan_error_806_refers_to_entitlement_not_invalid_token():
    from Backend.presentation.api import market_api

    message = market_api._dhan_option_auth_guidance(
        403,
        "Dhan option-chain API rejected the request (806): Data APIs not subscribed",
        profile_confirmed=False,
    )
    assert "do not buy the plan again" in message
    assert "profile identity could not be confirmed" in message
    assert "invalid credential pair" not in message


@pytest.mark.parametrize("lock_token,spacing,write_ok,reason", [
    (None, None, True, "coordination unavailable"),
    ("owner", 4, True, "request spacing active"),
    ("owner", None, False, "coordination unavailable"),
])
def test_dhan_production_refresh_fails_closed(monkeypatch, lock_token, spacing, write_ok, reason):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(market_api, "_DHAN_OPTION_CACHE", {})
    monkeypatch.setattr(market_api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(market_api.redis_service, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(market_api.redis_service, "acquire_lock", lambda *a, **kw: lock_token)
    monkeypatch.setattr(market_api.redis_service, "cooldown_remaining",
                        lambda name, **kw: spacing if name == "dhan-option-chain-spacing" else None)
    monkeypatch.setattr(market_api.redis_service, "start_cooldown_if_lock_owner", lambda *a, **kw: write_ok)
    monkeypatch.setattr(market_api.redis_service, "get_json", lambda key: "2026-12-31" if ":expiry:" in key else None)
    released = []
    monkeypatch.setattr(market_api.redis_service, "release_lock", lambda name, token: released.append(token))
    monkeypatch.setattr(market_api, "_dhan_option_provider_payload",
                        lambda *a, **kw: pytest.fail("Blocked request reached Dhan"))

    with pytest.raises(RuntimeError, match=reason):
        market_api._dhan_option_rows("NIFTY", [23400])
    assert released == ([lock_token] if lock_token else [])


def test_dhan_shared_snapshot_strikes_expiry_and_account_isolation(monkeypatch):
    from Backend.presentation.api import market_api

    store = {}
    calls = []
    credentials = {"client_id": "account-a", "access_token": "test-a"}
    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(market_api, "dhan_credentials", lambda: credentials)
    monkeypatch.setattr(market_api, "_DHAN_OPTION_CACHE", {})
    monkeypatch.setattr(market_api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(market_api.redis_service, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(market_api.redis_service, "acquire_lock", lambda *a, **kw: "owner")
    monkeypatch.setattr(market_api.redis_service, "release_lock", lambda *a: True)
    monkeypatch.setattr(market_api.redis_service, "cooldown_remaining", lambda name, **kw: None)
    monkeypatch.setattr(market_api.redis_service, "start_cooldown_if_lock_owner", lambda *a, **kw: True)
    monkeypatch.setattr(market_api.redis_service, "get_json", store.get)

    def save(key, value, *, ttl_seconds):
        assert ttl_seconds == (15 if ":chain:" in key else 60)
        store[key] = value
        return True

    def provider(path, body):
        calls.append(path)
        if path.endswith("expirylist"):
            return {"status": "success", "data": ["2026-12-31"]}
        return {"status": "success", "data": {"oc": {
            "23400": {"ce": {"last_price": 100, "quote_timestamp": "2026-12-10T09:00:00Z"}},
            "23450": {"ce": {"last_price": 80}},
        }}}

    monkeypatch.setattr(market_api.redis_service, "set_json_if_lock_owner", lambda name, token, key, value, **kw: save(key, value, **kw))
    monkeypatch.setattr(market_api, "_dhan_option_provider_payload", provider)
    first, _ = market_api._dhan_option_rows("NIFTY", [23400])
    second, _ = market_api._dhan_option_rows("NIFTY", [23450])
    assert len(calls) == 2
    assert first[0]["ce"]["quote_timestamp"] == "2026-12-10T09:00:00Z"
    assert second[0]["ce"]["quote_timestamp"] is None
    from datetime import datetime, timezone
    from Backend.application.options.quote_freshness import (
        QuoteFreshnessError, verify_exchange_quote_timestamp,
    )
    now = datetime(2026, 12, 10, 9, 1, tzinfo=timezone.utc)
    with pytest.raises(QuoteFreshnessError, match="stale"):
        verify_exchange_quote_timestamp(first[0]["ce"]["quote_timestamp"], now=now)
    with pytest.raises(QuoteFreshnessError, match="missing"):
        verify_exchange_quote_timestamp(second[0]["ce"]["quote_timestamp"], now=now)

    for key in list(store):
        if ":chain:" in key:
            del store[key]
    market_api._dhan_option_rows("NIFTY", [23400])
    assert calls == ["optionchain/expirylist", "optionchain", "optionchain"]
    credentials.update(client_id="account-b", access_token="test-b")
    market_api._dhan_option_rows("NIFTY", [23400])
    assert calls[-2:] == ["optionchain/expirylist", "optionchain"]
    assert len(calls) == 5


def test_dhan_concurrent_refresh_owner_blocks_second_process(monkeypatch):
    from Backend.presentation.api import market_api

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(market_api, "_DHAN_OPTION_CACHE", {})
    monkeypatch.setattr(market_api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(market_api.redis_service, "cooldown_remaining", lambda name, **kw: None)
    monkeypatch.setattr(market_api.redis_service, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(market_api.redis_service, "acquire_lock", lambda *a, **kw: "")
    monkeypatch.setattr(market_api.redis_service, "release_lock",
                        lambda *a: pytest.fail("Non-owner released lock"))
    monkeypatch.setattr(market_api, "_dhan_option_provider_payload",
                        lambda *a, **kw: pytest.fail("Concurrent refresh reached broker"))
    with pytest.raises(RuntimeError, match="refresh is already in progress"):
        market_api._dhan_option_rows("NIFTY", [23400])


def test_dhan_redis_cross_process_snapshot_and_lock(monkeypatch):
    import os
    import shutil
    import socket
    import subprocess
    import sys
    import time
    import uuid
    from pathlib import Path
    from Backend.application.redis_service import RedisService

    executable = shutil.which("redis-server")
    if not executable:
        if os.getenv("QUANTGRID_REQUIRE_REDIS_TEST") == "1":
            pytest.fail("Mandatory Redis integration dependency missing")
        pytest.skip("redis-server executable required for real Redis integration")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen(
        [executable, "--bind", "127.0.0.1", "--port", str(port),
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        monkeypatch.setenv("REDIS_URL", f"redis://127.0.0.1:{port}/0")
        service = RedisService()
        for _ in range(50):
            if service.configure().healthy:
                break
            time.sleep(0.1)
        else:
            pytest.fail("isolated Redis server failed to start")
        key = "test:chain:" + uuid.uuid4().hex
        lock = "test:refresh:" + uuid.uuid4().hex
        token = service.acquire_lock(lock, ttl_seconds=20)
        assert token
        assert service.set_json(key, {"chain": {"23400": {"ce": {"quote_timestamp": None}}}},
                                ttl_seconds=15)
        code = """
import sys
from Backend.application.redis_service import RedisService
service = RedisService()
assert service.configure().healthy
key, lock = sys.argv[1:]
assert service.get_json(key)["chain"]["23400"]["ce"]["quote_timestamp"] is None
assert service.acquire_lock(lock, ttl_seconds=20) == ""
assert not service.renew_lock(lock, "not-owner", ttl_seconds=20)
assert not service.release_lock(lock, "not-owner")
"""
        subprocess.run([sys.executable, "-c", code, key, lock],
                       env=os.environ.copy(), check=True, timeout=10)
        assert service.renew_lock(lock, token, ttl_seconds=20)
        assert service.set_json_if_lock_owner(lock, token, key, {"owner": "first"}, ttl_seconds=15)
        assert service.release_lock(lock, token)
        replacement = service.acquire_lock(lock, ttl_seconds=20)
        assert replacement
        assert service.set_json_if_lock_owner(lock, replacement, key, {"owner": "second"}, ttl_seconds=15)
        assert not service.set_json_if_lock_owner(lock, token, key, {"owner": "stale"}, ttl_seconds=15)
        assert service.get_json(key) == {"owner": "second"}
        assert not service.start_cooldown_if_lock_owner(lock, token, lock, ttl_seconds=5)
        assert service.cooldown_remaining(lock) is None
        assert service.start_cooldown_if_lock_owner(lock, replacement, lock, ttl_seconds=5)
        assert service.cooldown_remaining(lock) > 0
        assert not service.renew_lock(lock, token, ttl_seconds=20)
        assert service.release_lock(lock, replacement)
        assert service.acquire_lock(lock, ttl_seconds=20)

        # Independent worker and reader processes share ingestion outcomes.
        ingestion_code = """
import sys
from Backend.application.market_data_readiness import publish_ingestion_outcome, apply_ingestion_outcome
role = sys.argv[1]
live = {"healthy": True, "execution_fresh": True, "market_live": True}
if role in ("failure", "recovery"):
    assert publish_ingestion_outcome("NIFTY", "1m", role == "recovery")
else:
    result = apply_ingestion_outcome(live, "NIFTY", "1m")
    assert result["healthy"] is (role == "healthy")
    assert result["execution_fresh"] is (role == "healthy")
"""
        ingestion_env = os.environ.copy()
        ingestion_root = Path(__file__).resolve().parents[1] / "trading-service"
        ingestion_env["PYTHONPATH"] = os.pathsep.join([str(ingestion_root), ingestion_env.get("PYTHONPATH", "")])
        for role in ("blocked", "failure", "blocked", "recovery", "healthy"):
            subprocess.run([sys.executable, "-c", ingestion_code, role],
                           cwd=ingestion_root, env=ingestion_env, check=True, timeout=20)

        # Independent interpreters exercise the real market API retrieval path.
        broker_code = """
import sys
from datetime import datetime, timezone
from Backend.presentation.api import market_api as api
from Backend.application.options.quote_freshness import (
    QuoteFreshnessError, verify_exchange_quote_timestamp,
)
role = sys.argv[1]
api.dhan_credentials = lambda: {"client_id": "integration-account", "access_token": "integration-placeholder"}
assert api.redis_service.configure().healthy
calls = []
def provider(path, body):
    assert role == "producer", "consumer made a duplicate broker request"
    calls.append(path)
    if path.endswith("expirylist"):
        return {"status": "success", "data": ["2026-12-31"]}
    return {"status": "success", "data": {"oc": {
        "23400": {"ce": {"last_price": 100, "quote_timestamp": "2026-12-10T09:00:00Z"}},
        "23450": {"ce": {"last_price": 80}},
    }}}
api._dhan_option_provider_payload = provider
if role == "producer":
    rows, expiry = api._dhan_option_rows("NIFTY", [23400])
    assert calls == ["optionchain/expirylist", "optionchain"]
    assert rows[0]["ce"]["quote_timestamp"] == "2026-12-10T09:00:00Z"
else:
    rows, expiry = api._dhan_option_rows("NIFTY", [23400, 23450])
    assert not calls
    assert rows[0]["ce"]["ltp"] == 100
    assert rows[1]["ce"]["ltp"] == 80
    now = datetime(2026, 12, 10, 9, 1, tzinfo=timezone.utc)
    for row, reason in zip(rows, ("stale", "missing")):
        try:
            verify_exchange_quote_timestamp(row["ce"]["quote_timestamp"], now=now)
        except QuoteFreshnessError as exc:
            assert reason in str(exc)
        else:
            raise AssertionError("unsafe cached quote accepted")
assert expiry == "2026-12-31"
"""
        service_root = Path(__file__).resolve().parents[1] / "trading-service"
        child_env = os.environ.copy()
        child_env["PYTHONPATH"] = os.pathsep.join([str(service_root), child_env.get("PYTHONPATH", "")])
        for role in ("producer", "consumer"):
            subprocess.run([sys.executable, "-c", broker_code, role],
                           cwd=service_root, env=child_env, check=True, timeout=20)
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.mark.parametrize("empty_chain,publish_ok,reason", [
    (True, True, "empty option-chain"),
    (False, False, "snapshot publication failed"),
])
def test_dhan_production_rejects_unusable_snapshot(monkeypatch, empty_chain, publish_ok, reason):
    from Backend.presentation.api import market_api as api

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(api, "_DHAN_OPTION_CACHE", {})
    monkeypatch.setattr(api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(api.redis_service, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(api.redis_service, "acquire_lock", lambda *a, **kw: "owner")
    monkeypatch.setattr(api.redis_service, "cooldown_remaining", lambda *a, **kw: None)
    monkeypatch.setattr(api.redis_service, "start_cooldown_if_lock_owner", lambda *a, **kw: True)
    monkeypatch.setattr(api.redis_service, "get_json", lambda key: "2026-12-31" if ":expiry:" in key else None)
    monkeypatch.setattr(api.redis_service, "set_json_if_lock_owner", lambda *a, **kw: publish_ok)
    released = []
    monkeypatch.setattr(api.redis_service, "release_lock", lambda name, token: released.append(token))
    chain = {} if empty_chain else {"23400": {"ce": {"last_price": 100}}}
    monkeypatch.setattr(api, "_dhan_option_provider_payload",
                        lambda *a: {"status": "success", "data": {"oc": chain}})
    with pytest.raises(RuntimeError, match=reason):
        api._dhan_option_rows("NIFTY", [23400])
    assert released == ["owner"]
    assert not api._DHAN_OPTION_CACHE


def test_dhan_production_ignores_preexisting_local_cache(monkeypatch):
    import hashlib
    from Backend.presentation.api import market_api as api

    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(api, "dhan_credentials", lambda: {"client_id": "test", "access_token": "placeholder"})
    identity = hashlib.sha256(b"test\x00placeholder").hexdigest()
    monkeypatch.setattr(api, "_DHAN_OPTION_CACHE", {
        ("NIFTY", (23400,), identity): (api.monotonic() + 60, [{"strike": 23400}], "2026-12-31"),
    })
    monkeypatch.setattr(api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(api.redis_service, "cooldown_remaining", lambda *a, **kw: None)
    monkeypatch.setattr(api.redis_service, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(api.redis_service, "acquire_lock", lambda *a, **kw: None)
    monkeypatch.setattr(api, "_dhan_option_provider_payload", lambda *a: pytest.fail("Unexpected broker request"))
    with pytest.raises(RuntimeError, match="coordination unavailable"):
        api._dhan_option_rows("NIFTY", [23400])


@pytest.mark.parametrize("payload", [
    {"status": "failure", "remarks": {"details": {"reason": "unavailable"}}},
    {"status": "failure", "remarks": {"details": ["unavailable"]}},
    {"status": "failure", "data": {"details": {"reason": "unavailable"}, "805": "Too many requests"}},
    {"status": "failure", "data": {"details": ["unavailable"], "805": "Too many requests"}},
])
def test_dhan_nested_error_payload_does_not_crash(payload):
    from Backend.presentation.api.market_api import _dhan_failure_message

    message = _dhan_failure_message(payload)
    assert isinstance(message, str)
    assert "rejected" in message
    if "data" in payload:
        assert "805" in message


def test_dhan_strict_cooldown_failure_blocks_broker(monkeypatch):
    from Backend.presentation.api import market_api as api
    monkeypatch.setenv("QUANTGRID_ENV", "production")
    def unavailable(name, *, strict=False):
        assert strict
        raise RuntimeError("Redis cooldown verification unavailable.")
    monkeypatch.setattr(api.redis_service, "cooldown_remaining", unavailable)
    monkeypatch.setattr(api.redis_service, "acquire_lock", lambda *a, **kw: pytest.fail("Unexpected lock"))
    monkeypatch.setattr(api, "_dhan_option_provider_payload", lambda *a: pytest.fail("Unexpected broker request"))
    with pytest.raises(RuntimeError, match="cooldown verification unavailable"):
        api._dhan_option_rows("NIFTY", [23400])


def test_dhan_lost_lease_rejects_response(monkeypatch):
    from Backend.presentation.api import market_api as api
    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(api.redis_service, "cooldown_remaining", lambda *a, **kw: None)
    monkeypatch.setattr(api.redis_service, "acquire_lock", lambda *a, **kw: "owner")
    monkeypatch.setattr(api.redis_service, "release_lock", lambda *a: True)
    monkeypatch.setattr(api.redis_service, "start_cooldown_if_lock_owner", lambda *a, **kw: True)
    monkeypatch.setattr(api.redis_service, "get_json", lambda key: "2026-12-31" if ":expiry:" in key else None)
    ownership = iter([True, True, False])
    monkeypatch.setattr(api.redis_service, "renew_lock", lambda *a, **kw: next(ownership))
    monkeypatch.setattr(api, "_dhan_option_provider_payload", lambda *a: {"status": "success", "data": {"oc": {"23400": {"ce": {"last_price": 100}}}}})
    monkeypatch.setattr(api.redis_service, "set_json_if_lock_owner", lambda *a, **kw: pytest.fail("Lost owner published snapshot"))
    with pytest.raises(RuntimeError, match="lease lost"):
        api._dhan_option_rows("NIFTY", [23400])


def test_yahoo_finnifty_without_verified_ticker_fails_before_network(monkeypatch):
    import pytest
    from Backend.domain.market_data.provider import MarketDataProviderError
    from Backend.infrastructure.market_data import yahoo_provider

    def unexpected_request(*args, **kwargs):
        pytest.fail("Unsupported FINNIFTY must not reach Yahoo")

    monkeypatch.setattr(yahoo_provider, "urlopen", unexpected_request)
    with pytest.raises(MarketDataProviderError, match="no verified FINNIFTY ticker"):
        yahoo_provider.YahooProvider().get_candles("FINNIFTY", "1m", "5d", 100)


@pytest.mark.parametrize("raw,reason", [
    ({"status": "failure", "remarks": "private detail"}, "reported failure"),
    ({"status": "failure", "remarks": {"error_code": "DH-902", "error_message": "private detail"}}, "DH-902: Data API plan required"),
    ({"status": "failure", "remarks": {"error_code": "808", "error_message": "private detail"}}, r"reported failure \(808\)"),
    ({"data": {}}, "no usable candles"),
    ({"data": {"timestamp": ["invalid"]}}, "malformed"),
])
def test_dhan_failed_history_does_not_mark_fetch(monkeypatch, raw, reason):
    from Backend.infrastructure.market_data import dhan_provider as module
    provider = module.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda symbol: {"security_id": "27", "exchange_segment": "IDX_I"})
    monkeypatch.setattr(module, "dhan_sdk_client", lambda: SimpleNamespace(intraday_minute_data=lambda **kwargs: raw))
    monkeypatch.setattr(provider, "mark_fetch", lambda: pytest.fail("failed response marked fresh"))
    with pytest.raises(module.MarketDataProviderError, match=reason):
        provider.get_candles("FINNIFTY", "1m", "5d", 30)


def test_dhan_ohlc_validation_and_index_segment(monkeypatch):
    from Backend.infrastructure.market_data import dhan_provider as module
    assert module._valid_ohlc(dict(open=100, high=102, low=99, close=101))
    for row in (dict(open=0, high=102, low=99, close=101),
                dict(open=100, high=98, low=99, close=101),
                dict(open=100, high=float("inf"), low=99, close=101)):
        assert not module._valid_ohlc(row)
    monkeypatch.delenv("DHAN_EXCHANGE_SEGMENT_FINNIFTY", raising=False)
    assert module._exchange_segment("FINNIFTY") == "IDX_I"


def test_dhan_chain_spacing_starts_after_slow_expiry(monkeypatch):
    from Backend.presentation.api import market_api

    clock = [100.0]
    deadlines = {}
    calls = []
    monkeypatch.setenv("QUANTGRID_ENV", "production")
    monkeypatch.setattr(market_api, "monotonic", lambda: clock[0])
    monkeypatch.setattr(market_api, "_DHAN_OPTION_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(market_api, "_DHAN_OPTION_CACHE", {})
    redis = market_api.redis_service
    monkeypatch.setattr(redis, "acquire_lock", lambda *a, **kw: "owner")
    monkeypatch.setattr(redis, "renew_lock", lambda *a, **kw: True)
    monkeypatch.setattr(redis, "release_lock", lambda *a: True)
    monkeypatch.setattr(redis, "get_json", lambda key: None)
    monkeypatch.setattr(redis, "set_json_if_lock_owner", lambda *a, **kw: True)
    monkeypatch.setattr(redis, "cooldown_remaining",
                        lambda name, **kw: max(0, deadlines.get(name, 0) - clock[0]))

    def start(lock_name, token, name, *, ttl_seconds):
        deadlines[name] = clock[0] + ttl_seconds
        return True

    def provider(path, body):
        calls.append(path)
        if path.endswith("expirylist"):
            clock[0] += 6
            return {"status": "success", "data": ["2026-12-31"]}
        return {"status": "success", "data": {"oc": {
            "23400": {"ce": {"last_price": 100}},
        }}}

    monkeypatch.setattr(redis, "start_cooldown_if_lock_owner", start)
    monkeypatch.setattr(market_api, "_dhan_option_provider_payload", provider)
    market_api._dhan_option_rows("NIFTY", [23400])
    with pytest.raises(RuntimeError, match="request spacing active"):
        market_api._dhan_option_rows("NIFTY", [23400])
    assert calls == ["optionchain/expirylist", "optionchain"]


@pytest.mark.parametrize("request_time,previous,forming", [
    ("2026-12-18T09:16:30+05:30", "2026-12-18T09:15:00+05:30", "2026-12-18T09:16:00+05:30"),
    ("2026-12-18T15:29:45+05:30", "2026-12-18T15:28:00+05:30", "2026-12-18T15:29:00+05:30"),
])
def test_dhan_history_excludes_bar_incomplete_when_request_started(
    monkeypatch, request_time, previous, forming,
):
    from Backend.infrastructure.market_data import dhan_provider as module
    from datetime import timedelta

    clock = [datetime.fromisoformat(request_time)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

    def response(**kwargs):
        assert kwargs["to_date"] == datetime.fromisoformat(request_time).strftime("%Y-%m-%d %H:%M:%S")
        # Simulate a slow response crossing the minute boundary.
        clock[0] += timedelta(minutes=2)
        return {"data": [
            dict(timestamp=stamp, open=100, high=105, low=99, close=101, volume=0)
            for stamp in (previous, forming)
        ]}

    provider = module.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda symbol: {
        "security_id": "13", "exchange_segment": "IDX_I",
    })
    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(module, "dhan_sdk_client", lambda: SimpleNamespace(intraday_minute_data=response))
    result = provider.get_candles("NIFTY", "1m", "5d", 100)
    assert [row["timestamp"] for row in result] == [previous]


def test_dhan_history_only_unfinished_does_not_mark_fetch(monkeypatch):
    from Backend.infrastructure.market_data import dhan_provider as module

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 18, 9, 15, 30, tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(tz)

    provider = module.DhanProvider()
    monkeypatch.setattr(provider, "_require_configured", lambda: None)
    monkeypatch.setattr(provider, "resolve_instrument", lambda symbol: {
        "security_id": "13", "exchange_segment": "IDX_I",
    })
    monkeypatch.setattr(module, "datetime", Clock)
    raw = {"data": [dict(timestamp="2026-12-18T09:15:00+05:30",
                         open=100, high=105, low=99, close=101, volume=0)]}
    monkeypatch.setattr(module, "dhan_sdk_client", lambda: SimpleNamespace(intraday_minute_data=lambda **kw: raw))
    monkeypatch.setattr(provider, "mark_fetch", lambda: pytest.fail("unfinished bar marked fresh"))
    with pytest.raises(module.MarketDataProviderError, match="no usable candles"):
        provider.get_candles("NIFTY", "1m", "5d", 100)
