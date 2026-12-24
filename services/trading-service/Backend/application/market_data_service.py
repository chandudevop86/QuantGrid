from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any

from Backend.application.candle_validation import validate_live_candle
from Backend.application.monitoring import (
    observe_market_data_cache,
    observe_market_data_delay,
    observe_market_data_error,
    observe_market_data_tick,
)
from Backend.application.redis_service import redis_service
from Backend.core.config import get_settings
from Backend.domain.market_data.provider import MarketDataProvider, MarketDataProviderError
from Backend.infrastructure.market_data import AngelProvider, DhanProvider, FyersProvider, KiteProvider, UpstoxProvider, YahooProvider
from Backend.infrastructure.market_data.registry import (
    create_market_data_provider,
    create_paper_market_data_provider,
)
from Backend.config import Provider
from Backend.application.provider_consensus_engine import (
    ProviderConsensusEngine,
)

from Backend.infrastructure.market_data.consensus_adapter import (
    ConsensusProviderAdapter,
)
from Backend.infrastructure.market_data import (
    AngelProvider,
    DhanProvider,
    FyersProvider,
    KiteProvider,
    UpstoxProvider,
    YahooProvider
)
_MEMORY_CACHE: dict[str, tuple[float, Any]] = {}


def cache_ttl_seconds() -> int:
    try:
        return max(1, int(os.getenv("QUANTGRID_MARKET_CACHE_TTL_SECONDS", "5")))
    except ValueError:
        return 5


class MarketDataService:
    def __init__(
    self,
    provider: MarketDataProvider | None = None,
    consensus_engine=None,
    ) -> None:

        self.settings = get_settings()

        self.provider = provider or select_market_data_provider(
            self.settings.market_data_provider,
            paper_failover=not self.settings.live_trading_enabled,
        )

        self.consensus_engine = consensus_engine

        self.ttl = cache_ttl_seconds()
    def get_ltp(self, symbol: str, *, mode: str = "paper") -> dict[str, Any]:
        self._assert_provider_allowed(mode)
        key = self._cache_key("ltp", symbol.upper())
        cached = self._cache_get(key)
        if cached and self._is_fresh(cached.get("timestamp")):
            observe_market_data_cache(self.provider.provider_name, "ltp", True)
            return {**cached, "cache_status": "fresh"}
        observe_market_data_cache(self.provider.provider_name, "ltp", False)
        try:
            payload = self.provider.get_ltp(symbol)
        except Exception:
            observe_market_data_error(self.provider.provider_name, "ltp")
            if mode != "live":
                stale = self._cache_get(key, allow_expired=True)
                if stale and self._is_fresh(stale.get("timestamp")):
                    return {**stale, "cache_status": "provider_error_fallback", "provider_error": True}
            raise
        normalized = self._normalize_ltp_payload(symbol, payload)
        self._validate_ltp(normalized, mode=mode)
        quote_fresh = self._is_fresh(normalized.get("timestamp"))
        if quote_fresh:
            self._cache_set(key, normalized)
            observe_market_data_tick(self.provider.provider_name, symbol)
        else:
            normalized["provider_warning"] = (
                normalized.get("provider_warning")
                or "exchange_quote_timestamp_unverified"
            )
        observe_market_data_delay(self.provider.provider_name, symbol, normalized.get("feed_delay_seconds"))
        return {**normalized, "cache_status": "fresh" if quote_fresh else "unverified"}
    def get_consensus_ltp(
        self,
        symbol: str,
    ) -> dict[str, Any]:

        if self.consensus_engine is None:
            raise RuntimeError(
                "Provider consensus engine not configured"
            )


        consensus = (
            self.consensus_engine
            .build_consensus(symbol)
        )


        return {
            "symbol": symbol,

            "ltp": consensus.consensus_price,

            "price": consensus.consensus_price,

            "provider": consensus.selected_provider,

            "confidence": consensus.confidence,

            "accepted": consensus.accepted,

            "failover_used": consensus.failover_used,

            "warnings": consensus.warnings,

            "diagnostics": consensus.diagnostics,
        }
    def get_candles(self, symbol: str, interval: str, period: str = "1d", limit: int = 100, *, mode: str = "paper") -> dict[str, Any]:
        self._assert_provider_allowed(mode)
        limit = max(1, min(int(limit), 5000))
        minimum = min(limit, 30) if period in {"5d", "7d"} else 1
        key = self._cache_key("candles-v3", mode, symbol.upper(), interval, period, str(limit))
        cached = self._cache_get(key)
        if cached and len(cached.get("candles", [])) >= minimum:
            observe_market_data_cache(self.provider.provider_name, "candles", True)
            return {**cached, "cache_status": "fresh"}
        observe_market_data_cache(self.provider.provider_name, "candles", False)
        try:
            candles = self.provider.get_candles(symbol, interval, period, limit)
            if len(candles) < minimum:
                raise MarketDataProviderError(f"Insufficient candle history: received {len(candles)}, required {minimum}.")
        except Exception:
            observe_market_data_error(self.provider.provider_name, "candles")
            if mode != "live":
                stale = self._cache_get(key, allow_expired=True)
                if stale and len(stale.get("candles", [])) >= minimum and _candles_fresh(stale.get("candles", []), interval):
                    return {**stale, "cache_status": "provider_error_fallback", "provider_error": True}
            raise
        if not candles:
            raise MarketDataProviderError("Market data provider returned no candles.")
        fetched_at = getattr(self.provider, "latest_fetch_at", None) or _utc_now()
        validation = validate_live_candle(
            candles,
            interval=interval,
            mode="live" if mode == "live" else "paper",
            source=self.provider.provider_name,
            provider_fetched_at=fetched_at,
        )
        
        if mode == "live" and not validation.valid_for_execution:
            raise MarketDataProviderError(f"Live market feed is stale or invalid: {validation.market_status}")
        payload = {
            "provider": self.provider.provider_name,
            "provider_name": self.provider.provider_name,
            "symbol": symbol.upper(),
            "market_symbol": self.provider.normalize_symbol(symbol),
            "interval": interval,
            "period": period,
            "source": "live" if self.provider.live_suitable else "demo",
            "fetched_at": fetched_at,
            "latest_fetch_at": fetched_at,
            "candles": candles,
            "validation": validation.model_dump(),
            "market_status": validation.market_status,
            "fresh": validation.valid_for_analysis,
            "stale": not validation.valid_for_analysis,
            "feed_delay_seconds": validation.delay_seconds,
        }
        self._cache_set(key, payload)
        observe_market_data_delay(self.provider.provider_name, symbol, validation.delay_seconds)
        return {**payload, "cache_status": "fresh"}

    def health(self, symbol: str = "NIFTY", interval: str = "1m") -> dict[str, Any]:
        errors: list[str] = []
        ltp_payload = None
        candle_payload = None
        try:
            ltp_payload = self.get_ltp(symbol, mode="paper")
        except Exception as exc:
            errors.append(str(exc))
        try:
            candle_payload = self.get_candles(symbol, interval, "1d", 100, mode="paper")
        except Exception as exc:
            errors.append(str(exc))

        for kind, payload in (("ltp", ltp_payload), ("candles", candle_payload)):
            if (payload or {}).get("provider_error"):
                errors.append(f"{kind}: provider retrieval failed; cached fallback used")

        # Probe first, then collect provider health so a paper-mode failover reports
        # the provider that actually served this health check rather than stale state
        # from before the probe.
        status = self.provider.health_check()
        active_provider = str(
            status.get("provider_name")
            or status.get("provider")
            or self.provider.provider_name
        )
        configured_provider = str(self.settings.market_data_provider)
        fallback_chain = list(status.get("fallback_chain") or [active_provider])
        failover_used = bool(status.get("failover_used"))
        latest_fetch_at = (
            (ltp_payload or {}).get("timestamp")
            or (candle_payload or {}).get("latest_fetch_at")
            or getattr(self.provider, "latest_fetch_at", None)
        )
        fresh = bool(
            (ltp_payload or {}).get("cache_status") == "fresh"
            and (candle_payload or {}).get("fresh")
        )
        feed_fresh = fresh and not errors
        live_suitable = bool(self.provider.live_suitable and not errors)
        execution_eligible = bool(
            live_suitable
            and feed_fresh
            and not failover_used
        )

        if errors:
            status_reason = "provider_error"
        elif failover_used:
            status_reason = "paper_failover_active"
        elif not feed_fresh:
            status_reason = "stale_market_data"
        else:
            status_reason = "healthy"

        return status | {
            "configured_provider": configured_provider,
            "active_provider": active_provider,
            "fallback_chain": fallback_chain,
            "failover_used": failover_used,
            "provider_mode": "failover" if failover_used else "primary",
            "latest_fetch_at": latest_fetch_at,
            "last_tick_time": (ltp_payload or {}).get("timestamp"),
            "feed_delay_seconds": (ltp_payload or candle_payload or {}).get("feed_delay_seconds"),
            "cache_status": "provider_error_fallback" if any((payload or {}).get("provider_error") for payload in (ltp_payload, candle_payload)) else (ltp_payload or candle_payload or {}).get("cache_status", "miss"),
            "fresh": feed_fresh,
            "stale": not feed_fresh,
            "degraded": bool(errors or failover_used or not feed_fresh),
            "live_suitable": live_suitable,
            "paper_suitable": self.provider.paper_suitable,
            "execution_eligible": execution_eligible,
            "status_reason": status_reason,
            "feed_status": _feed_status(self.provider, fresh=feed_fresh, errors=errors),
            "errors": errors,
        }

    def _assert_provider_allowed(self, mode: str) -> None:
        live_mode = mode == "live" or self.settings.live_trading_enabled
        if not live_mode:
            return
        if self.provider.provider_name == "yahoo" and self.settings.allow_yahoo_for_live:
            return
        if not self.provider.live_suitable:
            raise MarketDataProviderError(f"{self.provider.provider_name} market data is demo/paper only and cannot be used for live trading.")

    def _normalize_ltp_payload(self, symbol: str, payload: dict[str, Any]) -> dict[str, Any]:
        ltp = payload.get("ltp", payload.get("price"))
        # Never replace a missing exchange quote time with local fetch time.
        timestamp = payload.get("timestamp")
        delay = _feed_delay_seconds(timestamp)
        return {
            **payload,
            "provider": self.provider.provider_name,
            "provider_name": self.provider.provider_name,
            "symbol": symbol.upper(),
            "market_symbol": payload.get("market_symbol") or self.provider.normalize_symbol(symbol),
            "exchange": payload.get("exchange") or "NSE",
            "ltp": round(float(ltp), 2) if ltp not in {None, ""} else None,
            "price": round(float(ltp), 2) if ltp not in {None, ""} else None,
            "timestamp": timestamp,
            "source": "live" if self.provider.live_suitable else "demo",
            "feed_delay_seconds": delay,
            "provider_warning": payload.get("provider_warning") or self.provider.warning,
        }

    def _validate_ltp(self, payload: dict[str, Any], *, mode: str) -> None:
        try:
            ltp = float(payload["ltp"])
        except (TypeError, ValueError, OverflowError):
            ltp = float("nan")
        if not math.isfinite(ltp) or ltp <= 0:
            raise MarketDataProviderError("Market data LTP must be finite and positive.")
        if mode == "live":
            exchange_timezone = str(payload.get("exchange_timezone") or "")
            if exchange_timezone != "Asia/Kolkata":
                raise MarketDataProviderError(f"Live tick timezone must be Asia/Kolkata; got {exchange_timezone or 'unknown'}.")
            if not self._is_fresh(payload.get("timestamp")):
                raise MarketDataProviderError("Live tick is stale.")

    def _is_fresh(self, timestamp: Any) -> bool:
        delay = _feed_delay_seconds(timestamp)
        return delay is not None and delay <= self.ttl

    def _cache_key(self, *parts: str) -> str:
        return "quantgrid:market:" + ":".join([self.provider.provider_name, *parts])

    def _cache_get(self, key: str, *, allow_expired: bool = False) -> Any | None:
        cached = redis_service.get_json(key)
        if cached is not None:
            return cached
        item = _MEMORY_CACHE.get(key)
        if not item:
            return None
        expires_at, value = item
        if not allow_expired and datetime.now(timezone.utc).timestamp() > expires_at:
            _MEMORY_CACHE.pop(key, None)
            return None
        return value

    def _cache_set(self, key: str, value: Any) -> None:
        redis_service.set_json(key, value, ttl_seconds=self.ttl)
        _MEMORY_CACHE[key] = (datetime.now(timezone.utc).timestamp() + self.ttl, value)


def select_market_data_provider(
    name: str,
    *,
    paper_failover: bool = False,
) -> MarketDataProvider:
    provider = (name or Provider.DHAN).strip().lower()
    if paper_failover:
        return create_paper_market_data_provider(provider)
    return create_market_data_provider(provider)

def get_provider_consensus_engine():

    return ProviderConsensusEngine(
        providers=[
            DhanProvider(),
            FyersProvider(),
            KiteProvider(),
            UpstoxProvider(),
            AngelProvider(),
        ]
    )
def get_market_data_service() -> MarketDataService:

    consensus_engine = (
        get_provider_consensus_engine()
    )

    return MarketDataService(
        consensus_engine=consensus_engine
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _feed_delay_seconds(timestamp: Any) -> float | None:
    if timestamp is None:
        return None
    try:
        if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
            parsed = datetime.fromtimestamp(float(timestamp), timezone.utc)
        else:
            parsed = timestamp if isinstance(timestamp, datetime) else datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    age = (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()
    return age if age >= 0 else None


def _candles_fresh(candles: list[dict[str, Any]], interval: str) -> bool:
    if not candles:
        return False
    validation = validate_live_candle(candles, interval=interval, mode="paper")
    return validation.valid_for_analysis


def _feed_status(provider: MarketDataProvider, *, fresh: bool, errors: list[str]) -> str:
    if errors:
        return "FEED DOWN"
    if provider.provider_name == "yahoo":
        return "DEMO/YAHOO MODE"
    if fresh:
        return "LIVE FEED"
    return "DELAYED FEED"
def _strategy_candles(
    candles_response: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Return candles formatted for strategy execution.
    """

    candles = list(candles_response.get("candles") or [])
    volume_missing = (
        candles_response.get("volume_status")
        == "not_reported_for_index"
    )

    if volume_missing:
        for candle in candles:
            candle["volume"] = None

    return candles
