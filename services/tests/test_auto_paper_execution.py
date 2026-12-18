from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from conftest import make_admin_headers

from Backend.domain.models.signal import StrategySignal


def _candles() -> list[dict]:
    return [
        {"timestamp": "2026-05-22T15:28:00+05:30", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
        {"timestamp": "2026-05-22T15:29:00+05:30", "open": 101, "high": 103, "low": 100, "close": 102, "volume": 1000},
        {"timestamp": "2026-05-22T15:30:00+05:30", "open": 102, "high": 104, "low": 101, "close": 103, "volume": 1000},
    ]


def _market_response(interval: str = "1m") -> dict:
    return {
        "symbol": "NIFTY",
        "market_symbol": "^NSEI",
        "interval": interval,
        "period": "1d",
        "source": "yahoo-finance",
        "volume_status": "reported",
        "fetched_at": "2026-05-22T10:01:00+00:00",
        "candles": _candles(),
    }


@pytest.mark.parametrize(("now", "expected_status"), [
    ("2026-05-22T15:40:00+05:30", "MARKET CLOSED"),
    ("2026-05-25T09:05:00+05:30", "PREMARKET"),
    ("2026-05-25T10:00:00+05:30", "DELAYED FEED"),
    ("2026-05-23T10:00:00+05:30", "WEEKEND"),
    ("2026-05-28T10:00:00+05:30", "HOLIDAY"),
])
def test_auto_paper_returns_per_strategy_diagnostics(app_client, monkeypatch, now, expected_status):
    import Backend.presentation.api.execution as execution_api
    from Backend.application.trading_service import TradingService

    monkeypatch.setattr(execution_api.market_service, "get_candles", lambda symbol, interval="1m", period="1d", limit=150: _market_response(interval))
    monkeypatch.setattr(TradingService, "run_strategy", lambda self, **kwargs: [])
    validate = execution_api.validate_live_candle
    monkeypatch.setattr(
        execution_api,
        "validate_live_candle",
        lambda *args, **kwargs: validate(*args, **kwargs, now=datetime.fromisoformat(now)),
    )

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/auto-paper",
        json={"symbol": "NIFTY", "strategies": ["amd", "breakout"]},
        headers=headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "no_trade"
    assert payload["symbol"] == "NIFTY"
    assert payload["reason"] == "No validated signal found across auto-scan strategies."
    assert set(payload["strategy_diagnostics"]) == {"amd", "breakout"}
    assert payload["strategy_diagnostics"]["amd"]["raw_signals"] == 0
    assert payload["validation"]["market_status"] == expected_status
    assert payload["validation"]["valid_for_execution"] is False


def test_auto_paper_submits_first_validated_signal(app_client, monkeypatch):
    import Backend.presentation.api.execution as execution_api
    import Backend.application.execution.execution_pipeline as execution_pipeline
    from Backend.application.trading_service import TradingService

    signal = StrategySignal(
        strategy_name="AMD + FVG + Supply/Demand",
        symbol="NIFTY",
        side="BUY",
        entry_price=103,
        stop_loss=100,
        target_price=110,
        signal_time=datetime.fromisoformat("2026-05-22T15:30:00+05:30"),
        metadata={"score": 9, "quantity": 75},
    )

    monkeypatch.setattr(execution_api.market_service, "get_candles", lambda symbol, interval="1m", period="1d", limit=150: _market_response(interval))
    monkeypatch.setattr(TradingService, "run_strategy", lambda self, **kwargs: [signal] if kwargs["strategy_name"] == "amd" else [])
    monkeypatch.setattr(execution_api, "validate_signals", lambda raw, **kwargs: (raw, "live"))
    monkeypatch.setattr(execution_api, "diagnose_signal_run", lambda raw, **kwargs: ["validated"])
    monkeypatch.setattr(execution_pipeline, "market_aligned", lambda item: True)
    monkeypatch.setattr(
        execution_api,
        "validate_live_candle",
        lambda *args, **kwargs: SimpleNamespace(
            valid=True,
            valid_for_analysis=True,
            valid_for_execution=True,
            market_status="LIVE MARKET",
            model_dump=lambda: {
                "valid": True,
                "valid_for_analysis": True,
                "valid_for_execution": True,
                "market_status": "LIVE MARKET",
            },
        ),
    )
    monkeypatch.setattr(execution_pipeline, "validate_live_candle", execution_api.validate_live_candle)
    monkeypatch.setattr(
        execution_pipeline,
        "decide_signal",
        lambda item, **kwargs: SimpleNamespace(
            score=9,
            regime="TRENDING",
            to_dict=lambda: {
                "allowed": True,
                "status": "ACTIVE",
                "reason": "OK",
                "score": 9,
                "regime": "TRENDING",
            },
        ),
    )
    monkeypatch.setattr(execution_pipeline, "evaluate_risk_gate", lambda decision: SimpleNamespace(allowed=True, reason="OK"))
    risk_payload = {
        "allowed": True,
        "reason": "OK",
        "risk_amount": 225.0,
        "max_allowed_risk": 1000.0,
        "details": {"risk_engine": {"risk_score": 100, "blocked_by": [], "warnings": []}},
    }
    monkeypatch.setattr(
        execution_pipeline,
        "validate_order_risk",
        lambda *args, **kwargs: SimpleNamespace(**risk_payload, to_dict=lambda: risk_payload),
    )
    monkeypatch.setattr(
        execution_pipeline,
        "validate_execution_constraints",
        lambda item: SimpleNamespace(
            accepted=True,
            reason="OK",
            quantity=75,
            lot_size=75,
            notional=7725,
            required_margin=7725,
        ),
    )

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/auto-paper",
        json={"symbol": "NIFTY", "strategies": ["amd", "breakout"]},
        headers=headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "paper_order_submitted"
    assert payload["strategy"] == "AMD + FVG + Supply/Demand"
    assert payload["signal"] == "BUY"
    assert payload["entry"] == 103
    assert payload["stop"] == 100
    assert payload["target"] == 110
    assert payload["reason"] == "OK"
    assert "amd" in payload["strategy_diagnostics"]


def test_auto_paper_rejects_valid_signal_after_market_close(app_client, monkeypatch):
    import Backend.presentation.api.execution as execution_api
    from Backend.application.trading_service import TradingService

    signal = StrategySignal(
        strategy_name="AMD + FVG + Supply/Demand",
        symbol="NIFTY",
        side="BUY",
        entry_price=103,
        stop_loss=100,
        target_price=110,
        signal_time=datetime.fromisoformat("2026-05-22T15:30:00+05:30"),
        metadata={"score": 9, "quantity": 75},
    )

    monkeypatch.setattr(execution_api.market_service, "get_candles", lambda symbol, interval="1m", period="1d", limit=150: _market_response(interval))
    monkeypatch.setattr(TradingService, "run_strategy", lambda self, **kwargs: [signal])
    monkeypatch.setattr(execution_api, "validate_signals", lambda raw, **kwargs: (raw, "live"))
    monkeypatch.setattr(execution_api, "diagnose_signal_run", lambda raw, **kwargs: ["validated"])
    validate = execution_api.validate_live_candle
    monkeypatch.setattr(
        execution_api,
        "validate_live_candle",
        lambda *args, **kwargs: validate(
            *args, **kwargs, now=datetime.fromisoformat("2026-05-22T15:40:00+05:30"),
        ),
    )

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/auto-paper",
        json={"symbol": "NIFTY", "strategies": ["amd"]},
        headers=headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "rejected"
    assert payload["reason"].startswith("MARKET_NOT_LIVE_FOR_EXECUTION:")


def test_manual_paper_rejects_invalid_signal_side(app_client, monkeypatch):
    import Backend.presentation.api.execution as execution_api

    monkeypatch.setattr(
        execution_api,
        "validate_live_candle",
        lambda *args, **kwargs: SimpleNamespace(valid_for_execution=True, model_dump=lambda: {}),
    )

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/order",
        json={
            "strategy_name": "bad",
            "symbol": "NIFTY",
            "side": "HOLD",
            "entry_price": 103,
            "stop_loss": 100,
            "target_price": 110,
            "signal_time": "2026-05-22T10:00:00Z",
            "metadata": {"score": 9, "quantity": 75},
        },
        headers=headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "rejected"
    assert payload["reason"] == "INVALID_SIDE"


def test_manual_paper_rejects_buy_signal_with_stop_above_entry(app_client, monkeypatch):
    import Backend.presentation.api.execution as execution_api

    monkeypatch.setattr(
        execution_api,
        "validate_live_candle",
        lambda *args, **kwargs: SimpleNamespace(valid_for_execution=True, model_dump=lambda: {}),
    )

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/order",
        json={
            "strategy_name": "bad-risk",
            "symbol": "NIFTY",
            "side": "BUY",
            "entry_price": 103,
            "stop_loss": 105,
            "target_price": 110,
            "signal_time": "2026-05-22T10:00:00Z",
            "metadata": {"score": 9, "quantity": 75},
        },
        headers=headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "rejected"
    assert payload["reason"] == "BUY_STOP_MUST_BE_BELOW_ENTRY"




def test_auto_paper_passes_explicit_multi_timeframe_inputs(app_client, monkeypatch):
    import Backend.presentation.api.execution as execution_api
    from Backend.application.trading_service import TradingService

    calls = []

    def fake_market(symbol, interval="1m", period="1d", limit=150):
        calls.append((interval, limit))
        return _market_response(interval)

    captured_params = {}

    def fake_run_strategy(self, **kwargs):
        captured_params.update(kwargs.get("params") or {})
        return []

    monkeypatch.setattr(execution_api.market_service, "get_candles", fake_market)
    monkeypatch.setattr(TradingService, "run_strategy", fake_run_strategy)

    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/auto-paper",
        json={"symbol": "NIFTY", "strategies": ["mtfa"]},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "no_trade"
    assert ("1m", 500) in calls
    assert ("5m", 500) in calls
    assert ("15m", 500) in calls
    assert ("60m", 500) in calls
    assert captured_params["live_mode"] is True

    for key in (
        "m5_candles",
        "m15_candles",
        "mtf_candles",
        "h1_candles",
        "h4_candles",
        "htf_candles",
        "daily_candles",
    ):
        assert key in captured_params


def test_auto_paper_rejects_unsupported_dhan_interval(app_client):
    headers = make_admin_headers(app_client)
    response = app_client.post(
        "/execution/auto-paper",
        json={"symbol": "NIFTY", "interval": "1d"},
        headers=headers,
    )

    assert response.status_code == 422
