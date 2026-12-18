from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from Backend.application import worker


class _MarketService:
    def __init__(self, timestamp=None):
        self.timestamp = timestamp or datetime.now(timezone.utc).isoformat()

    def get_candles(self, symbol, *, interval, period, limit):
        return {
            "candles": [
                {
                    "timestamp": self.timestamp,
                    "open": 1,
                    "high": 1,
                    "low": 1,
                    "close": 1,
                    "volume": 1,
                }
            ]
        }


def test_periodic_auto_paper_skips_outside_market_hours(monkeypatch):
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=False))

    called = []
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: called.append(payload))

    result = worker._run_periodic_auto_paper()

    assert result == {"status": "outside_market_hours", "execution_mode": "paper"}
    assert called == []


def test_periodic_auto_paper_scans_each_candle_once(monkeypatch):
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    # Both scans must see the exact same market candle; creating a fresh
    # service each call would generate a new timestamp and simulate new data.
    market_service = _MarketService()
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: market_service.get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])

    calls = []

    def fake_auto_paper(payload):
        calls.append(payload)
        return {"status": "no_trade", "execution_mode": "paper", "candles_analyzed": 30}

    monkeypatch.setattr(worker, "_run_auto_paper_job", fake_auto_paper)

    first = worker._run_periodic_auto_paper()
    second = worker._run_periodic_auto_paper()

    assert first["execution_mode"] == "paper"
    assert first["symbols"]["NIFTY"]["status"] == "no_trade"
    assert len(calls) == 1
    assert calls[0]["symbol"] == "NIFTY"
    assert calls[0]["interval"] == "1m"
    assert calls[0]["period"] == "5d"

    assert second["symbols"]["NIFTY"]["status"] == "already_scanned"
    assert len(calls) == 1


def test_auto_paper_worker_forces_paper_execution(monkeypatch):
    captured = []

    def fake_run_live_analysis(payload, *, snapshot=None):
        captured.append(payload)
        return {"execution_mode": payload.execution_mode}

    monkeypatch.setattr(worker, "run_live_analysis", fake_run_live_analysis)

    result = worker._run_auto_paper_job(
        {
            "symbol": "NIFTY",
            "strategies": ["breakout"],
        }
    )

    assert result["execution_mode"] == "paper"
    assert len(captured) == 1
    assert captured[0].auto_trade is True
    assert captured[0].execution_mode == "paper"


def test_auto_paper_skips_stale_and_future_candles(monkeypatch):
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    calls = []
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: calls.append(payload))

    for timestamp in (
        (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    ):
        monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: _MarketService(timestamp).get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
        result = worker._run_periodic_auto_paper()
        assert result["symbols"]["NIFTY"]["status"] == "stale_candle"

    assert calls == []
    assert worker._LAST_AUTO_PAPER_CANDLE == {}


def test_candle_ingestion_provenance_uses_provider_not_paper_demo_label():
    assert worker._candle_storage_source({
        "provider": "yahoo", "source": "demo",
    }) == "yahoo"
    assert worker._candle_storage_source({
        "provider_name": "dhan", "source": "live",
    }) == "dhan"
    assert worker._candle_storage_source({"source": "demo"}) == "demo"
    assert worker._candle_storage_source({}) == "unknown"


def test_auto_paper_retries_failed_analysis_on_same_candle(monkeypatch):
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    market = _MarketService()
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: market.get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    responses = iter([
        {"strategies": {
            "breakout": {"error": "temporary failure"},
            "crt_tbs": {"trades": [{"status": "paper_simulated"}]},
        }},
        {"strategies": {"breakout": {"candles_analyzed": 30, "trades": [{"status": "paper_simulated"}]}}},
    ])
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: next(responses))

    assert worker._run_periodic_auto_paper()["status"] == "partial_failure"
    assert worker._LAST_AUTO_PAPER_CANDLE == {}
    assert worker._run_periodic_auto_paper()["status"] == "completed"
    assert worker._run_periodic_auto_paper()["symbols"]["NIFTY"]["status"] == "already_scanned"


def test_auto_paper_provider_failure_does_not_block_other_symbols(monkeypatch):
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY", "BANKNIFTY"])

    class Market(_MarketService):
        def get_candles(self, symbol, **kwargs):
            if symbol == "NIFTY":
                raise RuntimeError("provider unavailable")
            return super().get_candles(symbol, **kwargs)

    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: Market().get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
    calls = []

    def scan(payload):
        calls.append(payload["symbol"])
        return {"status": "no_trade", "candles_analyzed": 30}

    monkeypatch.setattr(worker, "_run_auto_paper_job", scan)
    result = worker._run_periodic_auto_paper()
    assert result["status"] == "partial_failure"
    assert result["symbols"]["NIFTY"]["status"] == "market_data_error"
    assert calls == ["BANKNIFTY"]
    assert "NIFTY" not in worker._LAST_AUTO_PAPER_CANDLE


def test_auto_paper_reports_insufficient_history(monkeypatch):
    worker._LAST_AUTO_PAPER_CANDLE.clear()
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    market = _MarketService()
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: market.get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: {
        "strategies": {"breakout": {"candles_analyzed": 1, "trades": []}}
    })
    result = worker._run_periodic_auto_paper()
    assert result["status"] == "partial_failure"
    assert result["symbols"]["NIFTY"]["status"] == "insufficient_history"
    repeated = worker._run_periodic_auto_paper()
    assert repeated["status"] == "partial_failure"
    assert repeated["symbols"]["NIFTY"]["status"] == "insufficient_history"


def test_auto_paper_recovers_only_after_new_valid_candle(monkeypatch):
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_CANDLE", {})
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_INSUFFICIENT", {})
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    market = _MarketService((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: market.get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    calls = []

    def scan(payload):
        calls.append(payload)
        return {"candles_analyzed": 1 if len(calls) == 1 else 30}

    monkeypatch.setattr(worker, "_run_auto_paper_job", scan)
    assert worker._run_periodic_auto_paper()["status"] == "partial_failure"
    assert worker._run_periodic_auto_paper()["status"] == "partial_failure"
    assert len(calls) == 1
    market.timestamp = datetime.now(timezone.utc).isoformat()
    assert worker._run_periodic_auto_paper()["status"] == "completed"
    assert len(calls) == 2
    assert worker._LAST_AUTO_PAPER_INSUFFICIENT == {}


@pytest.mark.parametrize("analysis", [{}, {"candles_analyzed": None}, {"candles_analyzed": "30"}, {"candles_analyzed": True}, {"candles_analyzed": -1}, {"candles_analyzed": 30.5}])
def test_auto_paper_rejects_invalid_candle_count_without_replay(monkeypatch, analysis):
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_CANDLE", {})
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_INSUFFICIENT", {})
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    market = _MarketService()
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, interval, limit: market.get_candles(symbol, interval=interval, period="1d", limit=limit)["candles"])
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    calls = []

    def scan(payload):
        calls.append(payload)
        return {"strategies": {"breakout": analysis}}

    monkeypatch.setattr(worker, "_run_auto_paper_job", scan)
    for _ in range(2):
        result = worker._run_periodic_auto_paper()
        assert result["status"] == "partial_failure"
        assert result["symbols"]["NIFTY"]["status"] == "insufficient_history"
    assert len(calls) == 1


def test_periodic_scan_blocks_uncompleted_snapshot(monkeypatch):
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    monkeypatch.setattr(worker, "latest_candles", lambda *args: [{"timestamp": datetime.now(timezone.utc).isoformat()}])
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": False})
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: pytest.fail("unsafe scan"))
    assert worker._run_periodic_auto_paper()["status"] == "partial_failure"


def test_strategy_batch_reuses_snapshot_and_isolates_mutations(monkeypatch):
    from Backend.application import live_analysis_worker as analysis

    # Bind the actual analysis function to this worker instance after suite reloads.
    monkeypatch.setattr(worker, "run_live_analysis", analysis.run_live_analysis)

    calls = []
    seen = []
    def fetch(symbol, interval="1m", period="1d"):
        calls.append((symbol, interval, period))
        return {"candles": [{"timestamp": "2026-12-11T09:15:00+05:30", "close": 100}], "source": "dhan"}

    def strategy(self, **kwargs):
        seen.append(kwargs["data"][0]["close"])
        kwargs["data"][0]["close"] = 999
        return []

    monkeypatch.setattr(analysis, "get_candles", fetch)
    monkeypatch.setattr(analysis.TradingService, "run_strategy", strategy)
    monkeypatch.setattr(analysis, "split_signals", lambda *a, **k: ([], [], []))
    monkeypatch.setattr(analysis, "validate_signals", lambda *a, **k: ([], "dhan"))
    monkeypatch.setattr(analysis, "analyze_market_structure", lambda *a, **k: {})
    monkeypatch.setattr(analysis, "kill_switch_status", lambda: {"active": True})
    monkeypatch.setenv("QUANTGRID_AUTO_OPTION_PAPER_CANDIDATES", "false")
    result = worker._run_auto_paper_job({"symbol": "NIFTY", "strategies": ["breakout", "crt_tbs"]})
    assert all("error" not in item for item in result["strategies"].values())
    assert len(calls) == 4
    assert seen == [100, 100]
    worker._run_auto_paper_job({"symbol": "NIFTY", "strategies": ["breakout", "crt_tbs"]})
    assert len(calls) == 8


def test_standalone_analysis_does_not_mutate_provider_response(monkeypatch):
    from Backend.application import live_analysis_worker as analysis

    response = {"candles": [{"timestamp": "2026-12-11T09:15:00+05:30", "close": 100}], "source": "dhan"}
    def mutate(self, **kwargs):
        kwargs["data"][0]["close"] = 999
        return []

    monkeypatch.setattr(analysis, "get_candles", lambda *a, **k: response)
    monkeypatch.setattr(analysis.TradingService, "run_strategy", mutate)
    monkeypatch.setattr(analysis, "split_signals", lambda *a, **k: ([], [], []))
    monkeypatch.setattr(analysis, "validate_signals", lambda *a, **k: ([], "dhan"))
    monkeypatch.setattr(analysis, "analyze_market_structure", lambda *a, **k: {})
    analysis.run_live_analysis(analysis.LiveAnalysisPayload(symbol="NIFTY"))
    assert response["candles"][0]["close"] == 100


def test_provider_outage_fallback_blocks_auto_execution(monkeypatch):
    from Backend.application import live_analysis_worker as analysis
    from Backend.application.market_data_service import MarketDataService
    from types import SimpleNamespace

    class OfflineDhan:
        provider_name = "dhan"

        def get_candles(self, *args):
            raise OSError("simulated provider outage")

    service = MarketDataService(provider=OfflineDhan())
    cached = {"candles": [{"timestamp": "2026-12-11T09:15:00+05:30", "close": 100}], "source": "live"}
    monkeypatch.setattr(service, "_assert_provider_allowed", lambda mode: None)
    monkeypatch.setattr(service, "_cache_get", lambda key, allow_expired=False: cached if allow_expired else None)
    import Backend.application.market_data_service as market
    monkeypatch.setattr(market, "_candles_fresh", lambda *a: True)
    fallback = service.get_candles("NIFTY", "1m")
    assert fallback["cache_status"] == "provider_error_fallback"
    assert fallback["provider_error"] is True
    monkeypatch.setattr(analysis, "get_candles", lambda *a, **k: fallback)
    monkeypatch.setattr(analysis.TradingService, "run_strategy", lambda *a, **k: [])
    monkeypatch.setattr(analysis, "split_signals", lambda *a, **k: ([], [], []))
    monkeypatch.setattr(analysis, "validate_signals", lambda *a, **k: ([], "dhan"))
    monkeypatch.setattr(analysis, "analyze_market_structure", lambda *a, **k: {})
    monkeypatch.setattr(analysis, "kill_switch_status", lambda: {"active": False})
    monkeypatch.setattr(analysis, "validate_live_candle", lambda *a, **k: SimpleNamespace(
        valid_for_execution=True, market_status="LIVE MARKET", model_dump=lambda: {}))
    result = analysis.run_live_analysis(analysis.LiveAnalysisPayload(symbol="NIFTY", auto_trade=True))
    assert result["auto_trade_blocked_reason"] == "MARKET_DATA_NOT_EXECUTABLE: PROVIDER_ERROR_FALLBACK"
    assert result["trades"] == []


def test_generic_paper_persistence_rechecks_candle_readiness(monkeypatch):
    from Backend.application import live_analysis_worker as analysis
    from types import SimpleNamespace

    signal = SimpleNamespace()
    monkeypatch.setattr(analysis, "validate_execution_constraints",
                        lambda signal: SimpleNamespace(accepted=True))
    monkeypatch.setattr(analysis.ExecutionEngine, "order_from_signal", lambda *a: object())
    monkeypatch.setattr(analysis, "requested_quantity", lambda signal: 1)
    monkeypatch.setattr(analysis, "apply_order_constraints", lambda *a: object())
    def forbidden(*args, **kwargs):
        raise AssertionError("stale candle must not persist a paper trade")
    monkeypatch.setattr(analysis, "create_paper_trade", forbidden)
    result = analysis._generate_paper_trades([signal], candle_ready=lambda: False)
    assert result[0]["status"] == "no_trade"
    assert result[0]["reason"] == "MARKET_DATA_NOT_EXECUTABLE: COMPLETED_CANDLE_REQUIRED"


def test_provider_fallback_health_is_degraded_even_with_fresh_ltp(monkeypatch):
    from Backend.application.market_data_service import MarketDataService
    from types import SimpleNamespace

    provider = SimpleNamespace(provider_name="dhan", live_suitable=True,
                               paper_suitable=True, health_check=lambda: {"status": "available"})
    service = MarketDataService(provider=provider)
    monkeypatch.setattr(service, "get_ltp", lambda *a, **k: {"cache_status": "fresh"})
    monkeypatch.setattr(service, "get_candles", lambda *a, **k: {
        "cache_status": "provider_error_fallback", "provider_error": True, "fresh": True})
    result = service.health()
    assert result["degraded"] is True
    assert result["fresh"] is False
    assert result["execution_eligible"] is False
    assert result["status_reason"] == "provider_error"
    assert result["feed_status"] == "FEED DOWN"
    assert result["cache_status"] == "provider_error_fallback"


def test_periodic_scan_blocks_shared_ingestion_failure(monkeypatch):
    from Backend.application.redis_service import redis_service
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_CANDLE", {})
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    monkeypatch.setattr(worker, "latest_candles", lambda *args: [{"timestamp": datetime.now(timezone.utc).isoformat()}])
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {"execution_fresh": True})
    monkeypatch.setattr(redis_service, "get_json", lambda key: {"healthy": False})
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: pytest.fail("unsafe scan"))
    assert worker._run_periodic_auto_paper()["symbols"]["NIFTY"]["status"] == "stale_candle"
    assert worker._LAST_AUTO_PAPER_CANDLE == {}


def test_ingestion_failed_publication_prevents_provider_fetch(monkeypatch):
    monkeypatch.setattr(worker, "_candle_market_hours_only", lambda: False)
    monkeypatch.setattr(worker, "_candle_symbols", lambda: ["NIFTY"])
    monkeypatch.setattr(worker, "get_market_data_service", lambda: SimpleNamespace(get_candles=lambda *a, **k: pytest.fail("unsafe fetch")))
    monkeypatch.setattr(worker, "publish_ingestion_outcome", lambda *args: False)
    worker._run_candle_ingestion()


def test_periodic_scan_opening_pending_requires_verified_ingestion_and_expires(monkeypatch):
    from Backend.application.market_data_readiness import stored_market_data_readiness
    from Backend.application.redis_service import redis_service

    opening = datetime.fromisoformat("2026-12-18T09:15:00+05:30")
    clock = opening + timedelta(seconds=25)
    timestamp = "2026-12-17T15:29:00+05:30"
    outcome = {"healthy": True}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz) if tz else clock.replace(tzinfo=None)

    monkeypatch.setattr(worker, "datetime", Clock)
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_CANDLE", {})
    monkeypatch.setattr(worker, "_LAST_AUTO_PAPER_INSUFFICIENT", {})
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY"])
    monkeypatch.setattr(worker, "latest_candles", lambda *args: [{"timestamp": timestamp}])
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: stored_market_data_readiness(stamp, now=clock))
    monkeypatch.setattr(redis_service, "get_json", lambda key: outcome)
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: pytest.fail("unsafe opening scan"))
    monkeypatch.setenv("QUANTGRID_FEED_DELAY_TOLERANCE_SECONDS", "60")
    monkeypatch.setenv("QUANTGRID_CANDLE_REJECT_SECONDS", "300")

    pending = worker._run_periodic_auto_paper()
    assert pending["status"] == "opening_bar_pending"
    assert pending["symbols"]["NIFTY"]["status"] == "opening_bar_pending"
    assert pending["opening_pending_until"] == "2026-12-18T03:47:00+00:00"
    assert worker._LAST_AUTO_PAPER_CANDLE == {}

    for outcome in ({"healthy": False}, None, {"healthy": 1}):
        failed = worker._run_periodic_auto_paper()
        assert failed["status"] == "partial_failure"
        assert failed["symbols"]["NIFTY"]["status"] == "stale_candle"
        assert "opening_pending_until" not in failed

    outcome = {"healthy": True}
    clock = opening + timedelta(minutes=2)
    assert worker._run_periodic_auto_paper()["status"] == "partial_failure"
    assert worker._LAST_AUTO_PAPER_CANDLE == {}

    timestamp = "2026-12-18T09:15:00+05:30"
    calls = []
    def scan(payload):
        calls.append(payload["symbol"])
        return {"status": "no_trade", "candles_analyzed": 30}
    monkeypatch.setattr(worker, "_run_auto_paper_job", scan)
    assert worker._run_periodic_auto_paper()["status"] == "completed"
    assert worker._run_periodic_auto_paper()["symbols"]["NIFTY"]["status"] == "already_scanned"
    assert calls == ["NIFTY"]


def test_periodic_scan_opening_pending_cannot_mask_another_symbol_failure(monkeypatch):
    monkeypatch.setattr(worker, "get_market_session", lambda: SimpleNamespace(market_live=True))
    monkeypatch.setattr(worker, "_auto_paper_symbols", lambda: ["NIFTY", "BANKNIFTY"])
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(worker, "latest_candles", lambda symbol, *args: [{"timestamp": now.isoformat()}] if symbol == "NIFTY" else [])
    monkeypatch.setattr(worker, "stored_market_data_readiness", lambda stamp: {
        "healthy": True, "execution_fresh": False, "reason": "opening_bar_pending",
        "opening_pending_until": (now + timedelta(seconds=30)).isoformat(),
    })
    monkeypatch.setattr(worker, "apply_ingestion_outcome", lambda readiness, *args: readiness)
    monkeypatch.setattr(worker, "_run_auto_paper_job", lambda payload: pytest.fail("unsafe opening scan"))
    result = worker._run_periodic_auto_paper()
    assert result["status"] == "partial_failure"
    assert result["symbols"]["NIFTY"]["status"] == "opening_bar_pending"
    assert result["symbols"]["BANKNIFTY"]["status"] == "no_market_data"
    assert "opening_pending_until" not in result
