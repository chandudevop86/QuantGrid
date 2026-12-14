from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from copy import deepcopy
from typing import Any

from pydantic import BaseModel

from Backend.application.candle_validation import validate_live_candle, normalize_timestamp, _interval_seconds
from Backend.application.market_data_readiness import stored_market_data_readiness
from Backend.application.dto import serialize_signal
from Backend.application.job_events import publish_job_update
from Backend.application.kill_switch import kill_switch_status
from Backend.application.job_store import claim_job, claim_next_queued_job, update_job, utc_now
from Backend.application.notifications import alert_job_finished
from Backend.application.paper_trade_store import create_paper_trade
from Backend.application.option_contract_resolver import OptionContractResolver, OptionSelectionError
from Backend.application.signal_validation import validate_signals
from Backend.application.signal_quality import split_signals
from Backend.domain.engine.order_factory import ExecutionEngine
from Backend.domain.execution_constraints import apply_order_constraints, requested_quantity, validate_execution_constraints
from Backend.domain.models.order import Order
from Backend.domain.models.signal import StrategySignal
from Backend.domain.market_structure import analyze_market_structure
from Backend.application.trading_service import TradingService
from Backend.application.market_data_service import MarketDataService

logger = logging.getLogger(__name__)
JOB_START_DELAY_SECONDS = 0.75

market_service = MarketDataService()


def get_candles(symbol: str, interval: str = "1m", period: str = "1d") -> dict[str, Any]:
    """Stable market-data boundary used by the worker and its deterministic tests."""
    return market_service.get_candles(symbol, interval=interval, period=period)


class LiveAnalysisPayload(BaseModel):
    symbol: str
    interval: str = "1m"
    period: str = "1d"
    strategy: str = "breakout"
    capital: float = 100000
    risk_pct: float = 2
    rr_ratio: float = 2
    auto_trade: bool = False
    execution_mode: str = "paper"


def _serialize_order(order: Order) -> dict[str, Any]:
    serialized = asdict(order)
    if order.created_at is not None:
        serialized["created_at"] = order.created_at.isoformat()
    return serialized


def _generate_paper_trades(signals: list[StrategySignal], *, candle_ready=None) -> list[dict[str, Any]]:
    execution_engine = ExecutionEngine()
    trades: list[dict[str, Any]] = []
    for signal in signals:
        constraints = validate_execution_constraints(signal)
        if not constraints.accepted:
            trades.append({
                "status": "no_trade",
                "source": "auto_signal",
                "reason": constraints.reason,
                "lot_size": constraints.lot_size,
                "rounded_quantity": constraints.quantity,
                "required_margin": constraints.required_margin,
            })
            continue

        order = apply_order_constraints(
            execution_engine.order_from_signal(signal),
            constraints,
            requested_quantity(signal),
        )
        if candle_ready is not None and not candle_ready():
            trades.append({"status": "no_trade", "source": "auto_signal", "reason": "MARKET_DATA_NOT_EXECUTABLE: COMPLETED_CANDLE_REQUIRED"})
            continue
        saved = create_paper_trade(
            {
                "strategy": signal.strategy_name,
                "symbol": signal.symbol,
                "side": signal.side,
                "entry": signal.entry_price,
                "stop_loss": signal.stop_loss,
                "target": signal.target_price,
                "status": "paper_simulated",
                "pnl": 0.0,
                "quantity": order.quantity,
                "reason": "OK",
                "score": signal.metadata.get("score") or signal.metadata.get("total_score") or 0,
                "regime": signal.metadata.get("regime"),
                "signal_time": signal.signal_time.isoformat(),
            }
        )
        trades.append({
            "status": "paper_simulated",
            "source": "auto_signal",
            "order": _serialize_order(order),
            "paper_trade_id": saved["id"],
        })
    return trades


def _prepare_strategy_candles(candles_response: dict[str, Any]) -> list[dict[str, Any]]:
    candles = list(candles_response.get("candles", []))
    if candles_response.get("volume_status") == "not_reported_for_index":
        return [{**candle, "volume": None} for candle in candles]
    return candles


def _paper_option_candidate(signals: list[StrategySignal]) -> dict[str, Any]:
    """Inspect a verified CE/PE contract, without placing or simulating fills."""
    if not signals:
        return {"status": "no_trade", "reason": "no_validated_signal"}
    signal = signals[0]
    if signal.symbol.upper() != "NIFTY" or signal.side.upper() not in {"BUY", "SELL"}:
        return {"status": "no_trade", "reason": "unsupported_option_signal"}
    option_type = "CE" if signal.side.upper() == "BUY" else "PE"
    try:
        from Backend.presentation.api.market_api import get_option_chain

        chain = get_option_chain("NIFTY", _role="trader")
        return OptionContractResolver().resolve(
            symbol="NIFTY", option_type=option_type, chain=chain
        )
    except OptionSelectionError as exc:
        return {"status": "no_trade", "reason": str(exc)}
    except Exception:
        logger.exception("Paper NIFTY option-chain inspection failed")
        return {"status": "no_trade", "reason": "option_chain_unavailable"}


def run_live_analysis(payload: LiveAnalysisPayload, *, snapshot: dict | None = None) -> dict[str, Any]:
    execution_mode = payload.execution_mode.strip().lower()
    if execution_mode != "paper":
        raise ValueError("Live auto-trading is disabled; only paper execution is supported.")

    def load(interval: str, period: str) -> dict:
        key = (payload.symbol.upper(), interval, period)
        if snapshot is None:
            return deepcopy(get_candles(payload.symbol, interval=interval, period=period))
        if key not in snapshot:
            snapshot[key] = deepcopy(get_candles(payload.symbol, interval=interval, period=period))
        return deepcopy(snapshot[key])

    candles_response = load(payload.interval, payload.period)
    confirmation_response = load("5m", payload.period)
    trend_response = load("15m", payload.period)
    hourly_response = load("1h", "5d")
    if payload.auto_trade:
        now = datetime.now(timezone.utc)
        for response, interval in ((candles_response, payload.interval), (confirmation_response, "5m"), (trend_response, "15m"), (hourly_response, "1h")):
            response["candles"] = [bar for bar in response.get("candles", []) if (stamp := normalize_timestamp(bar.get("timestamp"))) is not None and stamp + timedelta(seconds=_interval_seconds(interval)) <= now]
    candles = _prepare_strategy_candles(candles_response)
    confirmation_candles = _prepare_strategy_candles(confirmation_response)
    trend_candles = _prepare_strategy_candles(trend_response)
    hourly_candles = _prepare_strategy_candles(hourly_response)
    execution_timestamp = candles[-1].get("timestamp") if candles else None
    service = TradingService()
    candle_validation = validate_live_candle(
        candles,
        interval=payload.interval,
        mode="paper",
        source=candles_response.get("source"),
        provider_fetched_at=candles_response.get("fetched_at"),
    )
    raw_signals = service.run_strategy(
        strategy_name=payload.strategy,
        data=candles,
        symbol=payload.symbol.upper(),
        capital=payload.capital,
        risk_pct=payload.risk_pct,
        rr_ratio=payload.rr_ratio,
        params={"live_mode": True,"mtf_candles": confirmation_candles, "htf_candles": trend_candles, "h1_candles": hourly_candles},
    )
    gate_active_signals, rejected_signals, stale_signals = split_signals(
    raw_signals,
    candles_1m=candles,
    candles_by_timeframe={
        "5m": confirmation_candles,
        "15m": trend_candles,
        "1h": hourly_candles,
    },
    )
    # Optional audit ingestion occurs before any paper-trade generation.
    # Ingestion errors deliberately abort the scan instead of allowing unaudited execution.
    from Backend.application.signal_event_ingestion import (
        scanner_event_ingestion_enabled,
        record_scanner_decisions,
    )
    if scanner_event_ingestion_enabled():
        record_scanner_decisions(
            gate_active_signals,
            rejected_signals,
            stale_signals,
            snapshot_time=candles[-1]["timestamp"] if candles else "NO_CANDLE",
        )
    signals, data_source = validate_signals(
        gate_active_signals,
        symbol=payload.symbol,
        candles=candles,
        candle_source=candles_response.get("source"),
    )
    serialized_signals = [serialize_signal(signal) for signal in signals]
    institutional_analysis = analyze_market_structure(candles, signals=signals, raw_signals=raw_signals)

    auto_trade_blocked_reason: str | None = None
    if payload.auto_trade:
        halt = kill_switch_status()
        market_status = str(getattr(candle_validation, "market_status", "UNKNOWN"))
        if halt.get("active"):
            auto_trade_blocked_reason = f"KILL_SWITCH_ACTIVE: {halt.get('reason') or 'Trading halted'}"
        elif any(response.get("provider_error") for response in (candles_response, confirmation_response, trend_response, hourly_response)):
            auto_trade_blocked_reason = "MARKET_DATA_NOT_EXECUTABLE: PROVIDER_ERROR_FALLBACK"
        elif not bool(getattr(candle_validation, "valid_for_execution", False)):
            auto_trade_blocked_reason = f"MARKET_DATA_NOT_EXECUTABLE: {market_status}"
        elif market_status.upper() != "LIVE MARKET":
            auto_trade_blocked_reason = f"MARKET_NOT_LIVE_FOR_EXECUTION: {market_status}"
        elif not stored_market_data_readiness(execution_timestamp, interval_seconds=_interval_seconds(payload.interval))["execution_fresh"]:
            auto_trade_blocked_reason = "MARKET_DATA_NOT_EXECUTABLE: COMPLETED_CANDLE_REQUIRED"

    # An explicit PAPER-ONLY option pilot must never treat underlying NIFTY
    # spot signals as filled CE/PE contracts. Select a verified candidate
    # instead; option order sizing, fill simulation and exits remain blocked.
    option_candidate = None
    option_paper_pilot = (
        payload.auto_trade
        and payload.symbol.upper() == "NIFTY"
        and os.getenv("QUANTGRID_AUTO_OPTION_PAPER_CANDIDATES", "").strip().lower()
        in {"1", "true", "yes"}
    )
    if option_paper_pilot and auto_trade_blocked_reason is None:
        option_candidate = _paper_option_candidate(signals)
    auto_trades = []
    if payload.auto_trade and auto_trade_blocked_reason is None and not option_paper_pilot:
        if payload.symbol.upper() == "NIFTY":
            from Backend.application.options.auto_paper_execution import execute_option_paper

            auto_trades = [execute_option_paper(
                signal, capital=payload.capital, risk_pct=payload.risk_pct,
                rr_ratio=payload.rr_ratio,
                candle_ready=lambda: stored_market_data_readiness(
                    execution_timestamp,
                    interval_seconds=_interval_seconds(payload.interval),
                )["execution_fresh"],
            ) for signal in signals]
        else:
            auto_trades = _generate_paper_trades(signals, candle_ready=lambda: stored_market_data_readiness(
                execution_timestamp,
                interval_seconds=_interval_seconds(payload.interval),
            )["execution_fresh"])
    if any(str(trade.get("reason") or "").startswith("MARKET_DATA_NOT_EXECUTABLE") for trade in auto_trades):
        auto_trade_blocked_reason = "MARKET_DATA_NOT_EXECUTABLE: COMPLETED_CANDLE_REQUIRED"
    if option_paper_pilot and auto_trade_blocked_reason is None:
        auto_trade_blocked_reason = "NIFTY_OPTION_CANDIDATE_ONLY_NO_EXECUTION"
    logger.info(
        "Live analysis generated signals=%s persisted_paper_trades=%s no_trade=%s no_trade_reasons=%s for %s/%s",
        len(serialized_signals),
        sum(trade.get("status") == "paper_simulated" for trade in auto_trades),
        sum(trade.get("status") == "no_trade" for trade in auto_trades),
        [trade.get("reason") for trade in auto_trades if trade.get("status") == "no_trade"],
        payload.symbol.upper(),
        payload.strategy,
    )
    return {
        "data_source": data_source,
        "candles_analyzed": len(candles),
        "auto_trade": payload.auto_trade,
        "auto_trade_blocked_reason": auto_trade_blocked_reason,
        "execution_mode": execution_mode,
        "market_data": {
            "source": candles_response.get("source"),
            "market_symbol": candles_response.get("market_symbol"),
            "volume_status": candles_response.get("volume_status"),
            "warning": candles_response.get("warning"),
            "validation": candle_validation.model_dump(),
        },
        "validation": candle_validation.model_dump(),
        "institutional_analysis": institutional_analysis,
        "signals": serialized_signals,
        "active_signals": serialized_signals,
        "rejected_signals": [
            {"signal": serialize_signal(item["signal"]), "decision": item["decision"]}
            for item in rejected_signals
        ],
        "stale_signals": [
            {"signal": serialize_signal(item["signal"]), "decision": item["decision"]}
            for item in stale_signals
        ],
        "trades": auto_trades,
        "option_candidate": option_candidate,
    }


def _finish_claimed_job(job_id: str, payload_data: dict[str, Any]) -> dict[str, Any] | None:
    payload = LiveAnalysisPayload(**payload_data)
    try:
        result = run_live_analysis(payload)
        finished_job = update_job(
            job_id,
            {
                "status": "completed",
                "completed_at": utc_now(),
                "result": result,
            },
        )
    except Exception as exc:
        logger.exception("Live analysis job failed: %s", job_id)
        finished_job = update_job(
            job_id,
            {
                "status": "failed",
                "completed_at": utc_now(),
                "error": str(exc),
            },
        )

    if finished_job:
        publish_job_update(finished_job)
        alert_job_finished(finished_job)
    return finished_job


async def execute_job(job_id: str) -> dict[str, Any] | None:
    await asyncio.sleep(JOB_START_DELAY_SECONDS)
    claimed = claim_job(job_id)
    if claimed is None:
        return None

    job, payload_data = claimed
    publish_job_update(job)
    await asyncio.sleep(JOB_START_DELAY_SECONDS)
    return await asyncio.to_thread(_finish_claimed_job, job_id, payload_data)


def process_next_job() -> dict[str, Any] | None:
    time.sleep(JOB_START_DELAY_SECONDS)
    claimed = claim_next_queued_job()
    if claimed is None:
        return None

    job, payload_data = claimed
    publish_job_update(job)
    return _finish_claimed_job(job["job_id"], payload_data)


def run_worker_loop(poll_interval: float = 1.0) -> None:
    logger.info("Live analysis worker started")
    while True:
        processed = process_next_job()
        if processed is None:
            time.sleep(poll_interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker_loop()
